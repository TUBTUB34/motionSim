from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.application.backups import backup_filename
from tests.rebuild.fakes import PASSWORD, FakeRemote, FakeRobotFiles, needs_window, open_shell, run_window
from tests.rebuild.test_backups import EVERYTHING, ROBOT
from tests.spec import proves


@needs_window
class BackupsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.remote = FakeRemote(ROBOT)
        self.shell = self.enterContext(open_shell(FakeRobotFiles(self.remote)))
        self.page = self.shell.show('backups')
        self.page.connection.ip.set('192.0.2.5')
        self.page.connection.password.set(PASSWORD)
        self.page.project_name.set('Cell 7')
        self.shell.root.update()

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: self.page.job is None))

    def create(self):
        self.page.create()
        self.finish()
        return self.page.status.get()

    @proves('BAK-05', 'WRK-07')
    def test_opening_the_page_does_nothing_and_says_what_it_is_not(self):
        self.assertEqual((self.remote.connections, self.remote.calls), (0, []))
        self.assertIn('not a controller image or the UR Support File', self.page.contents.cget('text'))
        self.assertFalse(self.shell.services.workspace.root.exists())

    @proves('BAK-01')
    def test_a_complete_backup_lands_in_the_project_and_never_replaces_one(self):
        folder = self.shell.services.workspace.path('backups')
        name = backup_filename('Cell 7')
        self.assertIn(name, self.page.filename.cget('text'))
        self.assertIn('Robot copy removed', self.create())
        self.assertEqual((folder / name).read_text().splitlines(), list(EVERYTHING))
        (folder / name).write_bytes(b'keep')
        self.create()
        self.assertEqual((folder / name).read_bytes(), b'keep')
        self.assertEqual(len(list(folder.glob('Cell 7-*.tar'))), 2)
        self.assertEqual(self.page.activity.text.get('1.0', 'end').count('Downloading backup'), 2)
        self.assertNotIn(PASSWORD, self.page.activity.text.get('1.0', 'end'))

    @proves('BAK-02')
    def test_only_ticked_items_are_read_and_none_is_refused(self):
        self.page.complete.set(False)
        for name, variable in self.page.chosen.items():
            variable.set(name == 'logs')
        self.page._show_contents()
        self.shell.root.update()
        self.assertTrue(self.page.items.winfo_ismapped())
        self.create()
        self.assertEqual(self.remote.archives[0][0], ('/root/log_history.txt', '/root/log_history.bak'))
        self.page.chosen['logs'].set(False)
        self.page._show_contents()
        self.assertIn('at least one', self.page.contents.cget('text'))
        self.page.create()
        self.assertIsNone(self.page.job)
        self.assertIn('Select at least one', self.page.status.get())
        self.assertEqual(self.remote.connections, 1)

    @proves('BAK-01')
    def test_incomplete_details_start_nothing(self):
        for variable, value, message in ((self.page.project_name, '', 'Enter a project name'),
                                         (self.page.connection.password, '', 'password'),
                                         (self.page.directory, str(self.folder / 'missing'),
                                          'Choose an existing folder')):
            before = variable.get()
            variable.set(value)
            self.page.create()
            self.assertIn(message, self.page.status.get())
            variable.set(before)
        self.assertEqual((self.page.job, self.remote.connections), (None, 0))
        self.assertFalse(self.shell.services.workspace.root.exists())

    @proves('BAK-04', 'NFR-06')
    def test_cancelling_shows_where_the_robot_copy_is_and_frees_the_page(self):
        self.remote.before_download = lambda path: self.page.job.cancel()
        text = self.create()
        path = self.remote.archives[0][1]
        self.assertIn('Backup cancelled.', text)
        self.assertIn(path, text)
        self.assertIn(path, self.page.activity.text.get('1.0', 'end'))
        self.assertEqual((str(self.page.start_button.cget('state')), str(self.page.cancel_button.cget('state'))),
                         ('normal', 'disabled'))

    @proves('BAK-03', 'BAK-04')
    def test_skipped_sources_and_failures_are_shown(self):
        del self.remote.files['/apps/cap.jar']
        self.assertIn('Skipped missing sources: /apps', self.create())
        self.remote.before_download = lambda path: self.remote.errors.update({path: TimeoutError('Download stalled')})
        self.assertIn(f'Download stalled · Check robot archive at', self.create())

    @proves('WRK-01')
    def test_the_destination_follows_the_project_unless_chosen_by_hand(self):
        workspace = self.shell.services.workspace
        workspace.switch('Second', create=True)
        self.assertEqual(self.page.directory.get(), str(workspace.path('backups')))
        with patch('armchair.desktop.pages.backups.filedialog.askdirectory', return_value=str(self.folder)):
            self.page.choose_folder()
        workspace.switch('Third', create=True)
        self.assertEqual(self.page.directory.get(), str(self.folder))
