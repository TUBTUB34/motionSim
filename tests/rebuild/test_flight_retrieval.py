import errno
import hashlib
import io
import json
from pathlib import Path
import unittest
import zipfile

from armchair.adapters.ssh.session import SshRobotFiles
from armchair.adapters.ssh.trust import NotTrusted
from armchair.application.archives import open_saved, read_archive
from armchair.application.flights import FlightRetrieval, project_recordings, recording_time
from armchair.application.jobs import Cancelled
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, Credentials
from armchair.application.robot_pull import RobotPaths
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, temporary_services
from tests.rebuild.recordings import recording_zip
from tests.spec import proves

ONE, TWO = (f'/root/flightreports/recording2026040{day}_10_00_00.zip' for day in (1, 2))
ROBOT_FOLDER = 'robot-3d0d4c59a0e01b37ecf4ce9d'  # SHA256:robot and SERIAL-1


class FlightTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({ONE: recording_zip()})
        self.services = self.enterContext(temporary_services(FakeRobotFiles(self.remote)))
        self.archives = self.services.archives
        self.folder = self.services.workspace.path('flights')
        self.retrieval = self.open()

    def open(self, ip='192.0.2.1'):
        return FlightRetrieval(self.services.robot_files, self.archives, Credentials(ip, 'root', PASSWORD),
                               paths=RobotPaths(LOG_PATH, FLIGHT_FOLDER),
                               validate=self.services.adapters.validate_recording)

    def refresh(self):
        self.retrieval.refresh(DirectJob())
        return self.retrieval.entries

    def download(self, paths=None, job=None):
        return self.retrieval.download(job or DirectJob(), paths)

    def recordings(self):
        adapters = self.services.adapters
        return project_recordings(self.archives, self.folder, adapters.discover_recordings, adapters.recorded_program)

    def library(self, data, size=None):
        """A download as version 2 registered it."""
        folder = self.folder / ROBOT_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'flight-one.zip').write_bytes(data)
        (folder / 'manifest.json').write_text(json.dumps({'serial': 'SERIAL-1', 'files': {ONE: {
            'local': 'flight-one.zip', 'size': size or len(data), 'mtime': 1_760_000_000,
            'sha256': hashlib.sha256(data).hexdigest()}}}))
        return folder / 'flight-one.zip'


