# apps/people/services.py
from datetime import timedelta
from decimal import Decimal
from django.db.models import Q
from django.utils import timezone

from .models import (Attempt, AttendanceRecord, Cohort, Enrollment, Price, Student,
                     StudentGuardian, Track, TRSScore, DEFAULT_PLAN)


    



def attach_student_profile(user, claim_code=None):
    """
    Call right after creating a TUser with role=STUDENT.
    Links to an existing unclaimed Student profile if a valid claim_code
    was supplied; otherwise creates a fresh independent profile.
    """
    if claim_code:
        student = Student.objects.filter(claim_code=claim_code, user__isnull=True).first()
        if student:
            student.user = user
            student.claim_code = None
            student.save(update_fields=['user', 'claim_code'])
            return student

    return Student.objects.create(
        user=user,
        first_name=user.first_name,
        last_name=user.last_name,
    )

# TRS related
# enrolment checks
def can_act_for_student(user, student):
    """Own account, or a guardian of a student who has no login of their own."""
    if not user.is_authenticated:
        return False
    if student.user_id is not None:
        return student.user_id == user.id
    return StudentGuardian.objects.filter(student=student, guardian=user).exists()


def advance_if_lesson_complete(enrollment, lesson):
    if lesson is None or enrollment.delivery_mode == Enrollment.DeliveryMode.COHORT:
        return False
    current = enrollment.effective_lesson
    if current is None or lesson.pk != current.pk:
        return False  # catch-up work on an earlier lesson must not advance anyone
    assessment_ids = set(lesson.assessments.values_list('id', flat=True))
    if not assessment_ids:
        return False
    finalized_ids = set(
        Attempt.objects.filter(
            enrollment=enrollment, assessment_id__in=assessment_ids,
            status__in=[Attempt.Status.VERIFIED, Attempt.Status.AUTO_PASSED],
        ).values_list('assessment_id', flat=True)
    )
    if finalized_ids >= assessment_ids:
        return enrollment.mark_current_lesson_complete()
    return False


# recompute the TRS score for a student in a given dimension, based on all verified attempts.And delivery dimension is special — it only counts the latest verified attempt, not an average of all attempts.
def recompute_trs_score(student, dimension):
    finalized = Attempt.objects.filter(
        enrollment__student=student,
        assessment__dimension=dimension,
        status__in=[Attempt.Status.VERIFIED, Attempt.Status.AUTO_PASSED],
        score__isnull=False,
    )

    if dimension.code == 'delivery':
        # Snapshot-only — the current capstone state, not a history of every attempt.
        latest = finalized.order_by('-reviewed_at', '-submitted_at').first()
        if not latest:
            return
        pct = (Decimal(latest.score) / Decimal(latest.assessment.max_score)) * 100
        TRSScore.objects.update_or_create(
            student=student, dimension=dimension,
            defaults={'score': round(pct, 2), 'attempt_count': 1},
        )
        return

    count = finalized.count()
    if count == 0:
        return
    total_pct = sum(Decimal(a.score) / Decimal(a.assessment.max_score) for a in finalized)
    avg_pct = (total_pct / count) * 100
    TRSScore.objects.update_or_create(
        student=student, dimension=dimension,
        defaults={'score': round(avg_pct, 2), 'attempt_count': count},
    )

# 
def can_manage_student(user, student):
    if not user.is_authenticated:
        return False
    return student.user_id == user.id or StudentGuardian.objects.filter(
        student=student, guardian=user
    ).exists()

#


def user_school(user):
    return getattr(user, 'school', None)  # only school partners have one


def open_cohorts_for(user, track):
    """Cohorts of this track this user may enroll into right now."""
    now = timezone.now()
    school = user_school(user)
    visible = Q(school__isnull=True)
    if school is not None:
        visible |= Q(school=school)
    return (Cohort.objects.filter(track=track, is_active=True).filter(visible)
            .filter(Q(enrollment_opens_at__isnull=True) | Q(enrollment_opens_at__lte=now))
            .filter(Q(enrollment_closes_at__isnull=True) | Q(enrollment_closes_at__gte=now)))


def tracks_for(user):
    """Tracks this user should see in the enrollment picker."""
    school = user_school(user)
    q = Q(audience=Track.Audience.PUBLIC)
    if school is not None:
        q |= Q(audience=Track.Audience.SCHOOL, cohorts__school=school, cohorts__is_active=True)
    return Track.objects.filter(is_active=True).filter(q).distinct()

LIVE_STATUSES = [Enrollment.Status.PENDING_PAYMENT, Enrollment.Status.ACTIVE]
MAX_ROSTER = 60


