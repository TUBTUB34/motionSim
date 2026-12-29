import errno
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import unittest
from unittest.mock import Mock, patch

from armchair.application import status_collection
from armchair.application.backups import backup_filename
from armchair.application.flights import FlightRetrieval
from armchair.application.jobs import Cancelled
from armchair.application.ports import Credentials
from armchair.application.status import analyze_folder
from armchair.application.status_collection import Limits, SourceCollection
from armchair.domain.log_events import MAX_LOG_BYTES
from tests.rebuild.evidence import damaged, flight_zip, log_line
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, temporary_services
from tests.spec import proves

LOG, OLD_LOG, FLIGHT = '/root/log_history.txt', '/root/log_history.bak', '/root/flightreports/rec.zip'
CREDENTIALS = Credentials('192.0.2.1', 'root', PASSWORD)


def tar_of(remote, paths):
    """A TAR as the robot makes it with ``tar -P``: absolute names and its own file times."""
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode='w') as archive:
        for path in paths:
            info = tarfile.TarInfo(path)
            info.size, info.mtime = len(remote.files[path]), remote.mtimes[path]
            archive.addfile(info, io.BytesIO(remote.files[path]))
    return content.getvalue()


class ArchivingRemote(FakeRemote):
    """A robot whose archives really hold its files."""
    can_archive = True

    def make_archive(self, sources, folder):
        if not self.can_archive:
            raise OSError('tar is not available')
        paths = [path for path in self.files if any(path == source or path.startswith(source + '/')
                                                    for source in sources)]
        self.archives.append(sources)
        self.write(f'{folder}/backup.tar', tar_of(self, paths))
        return []


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.remote = ArchivingRemote({LOG: log_line().encode(),
                                       OLD_LOG: log_line('C153A0:6',
                                                         time='2026-03-01 08:00:00').encode(), FLIGHT: flight_zip()})
        self.services = self.enterContext(temporary_services(FakeRobotFiles(self.remote)))
        self.workspace = self.services.workspace
        self.destination = self.workspace.robot_path('status', CREDENTIALS.ip)

    def collect(self, job=None, fails=None, **options):
        self.job = job or DirectJob()
        self.remote.downloads.clear()
        self.collection = collection = SourceCollection(self.services.robot_files, CREDENTIALS,
                                                        destination=self.destination,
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

    def states(self):
        return {record['remote_path']: record['status'] for record in self.manifest['files']}

    def origins(self):
        return {record['remote_path']: record.get('origin') for record in self.manifest['files']}

    def save_backup(self, paths, name='Cell-2026-01-01.tar'):
        (self.workspace.prepare(self.workspace.path('backups')) / name).write_bytes(tar_of(self.remote, paths))

    def one_by_one(self):
        self.remote.can_archive = False

    # Reuse and the single archive ------------------------------------------------------------
    @proves('STA-02')
    def test_with_nothing_saved_one_archive_goes_into_backups_and_supplies_everything(self):
        collection = self.collect()
        name = backup_filename(self.workspace.project)
        archive, = self.workspace.path('backups').iterdir()
        self.assertEqual((archive.name, collection.archive), (name, archive))
        self.assertEqual(self.remote.archives, [[OLD_LOG, LOG, FLIGHT]])
        self.assertEqual(len(self.remote.downloads), 1, 'only the archive')
        self.assertEqual(set(self.origins().values()), {f'downloaded as {name}'})
        self.assertFalse([path for path in self.remote.files if 'ur-backup' in path], 'the robot copy is removed')
        self.assertTrue(collection.complete)
        self.assertEqual((self.manifest['status'], self.manifest['serial'], self.manifest['fingerprint']),
                         ('complete', 'SERIAL-1', 'SHA256:robot'))
        self.assertTrue(self.manifest['robot_id'].startswith('robot-'))
        self.assertEqual(collection.message, f'Diagnostic sources saved: 3 downloaded as {name}.')
        for record in self.manifest['files']:
            data = (collection.folder / record['path']).read_bytes()
            self.assertEqual((data, record['sha256']), (self.remote.files[record['remote_path']],
                                                        hashlib.sha256(data).hexdigest()))
        status = analyze_folder(self.services.adapters, collection.folder, DirectJob())
        self.assertIn(('Robot serial', 'SERIAL-1'), status.robot_details)
        self.assertEqual(status.diagnostic_report.warnings, [])

    @proves('STA-02')
    def test_a_backup_is_reused_and_only_missing_or_changed_files_are_downloaded(self):
        self.save_backup([LOG, OLD_LOG, FLIGHT])
        self.collect()
        self.assertEqual((self.remote.downloads, set(self.origins().values())), ([], {'backup Cell-2026-01-01.tar'}))
        shutil.rmtree(self.collection.folder)
        self.remote.write(LOG, self.remote.files[LOG] + log_line('C174A1:6', time='2026-04-02 09:00:00').encode())
        self.remote.write('/root/flightreports/new.zip', flight_zip(rows=((1, 0), (2, 3))))
        self.collect()
        self.assertEqual(sorted(self.remote.downloads), ['/root/flightreports/new.zip', LOG])
        self.assertEqual(self.states()[FLIGHT], 'reused')
        self.assertEqual(self.remote.archives, [])
        self.assertEqual(self.collection.message, 'Diagnostic sources saved: 2 from backup Cell-2026-01-01.tar, 2 '
                                                  'downloaded.')

    @proves('STA-02')
    def test_older_backups_are_opened_only_when_needed(self):
        self.save_backup([FLIGHT], 'Older-2025-01-01.tar')
        self.save_backup([LOG, OLD_LOG, FLIGHT])
        os.utime(self.workspace.path('backups') / 'Older-2025-01-01.tar', (1, 1))
        with patch('armchair.application.saved_sources.tarfile.open', wraps=tarfile.open) as opened:
            self.collect()
        self.assertEqual({Path(call.args[0]).name for call in opened.call_args_list}, {'Cell-2026-01-01.tar'})

    @proves('STA-02')
    def test_the_flight_library_and_an_earlier_dataset_are_reused_after_a_checksum(self):
        retrieval = FlightRetrieval(self.services.robot_files, CREDENTIALS, self.workspace.path('flights'),
                                    prepare=self.workspace.prepare,
                                    validate=self.services.adapters.validate_recording,
                                    atomic_file=self.services.adapters.atomic_file)
        retrieval.download(DirectJob())
        retrieval.close()
        self.save_backup([LOG, OLD_LOG])
        self.collect()
        self.assertEqual((self.remote.downloads, self.origins()[FLIGHT]), ([], 'Flight reports library'))
        first = self.collection.folder
        shutil.rmtree(self.workspace.path('backups'))
        shutil.rmtree(self.workspace.path('flights'))
        self.collect()
        self.assertEqual((self.remote.downloads, set(self.origins().values())), ([], {
            f'earlier Robot Status dataset {first.name}'}))
        for folder in self.destination.iterdir():
            (folder / 'logs/log_history.txt').write_bytes(b'x' * len(self.remote.files[LOG]))
        self.collect()
        self.assertEqual(self.remote.downloads, [LOG], 'a damaged copy is not used')

    @proves('STA-02')
    def test_a_saved_log_is_reused_only_when_its_end_matches_the_robots(self):
        self.save_backup([LOG, FLIGHT])
        logs = self.workspace.prepare(self.workspace.path('logs'))
        (logs / 'log_history.bak').write_bytes(b'x' * len(self.remote.files[OLD_LOG]))
        self.collect()
        self.assertEqual(self.remote.downloads, [OLD_LOG])
        shutil.rmtree(self.collection.folder)
        (logs / 'log_history.bak').write_bytes(self.remote.files[OLD_LOG])
        self.collect()
        self.assertEqual((self.remote.downloads, self.origins()[OLD_LOG]), ([], 'Logs folder'))

    @proves('STA-02')
    def test_the_archive_holds_no_more_files_than_the_limit(self):
        self.collect(limits=Limits(files=2))
        self.assertEqual(self.remote.archives, [[OLD_LOG, LOG]])
        self.assertEqual(self.states()[FLIGHT], 'skipped')

    @proves('STA-03')
    def test_a_connection_that_breaks_during_the_comparison_only_costs_a_download(self):
        self.save_backup([LOG, FLIGHT])
        logs = self.workspace.prepare(self.workspace.path('logs'))
        (logs / 'log_history.bak').write_bytes(self.remote.files[OLD_LOG])
        self.remote.read_tail = Mock(side_effect=RuntimeError('SSH session not active'))
        self.collect()
        self.assertEqual(self.remote.downloads, [OLD_LOG])

    @proves('STA-02')
    def test_a_damaged_zip_in_a_backup_is_downloaded_again(self):
        whole = self.remote.files[FLIGHT]
        self.remote.write(FLIGHT, damaged(whole))
        self.save_backup([LOG, OLD_LOG, FLIGHT])
        self.remote.write(FLIGHT, whole)
        self.collect()
        self.assertEqual(self.remote.downloads, [FLIGHT])

    @proves('STA-02')
    def test_another_robots_dataset_is_not_reused(self):
        self.one_by_one()
        self.collect()
        self.remote.fingerprint = 'SHA256:other'
        self.collect()
        self.assertEqual(len(self.remote.downloads), 3)

    # Partial collections ---------------------------------------------------------------------
    @proves('STA-03')
    def test_a_failed_archive_falls_back_to_single_files(self):
        self.one_by_one()
        self.collect()
        self.assertEqual(self.remote.downloads, [OLD_LOG, LOG, FLIGHT])
        self.assertIn('Single-archive download failed (tar is not available', ' '.join(self.collection.warnings))
        self.assertFalse(self.collection.archive)

    @proves('STA-03')
    def test_a_missing_or_failing_source_leaves_a_partial_dataset(self):
        self.one_by_one()
        for path, error, state in ((LOG, None, 'missing'), (FLIGHT, OSError(errno.EACCES, 'Permission denied'),
                                                            'failed'),
                                   ('/root/flightreports', FileNotFoundError(errno.ENOENT, 'gone'), 'missing')):
            with self.subTest(path):
                shutil.rmtree(self.destination, ignore_errors=True)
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
        self.one_by_one()
        job = DirectJob()
        self.remote.before_download = lambda path: job.cancel() if path == LOG else None
        collection = self.collect(job, fails=Cancelled)
        self.assertEqual(self.states(), {OLD_LOG: 'downloaded', LOG: 'cancelled'})
        self.assertEqual((self.manifest['status'], collection.complete), ('cancelled', False))
        self.assertTrue((collection.folder / 'logs/log_history.bak').is_file())
        self.assertFalse((collection.folder / 'logs/log_history.txt').exists())
        self.assertEqual(collection.message, 'Collection cancelled. Completed source files were preserved.')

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
        self.one_by_one()
        self.remote.write('/root/flightreports/bad.zip', b'bad archive')
        self.remote.before_download = lambda path: self.remote.mtimes.update({path: 5}) if path == FLIGHT else None
        self.collect()
        self.assertEqual((self.states()[FLIGHT], self.states()['/root/flightreports/bad.zip']), ('failed', 'failed'))
        self.assertIn('changed during download', ' '.join(self.collection.warnings))
        self.assertFalse(list(self.collection.folder.rglob('*.zip')))
        shutil.rmtree(self.collection.folder)
        with patch.dict(status_collection.FILE_LIMITS, flight=10, log=MAX_LOG_BYTES):
            self.collect()
        self.assertNotIn(FLIGHT, self.remote.downloads)
        self.assertIn('MiB file limit', ' '.join(self.collection.warnings))

    @proves('STA-03')
    def test_a_growing_log_keeps_its_new_rows_up_to_the_limit(self):
        self.one_by_one()
        grown = self.remote.files[LOG] + b'one more row\n'
        self.remote.before_download = lambda path: self.remote.files.update({path: grown}) if path == LOG else None
        self.collect()
        self.assertEqual((self.collection.folder / 'logs/log_history.txt').read_bytes(), grown)
        self.assertEqual(next(record['size'] for record in self.collection.records if record['remote_path'] == LOG),
                         len(grown))
        shutil.rmtree(self.collection.folder)
        self.remote.write(LOG, grown[:-5])
        with patch.dict(status_collection.FILE_LIMITS, log=len(grown) - 1):
            self.collect()
        self.assertEqual(self.states()[LOG], 'failed')

    @proves('STA-03')
    def test_reached_limits_are_stated_and_the_dataset_is_partial(self):
        self.one_by_one()
        self.remote.write('/root/flightreports/second.zip', flight_zip(rows=((1, 0), (2, 1))))
        size = len(self.remote.files[LOG])
        for limits, text, saved in ((Limits(files=2), 'file limit reached', 2),
                                    (Limits(total_bytes=2 * size + 20), 'Total diagnostic download size limit', 2),
                                    (Limits(listing_entries=1), 'scan limit reached', 3)):
            shutil.rmtree(self.destination, ignore_errors=True)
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
                SourceCollection(None, CREDENTIALS, destination='', workspace=None, adapters=None, **wrong)

    @proves('STA-03')
    def test_a_dropped_connection_never_continues_on_another_robot(self):
        self.one_by_one()
        dropped = []

        def drop(path):
            if path == LOG and not dropped:
                dropped.append(path)
                self.remote.open = False
        self.remote.before_download = drop
        self.collect()
        self.assertEqual((self.states()[LOG], self.remote.connections), ('downloaded', 2))
        shutil.rmtree(self.collection.folder)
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
