# apps/cbt/exports.py
import csv

from django.http import HttpResponse
from django.utils import timezone
from django.utils.text import slugify

from . import services
from .models import CbtAttempt

HEADER = ['Class', 'Term', 'Subject', 'Exam', 'Admission no', 'Name', 'Status', 'Questions', 'Answered',
          'Correct', 'Exam score', 'Exam out of', 'Estimated mid-term (worked out from the exam score)',
          'Mid-term out of', 'Times left the exam page', 'Started', 'Submitted', 'Minutes taken']


def safe(value):
    """Stop a typed name like =HYPERLINK(...) from running as a formula when the file is opened in Excel."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def _local(dt):
    return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M') if dt else ''


def scores_response(sittings):
    sittings = list(sittings)
    for sitting in sittings:
        services.finalize_expired(sitting)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    label = slugify(sittings[0].title) if len(sittings) == 1 else 'exams'
    response['Content-Disposition'] = f'attachment; filename="cbt-scores-{label}-{timezone.localdate()}.csv"'
    response.write('﻿')  # lets Excel read the file as UTF-8
    writer = csv.writer(response)
    writer.writerow(HEADER)
    for sitting in sittings:
        attempts = sitting.attempts.order_by('student_name', 'admission_no')
        for a in attempts:
            finished = a.status != CbtAttempt.Status.IN_PROGRESS
            minutes = round((a.submitted_at - a.started_at).total_seconds() / 60, 1) if a.submitted_at else ''
            writer.writerow([safe(v) for v in [
                sitting.class_level, sitting.get_term_display(), sitting.subject, sitting.title, a.admission_no,
                a.student_name, a.get_status_display(), a.total_questions, len(a.answers or {}),
                a.correct_count if finished else '', a.exam_score if finished else '', sitting.exam_marks,
                a.midterm_estimate if finished else '', sitting.midterm_marks, a.leave_count,
                _local(a.started_at), _local(a.submitted_at), minutes]])
    return response
