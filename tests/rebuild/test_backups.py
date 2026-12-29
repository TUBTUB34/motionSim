from datetime import datetime, timezone
import errno
from pathlib import Path
import posixpath
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters.files import atomic_file
from armchair.application.backups import (CONTENTS, archive_to_file, back_up, backup_filename, backup_sources,
                                          unique_destination)
from armchair.application.jobs import Cancelled
from armchair.application.ports import Credentials
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles
from tests.spec import proves

ROBOT = {'/programs/a.urp': b'program', '/apps/cap.jar': b'cap', '/data/apps/cap.db': b'data',
         '/root/log_history.txt': b'log', '/root/log_history.bak': b'old log', '/root/flightreports/r.zip': b'flight'}
EVERYTHING = ('/programs', '/apps', '/data/apps', '/root/log_history.txt', '/root/log_history.bak',
              '/root/flightreports')


def sources(*contents, log_path='/root/log_history.txt', flight_folder='/root/flightreports'):
    return backup_sources(contents or CONTENTS, log_path=log_path, flight_folder=flight_folder)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.destination = self.folder / 'Cell-2026-04-01.tar'
        self.remote = FakeRemote(ROBOT)
        self.job = DirectJob()

    def back_up(self, wanted=None):
        return back_up(FakeRobotFiles(self.remote), Credentials('192.0.2.5', 'root', PASSWORD), self.job,
                       sources=wanted or sources(), destination=self.destination, atomic_file=atomic_file)

    def assert_kept(self, message, error=OSError):
        """The backup fails, names the robot copy it left, and leaves nothing on this PC."""
        with self.assertRaisesRegex(error, message) as caught:
            self.back_up()
        (_, path), = self.remote.archives
        self.assertIn(f'Check robot archive at {path}', str(caught.exception))
        self.assertIn(path, self.remote.files)
        self.assertEqual(self.remote.removed, [])
        self.assertEqual(list(self.folder.iterdir()), [])
        return str(caught.exception)

    @proves('BAK-01', 'BAK-04')
    def test_a_complete_backup_is_saved_before_the_robot_copy_is_removed(self):
        remove = self.remote.remove_archive

        def remove_after_save(path):
            self.assertEqual(self.destination.read_bytes().decode().splitlines(), list(EVERYTHING))
            remove(path)
        self.remote.remove_archive = remove_after_save
        message = self.back_up()
        (archived, path), = self.remote.archives
        self.assertEqual((archived, self.remote.removed), (EVERYTHING, [path]))
        self.assertRegex(path, r'^/tmp/ur-backup-[0-9a-f]{32}/backup\.tar$')
        self.assertEqual(message, f'Saved backup to {self.destination} · Robot copy removed')
        self.assertEqual([entry.name for entry in self.folder.iterdir()], [self.destination.name])
        self.assertTrue(any(re.fullmatch('Downloading backup .*fake', text) for text in self.job.statuses))
        self.assertEqual(self.job.fractions[-1], 1)

    @proves('BAK-01')
    def test_names_carry_the_project_and_utc_date_and_never_collide(self):
        self.assertEqual(backup_filename(' Line 1: north/south. ', '2026-04-01'), 'Line 1- north-south-2026-04-01.tar')
        with patch('armchair.application.backups.datetime') as clock:
            clock.now.side_effect = lambda zone: datetime(2026, 4, 1, 23, 30, tzinfo=zone)
            self.assertEqual(backup_filename('Cell'), 'Cell-2026-04-01.tar')
            clock.now.assert_called_once_with(timezone.utc)
        self.assertLess(len(backup_filename('é' * 300).encode()), 200)
        for empty in ('', ' .. ', '-'):
            with self.subTest(empty), self.assertRaisesRegex(ValueError, 'Enter a project name'):
                backup_filename(empty)
        self.assertEqual(unique_destination(self.folder, self.destination.name), self.destination)
        self.destination.write_bytes(b'keep')
        other = unique_destination(self.folder, self.destination.name)
        self.assertRegex(other.name, r'^Cell-2026-04-01-[0-9a-f]{8}\.tar$')
        self.assertFalse(other.exists())

    @proves('BAK-02')
    def test_only_the_ticked_items_are_touched(self):
        paths = {'programs': ['/programs'], 'apps': ['/apps', '/data/apps'],
                 'logs': ['/data/logs/history.txt', '/data/logs/history.bak'], 'flights': ['/data/reports']}
        for chosen in (('logs',), ('flights',), ('programs', 'flights'), ('apps', 'logs'), tuple(paths)):
            with self.subTest(chosen):
                self.assertEqual([path for path,
                                  _ in sources(*chosen, log_path='/data/logs/history.bak',
                                               flight_folder='/data/reports/')],
                                 [path for name in chosen for path in paths[name]])
        self.back_up(sources('programs'))
        self.assertEqual({call for call in self.remote.calls if not call[1].startswith('/tmp/')},
                         {('stat', '/programs')})

    @proves('BAK-02')
    def test_an_empty_choice_or_a_wrong_robot_path_is_refused(self):
        for contents in ((), ('programs', 'system')):
            with self.subTest(contents), self.assertRaisesRegex(ValueError, 'Select at least one'):
                backup_sources(contents, log_path='/root/log.txt', flight_folder='/root/flightreports')
        for folder in ('/', '//', '/root/..', 'relative/path', '/root/a\nb'):
            with self.subTest(folder), self.assertRaises(ValueError):
                sources('flights', flight_folder=folder)
        with self.assertRaisesRegex(ValueError, 'absolute robot log path'):
            sources('logs', log_path='log.txt')
        self.assertEqual(sources('programs', log_path='', flight_folder='relative'), [('/programs', 'directory')])

    @proves('BAK-03')
    def test_missing_sources_are_skipped_and_listed(self):
        del self.remote.files['/apps/cap.jar'], self.remote.files['/root/log_history.bak']
        message = self.back_up()
        self.assertEqual(self.remote.archives[0][0],
                         tuple(p for p in EVERYTHING if p not in ('/apps', '/root/log_history.bak')))
        self.assertTrue(message.endswith('Skipped missing sources: /apps, /root/log_history.bak'), message)

    @proves('BAK-03')
    def test_nothing_to_back_up_creates_no_archive(self):
        self.remote = FakeRemote()
        with self.assertRaisesRegex(OSError, 'all requested paths are missing') as caught:
            self.back_up()
        self.assertEqual(self.remote.archives, [])
        self.assertNotIn('Check robot archive', str(caught.exception))
        self.assertIn('Skipped missing sources: /programs', str(caught.exception))

    @proves('BAK-03')
    def test_access_errors_and_wrong_types_stop_before_anything_is_created(self):
        for error in (PermissionError(errno.EACCES, 'Permission denied'), OSError(errno.EIO, 'Input/output error')):
            with self.subTest(error):
                self.remote.errors['/data/apps'] = error
                with self.assertRaisesRegex(OSError, error.strerror) as caught:
                    self.back_up()
                self.assertNotIn('Skipped', str(caught.exception))
        self.remote.errors.clear()
        self.remote = FakeRemote({'/programs': b'a file', '/root/log_history.txt/nested': b''})
        for contents, message in ((('programs',), 'not a directory: /programs'),
                                  (('logs',), 'not a file: /root/log_history.txt')):
            with self.subTest(contents), self.assertRaisesRegex(OSError, message):
                self.back_up(sources(*contents))
        self.assertEqual(self.remote.archives, [])

    @proves('BAK-03', 'NFR-02')
    def test_an_archive_error_is_reported_without_the_password(self):
        def fail(_sources, folder):
            raise OSError(f'Robot tar exited with status 2: {PASSWORD} permission denied')
        self.remote.make_archive = fail
        with self.assertRaisesRegex(OSError,
                                    'status 2: .*permission denied.*Check robot archive at /tmp/ur-backup-') as caught:
            self.back_up()
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertEqual((self.remote.downloads, list(self.folder.iterdir())), ([], []))

    @proves('BAK-04', 'NFR-05')
    def test_a_failed_download_keeps_the_robot_copy_and_the_previous_file(self):
        self.remote.before_download = lambda path: self.remote.errors.update({path: TimeoutError('Download stalled')})
        self.assert_kept('Backup not saved · Download stalled')
        for method in ('os.replace', 'os.fsync'):
            with self.subTest(method), patch(f'armchair.adapters.files.{method}', side_effect=OSError('disk error')):
                self.remote = FakeRemote(ROBOT)
                self.assert_kept('disk error')
        self.remote = FakeRemote(ROBOT)
        self.destination.write_bytes(b'previous')
        self.remote.before_download = lambda path: self.remote.write(path, b'short')
        with self.assertRaises(OSError):
            self.back_up()
        self.assertEqual(self.destination.read_bytes(), b'previous')

    @proves('BAK-04')
    def test_an_archive_that_is_empty_or_changes_size_is_not_a_backup(self):
        make, download = self.remote.make_archive, self.remote.download
        self.remote.make_archive = lambda names, folder: (make(names, folder),
                                                          self.remote.write(f'{folder}/backup.tar', b''))
        self.assert_kept('empty archive')

        def grow_afterwards(path, *args, **options):
            download(path, *args, **options)
            self.remote.write(path, self.remote.files[path] + b'more')
        self.remote = FakeRemote(ROBOT)
        download, self.remote.download = self.remote.download, grow_afterwards
        self.assert_kept('changed during download')

    @proves('BAK-04', 'NFR-06')
    def test_cancelling_at_any_stage_keeps_the_robot_copy_and_says_where(self):
        make = self.remote.make_archive

        def cancelled_while_archiving(names, folder):
            make(names, folder)
            self.job.cancel()
            self.job.check()
        self.remote.make_archive = cancelled_while_archiving
        self.assertIn('Backup cancelled.', self.assert_kept('Backup not saved', Cancelled))
        # Cancelling closes the connection, so the transfer itself fails with an unrelated error.
        self.remote, self.job = FakeRemote(ROBOT), DirectJob()
        self.remote.before_download = lambda path: self.job.cancel()
        self.assertIn('Backup cancelled.', self.assert_kept('Backup not saved', Cancelled))

    @proves('BAK-04')
    def test_a_failed_clean_up_still_reports_the_saved_backup(self):
        def refuse(path):
            raise PermissionError(errno.EACCES, f'Permission denied for {PASSWORD}')
        self.remote.remove_archive = refuse
        message = self.back_up()
        path = self.remote.archives[0][1]
        self.assertTrue(self.destination.is_file())
        self.assertTrue(message.startswith(f'Saved backup to {self.destination}, but robot cleanup failed: '), message)
        self.assertIn(f'Check robot archive at {path}', message)
        self.assertNotIn(PASSWORD, message)

    @proves('BAK-03')
    def test_a_file_that_the_robot_was_writing_is_named(self):
        make = self.remote.make_archive
        self.remote.make_archive = lambda names, folder: make(names, folder) or ['/root/log_history.txt']
        self.assertRegex(self.back_up(), 'Saved backup to .*Changed while the robot read it.*: /root/log_history.txt')

    @proves('BAK-04')
    def test_the_robot_folder_is_private_to_each_archive(self):
        for number in range(2):
            with FakeRobotFiles(self.remote).connect(Credentials('192.0.2.5', 'root', PASSWORD), self.job) as remote:
                self.assertEqual(archive_to_file(remote, self.job, ['/programs'], self.folder / f'{number}.tar',
                                                 atomic_file=atomic_file), ('', []))
        self.assertEqual(len({posixpath.dirname(path) for _, path in self.remote.archives}), 2)
