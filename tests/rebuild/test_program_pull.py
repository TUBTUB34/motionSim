from pathlib import Path, PurePosixPath
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from armchair.adapters.program_files import discover_programs, load_program
from armchair.application.jobs import Cancelled
from armchair.application.ports import Credentials
from armchair.application.programs import pull_programs, storable_name
from tests.rebuild.fakes import PASSWORD, DirectJob, FakeRemote, FakeRobotFiles
from tests.spec import proves

ROBOT = Credentials('192.0.2.5', 'root', PASSWORD)
FILES = {'app/demo.urp': b'<URProgram lastSavedIn="5.24" installation="../default"/>',
         'app/demo.script': b'movel(pose,a=3)',
         'default.installation': b'<Installation/>', 'ignored.txt': b'not program source'}


class LinkingRemote(FakeRemote):
    """A robot with symbolic links: ``links`` holds their paths."""
    links = ()

    def listdir(self, path):
        yield from super().listdir(path)
        for link in self.links:
            if str(PurePosixPath(link).parent) == path:
                yield SimpleNamespace(filename=PurePosixPath(link).name, st_mode=stat.S_IFLNK | 0o777, st_size=0,
                                      st_mtime=0)


class ProgramPullTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.job = DirectJob()

    def remote(self, files=FILES, root='/programs'):
        return LinkingRemote({f'{root}/{name}': data for name, data in files.items()})

    def pull(self, remote):
        return pull_programs(FakeRobotFiles(remote), ROBOT, self.job, self.folder)

    def assert_refused(self, remote, message, error=(ValueError, OSError)):
        with self.assertRaisesRegex(error, message):
            self.pull(remote)
        self.assertEqual(list(self.folder.iterdir()), [], 'nothing partial is left')

    @proves('PRG-02')
    def test_only_program_files_are_downloaded_in_their_folders(self):
        remote = self.remote()
        remote.links = ('/programs/link.script', '/programs/elsewhere')
        snapshot = self.pull(remote)
        self.assertRegex(snapshot.name, r'^robot-programs-192\.0\.2\.5-')
        self.assertEqual({path.relative_to(snapshot).as_posix() for path in snapshot.rglob('*') if path.is_file()},
                         {'programs/app/demo.urp', 'programs/app/demo.script', 'programs/default.installation'})
        program = load_program(discover_programs(snapshot)[0])
        self.assertEqual(program.script, 'movel(pose,a=3)')
        self.assertTrue(program.installation_source.endswith('default.installation'))
        self.assertTrue(any('Skipped 2 symbolic links' in text for text in self.job.statuses))
        self.assertRegex(self.job.statuses[-1], r'2/3 files · 0\.00/0\.00 MiB · default\.installation · fake')
        self.assertFalse(remote.open)
        self.assertEqual(remote.archives, [])

    @proves('PRG-02')
    def test_program_is_used_only_without_programs(self):
        self.assertTrue((self.pull(self.remote(root='/program')) / 'program/app/demo.urp').is_file())
        both = self.remote()
        both.write('/program/old.urp', b'<URProgram/>')
        self.assertEqual([path.name for path in self.pull(both).iterdir()], ['programs'])
        both.errors['/programs'] = PermissionError('Denied')
        with self.assertRaises(PermissionError):
            self.pull(both)
        self.assertNotIn(('stat', '/program'), both.calls)

    @proves('PRG-02')
    def test_a_robot_without_programs_says_so(self):
        self.assert_refused(self.remote({'demo.script': b''}), 'No URP files found in /programs')
        self.assert_refused(FakeRemote(), 'folder not found: /programs or /program')
        self.assert_refused(FakeRemote({'/programs': b''}), 'not a directory')

    @proves('PRG-02')
    def test_a_change_during_the_download_discards_everything(self):
        def change_script(remote, when):
            def before_download(path):
                if path.endswith(when):
                    remote.mtimes['/programs/app/demo.script'] += 1
            remote.before_download = before_download
            return remote
        self.assert_refused(change_script(self.remote(), 'demo.script'), 'changed during download')
        self.assert_refused(change_script(self.remote(), 'default.installation'),
                            'changed while downloading the snapshot')
        remote = self.remote()
        remote.before_download = lambda path: remote.files.pop('/programs/app/demo.script', None)
        self.assert_refused(remote, '')

    @proves('PRG-02')
    def test_names_windows_cannot_store_are_refused(self):
        for name in ('CON.script', 'bad:demo.script', 'bad\\demo.script', 'NUL .urp', 'bad?.urp', 'COM¹.script',
                     'folder./a.script'):
            with self.subTest(name):
                self.assert_refused(self.remote({'demo.urp': b'', name: b''}), 'cannot be saved safely')
        for name in ('COM10.script', 'my tool.urp', 'install.v2.installation'):
            self.assertEqual(storable_name(name), name)
        for files in ({'Demo.urp': b'', 'demo.urp': b''}, {'Cell/a.urp': b'', 'cell/a.urp': b''}):
            self.assert_refused(self.remote(files), 'Ambiguous Windows filename')

    @proves('PRG-02', 'NFR-05')
    def test_earlier_downloads_stay_untouched(self):
        first = self.pull(self.remote())
        before = {path: path.read_bytes() for path in first.rglob('*') if path.is_file()}
        second = self.pull(self.remote({'demo.urp': b'new'}))
        self.assertNotEqual(first, second)
        broken = self.remote()
        broken.errors['/programs/default.installation'] = OSError('link failed')
        with self.assertRaisesRegex(OSError, 'link failed'):
            self.pull(broken)
        self.assertEqual(set(self.folder.iterdir()), {first, second})
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    @proves('NFR-05', 'NFR-06')
    def test_cancelling_leaves_nothing_behind(self):
        remote = self.remote()
        remote.before_download = lambda path: self.job.cancel()
        self.assert_refused(remote, '', Cancelled)
        self.assertFalse(remote.open)

    @proves('PRG-02', 'NFR-03')
    def test_the_listing_is_bounded(self):
        for limit in ('MAX_SOURCE_BYTES', 'MAX_TOTAL_BYTES', 'MAX_FILES', 'MAX_FOLDERS', 'MAX_ENTRIES'):
            with self.subTest(limit), patch(f'armchair.application.programs.{limit}', 1):
                self.assert_refused(self.remote(), 'limit|Too many')
        with patch('armchair.application.programs.MAX_DEPTH', 0):
            self.assert_refused(self.remote(), 'nesting')

    @proves('PRG-02')
    def test_progress_adds_up_when_files_arrive_side_by_side(self):
        class SideBySide(LinkingRemote):
            """Reports every file halfway before any of them is finished."""

            def download(self, path, stream, size, *, progress, **options):
                self.pending.append(progress)
                progress(size // 2)
                return super().download(path, stream, size, progress=self.pending[0] if len(self.pending) == 3
                                        else None, **options)
        remote = SideBySide({f'/programs/{name}.urp': bytes(2 * 1024 * 1024) for name in 'abc'})
        remote.pending = []
        with patch('armchair.application.programs.REPORT_SECONDS', 0):
            self.pull(remote)
        counts = [text.split(' · ')[2] for text in self.job.statuses if 'Downloading program sources' in text]
        self.assertEqual(counts, ['1.00/6.00 MiB', '2.00/6.00 MiB', '3.00/6.00 MiB', '4.00/6.00 MiB'])
