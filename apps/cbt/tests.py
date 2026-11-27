# apps/cbt/tests.py
import csv
import io
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import importer, services
from .models import CbtAttempt, ExamSitting, Question
from .scoring import exam_score, midterm_estimate


def make_questions(n=30, class_level='JSS 2', term='first', subject='Coding', start=0):
    return Question.objects.bulk_create([
        Question(class_level=class_level, subject=subject, term=term, text=f"Question {start + i}?",
                 option_a='one', option_b='two', option_c='three', option_d='four', correct='A')
        for i in range(n)])


class ScoringTests(TestCase):
    def test_exam_score_is_whole_marks_rounded_half_up(self):
        self.assertEqual(exam_score(15, 20, 60), 45)
        self.assertEqual(exam_score(1, 8, 60), 8)    # 7.5 rounds up
        self.assertEqual(exam_score(0, 20, 60), 0)
        self.assertEqual(exam_score(0, 0, 60), 0)     # no questions: no crash

    def test_midterm_estimate_never_below_the_floor_and_never_above_the_total(self):
        self.assertEqual(midterm_estimate(0, 60, 40, 20), 20)
        self.assertEqual(midterm_estimate(30, 60, 40, 20), 30)
        self.assertEqual(midterm_estimate(60, 60, 40, 20), 40)
        self.assertEqual(midterm_estimate(45, 60, 40, 20), 35)
        self.assertEqual(midterm_estimate(1, 60, 40, 20), 20)    # 20.33 -> 20
        self.assertEqual(midterm_estimate(2, 60, 40, 20), 21)    # 20.67 -> 21
        self.assertTrue(all(20 <= midterm_estimate(x, 60, 40, 20) <= 40 for x in range(0, 61)))
        self.assertEqual(midterm_estimate(99, 60, 40, 20), 40)   # out of range input is clamped


class Base(TestCase):
    def setUp(self):
        cache.clear()
        make_questions(30)
        self.sitting = ExamSitting.objects.create(
            title='JSS 2 First Term Coding', class_level='JSS 2', subject='Coding', term='first',
            question_count=20, duration_minutes=30, is_open=True)

    def post(self, name, data=None, client=None):
        return (client or self.client).post(reverse(name), json.dumps(data or {}), content_type='application/json')

    def start(self, name='Ada Obi', adm='A001', client=None, code=None):
        return self.post('cbt-start', {'code': code or self.sitting.code, 'name': name, 'admission_no': adm}, client)

    def attempt(self, adm='A001'):
        return CbtAttempt.objects.get(sitting=self.sitting, admission_key=services.normalize_key(adm))


class EnteringTests(Base):
    def test_home_page_needs_no_login_and_is_not_indexed(self):
        page = self.client.get(reverse('cbt-home'))
        self.assertContains(page, 'Exam code')
        self.assertContains(page, 'noindex')

    def test_lookup_shows_what_the_code_is_for(self):
        data = self.client.get(reverse('cbt-lookup'), {'code': self.sitting.code.lower()}).json()
        self.assertEqual((data['class_level'], data['term'], data['questions'], data['open']),
                         ('JSS 2', 'First term', 20, True))

    def test_wrong_code_is_refused_and_repeated_guessing_is_throttled(self):
        self.assertEqual(self.start(code='ZZZZZZ').status_code, 404)
        for _ in range(15):
            self.start(code='ZZZZZZ')
        self.assertEqual(self.start().status_code, 429)  # even the right code, from the guessing address

    def test_a_whole_class_with_right_codes_is_never_throttled(self):
        for i in range(30):
            self.assertEqual(self.start(name=f'Pupil {i}', adm=f'S{i:03d}', client=self.client_class()).status_code, 200)

    def test_name_and_admission_number_are_required(self):
        self.assertEqual(self.start(name='A').status_code, 400)
        self.assertEqual(self.start(adm='  ').status_code, 400)

    def test_closed_or_unready_exams_cannot_be_started(self):
        self.sitting.is_open = False
        self.sitting.save()
        self.assertEqual(self.start().status_code, 409)
        self.sitting.is_open = True
        self.sitting.question_count = 31
        self.sitting.save()
        self.assertEqual(self.start().status_code, 409)

    def test_each_admission_number_sits_once_and_cannot_be_reused_from_another_device(self):
        self.assertEqual(self.start().status_code, 200)
        again_same_device = self.start()
        self.assertEqual((again_same_device.status_code, again_same_device.json().get('resume')), (409, True))
        other_device = self.start(adm=' a 001 ', client=self.client_class())     # same admission number, spaces and case
        self.assertEqual(other_device.status_code, 409)
        self.assertEqual(self.sitting.attempts.count(), 1)