class ProjectTests(FlightTests):
    @proves('FLT-01')
    def test_only_finished_recordings_are_offered_and_nothing_is_created(self):
        self.assertEqual(self.recordings(), [])
        self.assertFalse(self.folder.exists() or self.archives.folder.exists())
        self.folder.mkdir(parents=True)
        for name in ('report.zip', 'incomplete.part.zip', '.flight-1.part.zip'):
            (self.folder / name).write_bytes(recording_zip())
        (self.folder / 'live.csv').write_text('Timestamp [s]\n1\n2\n')
        (self.folder / 'psm.ura').write_text('statistics')
        with zipfile.ZipFile(self.folder / 'robot_configuration.zip', 'w') as archive:
            archive.writestr('summary.log', 'configuration')
        kept = self.library(recording_zip())
        (kept.parent / 'unregistered.zip').write_bytes(recording_zip())
        self.assertEqual({recording.path.name for recording in self.recordings()},
                         {'report.zip', 'live.csv', 'flight-one.zip'})
        manifest = json.loads((kept.parent / 'manifest.json').read_text())
        for local in ('../report.zip', '.flight.part.zip', 'deleted.zip'):
            manifest['files'][local] = {'local': local}
        (kept.parent / 'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(len(self.recordings()), 3)
        (kept.parent / 'manifest.json').write_text('{"files": [')
        self.assertEqual(len(self.recordings()), 2)

    @proves('FLT-01')
    def test_recordings_come_newest_first_with_their_robot_and_each_once(self):
        self.remote.write(TWO, recording_zip())
        self.library(recording_zip())  # also downloaded by an earlier version
        self.refresh()
        self.download()
        (self.archives.folder / 'copy.tar').write_bytes(next(self.archives.folder.glob('*.tar')).read_bytes())
        found = self.recordings()
        self.assertEqual([f'{recording.time:%Y-%m-%d %H:%M}' for recording in found], ['2026-04-02 10:00', '2026-04-01 10:00'])
        self.assertEqual(found[0].robot, '192.0.2.1')
        report = self.services.adapters.load_recording(found[0].path)
        self.assertEqual(report.name, Path(TWO).name)

    @proves('FLT-16')
    def test_another_project_shows_its_own_recordings(self):
        self.refresh()
        self.download()
        self.services.workspace.switch('Cell 7', create=True)
        self.folder = self.services.workspace.path('flights')
        self.assertEqual(self.recordings(), [])
        self.assertFalse(self.refresh()[0].saved)

    @proves('FLT-01')
    def test_a_renamed_recording_is_dated_by_its_file(self):
        self.assertEqual(recording_time('/x/recording20260401_10_02_03.zip', 0).isoformat(), '2026-04-01T10:02:03')
        self.assertEqual(recording_time('crash.zip', 86400).year, 1970)


class RetrievalTests(FlightTests):
    # Listing -------------------------------------------------------------------------------
    @proves('FLT-12')
    def test_a_listing_is_one_metadata_request_over_one_connection(self):
        self.remote.write(TWO, recording_zip())
        for name in ('robot_configuration1.zip', 'readme.txt', 'a\\b.zip', 'folder.zip/inner'):
            self.remote.write(f'/root/flightreports/{name}', b'x')
        self.assertEqual([(entry.path, entry.saved) for entry in self.refresh()], [(TWO, False), (ONE, False)])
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

    # Downloading ---------------------------------------------------------------------------
    @proves('FLT-13', 'BAK-07')
    def test_a_download_goes_into_the_robots_file_and_is_then_known(self):
        self.refresh()
        job = DirectJob()
        result = self.download([ONE, ONE], job)
        path, = self.archives.folder.iterdir()
        self.assertEqual((result.path, result.downloaded, result.complete), (path, 1, True))
        self.assertRegex(path.name, r'^General-192\.0\.2\.1-\d{4}-\d\d-\d\d\.tar$')
        with open_saved(path / ONE[1:]) as stream:
            self.assertEqual(stream.read(), recording_zip())
        self.assertEqual([value.saved for kind, value in job.events if kind == 'arrived'], [True])
        self.assertTrue(self.open().entries == [] and self.refresh()[0].saved)
        self.assertEqual(self.download().downloaded, 0)
        self.assertEqual(self.remote.downloads, [ONE])

    @proves('FLT-13')
    def test_a_recording_without_a_timestamp_never_counts_as_saved(self):
        self.remote.mtimes[ONE] = 0
        self.refresh()
        self.download()
        self.assertFalse(self.refresh()[0].saved)

    @proves('FLT-13')
    def test_unreadable_recordings_are_not_kept_and_do_not_stop_the_others(self):
        other = io.BytesIO()
        with zipfile.ZipFile(other, 'w') as archive:
            archive.writestr('summary.log', 'no telemetry')
        for name, data in (('broken', b'broken'), ('other', other.getvalue()), ('empty', b'')):
            self.remote.write(f'/root/flightreports/{name}.zip', data)
        self.refresh()
        result = self.download()
        self.assertEqual({Path(path).stem for path in result.problems}, {'broken', 'other', 'empty'})
        self.assertEqual(result.problems['/root/flightreports/other.zip'], 'Archive contains no recorded flight telemetry.')
        self.assertEqual([entry.path for entry in self.retrieval.entries if entry.saved], [ONE])
        self.assertTrue(all(entry.problem for entry in self.retrieval.entries if not entry.saved))
        self.assertEqual([file.path for file in read_archive(result.path).recordings()], [ONE])

    @proves('FLT-13')
    def test_when_every_recording_is_damaged_no_file_is_made(self):
        self.remote.write(ONE, b'broken')
        self.refresh()
        self.assertIsNone(self.download().path)
        self.assertEqual(list(self.archives.folder.iterdir()), [])

    @proves('FLT-13', 'FLT-15')
    def test_a_recording_that_changes_meanwhile_is_not_kept(self):
        self.refresh()
        self.remote.before_download = lambda path: self.remote.mtimes.update({path: self.remote.mtimes[path] + 1})
        self.assertIn('changed on the robot', self.download().problems[ONE])

    # Robots --------------------------------------------------------------------------------
    @proves('FLT-14')
    def test_each_robot_and_controller_has_its_own_file(self):
        for fingerprint, serial in (('SHA256:robot', b'SERIAL-1'), ('SHA256:other', b'SERIAL-1'),
                                    ('SHA256:robot', b'SERIAL-2'), ('SHA256:robot', None)):
            self.remote.fingerprint = fingerprint
            self.remote.files.pop('/root/ur-serial', None)
            if serial:
                self.remote.write('/root/ur-serial', serial)
            self.retrieval = self.open()
            self.assertFalse(self.refresh()[0].saved)
            self.download()
        self.assertEqual(len(list(self.archives.folder.iterdir())), 4)

    @proves('FLT-14')
    def test_a_batch_stops_when_another_robot_answers_the_reconnect(self):
        self.remote.write(TWO, recording_zip())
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
                self.assertEqual(list(self.archives.folder.iterdir()), [])
        # Refreshing starts over with the robot that is there now.
        self.remote.before_download = lambda path: None
        self.assertEqual(len(self.refresh()), 2)

    # Interruptions -------------------------------------------------------------------------
    @proves('FLT-15')
    def test_a_connection_that_closed_between_jobs_is_reopened(self):
        self.refresh()
        self.remote.open = False
        self.assertEqual((self.download().downloaded, self.remote.connections), (1, 2))

    @proves('FLT-15')
    def test_a_dropped_connection_is_retried_twice_with_increasing_delay(self):
        for drops, downloaded in ((2, 1), (99, 0)):
            with self.subTest(drops=drops):
                remaining, waits, job = [drops], [], DirectJob()
                self.remote.mtimes[ONE] += 1
                self.refresh()

                def drop(_path):
                    if remaining[0]:
                        remaining[0] -= 1
                        raise ConnectionError('reset')
                self.remote.before_download, job.wait = drop, waits.append
                if downloaded:
                    self.assertEqual(self.download(job=job).downloaded, 1)
                else:
                    with self.assertRaises(ConnectionError):
                        self.download(job=job)
                self.assertEqual(waits, [.25, .5])
                self.remote.before_download = lambda path: None

    @proves('FLT-15', 'NFR-06')
    def test_cancelling_keeps_what_arrived_and_the_rest_stays_new(self):
        self.remote.write(TWO, recording_zip())
        self.refresh()
        job = DirectJob()
        self.remote.before_download = lambda path: path == ONE and job.cancel()
        with self.assertRaises(Cancelled):
            self.download(job=job)
        self.assertFalse(self.remote.open)
        self.assertEqual([entry.saved for entry in self.retrieval.entries], [True, False])
        self.remote.before_download = lambda path: None
        self.assertEqual((self.download().downloaded, len(self.recordings())), (1, 2))

    @proves('NFR-02')
    def test_failure_reasons_never_hold_the_password(self):
        self.refresh()

        def refuse(_path):
            raise OSError(f'login {PASSWORD} refused')
        self.remote.before_download = refuse
        self.assertEqual(self.download().problems, {ONE: 'login [redacted] refused'})

    @proves('NFR-14', 'BAK-07')
    def test_a_version_2_download_is_recognised_and_left_alone(self):
        kept = self.library(recording_zip())
        self.assertTrue(self.refresh()[0].saved)
        self.library(recording_zip()[:-1], size=len(recording_zip()))
        self.assertFalse(self.refresh()[0].saved, 'a cut-off copy is downloaded again')
        self.download()
        self.assertEqual(kept.read_bytes(), recording_zip()[:-1])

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
