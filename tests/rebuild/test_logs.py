import errno
import unittest

from armchair.adapters.log_files import load_logs
from armchair.application.jobs import Cancelled
from armchair.application.logs import fetch_logs, saved_logs
from armchair.application.ports import FLIGHT_FOLDER, Credentials
from armchair.application.robot_pull import RobotPaths
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, temporary_services
from tests.rebuild.test_log_events import line
from tests.spec import proves

CURRENT, ROTATED = '/root/log_history.txt', '/root/log_history.bak'


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({ROTATED: line(time='2026-03-01 12:00:00').encode(),
                                  CURRENT: line(time='2026-04-01 12:00:00', uptime='2s').encode()})
        self.services = self.enterContext(temporary_services(FakeRobotFiles(self.remote)))
        self.archives = self.services.archives
        self.job = DirectJob()

    def fetch(self, remote_path=CURRENT):
        return fetch_logs(self.services.robot_files, self.archives, Credentials('192.0.2.5', 'root', PASSWORD), self.job,
                          paths=RobotPaths(remote_path, FLIGHT_FOLDER), load_logs=load_logs)

    @proves('LOG-01')
    def test_both_logs_become_one_timeline_whichever_was_named(self):
        for path in (CURRENT, ROTATED):
            with self.subTest(path):
                data = self.fetch(path)
                self.assertEqual([event['date'] for event in data.events], ['2026-04-01', '2026-03-01'])
                self.assertEqual(data.source, '192.0.2.5 · log_history.bak + log_history.txt')
        self.assertEqual(sorted(self.remote.downloads), sorted((ROTATED, CURRENT)), 'the second time nothing is new')
        self.assertFalse(self.remote.open)
        self.assertTrue(any('of 2 files' in text and '/s' in text for text in self.job.statuses), self.job.statuses)

    @proves('LOG-02')
    def test_only_a_missing_rotated_log_is_acceptable(self):
        rotated = self.remote.files.pop(ROTATED)
        data = self.fetch()
        self.assertEqual((len(data.events), data.metadata['warning']), (1, 'Backup not found · Current log only'))
        self.remote.errors[ROTATED] = PermissionError(errno.EACCES, 'Permission denied')
        with self.assertRaisesRegex(OSError, 'log_history.bak: .*Permission denied'):
            self.fetch()
        self.remote.errors.clear()
        self.remote.write(ROTATED, rotated)
        del self.remote.files[CURRENT]
        with self.assertRaisesRegex(FileNotFoundError, 'no log at /root/log_history.txt'):
            self.fetch()

    @proves('LOG-03')
    def test_a_fetched_log_is_kept_and_opens_without_the_robot(self):
        self.assertEqual(saved_logs(self.archives), [])
        data = self.fetch()
        (label, paths), = saved_logs(self.archives)
        self.assertRegex(label, r'^192\.0\.2\.5 · \d{4}-\d\d-\d\d$')
        self.assertRegex(data.metadata['saved_in'], r'^General-192\.0\.2\.5-\d{4}-\d\d-\d\d\.tar$')
        self.remote.files.clear()
        self.assertEqual(load_logs(paths).events, data.events)

    @proves('LOG-04')
    def test_a_growing_log_includes_its_new_rows(self):
        appended = line(time='2026-04-02 12:00:00', uptime='3s').encode()

        def grow(path):
            if path == CURRENT:
                self.remote.write(path, self.remote.files[path] + appended)
        self.remote.before_download = grow
        self.assertEqual(self.fetch().events[0]['date'], '2026-04-02')

    @proves('NFR-06')
    def test_cancelling_before_anything_arrived_saves_nothing(self):
        self.remote.before_download = lambda path: self.job.cancel()
        with self.assertRaises(Cancelled):
            self.fetch()
        self.assertEqual(list(self.archives.folder.iterdir()), [])