class QuestionSelectionTests(Base):
    def test_student_gets_exactly_the_number_the_admin_chose_and_no_answers_leak(self):
        resp = self.start()
        data = resp.json()
        self.assertEqual(len(data['questions']), 20)
        self.assertNotIn('correct', resp.content.decode())
        self.assertTrue(all(set(q) == {'id', 'text', 'options'} for q in data['questions']))

    def test_only_matching_active_questions_are_used(self):
        make_questions(5, class_level='SS 1', start=100)
        make_questions(5, term='second', start=200)
        make_questions(5, subject='Maths', start=300)
        Question.objects.filter(text__in=[f"Question {i}?" for i in range(10)]).update(is_active=False)
        make_questions(3, term='', start=400)                       # blank term: usable in any term
        ids = set(self.sitting.available_questions().values_list('text', flat=True))
        self.assertTrue(all(t.startswith('Question ') for t in ids))
        self.assertEqual(len(ids), 20 + 3)
        self.assertFalse(any(f"Question {i}?" in ids for i in list(range(10)) + list(range(100, 105)) + list(range(200, 205)) + list(range(300, 305))))

    def test_students_get_different_questions_and_option_orders(self):
        a = [q['id'] for q in self.start(adm='A1', client=self.client_class()).json()['questions']]
        b = [q['id'] for q in self.start(adm='A2', client=self.client_class()).json()['questions']]
        c = [q['id'] for q in self.start(adm='A3', client=self.client_class()).json()['questions']]
        self.assertTrue(len({tuple(a), tuple(b), tuple(c)}) > 1)
        orders = {tuple(o['key'] for o in q['options']) for q in self.start(adm='A4', client=self.client_class()).json()['questions']}
        self.assertTrue(len(orders) > 1)
        self.assertTrue(all(sorted(o) == ['A', 'B', 'C', 'D'] for o in orders))


class ExamFlowTests(Base):
    def setUp(self):
        super().setUp()
        self.payload = self.start().json()
        self.a = self.attempt()

    def answer(self, qid, option):
        return self.post('cbt-answer', {'question': qid, 'option': option})

    def test_answers_are_saved_as_the_student_goes_and_can_be_changed(self):
        q = self.payload['questions'][0]['id']
        self.assertTrue(self.answer(q, 'B').json()['saved'])
        self.answer(q, 'C')
        self.a.refresh_from_db()
        self.assertEqual(self.a.answers, {str(q): 'C'})

    def test_made_up_questions_and_options_are_rejected(self):
        self.assertEqual(self.answer(999999, 'A').status_code, 400)
        self.assertEqual(self.answer(self.payload['questions'][0]['id'], 'Z').status_code, 400)

    def test_submit_scores_correct_answers_out_of_60_and_estimates_the_midterm(self):
        for q in self.payload['questions'][:15]:     # correct answer is A for every seeded question
            self.answer(q['id'], 'A')
        for q in self.payload['questions'][15:18]:
            self.answer(q['id'], 'B')
        done = self.post('cbt-submit').json()
        self.assertEqual((done['submitted'], done['status']), (True, 'submitted'))
        self.a.refresh_from_db()
        self.assertEqual((self.a.correct_count, self.a.exam_score, self.a.midterm_estimate), (15, 45, 35))
        self.assertNotIn('score', json.dumps(done))   # students are never shown a score

    def test_blank_paper_gets_zero_exam_and_the_floor_midterm(self):
        self.post('cbt-submit')
        self.a.refresh_from_db()
        self.assertEqual((self.a.exam_score, self.a.midterm_estimate), (0, 20))

    def test_full_marks_gives_60_and_40(self):
        self.post('cbt-submit', {'answers': {str(q['id']): 'A' for q in self.payload['questions']}})
        self.a.refresh_from_db()
        self.assertEqual((self.a.exam_score, self.a.midterm_estimate), (60, 40))

    def test_nothing_can_change_after_submitting(self):
        self.post('cbt-submit')
        late = self.answer(self.payload['questions'][0]['id'], 'A').json()
        self.assertTrue(late['submitted'])
        self.a.refresh_from_db()
        self.assertEqual(self.a.answers, {})

    def test_time_running_out_scores_what_was_saved_and_blocks_further_answers(self):
        q = self.payload['questions'][0]['id']
        self.answer(q, 'A')
        CbtAttempt.objects.filter(pk=self.a.pk).update(deadline=timezone.now() - timedelta(minutes=5))
        late = self.answer(self.payload['questions'][1]['id'], 'A').json()
        self.assertEqual(late['status'], 'timed_out')
        self.a.refresh_from_db()
        self.assertEqual((self.a.correct_count, self.a.status), (1, 'timed_out'))

    def test_a_submit_just_after_zero_is_still_accepted(self):
        CbtAttempt.objects.filter(pk=self.a.pk).update(deadline=timezone.now() - timedelta(seconds=5))
        self.assertEqual(self.post('cbt-submit').json()['status'], 'submitted')

    def test_without_a_session_nothing_works(self):
        stranger = self.client_class()
        for name in ('cbt-answer', 'cbt-leave', 'cbt-submit', 'cbt-resume'):
            self.assertEqual(self.post(name, {}, stranger).status_code, 404)


