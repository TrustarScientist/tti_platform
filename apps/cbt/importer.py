# apps/cbt/importer.py
"""Bulk question upload from CSV or Excel. All or nothing: if any row has a problem, nothing is saved."""
import csv
import io
import re

from .models import LETTERS, Question, Term

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
COLUMNS = ['class_level', 'subject', 'term', 'question', 'option_a', 'option_b', 'option_c', 'option_d', 'correct']
SAMPLE_ROWS = [
    ['JSS 2', 'Coding', 'first', 'Which block makes a sprite move forward in Scratch?', 'move 10 steps', 'say Hello', 'wait 1 seconds', 'play sound', 'A'],
    ['JSS 2', 'Coding', '', 'What does CPU stand for?', 'Central Processing Unit', 'Computer Power Unit', '', '', 'A'],
]
TERM_WORDS = {'first': Term.FIRST, '1': Term.FIRST, '1st': Term.FIRST, 'first term': Term.FIRST,
              'second': Term.SECOND, '2': Term.SECOND, '2nd': Term.SECOND, 'second term': Term.SECOND,
              'third': Term.THIRD, '3': Term.THIRD, '3rd': Term.THIRD, 'third term': Term.THIRD}
ALIASES = {'class': 'class_level', 'level': 'class_level', 'questions': 'question', 'text': 'question',
           'answer': 'correct', 'correct_answer': 'correct', 'correct_option': 'correct'}


class ImportFileError(Exception):
    pass


def _header(name):
    key = re.sub(r'[\s\-]+', '_', str(name or '').strip().lower())
    return ALIASES.get(key, key)


def read_rows(uploaded):
    """Returns a list of dicts keyed by our column names. Raises ImportFileError for an unusable file."""
    if uploaded.size > MAX_BYTES:
        raise ImportFileError("That file is too big (limit 2 MB). Split it into smaller files.")
    name = uploaded.name.lower()
    data = uploaded.read()
    if name.endswith('.csv'):
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1252', errors='replace')
        grid = list(csv.reader(io.StringIO(text)))
    elif name.endswith('.xlsx'):
        try:
            from openpyxl import load_workbook
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
            grid = [['' if c is None else str(c) for c in row] for row in sheet.iter_rows(values_only=True)]
        except Exception:
            raise ImportFileError("That Excel file couldn't be read. Save it again as .xlsx or .csv and retry.")
    else:
        raise ImportFileError("Upload a .csv or .xlsx file.")
    grid = [row for row in grid if any(str(c).strip() for c in row)]
    if not grid:
        raise ImportFileError("The file is empty.")
    headers = [_header(h) for h in grid[0]]
    missing = [c for c in ('class_level', 'question', 'option_a', 'option_b', 'correct') if c not in headers]
    if missing:
        raise ImportFileError("Missing column(s): " + ', '.join(missing) + ". Download the template to see the layout.")
    rows = []
    for number, row in enumerate(grid[1:], start=2):
        record = {h: (str(row[i]).strip() if i < len(row) else '') for i, h in enumerate(headers) if h}
        record['_row'] = number
        rows.append(record)
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"Too many rows ({len(rows)}). Upload at most {MAX_ROWS} at a time.")
    return rows


def _dedupe_key(class_level, subject, term, text):
    return (class_level.lower(), subject.lower(), term, ' '.join(text.lower().split()))


def parse(rows):
    """Returns (questions_to_create, errors, duplicates_skipped). Nothing touches the database except reading."""
    existing = {_dedupe_key(q.class_level, q.subject, q.term, q.text)
                for q in Question.objects.only('class_level', 'subject', 'term', 'text')}
    seen, valid, errors, duplicates = set(), [], [], 0
    for r in rows:
        row, problems = r['_row'], []
        class_level = ' '.join(r.get('class_level', '').split())
        subject = ' '.join(r.get('subject', '').split()) or 'Coding'
        text = r.get('question', '').strip()
        term_raw = r.get('term', '').strip().lower()
        term = TERM_WORDS.get(term_raw, '') if term_raw else ''
        options = {l: r.get(f'option_{l.lower()}', '').strip() for l in LETTERS}
        correct = r.get('correct', '').strip().upper()
        if not class_level:
            problems.append("class_level is empty")
        if not text:
            problems.append("question is empty")
        elif len(text) > 1000:
            problems.append("question is longer than 1000 characters")
        if term_raw and not term:
            problems.append(f"term '{r.get('term')}' isn't first, second or third")
        filled = [l for l in LETTERS if options[l]]
        if len(filled) < 2 or filled != list(LETTERS[:len(filled)]):
            problems.append("fill options A and B, and don't leave a gap (no C without B)")
        if any(len(options[l]) > 300 for l in filled):
            problems.append("an option is longer than 300 characters")
        if correct not in LETTERS:
            problems.append("correct must be A, B, C or D")
        elif correct not in filled:
            problems.append(f"correct is {correct} but option {correct} is empty")
        if problems:
            errors.append((row, '; '.join(problems)))
            continue
        key = _dedupe_key(class_level, subject, term, text)
        if key in existing or key in seen:
            duplicates += 1
            continue
        seen.add(key)
        valid.append(Question(class_level=class_level, subject=subject, term=term, text=text,
                              option_a=options['A'], option_b=options['B'], option_c=options['C'],
                              option_d=options['D'], correct=correct))
    return valid, errors, duplicates


def sample_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    writer.writerows(SAMPLE_ROWS)
    return out.getvalue()
