# apps/cbt/models.py
"""Login-free computer-based tests. Students enter with an exam code; questions come from a bank."""
import secrets

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'  # no 0/O/1/I/L: easy to read out in a classroom
LETTERS = ('A', 'B', 'C', 'D')


def new_token():
    return secrets.token_urlsafe(24)


class Term(models.TextChoices):
    FIRST = 'first', 'First term'
    SECOND = 'second', 'Second term'
    THIRD = 'third', 'Third term'


class Question(models.Model):
    class_level = models.CharField(max_length=80, db_index=True, help_text="e.g. Primary 4, JSS 2, SS 1")
    subject = models.CharField(max_length=80, default='Coding')
    term = models.CharField(max_length=10, choices=Term.choices, blank=True,
                            help_text="Leave blank if the question can be used in any term.")
    text = models.TextField(max_length=1000)
    option_a = models.CharField(max_length=300)
    option_b = models.CharField(max_length=300)
    option_c = models.CharField(max_length=300, blank=True)
    option_d = models.CharField(max_length=300, blank=True)
    correct = models.CharField(max_length=1, choices=[(l, l) for l in LETTERS])
    is_active = models.BooleanField(default=True, help_text="Untick to stop a question being used without deleting it.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['class_level', 'subject', 'id']

    def __str__(self):
        return f"{self.class_level}: {self.text[:60]}"

    def options(self):
        """{'A': text, ...} for the options that exist, in A-D order."""
        found = {l: getattr(self, f'option_{l.lower()}').strip() for l in LETTERS}
        return {l: t for l, t in found.items() if t}

    def clean(self):
        options = self.options()
        letters = list(options)
        if len(letters) < 2 or letters != list(LETTERS[:len(letters)]):
            raise ValidationError("Give at least options A and B, and don't skip a letter (no C without B).")
        if self.correct not in options:
            raise ValidationError("The correct answer must be one of the options you filled in.")


class ExamSitting(models.Model):
    """One exam opened by the admin for one class and term. Students enter with its code."""
    title = models.CharField(max_length=120, help_text="e.g. JSS 2 First Term Coding Exam")
    class_level = models.CharField(max_length=80, help_text="Must match the class used in the question bank.")
    subject = models.CharField(max_length=80, default='Coding')
    term = models.CharField(max_length=10, choices=Term.choices)
    code = models.CharField(max_length=8, unique=True, editable=False)
    question_count = models.PositiveSmallIntegerField(default=20, help_text="How many questions each student sees.")
    duration_minutes = models.PositiveSmallIntegerField(default=30)
    exam_marks = models.PositiveSmallIntegerField(default=60, help_text="The exam is scored out of this.")
    midterm_marks = models.PositiveSmallIntegerField(default=40, help_text="Mid-term is out of this.")
    midterm_floor = models.PositiveSmallIntegerField(default=20, help_text="Nobody's estimated mid-term goes below this.")
    is_open = models.BooleanField(default=False, help_text="Students can only start while this is ticked.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} ({self.code})"

    def available_questions(self):
        qs = Question.objects.filter(is_active=True, class_level__iexact=self.class_level,
                                     subject__iexact=self.subject)
        return qs.filter(models.Q(term=self.term) | models.Q(term=''))

    @property
    def available_count(self):
        return self.available_questions().count()

    @property
    def is_ready(self):
        return self.question_count > 0 and self.available_count >= self.question_count

    def clean(self):
        if self.question_count < 1:
            raise ValidationError({'question_count': "Show at least 1 question."})
        if self.duration_minutes < 1:
            raise ValidationError({'duration_minutes': "Allow at least 1 minute."})
        if self.midterm_floor > self.midterm_marks:
            raise ValidationError({'midterm_floor': "The floor can't be higher than the mid-term total."})
        if self.is_open and self.pk is not None and not self.is_ready:
            raise ValidationError(
                f"Can't open this exam: it shows {self.question_count} questions but the bank has only "
                f"{self.available_count} for {self.class_level}, {self.get_term_display()}.")

    def save(self, *args, **kwargs):
        if not self.code:
            while True:
                code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(6))
                if not ExamSitting.objects.filter(code=code).exists():
                    self.code = code
                    break
        super().save(*args, **kwargs)


class CbtAttempt(models.Model):
    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'In progress'
        SUBMITTED = 'submitted', 'Submitted'
        AUTO_SUBMITTED = 'auto_submitted', 'Auto-submitted (left the exam page)'
        TIMED_OUT = 'timed_out', 'Time ran out'

    sitting = models.ForeignKey(ExamSitting, on_delete=models.CASCADE, related_name='attempts')
    student_name = models.CharField(max_length=120)
    admission_no = models.CharField(max_length=40)
    admission_key = models.CharField(max_length=40, editable=False)
    token = models.CharField(max_length=48, unique=True, default=new_token, editable=False)
    question_ids = models.JSONField(default=list)
    option_orders = models.JSONField(default=dict)
    answers = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_PROGRESS)
    started_at = models.DateTimeField(default=timezone.now)
    deadline = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    leave_count = models.PositiveSmallIntegerField(default=0)
    leave_log = models.JSONField(default=list)
    total_questions = models.PositiveSmallIntegerField(default=0)
    correct_count = models.PositiveSmallIntegerField(null=True, blank=True)
    exam_score = models.PositiveSmallIntegerField(null=True, blank=True)
    midterm_estimate = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['sitting', 'student_name']
        constraints = [models.UniqueConstraint(fields=['sitting', 'admission_key'], name='one_attempt_per_student')]

    def __str__(self):
        return f"{self.student_name} ({self.admission_no}) · {self.sitting.title}"
