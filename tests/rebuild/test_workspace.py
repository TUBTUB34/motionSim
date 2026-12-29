import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.application.jobs import Cancelled, Refused
from armchair.application.preferences import Preferences
from armchair.application.workspace import MARKER, Workspace, default_root, list_projects, validate_project_name
from tests.rebuild.fakes import DirectJob
from tests.spec import proves


class MemoryStore:
    def __init__(self):
        self.saved = None

    def load(self):
        return self.saved

    def save(self, state):
        self.saved = state


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.root, self.legacy, self.store = self.folder / 'Projects', self.folder / 'appdata', MemoryStore()
        self.workspace = self.open()

    def open(self):
        return Workspace(Preferences(self.store), root=self.root, legacy=self.legacy)

    @proves('WRK-01')
    def test_every_destination_follows_the_project_and_it_is_remembered(self):
        moves = []
        self.workspace.changed.connect(lambda: moves.append(self.workspace.path('backups')))
        self.workspace.switch('Cell 4', create=True)
        self.assertEqual(moves, [self.root / 'Cell 4' / 'Backups'])
        self.assertEqual(self.workspace.robot_path('programs', '2001:db8::1'),
                         self.root / 'Cell 4' / 'Robot programs' / '2001-db8--1')
        self.assertEqual(self.open().folder, self.root / 'Cell 4')

    @proves('NFR-14')
    def test_version_2_projects_are_found_by_marker_or_subfolder(self):
        for name in ('beta/Backups', 'Old job/Flight reports', 'Holiday photos'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'Alpha').mkdir()
        (self.root / 'Alpha' / '.urmotionstudio-project').touch()
        self.assertEqual(MARKER, '.urmotionstudio-project')
        self.assertEqual(list_projects(self.root), ['Alpha', 'beta', 'Old job'])

    @proves('WRK-02')
    def test_folders_appear_only_on_save_and_a_missing_drive_is_never_recreated(self):
        self.assertIsNone(self.workspace.dialog_start('logs'))
        self.assertFalse(self.root.exists())
        self.assertEqual(self.workspace.dialog_start('reports', saving=True), str(self.workspace.path('reports')))
        self.assertEqual(self.workspace.dialog_start('logs'), str(self.workspace.folder))
        drive = self.folder / 'usb-drive'
        drive.mkdir()
        self.workspace.switch('General', root=drive)
        drive.rmdir()
        self.assertIsNone(self.workspace.dialog_start('reports', saving=True))
        with self.assertRaisesRegex(ValueError, 'not available'):
            self.workspace.prepare(self.workspace.path('backups'))
        with self.assertRaisesRegex(ValueError, 'not available'):
            self.workspace.switch('New project', create=True)
        (self.legacy / 'flightreports' / 'robot-a').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'not available'):
            self.workspace.move_legacy(DirectJob())
        self.assertFalse(drive.exists())
        self.assertEqual(self.workspace.project, 'General')

    @proves('WRK-02')
    def test_a_folder_outside_the_workspace_must_already_exist(self):
        outside = self.folder / 'elsewhere'
        with self.assertRaisesRegex(ValueError, 'existing folder'):
            self.workspace.prepare(outside)
        outside.mkdir()
        self.assertEqual(self.workspace.prepare(outside), outside)

    @proves('WRK-03')
    def test_switching_is_refused_while_work_is_running_and_names_it(self):
        self.workspace.busy = lambda: ['Backup', 'Live monitor recording']
        with self.assertRaisesRegex(Refused, 'Backup, Live monitor recording'):
            self.workspace.switch('Cell 4', create=True)
        self.assertEqual(self.workspace.project, 'General')
        self.assertFalse(self.root.exists())

    @proves('WRK-04')
    def test_project_names_are_portable_and_case_does_not_make_a_new_project(self):
        self.assertEqual(validate_project_name('  Cell 4 – Line B  '), 'Cell 4 – Line B')
        self.assertEqual(validate_project_name('x' * 80), 'x' * 80)
        for name in ('', '   ', 'a/b', 'a\\b', 'x:y', 'what?', 'CON', 'nul.txt', 'COM1', 'trailing.', '..', 'x' * 81, None, 'a\tb'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_project_name(name)
        self.workspace.switch('Cell 4', create=True)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.workspace.switch('cell 4', create=True)
        self.workspace.switch('CELL 4')
        self.assertEqual(self.workspace.project, 'Cell 4')

    @proves('WRK-01')
    def test_a_project_that_cannot_be_remembered_is_not_switched_to(self):
        with patch.object(self.store, 'save', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.workspace.switch('Cell 4')
        self.assertEqual(self.workspace.project, 'General')

    @proves('WRK-05')
    def test_earlier_files_move_without_overwriting_and_leftovers_are_listed(self):
        for name in ('flightreports/robot-a', 'flightreports/robot-b', 'Robot Status/192.0.2.8', 'Robot programs'):
            (self.legacy / name).mkdir(parents=True)
        (self.legacy / 'flightreports' / 'robot-a' / 'manifest.json').write_text('{}')
        (self.workspace.path('flights') / 'robot-b').mkdir(parents=True)
        self.assertEqual({folder.name for folder, _kind in self.workspace.legacy_folders()}, {'flightreports', 'Robot Status'})
        self.assertEqual(self.workspace.move_legacy(DirectJob()),
                         (['Flight reports/robot-a', 'Robot Status/192.0.2.8'], ['Flight reports/robot-b'], []))
        self.assertTrue((self.workspace.path('flights') / 'robot-a' / 'manifest.json').is_file())
        self.assertTrue((self.legacy / 'flightreports' / 'robot-b').is_dir())
        self.assertFalse((self.legacy / 'Robot Status').exists())

    @proves('WRK-05', 'NFR-05')
    def test_a_move_across_drives_never_leaves_a_partial_copy(self):
        for name in ('robot-a', 'robot-b'):
            (self.legacy / 'flightreports' / name).mkdir(parents=True)
            (self.legacy / 'flightreports' / name / 'report.zip').write_bytes(b'zip')
        rename, copytree = os.rename, shutil.copytree

        def across_drives(source, destination):
            if '.partial-' not in str(source):
                raise OSError(18, 'Invalid cross-device link')
            rename(source, destination)

        def full_disk(source, destination):
            copytree(source, destination)
            if Path(source).name == 'robot-b':
                raise OSError(28, 'No space left on device')
        with (patch('armchair.application.workspace.os.rename', across_drives),
              patch('armchair.application.workspace.shutil.copytree', full_disk)):
            moved, skipped, failed = self.workspace.move_legacy(DirectJob())
        self.assertEqual((moved, skipped, failed), (['Flight reports/robot-a'], [], ['Flight reports/robot-b: No space left on device']))
        self.assertEqual([path.name for path in self.workspace.path('flights').iterdir()], ['robot-a'])
        self.assertTrue((self.legacy / 'flightreports' / 'robot-b' / 'report.zip').is_file())
        self.assertFalse((self.legacy / 'flightreports' / 'robot-a').exists())

    @proves('NFR-06')
    def test_cancelling_a_move_leaves_the_rest_where_it_was(self):
        (self.legacy / 'flightreports' / 'robot-a').mkdir(parents=True)
        job = DirectJob()
        job.cancel()
        with self.assertRaises(Cancelled):
            self.workspace.move_legacy(job)
        self.assertTrue((self.legacy / 'flightreports' / 'robot-a').is_dir())

    def test_the_default_root_can_be_redirected(self):
        with patch.dict('os.environ', {'MOTIONSIM_WORKSPACE': str(self.root)}):
            self.assertEqual(default_root(), self.root)
