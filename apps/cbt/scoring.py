# apps/cbt/scoring.py
from decimal import ROUND_HALF_UP, Decimal


def _round(value):
    return int(Decimal(value).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def exam_score(correct, total, exam_marks):
    """Whole marks out of exam_marks, rounded half up. No questions means no score, not a crash."""
    if not total:
        return 0
    return _round(Decimal(correct) * exam_marks / total)


def midterm_estimate(exam, exam_marks, midterm_marks, floor):
    """Rough mid-term: floor + exam share x (midterm_marks - floor). Nobody goes below the floor."""
    if not exam_marks:
        return floor
    estimate = Decimal(floor) + Decimal(exam) / exam_marks * (midterm_marks - floor)
    return max(floor, min(midterm_marks, _round(estimate)))
