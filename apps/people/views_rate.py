# apps/people/views_rate.py
from django.contrib import messages
from django.db import transaction
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from .models import Assessment, Attempt, Cohort, Enrollment, StudentGuardian
from .services import can_teach_cohort, can_teach_enrollment, recompute_trs_score
from .views_teach import TeacherRequiredMixin

# Labels match the TRS bands. Values are the percent of the maximum score each level is saved as.
LEVELS = [('Emerging', 10), ('Developing', 30), ('Proficient', 50), ('Advanced', 70), ('Exceptional', 90)]
LEVEL_VALUES = {value for _, value in LEVELS}


def rateable_assessments(track):
    return (Assessment.objects.filter(track=track, media_required=False)
            .select_related('dimension').order_by('dimension__name', 'title'))


def _nearest_level(percent):
    return min(LEVELS, key=lambda level: abs(level[1] - percent))[1]


def current_ratings(enrollments, assessment):
    ratings = {}
    attempts = (Attempt.objects
                .filter(enrollment__in=enrollments, assessment=assessment, status=Attempt.Status.VERIFIED)
                .order_by('submitted_at'))
    for a in attempts:
        percent = (a.score or 0) * 100 / assessment.max_score if assessment.max_score else 0
        ratings[a.enrollment_id] = {'level': _nearest_level(percent), 'note': a.feedback}
    return ratings


def guarded_student_ids(user, enrollments):
    return set(StudentGuardian.objects
               .filter(guardian=user, student_id__in=[e.student_id for e in enrollments])
               .values_list('student_id', flat=True))


@transaction.atomic
def save_ratings(enrollments, assessment, post, reviewer):
    locked = guarded_student_ids(reviewer, enrollments)
    saved = 0
    for e in enrollments:
        if e.student_id in locked:
            continue
        raw = post.get(f'level_{e.pk}', '')
        if not raw.isdigit() or int(raw) not in LEVEL_VALUES:
            continue  # "Not rated" or tampered value
        if Attempt.objects.filter(enrollment=e, assessment=assessment,
                                  status=Attempt.Status.AUTO_PASSED).exists():
            continue
        attempt = (Attempt.objects
                   .filter(enrollment=e, assessment=assessment,
                           status__in=[Attempt.Status.VERIFIED, Attempt.Status.NEEDS_REVIEW])
                   .order_by('-submitted_at').first())
        if attempt is None:
            attempt = Attempt(enrollment=e, assessment=assessment, submitted_by=reviewer)
        attempt.status = Attempt.Status.VERIFIED
        attempt.score = round(int(raw) * assessment.max_score / 100)
        attempt.feedback = post.get(f'note_{e.pk}', '').strip()[:500]
        attempt.save()
        recompute_trs_score(e.student, assessment.dimension)
        saved += 1
    return saved


class _RateBase(TeacherRequiredMixin, View):
    """Subclasses supply: _load(request, key) -> (enrollments, track, back_url) or None."""

    def _page(self, request, key, assessment_id):
        loaded = self._load(request, key)
        if loaded is None:
            return None, HttpResponseForbidden("You don't teach this class.")
        enrollments, track, back_url = loaded
        assessments = list(rateable_assessments(track))
        assessment = next((a for a in assessments if str(a.pk) == str(assessment_id)), None)
        return (enrollments, track, back_url, assessments, assessment), None

    def _render(self, request, enrollments, track, back_url, assessments, assessment):
        rows = []
        if assessment is not None:
            ratings = current_ratings(enrollments, assessment)
            locked = guarded_student_ids(request.user, enrollments)
            for e in enrollments:
                rows.append({'enrollment': e, 'locked': e.student_id in locked,
                             **ratings.get(e.pk, {'level': None, 'note': ''})})
        return render(request, 'people/teach_rate.html', {
            'track': track, 'back_url': back_url, 'assessments': assessments,
            'assessment': assessment, 'rows': rows, 'levels': LEVELS,
        })

    def get(self, request, **kwargs):
        page, error = self._page(request, kwargs, request.GET.get('assessment'))
        return error or self._render(request, *page)

    def post(self, request, **kwargs):
        page, error = self._page(request, kwargs, request.POST.get('assessment'))
        if error:
            return error
        enrollments, _, _, _, assessment = page
        if assessment is None or not assessment.max_score:
            messages.error(request, "Choose an assessment with a maximum score first.")
            return redirect(request.path)
        count = save_ratings(enrollments, assessment, request.POST, request.user)
        messages.success(request, f"Saved {count} rating(s) for {assessment.title}.")
        return redirect(f"{request.path}?assessment={assessment.pk}")


class CohortRateView(_RateBase):
    def _load(self, request, kwargs):
        cohort = get_object_or_404(Cohort.objects.select_related('track'), pk=kwargs['pk'])
        if not can_teach_cohort(request.user, cohort):
            return None
        enrollments = list(cohort.enrollments.filter(status=Enrollment.Status.ACTIVE)
                           .select_related('student')
                           .order_by('student__first_name', 'student__last_name'))
        return enrollments, cohort.track, reverse('teach-cohort', args=[cohort.pk])


class OneOnOneRateView(_RateBase):
    def _load(self, request, kwargs):
        enrollment = get_object_or_404(
            Enrollment.objects.select_related('student', 'track'),
            pk=kwargs['enrollment_id'], delivery_mode=Enrollment.DeliveryMode.ONE_ON_ONE)
        if not can_teach_enrollment(request.user, enrollment):
            return None
        return [enrollment], enrollment.track, reverse('teach-enrollment', args=[enrollment.pk])