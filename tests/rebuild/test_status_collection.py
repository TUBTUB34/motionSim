import errno
import hashlib
import json
import shutil
import unittest
from unittest.mock import patch

from armchair.application import status_collection
from armchair.application.backups import back_up
from armchair.application.jobs import Cancelled
from armchair.application.ports import FLIGHT_FOLDER, Credentials
from armchair.application.robot_pull import RobotPaths
from armchair.application.status import analyze_folder
from armchair.application.status_collection import Limits, SourceCollection
from armchair.domain.log_events import MAX_LOG_BYTES
from tests.rebuild.evidence import flight_zip, log_line
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, temporary_services
from tests.spec import proves

LOG, OLD_LOG, FLIGHT = '/root/log_history.txt', '/root/log_history.bak', '/root/flightreports/rec.zip'
CREDENTIALS = Credentials('192.0.2.1', 'root', PASSWORD)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({LOG: log_line().encode(),
                                       OLD_LOG: log_line('C153A0:6',
                                                         time='2026-03-01 08:00:00').encode(), FLIGHT: flight_zip()})
        self.services = self.enterContext(temporary_services(FakeRobotFiles(self.remote)))
        self.workspace = self.services.workspace
        self.destination = self.workspace.robot_path('status', CREDENTIALS.ip)

    def collect(self, job=None, fails=None, **options):
        self.job = job or DirectJob()
        self.remote.downloads.clear()
        self.collection = collection = SourceCollection(self.services.robot_files, self.services.archives,
                                                        CREDENTIALS, destination=self.destination,
                                                        workspace=self.workspace,
                                                        adapters=self.services.adapters, **options)
        if fails:
            with self.assertRaises(fails):
                collection.run(self.job)
        else:
            self.assertIs(collection.run(self.job), collection)
        self.manifest = json.loads((collection.folder / 'diagnostic_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(self.manifest['files'], collection.records)
        self.assertFalse(list(collection.folder.rglob('*.part*')))
        self.assertFalse(self.remote.open, 'the connection is closed')
        return collection

    def forget(self):
        """Start over with an empty project."""
        for folder in (self.destination, self.services.archives.folder):
            shutil.rmtree(folder, ignore_errors=True)

    def states(self):
        return {record['remote_path']: record['status'] for record in self.manifest['files']}

    def origins(self):
        return {record['remote_path']: record.get('origin') for record in self.manifest['files']}

    # Reuse ------------------------------------------------------------------------------------
    @proves('STA-02')
    def test_everything_goes_into_the_robots_file_and_supplies_the_dataset(self):
        collection = self.collect()
        archive, = self.services.archives.folder.iterdir()
        self.assertEqual(collection.archive, archive)
        self.assertRegex(archive.name, r'^General-192\.0\.2\.1-\d{4}-\d\d-\d\d\.tar$')
        self.assertEqual(set(self.origins().values()), {archive.name})
        self.assertTrue(collection.complete)
        self.assertEqual((self.manifest['status'], self.manifest['serial'], self.manifest['fingerprint']),
                         ('complete', 'SERIAL-1', 'SHA256:robot'))
        self.assertTrue(self.manifest['robot_id'].startswith('robot-'))
        self.assertEqual(collection.message, f'Diagnostic sources saved: 3 downloaded · {archive.name}')
        for record in self.manifest['files']:
            data = (collection.folder / record['path']).read_bytes()
            self.assertEqual((data, record['sha256']), (self.remote.files[record['remote_path']],
                                                        hashlib.sha256(data).hexdigest()))
        status = analyze_folder(self.services.adapters, collection.folder, DirectJob())
        self.assertIn(('Robot serial', 'SERIAL-1'), status.robot_details)
        self.assertEqual(status.diagnostic_report.warnings, [])

    @proves('STA-02', 'BAK-07')
    def test_a_backup_is_reused_and_only_missing_or_changed_files_are_downloaded(self):
        back_up(self.services.robot_files, self.services.archives, CREDENTIALS, DirectJob(), contents=('logs', 'flights'),
                paths=RobotPaths(LOG, FLIGHT_FOLDER))
        self.collect()
        self.assertEqual((self.remote.downloads, set(self.states().values())), ([], {'reused'}))
        self.remote.write(LOG, self.remote.files[LOG] + log_line('C174A1:6', time='2026-04-02 09:00:00').encode(),
                          1_760_000_100)
        self.remote.write('/root/flightreports/new.zip', flight_zip(rows=((1, 0), (2, 3))))
        self.collect()
        self.assertEqual(sorted(self.remote.downloads), ['/root/flightreports/new.zip', LOG])
        self.assertEqual(self.states()[FLIGHT], 'reused')
        self.assertIn('2 already in the project, 2 downloaded', self.collection.message)

    @proves('STA-02')
    def test_no_more_files_than_the_limit_are_downloaded(self):
        self.collect(limits=Limits(files=2))
        self.assertEqual(sorted(self.remote.downloads), [OLD_LOG, LOG])
        self.assertEqual(self.states()[FLIGHT], 'skipped')

    @proves('STA-02')
    def test_another_robots_files_are_not_reused(self):
        self.collect()
        self.remote.fingerprint = 'SHA256:other'
        self.collect()
        self.assertEqual(len(self.remote.downloads), 3)

    # Partial collections ---------------------------------------------------------------------
    @proves('STA-03')
    def test_a_missing_or_failing_source_leaves_a_partial_dataset(self):
        for path, error, state in ((LOG, None, 'missing'), (FLIGHT, OSError(errno.EACCES, 'Permission denied'),
                                                            'failed'),
                                   ('/root/flightreports', FileNotFoundError(errno.ENOENT, 'gone'), 'missing')):
            with self.subTest(path):
                self.forget()
                saved = dict(self.remote.files)
                if error is None:
                    del self.remote.files[path]
                else:
                    self.remote.before_download = self.failing(path, error)
                    self.remote.errors = {path: error} if path != FLIGHT else {}
                self.collect()
                self.assertEqual((self.states()[path], self.manifest['status']), (state, 'partial'))
                self.assertEqual(list(self.states().values()).count('downloaded'), 2)
                self.assertTrue(self.collection.warnings)
                self.remote.files, self.remote.errors, self.remote.before_download = saved, {}, lambda _path: None

    @staticmethod
    def failing(path, error):
        def before_download(asked):
            if asked == path:
                raise error
        return before_download

    @proves('STA-03')
    def test_cancelling_keeps_finished_files_and_says_so(self):
        job = DirectJob()
        self.remote.before_download = lambda path: job.cancel() if path == LOG else None
        collection = self.collect(job, fails=Cancelled)
        self.assertEqual((self.states(), self.manifest['status'], collection.complete), ({}, 'cancelled', False))
        archive, = self.services.archives.all()
        self.assertEqual([path.name for path in archive.logs()], ['log_history.bak'])
        self.assertEqual(collection.message, 'Collection cancelled. Files that arrived are kept in the robot’s backup file.')

    @proves('STA-03')
    def test_nothing_usable_is_a_failure_and_secrets_are_hidden(self):
        for path in (LOG, OLD_LOG, FLIGHT):
            del self.remote.files[path]
        self.collect(fails=OSError)
        self.assertEqual((self.manifest['status'], self.collection.message), ('failed',
            'No usable diagnostic sources were retrieved.'))
        self.services.robot_files.refuse = ValueError(f'{PASSWORD} denied')
        self.collect(fails=ValueError)
        self.assertEqual(self.collection.message, '[redacted] denied')
        self.assertNotIn(PASSWORD, json.dumps(self.manifest) + ' '.join(self.job.statuses))

    @proves('STA-03')
    def test_changed_damaged_and_oversized_recordings_are_not_published(self):
        self.remote.write('/root/flightreports/bad.zip', b'bad archive')
        self.remote.before_download = lambda path: self.remote.mtimes.update({path: 5}) if path == FLIGHT else None
        self.collect()
        self.assertEqual((self.states()[FLIGHT], self.states()['/root/flightreports/bad.zip']), ('failed', 'failed'))
        self.assertIn('changed on the robot during the download', ' '.join(self.collection.warnings))
        self.assertFalse(list(self.collection.folder.rglob('*.zip')))
        self.forget()
        with patch.dict(status_collection.FILE_LIMITS, flight=10, log=MAX_LOG_BYTES):
            self.collect()
        self.assertNotIn(FLIGHT, self.remote.downloads)
        self.assertIn('MiB file limit', ' '.join(self.collection.warnings))

    @proves('STA-03')
    def test_a_growing_log_keeps_its_new_rows(self):
        grown = self.remote.files[LOG] + b'one more row\n'
        self.remote.before_download = lambda path: self.remote.files.update({path: grown}) if path == LOG else None
        self.collect()
        self.assertEqual((self.collection.folder / 'logs/log_history.txt').read_bytes(), grown)
        self.assertEqual(next(record['size'] for record in self.collection.records if record['remote_path'] == LOG),
                         len(grown))

    @proves('STA-03')
    def test_reached_limits_are_stated_and_the_dataset_is_partial(self):
        self.remote.write('/root/flightreports/second.zip', flight_zip(rows=((1, 0), (2, 1))))
        size = len(self.remote.files[LOG])
        for limits, text, saved in ((Limits(files=2), 'Diagnostic limit of 2 files', 2),
                                    (Limits(total_bytes=2 * size + 20), 'Diagnostic limit of', 2)):
            self.forget()
            self.collect(limits=limits)
            self.assertIn(text, ' '.join(self.collection.warnings))
            self.assertEqual((len(self.remote.downloads), self.manifest['status']), (saved, 'partial'))

    @proves('STA-02')
    def test_either_log_name_can_be_given_and_unsafe_names_are_ignored(self):
        self.remote.write('/root/flightreports/bad\\path.zip', flight_zip())
        self.remote.write('/root/flightreports/robot_configuration1.zip', flight_zip())
        self.collect(log_path=OLD_LOG)
        self.assertEqual((self.collection.folder / 'logs/log_history.txt').read_bytes(), self.remote.files[LOG])
        self.assertEqual(sorted(self.states()), sorted((LOG, OLD_LOG, FLIGHT)))
        for wrong in ({'log_path': 'log_history.txt'}, {'flight_folder': 'flightreports'}):
            with self.assertRaisesRegex(ValueError, 'absolute'):
                SourceCollection(None, None, CREDENTIALS, destination='', workspace=None, adapters=None, **wrong)

    @proves('STA-03')
    def test_an_older_log_is_not_passed_off_as_the_current_one(self):
        self.collect()
        self.remote.write(LOG, self.remote.files[LOG] * 2, 1_760_000_100)

        def unplug(_path):
            self.services.robot_files.refuse = ConnectionError('unplugged')
            self.remote.open = False
        self.remote.before_download = unplug
        self.collect()
        self.assertEqual((self.states()[LOG], self.states()[FLIGHT], self.manifest['status']), ('failed', 'reused', 'partial'))

    @proves('STA-03')
    def test_a_damaged_csv_recording_is_not_kept(self):
        self.remote.write('/root/flightreports/live.csv', b'no telemetry')
        self.collect()
        self.assertEqual(self.states()['/root/flightreports/live.csv'], 'failed')

    @proves('STA-03')
    def test_a_dropped_connection_never_continues_on_another_robot(self):
        dropped = []

        def drop(path):
            if path == LOG and not dropped:
                dropped.append(path)
                self.remote.open = False
        self.remote.before_download = drop
        self.collect()
        self.assertEqual((self.states()[LOG], self.remote.connections), ('downloaded', 2))
        self.forget()
        dropped.clear()

        def swap(path):
            if path == LOG:
                self.remote.open, self.remote.fingerprint = False, 'SHA256:other'
        self.remote.before_download = swap
        self.collect()
        self.assertEqual(self.states(), {OLD_LOG: 'downloaded', LOG: 'failed', FLIGHT: 'failed'})
        self.assertIn('identity changed', ' '.join(self.collection.warnings))


if __name__ == '__main__':
    unittest.main()
