# apps/cbt/services.py
import random
from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import CbtAttempt, Question
from .scoring import exam_score, midterm_estimate

MAX_LEAVES = 3          # the 3rd time a student leaves the exam page, the exam is submitted
GRACE_SECONDS = 20      # a submit that arrives just after the clock hits zero is still accepted
LEAVE_DEDUPE_SECONDS = 2  # blur + hidden fire together: one real exit is one strike


class StartError(Exception):
    pass


class AlreadyStarted(Exception):
    def __init__(self, attempt):
        self.attempt = attempt


def normalize_key(admission_no):
    return ''.join(admission_no.lower().split())


def start_attempt(sitting, name, admission_no, now=None):
    now = now or timezone.now()
    if not sitting.is_open:
        raise StartError("This exam is not open. Please ask your teacher.")
    if not sitting.is_ready:
        raise StartError("This exam isn't ready yet. Please tell your teacher.")
    key = normalize_key(admission_no)
    existing = sitting.attempts.filter(admission_key=key).first()
    if existing:
        raise AlreadyStarted(existing)
    ids = list(sitting.available_questions().values_list('pk', flat=True))
    chosen = random.sample(ids, sitting.question_count)
    questions = Question.objects.in_bulk(chosen)
    orders = {}
    for qid in chosen:
        letters = list(questions[qid].options())
        random.shuffle(letters)
        orders[str(qid)] = letters
    try:
        with transaction.atomic():
            return CbtAttempt.objects.create(
                sitting=sitting, student_name=' '.join(name.split()), admission_no=admission_no.strip(),
                admission_key=key, question_ids=chosen, option_orders=orders, started_at=now,
                deadline=now + timedelta(minutes=sitting.duration_minutes), total_questions=len(chosen))
    except IntegrityError:  # two requests for the same student at once
        raise AlreadyStarted(sitting.attempts.get(admission_key=key))


def remaining_seconds(attempt, now=None):
    now = now or timezone.now()
    return max(0, int((attempt.deadline - now).total_seconds()))


def finalize(attempt, status, now=None):
    """Mark an attempt finished and score it. Does nothing if it is already finished."""
    now = now or timezone.now()
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return attempt
    answers = attempt.answers or {}
    keys = dict(Question.objects.filter(pk__in=attempt.question_ids).values_list('pk', 'correct'))
    correct = sum(1 for qid, key in keys.items() if answers.get(str(qid)) == key)
    sitting = attempt.sitting
    score = exam_score(correct, attempt.total_questions, sitting.exam_marks)
    attempt.status = status
    attempt.submitted_at = min(now, attempt.deadline) if status == CbtAttempt.Status.TIMED_OUT else now
    attempt.correct_count = correct
    attempt.exam_score = score
    attempt.midterm_estimate = midterm_estimate(score, sitting.exam_marks, sitting.midterm_marks, sitting.midterm_floor)
    attempt.save()
    return attempt


def expire_if_needed(attempt, now=None):
    now = now or timezone.now()
    if attempt.status == CbtAttempt.Status.IN_PROGRESS and now > attempt.deadline + timedelta(seconds=GRACE_SECONDS):
        finalize(attempt, CbtAttempt.Status.TIMED_OUT, now)
    return attempt


def finalize_expired(sitting, now=None):
    """Score any attempt whose time has run out (student closed the laptop, lost power, etc.)."""
    for attempt in sitting.attempts.filter(status=CbtAttempt.Status.IN_PROGRESS):
        expire_if_needed(attempt, now)


def _valid_answer(attempt, qid, letter):
    return str(qid) in attempt.option_orders and letter in attempt.option_orders[str(qid)]


def save_answer(attempt, qid, letter, now=None):
    now = now or timezone.now()
    expire_if_needed(attempt, now)
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return False
    if not _valid_answer(attempt, qid, letter):
        raise ValueError("Not an option of this question.")
    attempt.answers[str(qid)] = letter
    attempt.save(update_fields=['answers'])
    return True


def submit(attempt, answers=None, now=None):
    now = now or timezone.now()
    expire_if_needed(attempt, now)
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return attempt
    for qid, letter in (answers or {}).items():
        if _valid_answer(attempt, qid, letter):
            attempt.answers[str(qid)] = letter
    return finalize(attempt, CbtAttempt.Status.SUBMITTED, now)


def record_leave(attempt, kind, now=None):
    """One strike per real exit. Returns the attempt; it is finalized on the MAX_LEAVES-th strike."""
    now = now or timezone.now()
    expire_if_needed(attempt, now)
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return attempt
    log = attempt.leave_log or []
    if log:
        last = datetime.fromisoformat(log[-1]['at'])
        if (now - last).total_seconds() < LEAVE_DEDUPE_SECONDS:
            return attempt
    attempt.leave_count += 1
    log.append({'at': now.isoformat(), 'kind': str(kind)[:20]})
    attempt.leave_log = log
    attempt.save(update_fields=['leave_count', 'leave_log'])
    if attempt.leave_count >= MAX_LEAVES:
        finalize(attempt, CbtAttempt.Status.AUTO_SUBMITTED, now)
    return attempt


def exam_payload(attempt, now=None):
    """Everything the browser needs. Never includes the correct answers."""
    questions_by_id = Question.objects.in_bulk(attempt.question_ids)
    questions = []
    for qid in attempt.question_ids:
        q = questions_by_id.get(qid)
        if q is None:
            continue
        options = q.options()
        order = [l for l in attempt.option_orders.get(str(qid), list(options)) if l in options]
        questions.append({'id': qid, 'text': q.text, 'options': [{'key': l, 'text': options[l]} for l in order]})
    return {
        'title': attempt.sitting.title, 'class_level': attempt.sitting.class_level,
        'student': attempt.student_name, 'remaining': remaining_seconds(attempt, now),
        'leaves': attempt.leave_count, 'max_leaves': MAX_LEAVES,
        'questions': questions, 'answers': attempt.answers,
    }
