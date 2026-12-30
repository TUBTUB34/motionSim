"""Backing up a robot: what is read, reused and kept when the connection drops."""
import errno
import tarfile
import unittest

from armchair.application.archives import read_archive
from armchair.application.backups import NoRobot, back_up, parse_addresses
from armchair.application.jobs import Cancelled
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, Credentials
from armchair.application.robot_pull import CONTENTS, RobotPaths
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles, temporary_services
from tests.spec import proves

RECORDING = '/root/flightreports/recording20260401_10_00_00.zip'
ROBOT = {'/programs/a.urp': b'program', '/programs/sub/b.script': b'script', '/apps/cap.jar': b'cap',
         '/data/apps/cap.db': b'data', LOG_PATH: b'log', '/root/log_history.bak': b'old log', RECORDING: b'flight'}


def files(path):
    return {name: file for name, file in read_archive(path).members.items() if file.kind == 'file'}


class PathTests(unittest.TestCase):
    @proves('BAK-02')
    def test_only_the_ticked_items_are_listed(self):
        paths = RobotPaths('/data/logs/history.bak', '/data/reports/')
        expected = {'programs': ['/programs'], 'apps': ['/apps', '/data/apps'],
                    'logs': ['/data/logs/history.bak', '/data/logs/history.txt'], 'flights': ['/data/reports']}
        for chosen in (('logs',), ('programs', 'flights'), ('apps', 'logs'), CONTENTS):
            with self.subTest(chosen):
                self.assertEqual(paths.roots(chosen), [path for name in chosen for path in expected[name]])
        for contents in ((), ('programs', 'system')):
            with self.subTest(contents), self.assertRaisesRegex(ValueError, 'Select at least one'):
                paths.roots(contents)

    @proves('BAK-02')
    def test_a_wrong_robot_path_is_refused(self):
        for folder in ('/', '//', '/root/..', 'relative/path', '/root/a\nb'):
            with self.subTest(folder), self.assertRaises(ValueError):
                RobotPaths(LOG_PATH, folder)
        with self.assertRaisesRegex(ValueError, 'absolute robot log path'):
            RobotPaths('log.txt', FLIGHT_FOLDER)

    @proves('BAK-06')
    def test_addresses_are_separated_in_any_usual_way(self):
        self.assertEqual(parse_addresses(' 192.0.2.5,192.0.2.6;192.0.2.5\n::1 '), ['192.0.2.5', '192.0.2.6', '::1'])
        for text, message in (('', 'at least one'), ('192.0.2.5 cell-4', '"cell-4" is not a valid'),
                              (' '.join(f'192.0.2.{n}' for n in range(51)), 'at most 50')):
            with self.subTest(text), self.assertRaisesRegex(ValueError, message):
                parse_addresses(text)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote(ROBOT)
        self.services = self.enterContext(temporary_services(FakeRobotFiles(self.remote)))
        self.archives = self.services.archives
        self.job = DirectJob()

    def back_up(self, *contents):
        return back_up(self.services.robot_files, self.archives, Credentials('192.0.2.5', 'root', PASSWORD), self.job,
                       contents=contents or CONTENTS, paths=RobotPaths(LOG_PATH, FLIGHT_FOLDER))

    def saved(self):
        path, = self.archives.folder.iterdir()
        return path

    @proves('BAK-01', 'NFR-01')
    def test_a_complete_backup_holds_everything_and_leaves_the_robot_alone(self):
        before = dict(self.remote.files)
        outcome = self.back_up()
        self.assertTrue(outcome.complete)
        self.assertEqual((set(files(self.saved())), outcome.notes), (set(ROBOT), ()))
        self.assertRegex(self.saved().name, r'^General-192\.0\.2\.5-\d{4}-\d\d-\d\d\.tar$')
        self.assertIn(f'7 files downloaded · {self.saved().name}', outcome.text)
        self.assertEqual(self.remote.files, before)
        with tarfile.open(self.saved()) as archive:
            self.assertEqual(archive.extractfile('/programs/sub/b.script').read(), b'script')

    @proves('BAK-02')
    def test_only_the_ticked_items_are_read(self):
        self.back_up('programs')
        self.assertEqual(set(files(self.saved())), {'/programs/a.urp', '/programs/sub/b.script'})
        self.assertFalse([call for call in self.remote.calls if call[1].startswith(('/apps', '/data', '/root/flight'))])

    @proves('BAK-07')
    def test_a_second_backup_downloads_only_what_changed(self):
        self.back_up('logs', 'flights')
        self.assertEqual(sorted(self.remote.downloads), sorted((LOG_PATH, '/root/log_history.bak', RECORDING)))
        self.remote.downloads.clear()
        self.remote.write(LOG_PATH, b'longer log', 1_760_000_100)
        outcome = self.back_up()
        self.assertEqual(set(self.remote.downloads), {LOG_PATH, '/programs/a.urp', '/programs/sub/b.script',
                                                      '/apps/cap.jar', '/data/apps/cap.db'})
        self.assertIn('5 files downloaded, 2 already here', outcome.text)
        self.assertEqual(set(files(self.saved())), set(ROBOT))

    @proves('BAK-03')
    def test_missing_sources_are_listed(self):
        del self.remote.files['/apps/cap.jar'], self.remote.files['/root/log_history.bak']
        outcome = self.back_up()
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.notes, ('Not on this robot: /apps, /root/log_history.bak',))

    @proves('BAK-03')
    def test_an_unreadable_file_is_named_and_the_rest_is_saved(self):
        self.remote.errors['/data/apps/cap.db'] = PermissionError(errno.EACCES, f'denied {PASSWORD}')
        before = self.remote._attributes
        self.remote._attributes = lambda path, link=False: before(path, link) if not link else self._listed(before, path)
        outcome = self.back_up()
        self.assertFalse(outcome.complete)
        self.assertTrue(outcome.text.startswith('Incomplete'))
        self.assertIn('/data/apps/cap.db', outcome.notes[0])
        self.assertNotIn(PASSWORD, outcome.notes[0])
        self.assertEqual(set(files(self.saved())), set(ROBOT) - {'/data/apps/cap.db'})

    def _listed(self, attributes, path):
        """Listing a folder shows a file that cannot be read."""
        error = self.remote.errors.pop(path, None)
        try:
            return attributes(path, True)
        finally:
            if error:
                self.remote.errors[path] = error

    @proves('BAK-03')
    def test_nothing_to_back_up_makes_no_file(self):
        self.remote.files = {}
        with self.assertRaisesRegex(ValueError, 'Is this a robot'):
            self.back_up()
        self.assertFalse(self.archives.folder.exists())

    @proves('BAK-04')
    def test_a_short_drop_continues_with_the_next_file(self):
        dropped = []

        def drop(path):
            if len(self.remote.downloads) == 3 and not dropped:
                dropped.append(path)
                self.remote.open = False
        self.remote.before_download = drop
        self.assertTrue(self.back_up().complete)
        self.assertEqual((len(dropped), len(self.remote.downloads), self.remote.connections), (1, 7, 2))

    @proves('BAK-04')
    def test_a_lost_connection_keeps_what_arrived(self):
        def drop(_path):
            if len(self.remote.downloads) == 3:
                self.services.robot_files.refuse = ConnectionError('unplugged')
                self.remote.open = False
        self.remote.before_download = drop
        outcome = self.back_up()
        self.assertFalse(outcome.complete)
        self.assertIn('connection was lost', outcome.notes[0])
        self.assertEqual(len(files(self.saved())), 3)
        self.assertFalse(read_archive(self.saved()).info['complete'])
        self.remote.before_download, self.services.robot_files.refuse = lambda _path: None, None
        self.remote.downloads.clear()
        self.assertTrue(self.back_up().complete)
        self.assertEqual((len(self.remote.downloads), set(files(self.saved()))), (4, set(ROBOT)))
        self.assertTrue(read_archive(self.saved()).info['complete'])

    @proves('BAK-04')
    def test_cancelling_keeps_what_arrived(self):
        self.remote.before_download = lambda _path: len(self.remote.downloads) == 2 and self.job.cancel()
        with self.assertRaises(Cancelled):
            self.back_up()
        self.assertEqual(len(files(self.saved())), 2)

    @proves('BAK-07', 'FLT-01', 'LOG-03')
    def test_other_robot_paths_are_remembered_when_something_else_is_downloaded(self):
        self.remote.write('/data/flights/recording20260402_10_00_00.zip', b'flight')
        self.remote.write('/data/log.txt', b'log')
        login = Credentials('192.0.2.5', 'root', PASSWORD)
        for contents, paths in ((('flights',), RobotPaths(LOG_PATH, '/data/flights')),
                                (('logs',), RobotPaths('/data/log.txt', FLIGHT_FOLDER)),
                                (('programs',), RobotPaths(LOG_PATH, FLIGHT_FOLDER))):
            back_up(self.services.robot_files, self.archives, login, self.job, contents=contents, paths=paths)
        archive, = self.archives.all()
        self.assertEqual((len(archive.recordings()), [path.name for path in archive.logs()]), (1, ['log.txt']))

    @proves('BAK-06')
    def test_an_address_without_a_robot_is_said_so(self):
        self.services.robot_files.remotes = {}
        with self.assertRaisesRegex(NoRobot, 'No robot found'):
            self.back_up()
        self.assertFalse(self.archives.folder.exists())

    def test_links_are_kept_and_not_followed(self):
        self.remote.links['/programs/latest'] = '/programs/sub'
        self.back_up('programs')
        self.assertEqual(read_archive(self.saved()).members['/programs/latest'].target, '/programs/sub')


if __name__ == '__main__':
    unittest.main()
