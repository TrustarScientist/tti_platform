# apps/cbt/views.py
"""Public (no login) exam endpoints. The exam page is one page: nothing on it navigates away."""
import json

from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from . import services
from .models import CbtAttempt, ExamSitting

SESSION_KEY = 'cbt_attempt_token'
WRONG_CODE_LIMIT = 15       # wrong codes per IP per window. Right codes never count: a whole class shares one IP.
WRONG_CODE_WINDOW = 600


def _ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    return (forwarded.split(',')[0].strip() or request.META.get('REMOTE_ADDR', '')) or 'unknown'


def _throttle_key(request):
    return f"cbt-wrong-code:{_ip(request)}"


def _throttled(request):
    return cache.get(_throttle_key(request), 0) >= WRONG_CODE_LIMIT


def _count_wrong_code(request):
    cache.set(_throttle_key(request), cache.get(_throttle_key(request), 0) + 1, WRONG_CODE_WINDOW)


def _json_body(request):
    try:
        data = json.loads(request.body.decode() or '{}')
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _error(message, status=400, **extra):
    return JsonResponse({'error': message, **extra}, status=status)


def _sitting_for_code(request, code):
    if _throttled(request):
        return None, _error("Too many wrong codes. Please wait a few minutes and ask your teacher for the code.", 429)
    sitting = ExamSitting.objects.filter(code=(code or '').strip().upper()).first()
    if sitting is None:
        _count_wrong_code(request)
        return None, _error("That exam code isn't right. Check it with your teacher.", 404)
    return sitting, None


def _current_attempt(request):
    token = request.session.get(SESSION_KEY)
    if not token:
        return None
    attempt = CbtAttempt.objects.select_related('sitting').filter(token=token).first()
    return services.expire_if_needed(attempt) if attempt else None


def _active_attempt(request):
    attempt = _current_attempt(request)
    return attempt if attempt and attempt.status == CbtAttempt.Status.IN_PROGRESS else None


def _done_response(attempt):
    return JsonResponse({'submitted': True, 'status': attempt.status}, status=200)


@never_cache
@ensure_csrf_cookie
def home(request):
    attempt = _active_attempt(request)
    return render(request, 'cbt/exam.html', {
        'resume_title': attempt.sitting.title if attempt else '',
        'resume_name': attempt.student_name if attempt else '',
    })


@never_cache
@require_GET
def lookup(request):
    sitting, error = _sitting_for_code(request, request.GET.get('code'))
    if error:
        return error
    return JsonResponse({
        'title': sitting.title, 'class_level': sitting.class_level, 'term': sitting.get_term_display(),
        'subject': sitting.subject, 'questions': sitting.question_count, 'minutes': sitting.duration_minutes,
        'open': sitting.is_open and sitting.is_ready,
    })


@never_cache
@require_POST
def start(request):
    data = _json_body(request)
    name = ' '.join(str(data.get('name', '')).split())
    admission_no = str(data.get('admission_no', '')).strip()
    if len(name) < 2 or len(name) > 120:
        return _error("Please type your full name.")
    if not admission_no or len(admission_no) > 40:
        return _error("Please type your admission number.")
    sitting, error = _sitting_for_code(request, data.get('code'))
    if error:
        return error
    try:
        attempt = services.start_attempt(sitting, name, admission_no)
    except services.StartError as exc:
        return _error(str(exc), 409)
    except services.AlreadyStarted as exc:
        existing = services.expire_if_needed(exc.attempt)
        if existing.token == request.session.get(SESSION_KEY) and existing.status == CbtAttempt.Status.IN_PROGRESS:
            return _error("Your exam is already running on this device.", 409, resume=True)
        return _error("This admission number has already started or finished this exam. "
                      "If that's a mistake, tell your teacher.", 409)
    request.session[SESSION_KEY] = attempt.token
    return JsonResponse(services.exam_payload(attempt))


@never_cache
@require_POST
def resume(request):
    """Coming back after the page was closed or reloaded. Counts as leaving the exam once."""
    attempt = _current_attempt(request)
    if attempt is None:
        return _error("No exam to resume.", 404)
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return _done_response(attempt)
    services.record_leave(attempt, 'reload')
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return _done_response(attempt)
    return JsonResponse(services.exam_payload(attempt))


@never_cache
@require_POST
def answer(request):
    attempt = _current_attempt(request)
    if attempt is None:
        return _error("No exam in progress.", 404)
    data = _json_body(request)
    try:
        saved = services.save_answer(attempt, data.get('question'), str(data.get('option', '')))
    except ValueError:
        return _error("That isn't a valid answer.")
    if not saved:
        return _done_response(attempt)
    return JsonResponse({'saved': True, 'remaining': services.remaining_seconds(attempt)})


@never_cache
@require_POST
def leave(request):
    attempt = _current_attempt(request)
    if attempt is None:
        return _error("No exam in progress.", 404)
    services.record_leave(attempt, _json_body(request).get('kind', 'left'))
    if attempt.status != CbtAttempt.Status.IN_PROGRESS:
        return _done_response(attempt)
    return JsonResponse({'leaves': attempt.leave_count, 'max_leaves': services.MAX_LEAVES,
                         'remaining': services.remaining_seconds(attempt)})


@never_cache
@require_POST
def submit(request):
    attempt = _current_attempt(request)
    if attempt is None:
        return _error("No exam in progress.", 404)
    answers = _json_body(request).get('answers')
    services.submit(attempt, answers if isinstance(answers, dict) else None)
    return _done_response(attempt)