def school_cohorts_for(user):
    """Open cohorts that belong to this school partner's school."""
    school = user_school(user)
    if school is None:
        return Cohort.objects.none()
    now = timezone.now()
    return (Cohort.objects.filter(school=school, is_active=True)
            .filter(Q(enrollment_opens_at__isnull=True) | Q(enrollment_opens_at__lte=now))
            .filter(Q(enrollment_closes_at__isnull=True) | Q(enrollment_closes_at__gte=now))
            .select_related('track'))


def seats_left(cohort):
    if not cohort.capacity:
        return None
    taken = cohort.enrollments.filter(status__in=LIVE_STATUSES).count()
    return max(cohort.capacity - taken, 0)


def parse_roster(text):
    """Turn pasted text into [{'first','last'}]. Returns (rows, errors, notes)."""
    rows, errors, notes, seen = [], [], [], set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = " ".join(raw.replace(",", " ").split())
        if not line:
            continue
        parts = line.split(" ")
        if len(parts) < 2:
            errors.append(f'Line {number}: "{line}" needs a first and a last name.')
            continue
        first, last = parts[0], " ".join(parts[1:])
        if len(first) > 100 or len(last) > 100:
            errors.append(f"Line {number}: that name is too long.")
            continue
        key = (first.lower(), last.lower())
        if key in seen:
            notes.append(f"{first} {last} was listed twice, so it counts once.")
            continue
        seen.add(key)
        rows.append({'first': first, 'last': last})
    if len(rows) > MAX_ROSTER:
        errors.append(f"Please add at most {MAX_ROSTER} students at a time.")
    return rows, errors, notes


def build_roster_plan(user, cohort, rows):
    """Mark each row: new student / existing (will be enrolled) / already (skip)."""
    existing = {(s.first_name.lower(), s.last_name.lower()): s
                for s in Student.objects.filter(guardianships__guardian=user)}
    live_ids = set(Enrollment.objects.filter(
        track=cohort.track, status__in=LIVE_STATUSES, student__in=list(existing.values()),
    ).values_list('student_id', flat=True))
    plan = []
    for row in rows:
        student = existing.get((row['first'].lower(), row['last'].lower()))
        if student is None:
            kind = 'new'
        elif student.pk in live_ids:
            kind = 'already'
        else:
            kind = 'existing'
        plan.append({**row, 'student': student, 'kind': kind})
    return plan


def enroll_in_school_cohort(student, cohort, enrolled_by):
    """Active, school-billed enrollment. Returns (enrollment, created)."""
    live = Enrollment.objects.filter(student=student, track=cohort.track, status__in=LIVE_STATUSES).first()
    if live:
        return live, False
    enrollment = Enrollment(
        student=student, track=cohort.track, delivery_mode=Enrollment.DeliveryMode.COHORT,
        cohort=cohort, enrolled_by=enrolled_by, school=cohort.school,
        billed_to=Enrollment.BilledTo.SCHOOL, status=Enrollment.Status.ACTIVE,
        activated_at=timezone.now(),
    )
    enrollment.full_clean()
    enrollment.save()
    return enrollment, True




def verify_attempt(attempt, *, reviewer, score, feedback=""):
    attempt.score = score
    attempt.status = Attempt.Status.VERIFIED
    attempt.reviewed_by = reviewer
    attempt.reviewed_at = timezone.now()
    if feedback:
        attempt.feedback = feedback  # never touch attempt.notes: that's the student's own answer
    attempt.save()
    recompute_trs_score(attempt.enrollment.student, attempt.assessment.dimension)
    advance_if_lesson_complete(attempt.enrollment, attempt.assessment.lesson)


def reject_attempt(attempt, *, reviewer, feedback=""):
    attempt.status = Attempt.Status.REJECTED
    attempt.reviewed_by = reviewer
    attempt.reviewed_at = timezone.now()
    if feedback:
        attempt.feedback = feedback
    attempt.save()


def can_teach_cohort(user, cohort):
    if not user.is_authenticated:
        return False
    if user.is_staff or user.role == user.Role.ADMIN:
        return True
    return user.role == user.Role.INSTRUCTOR and cohort.instructors.filter(pk=user.pk).exists()


def teachable_cohorts(user):
    qs = Cohort.objects.select_related('track', 'school').filter(is_active=True)
    if user.is_staff or user.role == user.Role.ADMIN:
        return qs
    if user.role == user.Role.INSTRUCTOR:
        return qs.filter(instructors=user)
    return qs.none()


