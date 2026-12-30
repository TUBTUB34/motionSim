import threading
import unittest

from armchair.application.archives import read_archive
from armchair.application.robot_link import make_settings
from armchair.desktop.kit.widgets import HintEntry
from tests.rebuild.fakes import (PASSWORD, FakeRemote, FakeRobotFiles, choose_robot, needs_window, open_shell,
                                 run_window, widgets)
from tests.rebuild.test_backups import ROBOT
from tests.spec import proves

FIRST, SECOND, EMPTY = '192.0.2.5', '192.0.2.6', '192.0.2.7'


@needs_window
class BackupsPageTests(unittest.TestCase):
    def setUp(self):
        self.remotes = {FIRST: FakeRemote(ROBOT), SECOND: FakeRemote(ROBOT, serial='SERIAL-2', fingerprint='SHA256:two')}
        self.shell = self.enterContext(open_shell(FakeRobotFiles(remotes=self.remotes)))
        self.services = self.shell.services
        self.page = self.shell.show('backups')
        self.page.password.set(PASSWORD)
        self.shell.root.update()

    def back_up(self, addresses=FIRST):
        self.page.addresses.set(addresses)
        self.page.start_button.invoke()
        self.finish()

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: not self.page._running))

    def row(self, address):
        return self.page.tree.item(address, 'values')

    @proves('BAK-05', 'WRK-07')
    def test_opening_the_page_does_nothing_and_says_what_it_is_not(self):
        self.assertEqual([remote.connections for remote in self.remotes.values()], [0, 0])
        self.assertIn('not a controller image or the UR Support File', self.page.contents.cget('text'))
        self.assertFalse(self.services.workspace.folder.exists())

    @proves('BAK-06', 'BAK-01', 'CON-14')
    def test_every_address_with_a_robot_is_backed_up(self):
        self.back_up(f'{FIRST}, {EMPTY} {SECOND}')
        self.assertEqual([self.row(address)[1] for address in (FIRST, EMPTY, SECOND)], ['Done', '', 'Done'])
        self.assertIn('No robot found at this address', self.row(EMPTY)[2])
        self.assertIn('Complete · 7 files downloaded', self.row(FIRST)[2])
        self.assertEqual({archive.info['ip'] for archive in self.services.archives.all()}, {FIRST, SECOND})
        self.assertIn('2 of 3 robots backed up completely', self.page.status.get())
        self.assertEqual(self.services.summaries['Backups'], '2 of 3 robots backed up')
        self.assertEqual(set(self.services.preferences.addresses), {FIRST, SECOND})

    @proves('BAK-07', 'LOG-03', 'FLT-01')
    def test_logs_and_flight_reports_show_what_a_backup_saved(self):
        logs, flights = self.shell.page('logs'), self.shell.page('flights')
        self.back_up()
        self.assertTrue(run_window(self.shell, lambda: logs.saved.get().startswith(FIRST)
                                   and flights.list.recordings))
        self.assertEqual(flights.list.recordings[0].robot, FIRST)
        self.assertEqual(len(self.remotes[FIRST].downloads), 7)

    @proves('BAK-06')
    def test_a_robot_that_was_used_before_keeps_its_own_login(self):
        self.services.link.choose(make_settings(SECOND, username='other', password='second'))
        self.back_up(f'{FIRST} {SECOND}')
        self.assertEqual({(login.ip, login.username, login.password) for login in self.services.robot_files.credentials},
                         {(FIRST, 'root', PASSWORD), (SECOND, 'other', 'second')})

    @proves('BAK-06', 'CON-06')
    def test_the_chosen_robot_is_filled_in_until_an_address_is_typed(self):
        choose_robot(self.services, FIRST)
        self.assertEqual(self.page.addresses.get(), FIRST)
        choose_robot(self.services, SECOND)
        self.assertEqual(self.page.addresses.get(), SECOND)
        self.page.add_address(FIRST)
        self.page.add_address(FIRST)
        choose_robot(self.services, EMPTY)
        self.assertEqual(self.page.addresses.get(), f'{SECOND}, {FIRST}')

    @proves('BAK-06', 'BAK-02')
    def test_mistakes_are_refused_before_any_connection(self):
        page = self.page
        page.password.set('')
        for addresses, message in (('', 'at least one robot'), ('robot.local', 'not a valid robot IP'),
                                   (FIRST, f'Enter the SSH password for {FIRST}')):
            with self.subTest(addresses):
                page.addresses.set(addresses)
                page.start_button.invoke()
                self.assertIn(message, page.status.get())
        page.password.set(PASSWORD)
        page.complete.set(False)
        for chosen in page.chosen.values():
            chosen.set(False)
        page._show_contents()
        self.assertIn('Tick at least one', page.contents.cget('text'))
        page.start_button.invoke()
        self.assertIn('Select at least one', page.status.get())
        self.assertEqual((page._running, self.services.robot_files.credentials), ({}, []))
        page.chosen['logs'].set(True)
        self.back_up()
        self.assertEqual(len(self.remotes[FIRST].downloads), 2)

    @proves('BAK-04', 'BAK-06', 'NFR-06', 'WRK-03')
    def test_cancelling_stops_every_robot_and_keeps_what_arrived(self):
        go, reached = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def hold(_path):
            if len(self.remotes[FIRST].downloads) == 2:
                reached.set()
                go.wait(60)
        self.remotes[FIRST].before_download = hold
        self.page.addresses.set(FIRST)
        self.page.start_button.invoke()
        self.assertTrue(run_window(self.shell, reached.is_set))
        self.assertEqual((str(self.page.start_button.cget('state')), str(self.page.cancel_button.cget('state'))),
                         ('disabled', 'normal'))
        hints = [entry._hint for entry in widgets(self.page, HintEntry)]
        self.assertTrue(all(hint.instate(['disabled']) for hint in hints), 'a hint looks like its field')
        self.assertEqual(self.services.work_in_progress(), [f'Backup {FIRST}'])
        self.page.cancel_button.invoke()
        go.set()
        self.finish()
        self.assertIn('Cancelled · Files that arrived are kept', self.row(FIRST)[2])
        path, = self.services.archives.folder.iterdir()
        self.assertEqual(sum(file.kind == 'file' for file in read_archive(path).members.values()), 2)
        self.assertEqual(str(self.page.start_button.cget('state')), 'normal')
        self.assertFalse(any(hint.instate(['disabled']) for hint in hints))

    @proves('BAK-06')
    def test_only_a_few_robots_at_a_time(self):
        go, seen = threading.Event(), []
        self.addCleanup(go.set)
        self.services.robot_files.reachable = lambda ip: seen.append(ip) or go.wait(60) and False
        addresses = [f'192.0.2.{number}' for number in range(10, 16)]
        self.page.addresses.set(' '.join(addresses))
        self.page.start_button.invoke()
        run_window(self.shell, lambda: len(seen) > 3, timeout=.5)
        self.assertEqual(sorted(seen), addresses[:3])
        self.assertEqual(self.row(addresses[3])[2], 'Waiting')
        go.set()
        self.finish()
        self.assertEqual(sorted(seen), addresses)

    @proves('NFR-02')
    def test_a_refused_login_shows_no_password(self):
        self.services.robot_files.refuse = OSError(f'login {PASSWORD} rejected')
        self.back_up()
        self.assertIn('Not backed up · login [redacted] rejected', self.row(FIRST)[2])
