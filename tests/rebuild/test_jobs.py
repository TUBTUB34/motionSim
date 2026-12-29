import threading
import time
import unittest
from unittest.mock import patch

from armchair.application import jobs as jobs_module
from armchair.application.jobs import Jobs
from tests.spec import proves


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.jobs, self.log = Jobs(), []
        self.ui = threading.get_ident()

    def start(self, work, **options):
        def record(kind):
            def handler(*values):
                self.assertEqual(threading.get_ident(), self.ui)
                self.log.append((kind, *values))
            return handler
        return self.jobs.start('Backup', work, **{kind: record(kind) for kind in ('done', 'failed', 'cancelled', 'status', 'events')},
                               **options)

    def settle(self):
        deadline = time.monotonic() + 5
        while self.jobs._running and time.monotonic() < deadline:
            self.jobs.pump()
            time.sleep(.002)

    @proves('NFR-08')
    def test_work_runs_off_the_ui_thread_and_reports_on_it(self):
        def work(job):
            self.assertNotEqual(threading.get_ident(), self.ui)
            job.status('half')
            job.emit('file', 'a.zip')
            return 42
        self.start(work)
        self.assertEqual(self.jobs.running(), ['Backup'])
        self.settle()
        self.assertEqual(self.log, [('status', 'half'), ('events', 'file', 'a.zip'), ('done', 42)])
        self.assertEqual(self.jobs.running(), [])

    @proves('NFR-06')
    def test_a_result_that_arrives_after_cancelling_is_ignored(self):
        started, release = threading.Event(), threading.Event()

        def work(job):
            started.set()
            release.wait(5)
            return 'late result'
        job = self.start(work)
        started.wait(5)
        job.cancel()
        release.set()
        self.settle()
        self.assertEqual(self.log, [('cancelled',)])

    @proves('NFR-06')
    def test_cancelling_closes_the_connection_that_blocks_the_worker(self):
        closed = threading.Event()

        def work(job):
            job.on_cancel(closed.set)
            job.emit('ready')
            closed.wait(5)
            raise OSError('socket closed')  # what a closed connection looks like to the worker
        job = self.start(work)
        while not self.log:
            self.jobs.pump()
        job.cancel()
        self.settle()
        self.assertEqual(self.log[-1], ('cancelled',))

    @proves('NFR-02')
    def test_secrets_never_reach_statuses_or_errors(self):
        def work(job):
            job.status('login root/hunter2')
            raise OSError('hunter2 refused')
        self.start(work, secrets=('hunter2',))
        self.settle()
        self.assertEqual(self.log, [('status', 'login root/[redacted]'), ('failed', '[redacted] refused')])

    @proves('CON-13')
    def test_an_unanswered_question_keeps_the_safe_default(self):
        with patch.object(jobs_module, 'QUESTION_TIMEOUT', .05):
            self.start(lambda job: job.ask('host_key', 'details', False))
            time.sleep(.2)  # nobody pumps, so nobody answers
            self.settle()
        self.assertEqual(self.log, [('done', False)])

    @proves('CON-13')
    def test_a_question_is_over_once_the_worker_stops_waiting(self):
        questions = []

        def too_late(question):
            questions.append(question)
            self.assertTrue(question.answered.wait(5), 'an open dialog closes')
            return True
        with patch.object(jobs_module, 'QUESTION_TIMEOUT', .05):
            self.start(lambda job: job.ask('host_key', 'details', False), ask=too_late)
            self.settle()
        self.assertEqual((self.log, len(questions)), ([('done', False)], 1))

    @proves('CON-13')
    def test_a_dialog_that_fails_still_releases_the_worker(self):
        def broken(_question):
            raise RuntimeError('window closed')
        self.start(lambda job: job.ask('host_key', None, False), ask=broken)
        with self.assertRaises(RuntimeError):
            for _ in range(500):
                self.jobs.pump()
                time.sleep(.002)
        self.settle()
        self.assertEqual(self.log, [('done', False)])

    def test_background_work_does_not_count_as_saving(self):
        release = threading.Event()
        self.start(lambda job: release.wait(5), background=True)
        self.assertEqual(self.jobs.running(), [])
        release.set()
        self.settle()
