# apps/cbt/admin.py
from django.contrib import admin, messages
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.html import format_html

from . import importer
from .exports import scores_response
from .models import CbtAttempt, ExamSitting, Question


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('short_text', 'class_level', 'subject', 'term', 'correct', 'is_active')
    list_filter = ('class_level', 'subject', 'term', 'is_active')
    search_fields = ('text',)
    list_per_page = 50
    actions = ['activate', 'deactivate']
    change_list_template = 'admin/cbt/question/change_list.html'

    @admin.display(description='Question')
    def short_text(self, obj):
        return obj.text[:90]

    @admin.action(description="Make selected questions active")
    def activate(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_active=True)} question(s) activated.")

    @admin.action(description="Make selected questions inactive")
    def deactivate(self, request, queryset):
        self.message_user(request, f"{queryset.update(is_active=False)} question(s) deactivated.")

    def get_urls(self):
        custom = [
            path('import/', self.admin_site.admin_view(self.import_view), name='cbt_question_import'),
            path('import/template.csv', self.admin_site.admin_view(self.template_view), name='cbt_question_template'),
        ]
        return custom + super().get_urls()

    def template_view(self, request):
        response = HttpResponse(importer.sample_csv(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="cbt-questions-template.csv"'
        return response

    def import_view(self, request):
        if not self.has_add_permission(request):
            raise Http404
        context = {**self.admin_site.each_context(request), 'opts': self.model._meta, 'title': 'Bulk import questions',
                   'columns': importer.COLUMNS}
        if request.method == 'POST' and request.FILES.get('file'):
            try:
                rows = importer.read_rows(request.FILES['file'])
            except importer.ImportFileError as exc:
                messages.error(request, str(exc))
                return render(request, 'admin/cbt/question/import.html', context)
            valid, errors, duplicates = importer.parse(rows)
            if errors:
                context.update(errors=errors[:50], error_total=len(errors), checked=len(rows))
                messages.error(request, f"Nothing was imported. Fix the {len(errors)} row(s) below and upload again.")
                return render(request, 'admin/cbt/question/import.html', context)
            with transaction.atomic():
                Question.objects.bulk_create(valid)
            note = f" {duplicates} duplicate(s) skipped." if duplicates else ""
            messages.success(request, f"Imported {len(valid)} question(s).{note}")
            return redirect(reverse('admin:cbt_question_changelist'))
        if request.method == 'POST':
            messages.error(request, "Choose a file first.")
        return render(request, 'admin/cbt/question/import.html', context)


@admin.register(ExamSitting)
class ExamSittingAdmin(admin.ModelAdmin):
    list_display = ('title', 'class_level', 'term', 'code', 'question_count', 'duration_minutes',
                    'questions_in_bank', 'is_open', 'taken', 'scores_link')
    list_filter = ('is_open', 'term', 'class_level')
    search_fields = ('title', 'code', 'class_level')
    readonly_fields = ('code', 'created_at')
    actions = ['open_exams', 'close_exams', 'download_scores']

    @admin.display(description='In bank')
    def questions_in_bank(self, obj):
        count = obj.available_count
        if count < obj.question_count:
            return format_html('<span style="color:#b91c1c;font-weight:600">{} (need {})</span>', count, obj.question_count)
        return count

    @admin.display(description='Taken')
    def taken(self, obj):
        return obj.attempts.count()

    @admin.display(description='Scores')
    def scores_link(self, obj):
        return format_html('<a href="{}">Download</a>', reverse('admin:cbt_examsitting_scores', args=[obj.pk]))

    def get_urls(self):
        custom = [path('<int:pk>/scores/', self.admin_site.admin_view(self.scores_view), name='cbt_examsitting_scores')]
        return custom + super().get_urls()

    def scores_view(self, request, pk):
        sitting = ExamSitting.objects.filter(pk=pk).first()
        if sitting is None or not self.has_view_permission(request, sitting):
            raise Http404
        return scores_response([sitting])

    @admin.action(description="Open selected exams for students")
    def open_exams(self, request, queryset):
        opened = 0
        for sitting in queryset:
            if sitting.is_ready:
                sitting.is_open = True
                sitting.save(update_fields=['is_open'])
                opened += 1
            else:
                self.message_user(request, f"'{sitting.title}' wasn't opened: the bank has {sitting.available_count} "
                                           f"question(s) but it needs {sitting.question_count}.", messages.ERROR)
        if opened:
            self.message_user(request, f"Opened {opened} exam(s).")

    @admin.action(description="Close selected exams")
    def close_exams(self, request, queryset):
        self.message_user(request, f"Closed {queryset.update(is_open=False)} exam(s).")

    @admin.action(description="Download scores (CSV) for selected exams")
    def download_scores(self, request, queryset):
        return scores_response(queryset)


@admin.register(CbtAttempt)
class CbtAttemptAdmin(admin.ModelAdmin):
    """Read-only record. Delete a row to let that student sit the exam again."""
    list_display = ('student_name', 'admission_no', 'sitting', 'status', 'exam_score', 'midterm_estimate',
                    'leave_count', 'submitted_at')
    list_filter = ('sitting', 'status')
    search_fields = ('student_name', 'admission_no')
    readonly_fields = [f.name for f in CbtAttempt._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