class LeavingTests(Base):
    def setUp(self):
        super().setUp()
        self.start()
        self.a = self.attempt()

    def leave_again(self):
        """Move the last strike back in time so the 2-second duplicate guard doesn't swallow the next one."""
        a = self.attempt()
        for entry in a.leave_log:
            entry['at'] = (timezone.now() - timedelta(seconds=30)).isoformat()
        a.save(update_fields=['leave_log'])
        return self.post('cbt-leave', {'kind': 'blur'})

    def test_two_warnings_then_the_third_exit_submits_the_exam(self):
        q = services.exam_payload(self.a)['questions'][0]['id']
        self.post('cbt-answer', {'question': q, 'option': 'A'})
        first = self.post('cbt-leave', {'kind': 'hidden'}).json()
        self.assertEqual((first['leaves'], first['max_leaves']), (1, 3))
        self.assertEqual(self.leave_again().json()['leaves'], 2)
        third = self.leave_again().json()
        self.assertEqual((third['submitted'], third['status']), (True, 'auto_submitted'))
        a = self.attempt()
        self.assertEqual((a.status, a.correct_count, a.leave_count), ('auto_submitted', 1, 3))

    def test_one_real_exit_is_one_strike_even_when_blur_and_hidden_both_fire(self):
        self.post('cbt-leave', {'kind': 'blur'})
        self.post('cbt-leave', {'kind': 'hidden'})
        self.post('cbt-leave', {'kind': 'fullscreen'})
        self.assertEqual(self.attempt().leave_count, 1)

    def test_every_strike_is_logged_with_its_time_and_kind(self):
        self.post('cbt-leave', {'kind': 'fullscreen'})
        log = self.attempt().leave_log
        self.assertEqual((len(log), log[0]['kind']), (1, 'fullscreen'))

    def test_coming_back_after_closing_the_page_works_but_costs_a_strike(self):
        home = self.client.get(reverse('cbt-home'))
        self.assertContains(home, 'Continue my exam')
        resumed = self.post('cbt-resume').json()
        self.assertEqual((len(resumed['questions']), resumed['leaves']), (20, 1))
        self.assertNotIn('correct', json.dumps(resumed))

    def test_refreshing_three_times_ends_the_exam(self):
        self.post('cbt-resume')
        self.attempt_time_shift = self.leave_again  # reuse the helper to age the strike
        a = self.attempt()
        a.leave_log[0]['at'] = (timezone.now() - timedelta(seconds=30)).isoformat()
        a.save(update_fields=['leave_log'])
        self.post('cbt-resume')
        a = self.attempt()
        for entry in a.leave_log:
            entry['at'] = (timezone.now() - timedelta(seconds=30)).isoformat()
        a.save(update_fields=['leave_log'])
        self.assertEqual(self.post('cbt-resume').json()['status'], 'auto_submitted')

    def test_leaving_after_submitting_changes_nothing(self):
        self.post('cbt-submit')
        self.assertTrue(self.post('cbt-leave', {'kind': 'blur'}).json()['submitted'])
        self.assertEqual(self.attempt().leave_count, 0)


class ImportTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('boss@example.com', 'pw')
        self.url = reverse('admin:cbt_question_import')

    def upload(self, text, name='q.csv'):
        return self.client.post(self.url, {'file': SimpleUploadedFile(name, text.encode('utf-8'))})

    HEAD = 'class_level,subject,term,question,option_a,option_b,option_c,option_d,correct\n'

    def test_only_logged_in_staff_can_import(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        user = get_user_model().objects.create_user('plain@example.com', 'pw')
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url), 'Bulk import questions')

    def test_valid_file_is_imported_with_terms_and_defaults(self):
        self.client.force_login(self.admin)
        resp = self.upload(self.HEAD + 'JSS 2,,first,What is a bug?,An error,A bee,,,A\nJSS 2,Coding,,2+2?,3,4,5,6,b\n', )
        self.assertRedirects(resp, reverse('admin:cbt_question_changelist'))
        q = Question.objects.get(text='What is a bug?')
        self.assertEqual((q.subject, q.term, q.option_c, q.correct), ('Coding', 'first', '', 'A'))
        self.assertEqual(Question.objects.get(text='2+2?').correct, 'B')
        self.assertEqual(Question.objects.get(text='2+2?').term, '')

    def test_one_bad_row_means_nothing_is_saved_and_the_problem_is_explained(self):
        self.client.force_login(self.admin)
        resp = self.upload(self.HEAD + 'JSS 2,,first,Good?,a,b,,,A\n,,first,No class?,a,b,,,A\nJSS 2,,fourth,Bad term?,a,b,,,A\n'
                                       'JSS 2,,,Gap?,a,b,,d,A\nJSS 2,,,Wrong key?,a,b,,,C\n')
        self.assertEqual(Question.objects.count(), 0)
        for message in ('class_level is empty', 'first, second or third', 'no C without B', 'option C is empty'):
            self.assertContains(resp, message)
        self.assertContains(resp, 'Nothing was imported')

    def test_duplicates_in_the_file_and_the_bank_are_skipped(self):
        self.client.force_login(self.admin)
        Question.objects.create(class_level='JSS 2', subject='Coding', term='', text='Same?', option_a='a', option_b='b', correct='A')
        self.upload(self.HEAD + 'jss 2,coding,,same?,a,b,,,A\nJSS 2,,,New?,a,b,,,A\nJSS 2,,,new?,a,b,,,A\n')
        self.assertEqual(Question.objects.count(), 2)

    def test_header_variants_and_excel_files_work(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(['Class', 'Question', 'Option A', 'Option B', 'Answer'])
        ws.append(['SS 1', 'Pick one', 'x', 'y', 'B'])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.force_login(self.admin)
        self.client.post(self.url, {'file': SimpleUploadedFile('q.xlsx', buf.getvalue())})
        self.assertEqual(Question.objects.get(text='Pick one').correct, 'B')

    def test_bad_files_are_refused_politely(self):
        self.client.force_login(self.admin)
        self.assertContains(self.upload('hello', 'q.txt'), 'Upload a .csv or .xlsx')
        self.assertContains(self.upload('a,b\n1,2\n'), 'Missing column')
        self.assertContains(self.upload(''), 'empty')
        self.assertEqual(Question.objects.count(), 0)

    def test_template_download_is_itself_importable(self):
        self.client.force_login(self.admin)
        rows = importer.read_rows(SimpleUploadedFile('t.csv', importer.sample_csv().encode()))
        valid, errors, dupes = importer.parse(rows)
        self.assertEqual((len(valid), errors), (2, []))
        self.assertEqual(self.client.get(reverse('admin:cbt_question_template')).status_code, 200)


class AdminAndExportTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser('boss@example.com', 'pw')

    def finish(self, name, adm, correct):
        c = self.client_class()
        payload = self.start(name, adm, c).json()
        answers = {str(q['id']): ('A' if i < correct else 'B') for i, q in enumerate(payload['questions'])}
        self.post('cbt-submit', {'answers': answers}, c)

    def rows(self, response):
        return list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))

    def test_scores_download_is_staff_only(self):
        url = reverse('admin:cbt_examsitting_scores', args=[self.sitting.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url)['Content-Type'], 'text/csv; charset=utf-8')

    def test_scores_file_has_exam_marks_and_clearly_labelled_estimated_midterm(self):
        self.finish('Ada Obi', 'A001', 20)
        self.finish('Bayo Ade', 'A002', 0)
        self.finish('Chi Eze', 'A003', 10)
        self.client.force_login(self.admin)
        rows = self.rows(self.client.get(reverse('admin:cbt_examsitting_scores', args=[self.sitting.pk])))
        head = rows[0]
        by_name = {r[head.index('Name')]: r for r in rows[1:]}
        score, mid = head.index('Exam score'), head.index('Estimated mid-term (worked out from the exam score)')
        self.assertEqual((by_name['Ada Obi'][score], by_name['Ada Obi'][mid]), ('60', '40'))
        self.assertEqual((by_name['Bayo Ade'][score], by_name['Bayo Ade'][mid]), ('0', '20'))
        self.assertEqual((by_name['Chi Eze'][score], by_name['Chi Eze'][mid]), ('30', '30'))
        self.assertEqual(by_name['Ada Obi'][head.index('Exam out of')], '60')

    def test_students_who_never_submitted_are_scored_once_their_time_is_up(self):
        payload = self.start('Dayo Ola', 'A009').json()
        self.post('cbt-answer', {'question': payload['questions'][0]['id'], 'option': 'A'})
        CbtAttempt.objects.filter(admission_key='a009').update(deadline=timezone.now() - timedelta(minutes=10))
        self.client.force_login(self.admin)
        rows = self.rows(self.client.get(reverse('admin:cbt_examsitting_scores', args=[self.sitting.pk])))
        head = rows[0]
        self.assertEqual((rows[1][head.index('Status')], rows[1][head.index('Correct')]), ('Time ran out', '1'))

    def test_names_cannot_inject_spreadsheet_formulas(self):
        self.finish('=HYPERLINK("http://evil","x")', 'A010', 1)
        self.client.force_login(self.admin)
        rows = self.rows(self.client.get(reverse('admin:cbt_examsitting_scores', args=[self.sitting.pk])))
        self.assertTrue(rows[1][rows[0].index('Name')].startswith("'="))

    def test_exit_count_is_reported_for_each_student(self):
        self.start('Ife Bola', 'A011')
        self.post('cbt-leave', {'kind': 'blur'})
        CbtAttempt.objects.filter(admission_key='a011').update(deadline=timezone.now() - timedelta(minutes=10))
        self.client.force_login(self.admin)
        rows = self.rows(self.client.get(reverse('admin:cbt_examsitting_scores', args=[self.sitting.pk])))
        self.assertEqual(rows[1][rows[0].index('Times left the exam page')], '1')

    def test_cannot_open_an_exam_the_bank_cannot_supply(self):
        self.sitting.is_open = False
        self.sitting.question_count = 99
        self.sitting.save()
        self.client.force_login(self.admin)
        self.client.post(reverse('admin:cbt_examsitting_changelist'),
                         {'action': 'open_exams', '_selected_action': [self.sitting.pk]})
        self.sitting.refresh_from_db()
        self.assertFalse(self.sitting.is_open)

    def test_sitting_codes_are_unique_and_easy_to_read_aloud(self):
        codes = {ExamSitting.objects.create(title=f't{i}', class_level='X', term='first').code for i in range(40)}
        self.assertEqual(len(codes), 40)
        self.assertTrue(all(len(c) == 6 and not set(c) & set('01OIL') for c in codes))

    def test_admin_pages_load(self):
        self.finish('Ada Obi', 'A001', 5)
        self.client.force_login(self.admin)
        for name in ('admin:cbt_question_changelist', 'admin:cbt_examsitting_changelist',
                     'admin:cbt_cbtattempt_changelist', 'admin:cbt_examsitting_add'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertContains(self.client.get(reverse('admin:cbt_question_changelist')), 'Bulk import questions')