def cohort_roster(cohort):
    """Returns (rows, current_lesson). Progress is measured on the batch's current lesson."""
    lesson = cohort.effective_lesson()
    enrollments = list(cohort.enrollments.filter(status__in=LIVE_STATUSES)
                       .select_related('student').order_by('student__first_name', 'student__last_name'))
    assessment_ids = list(lesson.assessments.values_list('id', flat=True)) if lesson else []
    done, waiting = {}, set()
    if enrollments and assessment_ids:
        attempts = Attempt.objects.filter(enrollment__in=enrollments, assessment_id__in=assessment_ids)
        for enrollment_id, assessment_id, status in attempts.values_list('enrollment_id', 'assessment_id', 'status'):
            if status in (Attempt.Status.VERIFIED, Attempt.Status.AUTO_PASSED):
                done.setdefault(enrollment_id, set()).add(assessment_id)
            elif status == Attempt.Status.NEEDS_REVIEW:
                waiting.add(enrollment_id)
    rows = [{'enrollment': e, 'student': e.student, 'done': len(done.get(e.id, ())),
             'total': len(assessment_ids), 'waiting': e.id in waiting} for e in enrollments]
    return rows, lesson


# attendance
ATTENDED = [AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.LATE]


def attendance_summary(enrollment):
    counted = enrollment.attendance.exclude(status=AttendanceRecord.Status.EXCUSED)
    return {'attended': counted.filter(status__in=ATTENDED).count(), 'total': counted.count()}


def consistency_score(student, today=None):
    """Attendance % over the trailing 4 weeks, or None if no sessions were recorded."""
    today = today or timezone.localdate()
    records = (AttendanceRecord.objects
               .filter(enrollment__student=student,
                       session__date__gte=today - timedelta(days=28), session__date__lte=today)
               .exclude(status=AttendanceRecord.Status.EXCUSED))
    total = records.count()
    if not total:
        return None
    return round(Decimal(records.filter(status__in=ATTENDED).count()) * 100 / Decimal(total), 2)



DEFAULT_REGION = 'NG'


def price_for(track, delivery_mode, region=DEFAULT_REGION, on=None, plan_code=DEFAULT_PLAN):
    """The price in force today for one plan of this format, or None if none is set."""
    today = on or timezone.localdate()
    return (Price.objects
            .filter(track=track, delivery_mode=delivery_mode, region=region, plan_code=plan_code,
                    is_active=True, effective_from__lte=today)
            .order_by('-effective_from').first())


def plans_for(track, delivery_mode, region=DEFAULT_REGION, on=None):
    """The price in force today for each plan of this format, shortest period first."""
    today = on or timezone.localdate()
    rows = (Price.objects
            .filter(track=track, delivery_mode=delivery_mode, region=region,
                    is_active=True, effective_from__lte=today)
            .order_by('plan_code', '-effective_from'))
    current = {}
    for row in rows:
        current.setdefault(row.plan_code, row)  # newest row per plan comes first
    return sorted(current.values(), key=lambda p: (p.access_days, p.amount))


def region_for(user):
    """Pricing region for this user. Always NG until a second currency exists; later it will
    read the billing country chosen at checkout."""
    return DEFAULT_REGION


def can_teach_enrollment(user, enrollment):
    if not user.is_authenticated:
        return False
    if user.is_staff or user.role == user.Role.ADMIN:
        return True
    if enrollment.cohort_id:
        return can_teach_cohort(user, enrollment.cohort)
    return user.role == user.Role.INSTRUCTOR and enrollment.instructor_id == user.id


def can_manage_wards(user):
    """Anyone may be a parent or guardian: admins, instructors, school staff. A student only if they are an
    independent adult learner (no guardian of their own)."""
    if not user.is_authenticated:
        return False
    if user.role != user.Role.STUDENT:
        return True
    profile = getattr(user, 'student_profile', None)
    return profile is not None and not profile.guardianships.exists()

def can_share_report(user, student):
    """A guardian, or a student who has no guardian (an independent adult learner)."""
    if not user.is_authenticated:
        return False
    if StudentGuardian.objects.filter(student=student, guardian=user).exists():
        return True
    return student.user_id == user.id and not student.guardianships.exists()


def teachable_one_on_one(user):
    qs = (Enrollment.objects
          .filter(delivery_mode=Enrollment.DeliveryMode.ONE_ON_ONE, status=Enrollment.Status.ACTIVE)
          .select_related('student', 'track').order_by('student__first_name'))
    if user.is_staff or user.role == user.Role.ADMIN:
        return qs
    if user.role == user.Role.INSTRUCTOR:
        return qs.filter(instructor=user)
    return qs.none()