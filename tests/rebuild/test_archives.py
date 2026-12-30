"""The robot archives of a project: naming, merging, reading inside them and surviving an interrupted download."""
from io import BytesIO
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from armchair.adapters.files import atomic_file
from armchair.application.archives import (Archives, PartFile, RobotFile, backup_filename, open_saved, read_archive,
                                           saved_state, split_saved)
from armchair.application.workspace import Workspace
from tests.spec import proves

ROBOT = 'robot-' + 'a' * 24
LOG, RECORDING = '/root/log_history.txt', '/root/flightreports/recording20260401_10_00_00.zip'
PROGRAM = '/programs/a.urp'


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.workspace = Workspace(SimpleNamespace(workspace=root, project='Cell'), root=root, legacy=root / 'old')
        self.archives = Archives(self.workspace, atomic_file)
        self.date = self.enterContext(patch('armchair.application.archives.today', return_value='2026-04-01'))

    def store(self, files, contents, robot=ROBOT, held=()):
        """Save {path: bytes}. ``held`` files are only listed, as when the project has them already."""
        listing = [RobotFile(path, len(data), 1000) for path, data in files.items()]
        with self.archives.part(robot) as part:
            for file in listing:
                if file.path not in held:
                    part.add(file, BytesIO(files[file.path]))
            return self.archives.store(robot, '192.0.2.5', listing, part, contents=contents)

    def names(self):
        return sorted(path.name for path in self.archives.folder.iterdir())

    def read(self, path):
        with open_saved(path) as stream:
            return stream.read()

    @proves('BAK-01')
    def test_names_are_portable_and_carry_robot_and_date(self):
        self.assertEqual(backup_filename(' Line 1: north/south. ', '192.0.2.5'), 'Line 1- north-south-192.0.2.5-2026-04-01.tar')
        self.assertEqual(backup_filename('Cell', 'fe80::1', '2026-01-02'), 'Cell-fe80--1-2026-01-02.tar')
        self.assertLess(len(backup_filename('é' * 300, '192.0.2.5').encode()), 200)
        self.assertEqual(backup_filename(' .. ', '192.0.2.5'), 'Robot-192.0.2.5-2026-04-01.tar')

    @proves('BAK-01', 'LOG-01', 'FLT-15')
    def test_logs_and_recordings_join_one_file_that_any_tar_program_opens(self):
        self.store({LOG: b'log'}, ['logs'])
        path = self.store({RECORDING: b'flight'}, ['flights'])
        self.assertEqual(self.names(), ['Cell-192.0.2.5-2026-04-01.tar'])
        with tarfile.open(path) as archive:
            self.assertEqual(sorted(archive.getnames()), sorted((LOG, RECORDING)))
            self.assertEqual(archive.extractfile(LOG).read(), b'log')
        saved = read_archive(path)
        self.assertEqual((saved.info['contents'], saved.info['ip'], saved.robot), (['flights', 'logs'], '192.0.2.5', ROBOT))
        self.assertEqual(self.read(path / RECORDING[1:]), b'flight')
        self.assertEqual(saved_state(path / LOG[1:])[1], 3)
        self.assertEqual(split_saved(path / LOG[1:]), (path, LOG))
        with self.assertRaises(FileNotFoundError):
            self.read(path / 'root/other')

    @proves('BAK-07')
    def test_a_backup_completes_the_file_that_held_only_logs(self):
        first = self.store({LOG: b'log'}, ['logs'])
        self.date.return_value = '2026-04-03'
        path = self.store({PROGRAM: b'program', LOG: b'log'}, ['programs', 'logs'], held=[LOG])
        self.assertEqual(self.names(), ['Cell-192.0.2.5-2026-04-03.tar'])
        self.assertFalse(first.exists())
        self.assertEqual((self.read(path / LOG[1:]), self.read(path / PROGRAM[1:])), (b'log', b'program'))

    @proves('BAK-01', 'BAK-07')
    def test_a_later_backup_reuses_the_earlier_one_without_changing_it(self):
        first = self.store({PROGRAM: b'program', LOG: b'log'}, ['programs', 'logs'])
        before = first.read_bytes()
        self.date.return_value = '2026-04-02'
        second = self.store({PROGRAM: b'program', LOG: b'longer log'}, ['programs', 'logs'], held=[PROGRAM])
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual((self.read(second / PROGRAM[1:]), self.read(second / LOG[1:])), (b'program', b'longer log'))

    def test_another_robot_at_the_same_address_gets_its_own_file(self):
        self.store({PROGRAM: b'one'}, ['programs'])
        other = self.store({PROGRAM: b'two'}, ['programs'], robot='robot-' + 'b' * 24)
        self.assertEqual(len(self.names()), 2)
        self.assertEqual(self.read(other / PROGRAM[1:]), b'two')

    def test_saving_the_same_files_again_writes_nothing(self):
        path = self.store({LOG: b'log'}, ['logs'])
        os.utime(path, (5, 5))
        self.store({LOG: b'log'}, ['logs'], held=[LOG])
        self.assertEqual(path.stat().st_mtime, 5)

    @proves('BAK-04')
    def test_an_interrupted_backup_survives_a_log_download_in_between(self):
        with self.archives.part(ROBOT) as part:
            part.add(RobotFile(PROGRAM, 7, 1000), BytesIO(b'program'))
        self.store({LOG: b'log'}, ['logs'])
        self.assertEqual([name[-5:] for name in self.names()], ['1.tar', '.part'])
        path = self.store({PROGRAM: b'program', LOG: b'log'}, ['programs', 'logs'], held=[PROGRAM, LOG])
        self.assertEqual((self.names(), self.read(path / PROGRAM[1:])), ([path.name], b'program'))

    @proves('BAK-01')
    def test_a_second_backup_on_one_day_forgets_deleted_programs_but_no_recordings(self):
        self.store({PROGRAM: b'program', '/programs/new/b.urp': b'b', RECORDING: b'flight'}, ['programs', 'flights'])
        with self.archives.part(ROBOT) as part:
            path = self.archives.store(ROBOT, '192.0.2.5', [], part, contents=['programs'], unreadable=['/programs/new'])
        self.assertEqual({name for name in read_archive(path).members}, {'/programs/new/b.urp', RECORDING})

    @proves('BAK-04')
    def test_a_part_that_was_cut_off_keeps_every_whole_file(self):
        with self.archives.part(ROBOT) as part:
            part.add(RobotFile(LOG, 3, 1000), BytesIO(b'log'))
            part.add(RobotFile(PROGRAM, 2000, 1000), BytesIO(b'p' * 2000))
        left, = self.archives.folder.glob('*.part')
        os.truncate(left, left.stat().st_size - tarfile.RECORDSIZE + 2000)
        for cut in (tarfile.BLOCKSIZE * 4 + 100, tarfile.BLOCKSIZE * 2 + 40):
            os.truncate(left, cut)
            with self.subTest(cut), self.archives.part(ROBOT) as part:
                self.assertEqual(part.path, left)
                self.assertEqual(set(part.held), {LOG})
        path = self.store({LOG: b'log'}, ['logs'], held=[LOG])
        self.assertEqual(self.read(path / LOG[1:]), b'log')
        self.assertEqual(self.names(), [path.name])

    def test_a_failed_file_leaves_the_part_readable(self):
        part = PartFile(self.workspace.prepare(self.archives.folder) / 'x.part')
        part.add(RobotFile(LOG, 3, 1000), BytesIO(b'log'))
        with self.assertRaises(OSError):
            part.add(RobotFile(PROGRAM, 100, 1000), BytesIO(b'short'))
        part.add(RobotFile(RECORDING, 6, 1000), BytesIO(b'flight'))
        part.close()
        self.assertEqual(set(read_archive(part.path).members), {LOG, RECORDING})

    @proves('BAK-07', 'NFR-14')
    def test_backups_of_earlier_versions_are_read_but_never_changed(self):
        old = self.workspace.prepare(self.archives.folder) / 'Line-2025-01-01.tar'
        with tarfile.open(old, 'w') as archive:
            for path in (LOG, PROGRAM):
                info = tarfile.TarInfo(path[1:])
                info.size, info.mtime = 3, 1000
                archive.addfile(info, BytesIO(b'old'))
        before = old.read_bytes()
        find = self.archives.copies(ROBOT)
        self.assertEqual(find(RobotFile(LOG, 3, 1000))[0], old)
        self.assertIsNone(find(RobotFile(LOG, 4, 1000)))
        self.assertIsNone(find(RobotFile(PROGRAM, 3, 1000)), 'it may be another robot’s program')
        path = self.store({LOG: b'old'}, ['logs'], held=[LOG])
        self.assertEqual((self.read(path / LOG[1:]), old.read_bytes()), (b'old', before))

    def test_unreadable_files_among_the_backups_are_skipped(self):
        path = self.store({LOG: b'log'}, ['logs'])
        (self.archives.folder / 'broken.tar').write_bytes(b'not a tar' * 200)
        self.assertEqual([archive.path for archive in self.archives.all()], [path])


if __name__ == '__main__':
    unittest.main()
