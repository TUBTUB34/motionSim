import errno
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from armchair.adapters.files import atomic_file
from armchair.adapters.recordings import validate_recording
from armchair.adapters.ssh.session import SshRobotFiles
from armchair.adapters.ssh.trust import NotTrusted
from armchair.application import flights
from armchair.application.flights import RETRIEVAL, FlightRetrieval, discover_library
from armchair.application.jobs import Cancelled, Refused
from armchair.application.ports import Credentials
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, settle, temporary_services
from tests.rebuild.recordings import recording_zip
from tests.spec import proves

ONE, TWO = '/root/flightreports/recording1.zip', '/root/flightreports/recording2.zip'

VERSION_2_MANIFEST = '''{
  "files": {
    "/root/flightreports/recording1.zip": {
      "local": "flight-recording1-0123456789ab.zip",
      "fingerprint": "SHA256:robot",
      "size": 52,
      "mtime": 1760000000,
      "sha256": "%s"
    }
  },
  "fingerprint": "SHA256:robot",
  "serial": "SERIAL-1"
}'''


class LibraryFolderTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @proves('FLT-01')
    def test_only_finished_registered_files_are_offered(self):
        robot = self.folder / 'robot-a'
        robot.mkdir()
        for name in ('kept.zip', 'unregistered.zip', '.flight.part.zip'):
            (robot / name).write_bytes(recording_zip())
        (self.folder / 'outside.zip').write_bytes(b'not a recording')
        (robot / 'manifest.json').write_text(json.dumps({'files': {
            'a': {'local': 'kept.zip'}, 'b': {'local': '../outside.zip'}, 'c': {'local': '.flight.part.zip'},
            'd': 'malformed', 'e': {'local': 'deleted.zip'}}}))
        self.assertEqual(discover_library(self.folder), [robot / 'kept.zip'])
        (robot / 'manifest.json').write_text('{"files": [')
        self.assertEqual(discover_library(self.folder), [])

    @proves('FLT-01')
    def test_a_folder_lists_recordings_and_verified_downloads(self):
        with temporary_services() as services:
            folder = services.workspace.path('flights')
            self.assertEqual(services.flights.recordings(), [])  # nothing saved yet, and nothing created
            self.assertFalse(folder.exists())
            (folder / 'robot-a').mkdir(parents=True)
            for name in ('report.zip', 'incomplete.part.zip', '.flight-1.part.zip', 'robot-a/download.zip',
                         'robot-a/other.zip'):
                (folder / name).write_bytes(recording_zip())
            (folder / 'live.csv').write_text('Timestamp [s]\n1\n2\n')
            (folder / 'psm.ura').write_text('statistics')
            with zipfile.ZipFile(folder / 'robot_configuration.zip', 'w') as archive:
                archive.writestr('summary.log', 'configuration')
            (folder / 'robot-a/manifest.json').write_text('{"files": {"/r/d.zip": {"local": "download.zip"}}}')
            self.assertEqual([path.relative_to(folder).as_posix() for path in services.flights.recordings()],
                             ['live.csv', 'report.zip', 'robot-a/download.zip'])
            with self.assertRaises(Cancelled):  # a newer scan replaces this one
                services.flights.recordings(Mock(side_effect=[None, None, Cancelled()]))

    @proves('FLT-16', 'WRK-01')
    def test_the_folder_follows_the_project_and_waits_for_retrieval(self):
        with temporary_services() as services:
            moves = []
            services.flights.changed.connect(lambda: moves.append(services.flights.folder))
            services.flights.choose(self.folder)
            services.flights.choose(self.folder)
            services.workspace.switch('Cell 7', create=True)
            self.assertEqual(moves, [self.folder.resolve(), services.workspace.path('flights')])
            job = services.jobs.start(RETRIEVAL, lambda job: job.wait(5) or job.wait(60))
            with self.assertRaisesRegex(Refused, 'cancel it before changing'):
                services.flights.choose(self.folder)
            with self.assertRaisesRegex(Refused, RETRIEVAL):
                services.workspace.switch('General')
            self.assertEqual(services.flights.folder, services.workspace.path('flights'))
            job.cancel()
            settle(services)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.library = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote = FakeRemote({ONE: recording_zip()})
        self.robot = FakeRobotFiles(self.remote)
        self.retrieval = self.open()

    def open(self, library=None):
        return FlightRetrieval(self.robot, Credentials('192.0.2.1', 'root', PASSWORD), library or self.library,
                               prepare=lambda folder: Path(folder).mkdir(parents=True, exist_ok=True) or folder,
                               validate=validate_recording, atomic_file=atomic_file)

    def refresh(self, **changes):
        self.retrieval.refresh(DirectJob(**changes))
        return self.retrieval.entries

    def download(self, paths=None, **options):
        job = DirectJob(**options)
        self.retrieval.download(job, paths)
        return job

    def reasons(self, job):
        return [value[1] for kind, value in job.events if kind == 'failed']

    def assert_nothing_partial(self):
        self.assertEqual([path for path in self.library.rglob('*') if '.part' in path.name], [])

    # Listing -------------------------------------------------------------------------------
    @proves('FLT-12')
    def test_a_listing_is_one_metadata_request_over_one_connection(self):
        self.remote.write(TWO, recording_zip(), mtime=1_760_000_100)
        for name in ('robot_configuration1.zip', 'readme.txt', 'a\\b.zip', 'folder.zip/inner'):
            self.remote.write(f'/root/flightreports/{name}', b'x')
        first = self.refresh()
        self.assertEqual([(entry.name, entry.mtime, entry.downloaded) for entry in first],
                         [('recording2.zip', 1_760_000_100, False), ('recording1.zip', 1_760_000_000, False)])
        self.assertEqual(self.remote.calls, [('listdir', '/root/flightreports')])
        self.refresh()
        self.assertEqual(self.remote.connections, 1)
        self.assertIs(self.remote.job.stopping, False)  # the open connection belongs to the newest job

    @proves('FLT-12')
    def test_empty_missing_and_unreadable_folders_are_told_apart(self):
        self.refresh()
        self.remote.errors['/root/flightreports'] = PermissionError(errno.EACCES, 'Denied')
        with self.assertRaisesRegex(PermissionError, 'does not let this user read /root/flightreports'):
            self.refresh()
        self.assertEqual(self.retrieval.entries, [])
        self.remote.errors.clear()
        del self.remote.files[ONE]
        with self.assertRaisesRegex(FileNotFoundError, 'no folder /root/flightreports'):
            self.refresh()
        self.remote.write('/root/flightreports/readme.txt', b'x')
        self.assertEqual(self.refresh(), [])

    @proves('FLT-12')
    def test_the_robot_folder_must_be_absolute(self):
        for directory in ('relative', '/root/../etc', '/root\nother'):
            with self.subTest(directory), self.assertRaises(ValueError):
                FlightRetrieval(self.robot, None, self.library, prepare=None, validate=None, atomic_file=None,
                                directory=directory)

    # Downloading ---------------------------------------------------------------------------
    @proves('FLT-13')
    def test_a_download_is_verified_published_and_then_skipped(self):
        self.refresh()
        job = self.download([ONE, ONE])
        path, = discover_library(self.library)
        self.assertEqual(path.read_bytes(), recording_zip())
        self.assertEqual((self.retrieval.completed, self.retrieval.failed, self.retrieval.entries[0].local_path),
                         (1, [], path))
        self.assertEqual([kind for kind, _value in job.events], ['progress', 'downloaded'])
        self.assert_nothing_partial()
        self.download()
        self.assertEqual(self.retrieval.completed, 0)  # nothing is new
        self.assertTrue(self.refresh()[0].downloaded)
        self.assertIn('Already verified: recording1.zip', self.download([ONE]).statuses)
        self.assertEqual(self.remote.downloads, [ONE])

    @proves('FLT-13')
    def test_a_corrupted_local_copy_is_downloaded_again(self):
        self.refresh()
        self.download()
        path, = discover_library(self.library)
        damaged = bytearray(path.read_bytes())
        damaged[0] ^= 1
        path.write_bytes(damaged)
        self.download()
        self.assertEqual(path.read_bytes(), recording_zip())
        self.assertEqual(self.remote.downloads, [ONE, ONE])

    @proves('FLT-13')
    def test_a_recording_without_a_timestamp_never_counts_as_downloaded(self):
        self.remote.mtimes[ONE] = 0
        self.refresh()
        self.download()
        self.assertFalse(self.refresh()[0].downloaded)

    @proves('FLT-13')
    def test_unreadable_recordings_are_not_published_and_do_not_stop_the_others(self):
        stored = io.BytesIO()
        with zipfile.ZipFile(stored, 'w') as archive:
            archive.writestr('files/realtimedata.csv', 'Timestamp [s]\n1\n2\n')
        with_other_data = io.BytesIO()
        with zipfile.ZipFile(with_other_data, 'w') as archive:
            archive.writestr('summary.log', 'no telemetry')
        for name, data in (('broken', b'broken'), ('crc', stored.getvalue().replace(b'Timestamp', b'Uimestamp', 1)),
                           ('other', with_other_data.getvalue()), ('empty', b'')):
            self.remote.write(f'/root/flightreports/{name}.zip', data, mtime=1_770_000_000)
        self.refresh()
        job = self.download()
        self.assertEqual(self.retrieval.completed, 1)
        self.assertEqual({Path(path).stem for path in self.retrieval.failed}, {'broken', 'crc', 'other', 'empty'})
        self.assertIn('Archive contains no recorded flight telemetry.', self.reasons(job))
        self.assertIn('Flight archive must be between 1 byte and 256 MiB.', self.reasons(job))
        self.assertEqual(len(discover_library(self.library)), 1)
        self.assert_nothing_partial()

    @proves('FLT-13')
    def test_progress_covers_the_file_and_the_batch(self):
        self.remote.write(TWO, recording_zip(), mtime=1_760_000_100)
        self.refresh()
        clock = iter(range(1000))
        with patch.object(flights.time, 'monotonic', lambda: next(clock)):
            job = self.download()
        progress = [value for kind, value in job.events if kind == 'progress']
        size = len(recording_zip())
        self.assertEqual([(p.index, p.count, p.received, p.batch_received, p.batch_size) for p in progress],
                         [(1, 2, size, size, 2 * size)] * 2 + [(2, 2, size, 2 * size, 2 * size)] * 2)
        self.assertEqual((progress[0].rate, progress[0].seconds_left), (size, 1.))
        self.assertIsNone(progress[1].seconds_left)

    # Robots --------------------------------------------------------------------------------
    @proves('FLT-14')
    def test_each_robot_and_controller_has_its_own_folder(self):
        self.refresh()
        self.download()
        for fingerprint, serial in (('SHA256:other', b'SERIAL-1'), ('SHA256:robot', b'SERIAL-2'),
                                    ('SHA256:robot', None)):
            self.remote.fingerprint = fingerprint
            self.remote.files.pop('/root/ur-serial', None)
            if serial:
                self.remote.write('/root/ur-serial', serial)
            self.retrieval = self.open()
            self.assertFalse(self.refresh()[0].downloaded)
            self.download()
        paths = discover_library(self.library)
        self.assertEqual((len(paths), len({path.name for path in paths}), len({path.parent for path in paths})),
                         (4, 1, 4))

    @proves('FLT-14')
    def test_a_batch_stops_when_another_robot_answers_the_reconnect(self):
        self.remote.write(TWO, recording_zip(), mtime=1_760_000_100)
        for change, message in ((lambda: setattr(self.remote, 'fingerprint', 'SHA256:other'), 'identity changed'),
                                (lambda: self.remote.write('/root/ur-serial', b'SERIAL-2'), 'serial changed')):
            with self.subTest(message):
                self.refresh()

                def drop(_path):
                    change()
                    raise TimeoutError('no data')
                self.remote.before_download = drop
                with self.assertRaisesRegex(ValueError, message):
                    self.download()
                self.assertEqual(self.retrieval.failed, [TWO, ONE])
                self.assertEqual(discover_library(self.library), [])
        # Refreshing starts over with the robot that is there now.
        self.remote.before_download = lambda path: None
        self.assertEqual(len(self.refresh()), 2)

    # Interruptions -------------------------------------------------------------------------
    @proves('FLT-15')
    def test_a_dropped_connection_is_retried_twice_with_increasing_delay(self):
        self.refresh()
        for drops, connections, completed in ((2, 3, 1), (9, 3, 0)):
            with self.subTest(drops=drops):
                remaining, waits, before = [drops], [], self.remote.connections - (self.retrieval._session.is_open)
                self.remote.mtimes[ONE] += 1
                self.refresh()

                def drop(_path):
                    if remaining[0]:
                        remaining[0] -= 1
                        raise ConnectionError('reset')
                self.remote.before_download = drop
                job = DirectJob()
                job.wait = waits.append
                self.retrieval.download(job)
                self.assertEqual(waits, [.25, .5])
                self.assertEqual(self.remote.connections - before, connections)
                self.assertEqual((self.retrieval.completed, len(self.retrieval.failed)), (completed, 1 - completed))
        self.assert_nothing_partial()

    @proves('FLT-15')
    def test_a_connection_that_closed_between_jobs_is_reopened(self):
        self.refresh()
        self.remote.open = False
        self.download()
        self.assertEqual((self.retrieval.completed, self.remote.connections), (1, 2))

    @proves('FLT-15', 'NFR-06')
    def test_cancelling_keeps_what_finished_and_the_rest_can_be_retried(self):
        self.remote.write(TWO, recording_zip(), mtime=1_760_000_100)
        self.refresh()
        job = DirectJob()
        self.remote.before_download = lambda path: path == ONE and job.cancel()
        with self.assertRaises(Cancelled):
            self.retrieval.download(job)
        self.assertFalse(self.remote.open)
        self.assertEqual((self.retrieval.completed, self.retrieval.failed), (1, [ONE]))
        self.assertEqual([entry.downloaded for entry in self.retrieval.entries], [True, False])
        self.assert_nothing_partial()
        self.remote.before_download = lambda path: None
        self.download(self.retrieval.failed)
        self.assertEqual((self.retrieval.completed, len(discover_library(self.library))), (1, 2))

    @proves('FLT-15', 'NFR-05')
    def test_a_full_disk_or_changed_file_keeps_existing_recordings(self):
        self.refresh()
        self.download()
        original, = discover_library(self.library)
        self.remote.write(ONE, recording_zip(rows=((1, .5), (1.002, .6))), mtime=1_760_000_200)
        with self.subTest('no space'):
            self.refresh()
            with patch.object(flights.shutil, 'disk_usage', return_value=SimpleNamespace(free=0)):
                self.assertIn('Not enough free disk space', self.reasons(self.download())[0])
            self.assertEqual(self.remote.downloads, [ONE])
        with self.subTest('changed since the listing'):
            self.remote.mtimes[ONE] += 1
            self.assertIn('changed since listing', self.reasons(self.download())[0])
            self.assertEqual(self.remote.downloads, [ONE])
        with self.subTest('changed during the download'):
            self.refresh()
            self.remote.before_download = lambda path: self.remote.mtimes.update({path: self.remote.mtimes[path] + 1})
            self.assertIn('changed during download', self.reasons(self.download())[0])
            self.remote.before_download = lambda path: None
        with self.subTest('manifest not saved'):
            self.refresh()
            with patch.object(flights.json, 'dump', side_effect=OSError(errno.ENOSPC, 'Full')):
                self.assertIn('Full', self.reasons(self.download())[0])
        self.assertEqual(discover_library(self.library), [original])
        self.assertEqual(list(original.parent.glob('*.zip')), [original])
        self.assert_nothing_partial()
        self.download(self.retrieval.failed)
        self.assertEqual(len(list(original.parent.glob('*.zip'))), 2)  # the older revision is not overwritten

    @proves('NFR-02')
    def test_failure_reasons_never_hold_the_password(self):
        self.refresh()
        self.remote.errors[ONE] = OSError(f'login {PASSWORD} refused')
        self.assertEqual(self.reasons(self.download()), ['login [redacted] refused'])

    # Contracts -----------------------------------------------------------------------------
    @proves('FLT-16')
    def test_download_state_belongs_to_the_chosen_folder(self):
        self.refresh()
        self.download()
        self.retrieval = self.open(self.library / 'second')
        self.assertFalse(self.refresh()[0].downloaded)
        self.download()
        self.retrieval = self.open()
        self.assertTrue(self.refresh()[0].downloaded)

    @proves('NFR-14')
    def test_a_version_2_library_is_recognised_without_downloading(self):
        data = b'any content: what is trusted is the recorded SHA-256'
        self.remote.write(ONE, data)
        folder = self.library / 'robot-3d0d4c59a0e01b37ecf4ce9d'  # SHA256:robot and SERIAL-1
        folder.mkdir()
        (folder / 'flight-recording1-0123456789ab.zip').write_bytes(data)
        manifest = VERSION_2_MANIFEST % hashlib.sha256(data).hexdigest()
        (folder / 'manifest.json').write_text(manifest)
        entry, = self.refresh()
        self.assertEqual(entry.local_path, folder / 'flight-recording1-0123456789ab.zip')
        self.download([ONE])
        self.assertEqual((self.retrieval.completed, self.remote.downloads), (1, []))
        # What is written has the same layout, so version 2 can read it too.
        self.remote.write(ONE, recording_zip())
        self.refresh()
        self.download()
        path, = discover_library(self.library)
        written = (folder / 'manifest.json').read_text()
        self.assertEqual(written, (VERSION_2_MANIFEST % hashlib.sha256(recording_zip()).hexdigest())
                         .replace('flight-recording1-0123456789ab.zip', path.name)
                         .replace(f'"size": {len(data)}', f'"size": {len(recording_zip())}'))
        self.assertRegex(path.name, r'^flight-recording1-[0-9a-f]{12}\.zip$')

    @proves('FLT-15')
    def test_only_dropped_connections_are_worth_a_retry(self):
        import paramiko
        transient = SshRobotFiles.transient
        for error in (TimeoutError(), EOFError(), ConnectionResetError(),
                      paramiko.SSHException('Server connection dropped'),
                      OSError('Socket is closed'), OSError(errno.EHOSTUNREACH, 'No route')):
            self.assertTrue(transient(error), error)
        for error in (paramiko.AuthenticationException(), NotTrusted('declined'), OSError(errno.ENOSPC, 'Full'),
                      FileNotFoundError(), ValueError('damaged')):
            self.assertFalse(transient(error), error)


if __name__ == '__main__':
    unittest.main()
