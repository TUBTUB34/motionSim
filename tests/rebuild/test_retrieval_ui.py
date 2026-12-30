import threading
import unittest

from armchair.application.ports import FLIGHT_FOLDER
from armchair.application.robot_link import make_settings
from tests.rebuild.fakes import PASSWORD, FakeClient, FakeRemote, FakeRobotFiles, choose_robot, needs_window, open_shell, run_window
from tests.rebuild.recordings import recording_zip
from tests.spec import proves

ONE = f'{FLIGHT_FOLDER}/recording20261012_15_10_47.zip'
TWO = f'{FLIGHT_FOLDER}/recording20261012_15_11_33.zip'


@needs_window
class RetrievalPageTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({ONE: recording_zip(), TWO: recording_zip(rows=((1, .5), (1.002, .6)))})
        self.shell = self.enterContext(open_shell(FakeRobotFiles(self.remote), lambda ip, rate: FakeClient([])))
        self.services = self.shell.services
        choose_robot(self.services)
        self.page = self.shell.show('retrieval')
        self.shell.root.update()

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: self.page.job is None))
        self.shell.root.update()

    def press(self, button):
        self.assertEqual(str(button.cget('state')), 'normal')
        button.invoke()
        self.finish()

    def list(self):
        self.press(self.page.refresh_button)

    def states(self):
        tree = self.page.tree
        return {path: tree.set(path, 'state') for path in tree.get_children()}

    def enabled(self):
        page = self.page
        buttons = dict(refresh=page.refresh_button, selected=page.download_button, new=page.new_button,
                       cancel=page.cancel_button)
        return [name for name, button in buttons.items() if str(button.cget('state')) == 'normal']

    def hold(self, path):
        """Make the download of ``path`` wait until the returned event is set."""
        go, self.reached = threading.Event(), threading.Event()

        def wait(downloading):
            if downloading == path:
                self.reached.set()
                go.wait(60)
        self.remote.before_download = wait
        self.addCleanup(go.set)
        return go

    @proves('FLT-12', 'FLT-14')
    def test_a_refresh_lists_the_robot_and_its_identity(self):
        self.assertEqual(self.enabled(), ['refresh'])
        self.assertIn('Refresh to list', self.page.count.get())
        self.list()
        tree = self.page.tree
        self.assertEqual({tree.set(path, 'date') for path in tree.get_children()},
                         {'12 Oct 2026, 15:10:47', '12 Oct 2026, 15:11:33'})
        self.assertEqual(self.states(), dict.fromkeys((ONE, TWO), 'New'))
        self.assertIn('2 new of 2 reports', self.page.count.get())
        self.assertEqual(self.page.identity.get(), 'Robot serial: SERIAL-1 · SSH identity: SHA256:robot')
        self.assertEqual(self.enabled(), ['refresh', 'new'])
        self.assertIn('2 new', self.services.summaries['Retrieve from robot'])

    @proves('FLT-12')
    def test_a_failed_refresh_clears_the_listing(self):
        self.list()
        self.remote.errors[FLIGHT_FOLDER] = PermissionError(13, 'denied')
        self.list()
        self.assertEqual(self.states(), {})
        self.assertIn('does not let this user read', self.page.status.get())
        self.remote.errors.clear()
        self.page.directory.set('/root/empty')
        self.remote.write('/root/empty/notes.txt', b'')
        self.list()
        self.assertIn('No flight reports found in this folder', self.page.status.get())
        self.page.directory.set('relative')
        self.page.refresh_button.invoke()
        self.assertEqual((self.page.job, self.page.status.get()), (None, 'Enter an absolute robot flight-report folder.'))

    @proves('FLT-13')
    def test_selected_and_then_all_new_recordings_reach_flight_reports(self):
        flights = self.shell.page('flights')
        self.list()
        self.page.tree.selection_set(ONE)
        self.shell.root.update()
        self.press(self.page.download_button)
        self.assertEqual(self.states(), {TWO: 'New'})
        self.page.show_saved.set(True)
        self.page._show_entries()
        self.assertEqual(self.states(), {ONE: 'In the project', TWO: 'New'})
        self.assertIn('1 new of 2', self.page.count.get())
        self.assertRegex(self.page.status.get(), r'^Completed · 1 reports .* Saved in General-192\.0\.2\.5-.*\.tar')
        self.page.tree.selection_set(ONE)
        self.page.download(self.page.tree.selection())
        self.finish()
        self.assertIn('already holds these', self.page.status.get())
        self.press(self.page.new_button)
        self.assertEqual(self.remote.downloads, [ONE, TWO])
        self.assertEqual(self.remote.connections, 1)
        self.assertEqual(self.enabled(), ['refresh'])
        self.assertTrue(run_window(self.shell, lambda: len(flights.list.recordings) == 2))

    @proves('FLT-13')
    def test_control_a_selects_everything(self):
        self.list()
        self.page.tree.focus_force()
        self.page.tree.event_generate('<Control-a>')
        self.shell.root.update()
        self.assertEqual(set(self.page.tree.selection()), {ONE, TWO})
        self.press(self.page.download_button)
        self.assertEqual(sorted(self.remote.downloads), [ONE, TWO])

    @proves('FLT-13', 'FLT-15')
    def test_a_failed_file_is_named_and_can_be_retried(self):
        self.list()
        good = self.remote.files[TWO]
        self.remote.files[TWO] = b'x' * len(good)
        self.press(self.page.new_button)
        self.assertEqual(set(self.states()), {TWO})
        self.assertTrue(self.states()[TWO].startswith('Failed: '))
        self.assertTrue(self.page.status.get().startswith('Failed · 1 reports saved, the others are still listed as new.'))
        self.remote.files[TWO] = good
        self.press(self.page.new_button)
        self.assertEqual(self.states(), {})

    @proves('FLT-15', 'NFR-06')
    def test_cancelling_keeps_what_finished_and_offers_the_rest_again(self):
        self.list()
        first, second = self.page.tree.get_children()
        go = self.hold(second)
        self.page.new_button.invoke()
        self.assertTrue(run_window(self.shell, self.reached.is_set))
        self.assertEqual(self.enabled(), ['cancel'])
        self.assertTrue(self.page.directory_entry.instate(['disabled']))
        self.page.cancel_button.invoke()
        self.assertIn('Cancelling', self.page.status.get())
        go.set()
        self.finish()
        self.assertEqual(self.states(), {second: 'New'})
        self.assertIn('Cancelled', self.page.status.get())
        self.assertEqual(len(list(self.services.archives.folder.iterdir())), 1)
        self.press(self.page.new_button)
        self.assertEqual((self.states(), sorted(self.remote.downloads)), ({}, sorted((first, second))))

    @proves('CON-06', 'FLT-12')
    def test_another_robot_never_inherits_the_listing(self):
        link = self.services.link
        self.list()
        self.assertEqual(self.services.robot_files.credentials[-1].ip, '192.0.2.5')
        link.changed.emit()  # nothing about the robot changed
        self.assertEqual(len(self.states()), 2)
        choose_robot(self.services, '192.0.2.6')
        self.assertEqual(self.states(), {})
        self.assertFalse(self.remote.open)
        self.assertIn('Robot changed', self.page.status.get())
        self.list()
        self.assertEqual(self.services.robot_files.credentials[-1].ip, '192.0.2.6')

    @proves('FLT-12')
    def test_changing_robot_cancels_the_download_and_clears_the_listing(self):
        self.list()
        go = self.hold(ONE)
        self.page.new_button.invoke()
        self.assertTrue(run_window(self.shell, self.reached.is_set))
        choose_robot(self.services, '192.0.2.6')
        go.set()
        self.finish()
        self.assertEqual(self.states(), {})
        self.assertIn('Robot changed', self.page.status.get())

    @proves('CON-07')
    def test_without_a_password_the_robot_panel_opens(self):
        self.services.link.connect(make_settings('192.0.2.5'))
        self.page.refresh_button.invoke()
        self.assertIsNone(self.page.job)
        self.assertTrue(self.shell.robot_panel.shown)
        self.assertIn('password', self.shell.robot_panel.message.cget('text'))
        self.shell.robot_panel.values['password'].set(PASSWORD)
        self.shell.robot_panel.connect_button.invoke()
        self.assertFalse(self.shell.robot_panel.shown)
        self.list()
        self.assertEqual(len(self.states()), 2)

    @proves('FLT-16')
    def test_another_project_checks_again_what_it_holds(self):
        self.list()
        self.press(self.page.new_button)
        self.services.workspace.switch('Cell 7', create=True)
        self.assertIn('Project changed', self.page.status.get())
        self.list()
        self.assertEqual(self.states(), dict.fromkeys((ONE, TWO), 'New'))

    @proves('NFR-02')
    def test_a_refused_login_shows_no_password(self):
        self.services.robot_files.refuse = OSError(f'login {PASSWORD} rejected')
        self.list()
        self.assertIn('login [redacted] rejected', self.page.status.get())
        self.assertEqual(self.enabled(), ['refresh'])

    @proves('NFR-11')
    def test_everything_stays_reachable_at_the_minimum_window_size(self):
        root, page = self.shell.root, self.page
        root.geometry('1120x740')
        run_window(self.shell, lambda: root.winfo_width() == 1120, timeout=3)
        for control in (page.robot.button, page.refresh_button, page.download_button, page.new_button, page.tree,
                        page.cancel_button):
            with self.subTest(str(control)):
                self.assertTrue(control.winfo_ismapped())
                left, top = control.winfo_rootx() - root.winfo_rootx(), control.winfo_rooty() - root.winfo_rooty()
                self.assertLessEqual(left + control.winfo_width(), root.winfo_width())
                self.assertLessEqual(top + control.winfo_height(), root.winfo_height())
