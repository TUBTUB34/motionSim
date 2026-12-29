import errno
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters.log_files import load_logs, save_log_pair
from armchair.application import logs
from armchair.application.jobs import Cancelled
from armchair.application.logs import fetch_and_load, log_pair
from armchair.application.ports import Credentials
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles
from tests.rebuild.test_log_events import line
from tests.spec import proves

CURRENT, ROTATED = '/root/log_history.txt', '/root/log_history.bak'


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({ROTATED: line(time='2026-03-01 12:00:00').encode(),
                                  CURRENT: line(time='2026-04-01 12:00:00', uptime='2s').encode()})
        self.job = DirectJob()

    def fetch(self, *, remote_path=CURRENT, save_to=None, save=save_log_pair):
        return fetch_and_load(FakeRobotFiles(self.remote), Credentials('192.0.2.5', 'root', PASSWORD), self.job,
                              remote_path=remote_path, save_to=save_to, load_logs=load_logs, save_log_pair=save)

    @proves('LOG-01')
    def test_both_logs_become_one_timeline_whichever_was_named(self):
        for path in (CURRENT, ROTATED):
            with self.subTest(path):
                self.remote.downloads.clear()
                data = self.fetch(remote_path=path)
                self.assertEqual(self.remote.downloads, [ROTATED, CURRENT])
                self.assertEqual([event['date'] for event in data.events], ['2026-04-01', '2026-03-01'])
                self.assertEqual(data.source, '192.0.2.5 · log_history.bak + log_history.txt')
        self.assertEqual((self.remote.archives, self.remote.removed), ([], []))
        self.assertFalse(self.remote.open)
        for text in ('Robot.log', '../log', '/root/a\nb'):
            with self.subTest(text), self.assertRaisesRegex(ValueError, 'absolute robot log path'):
                log_pair(text)

    @proves('LOG-01')
    def test_progress_names_the_file_its_size_and_the_speed(self):
        size = 3 * 1024 * 1024
        self.remote.write(CURRENT, b'\n' * size)
        clock = iter(range(0, 1000, 2))

        def two_steps(path, stream, count, *, progress, **_options):
            stream.write(self.remote.files[path])
            progress(count // 2)
            progress(count)
        self.remote.download = two_steps
        with patch('armchair.application.transfer_progress.time.monotonic', side_effect=lambda: next(clock)):
            self.fetch()
        self.assertIn('Downloading log_history.txt · 1.50 / 3.00 MiB · 768.0 KiB/s · 2s remaining · fake',
                      self.job.statuses)
        self.assertTrue(any(text.startswith('Downloading log_history.bak') for text in self.job.statuses))

    @proves('LOG-02')
    def test_only_a_missing_rotated_log_is_acceptable(self):
        rotated = self.remote.files.pop(ROTATED)
        data = self.fetch()
        self.assertEqual((len(data.events), data.metadata['warning']), (1, 'Backup not found · Current log only'))
        self.remote.errors[ROTATED] = PermissionError(errno.EACCES, 'Permission denied')
        with self.assertRaises(PermissionError):
            self.fetch()
        self.remote.errors.clear()
        self.remote.write(ROTATED, rotated)
        del self.remote.files[CURRENT]
        with self.assertRaises(FileNotFoundError):
            self.fetch()

    @proves('LOG-03')
    def test_a_copy_can_be_kept_and_a_failed_copy_still_loads(self):
        with TemporaryDirectory() as folder:
            chosen = Path(folder) / 'chosen.txt'
            data = self.fetch(save_to=chosen)
            self.assertEqual(data.metadata['saved_logs'], [str(chosen.with_suffix('.bak')), str(chosen)])
            self.assertEqual(chosen.read_bytes(), self.remote.files[CURRENT])
            self.assertEqual(chosen.with_suffix('.bak').read_bytes(), self.remote.files[ROTATED])
            data = self.fetch(save_to=Path(folder) / 'missing' / 'chosen.txt')
            self.assertEqual(len(data.events), 2)
            self.assertIn('missing', data.metadata['save_error'])

    @proves('LOG-04', 'LOG-09')
    def test_a_growing_log_includes_new_rows_up_to_the_limit(self):
        appended = line(time='2026-04-02 12:00:00', uptime='3s').encode()

        def grow(path):
            if path == CURRENT:
                self.remote.write(path, self.remote.files[path] + appended)
        self.remote.before_download = grow
        self.assertEqual(self.fetch().events[0]['date'], '2026-04-02')
        with patch.object(logs, 'MAX_LOG_BYTES', len(self.remote.files[CURRENT]) + 5):
            with self.assertRaisesRegex(ValueError, 'size limit'):
                self.fetch()
        with patch.object(logs, 'MAX_LOG_BYTES', 10):
            self.remote.downloads.clear()
            with self.assertRaisesRegex(ValueError, 'exceeds 64 MiB'):
                self.fetch()
            self.assertEqual(self.remote.downloads, [])

    @proves('NFR-06')
    def test_cancelling_during_the_download_saves_nothing(self):
        self.remote.before_download = lambda path: self.job.cancel()
        with TemporaryDirectory() as folder:
            with self.assertRaises(Cancelled):
                self.fetch(save_to=Path(folder) / 'chosen.txt')
            self.assertEqual(list(Path(folder).iterdir()), [])
