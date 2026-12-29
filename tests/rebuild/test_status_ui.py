from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.application.robot_link import make_settings
from tests.rebuild.evidence import flight_zip, log_line
from tests.rebuild.fakes import PASSWORD, FakeClient, FakeRemote, FakeRobotFiles, needs_window, open_shell, run_window
from tests.spec import proves

DIALOG = 'armchair.desktop.pages.status.filedialog.'
LOG, FLIGHT = '/root/log_history.txt', '/root/flightreports/rec.zip'


@needs_window
class StatusPageTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({LOG: log_line().encode(), FLIGHT: flight_zip()})
        self.shell = self.enterContext(open_shell(FakeRobotFiles(self.remote), lambda ip, rate: FakeClient([])))
        self.services = self.shell.services
        self.page = self.shell.show('status')
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.folder / 'log_history.txt').write_text(log_line() + log_line('C999A0:6', time='2026-04-03 09:00:00'),
                                                     encoding='utf-8')
        (self.folder / 'flight.zip').write_bytes(flight_zip())

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: self.page.job is None, 30))

    def reviewed(self):
        """A collection is followed by its review."""
        page = self.page
        self.assertTrue(run_window(self.shell, lambda: page.report is not None and page.job is None, 30),
                        page.status.get())

    def analyze(self):
        with patch(DIALOG + 'askdirectory', return_value=str(self.folder)):
            self.page.source_button.invoke()
        self.assertIsNotNone(self.page.job)
        self.finish()
        self.assertIsNotNone(self.page.report, self.page.status.get())

    def choose(self, source):
        self.page.source.set(source)
        self.page.selector.event_generate('<<ComboboxSelected>>')
        self.shell.root.update()

    def collect(self):
        """Offline: the login and the destination are asked for."""
        self.choose('Robot')
        self.page.connection.ip.set('192.0.2.1')
        self.page.connection.password.set(PASSWORD)
        with patch(DIALOG + 'askdirectory', return_value=str(self.folder)):
            self.page.source_button.invoke()

    def text(self, key=None):
        if key:
            self.page.tree.selection_set(key)
            self.shell.root.update()
        return self.page.details.text.get('1.0', 'end')

    def connect(self, ip):
        self.services.link.connect(make_settings(ip, 'root', PASSWORD))
        self.shell.root.update()

    def enabled(self, *widgets):
        return [not widget.instate(['disabled']) for widget in widgets]

    @proves('STA-01', 'STA-05', 'STA-06')
    def test_a_folder_is_reviewed_and_every_topic_can_be_read(self):
        page = self.page
        self.assertIn('Choose the evidence', self.text())
        self.assertEqual(self.enabled(page.export_button, page.cancel_button), [False, False])
        self.analyze()
        self.assertEqual(self.enabled(page.export_button, page.cancel_button, page.source_button), [True, False, True])
        self.assertIn('Robot Status ready · Monitor', page.status.get())
        self.assertIn('Monitor', self.services.summaries['Robot Status'])
        self.assertIn('Key numbers', self.text())
        for name in ('Base', 'Shoulder', 'Elbow', 'Wrist 1', 'Wrist 2', 'Wrist 3'):
            self.assertIn(name, self.text('joints'))
        expected = {'joint-0': 'Recommended checks', 'findings': 'F-01', 'finding-0': 'Likely cause',
                    'programs': 'Likely cause',
                    'timeline': '2026-04-01', 'actions': 'Further data needed',
                    'evidence': '2 of 2 incidents are listed.',
                    'incident-0': 'C157A0', 'sources': 'log_history.txt'}
        for key, wanted in expected.items():
            self.assertIn(wanted, self.text(key), key)
        self.assertIn('How findings are rated', self.text())

    @proves('STA-09')
    def test_the_export_uses_the_details_and_leaves_evidence_out_unless_ticked(self):
        self.analyze()
        page, target = self.page, self.folder / 'status.pdf'
        self.assertFalse(page.include_evidence.get())
        page.advanced_button.invoke()
        page.client.set('Example customer')
        with patch(DIALOG + 'asksaveasfilename', return_value=str(target)) as ask:
            page.export_button.invoke()
            self.finish()
            self.assertEqual(page.status.get(), f'Report saved: {target}')
            self.assertEqual(ask.call_args.kwargs['initialfile'], 'robot_status_report.pdf')
            self.assertTrue(target.read_bytes().startswith(b'%PDF-'))
            with patch.object(self.services.adapters, 'export_status_pdf', return_value=target) as export:
                page.include_evidence.set(True)
                page.export_button.invoke()
                self.finish()
        self.assertEqual(export.call_args.kwargs, {
            'metadata': {'client': 'Example customer', 'robot_label': '', 'prepared_by': ''}, 'include_evidence': True})

    @proves('STA-02', 'STA-03')
    def test_a_collection_is_analysed_and_its_gaps_are_shown(self):
        self.collect()
        self.assertEqual(self.enabled(self.page.source_button, self.page.selector, self.page.cancel_button),
                         [False, False, True])
        self.reviewed()
        self.assertIn('robot-diagnostics-', self.page.folder.get())
        self.assertIn('Coverage warnings', self.page.status.get())
        self.assertIn('log_history.bak', self.text('sources'), 'the rotated log was not there')
        self.assertTrue(self.page.connection.winfo_ismapped())

    @proves('STA-03')
    def test_a_cancelled_or_failed_collection_is_not_analysed(self):
        page = self.page
        self.remote.before_download = lambda path: page.job.cancel() if path == FLIGHT else None
        self.collect()
        self.finish()
        self.assertIsNone(page.report)
        self.assertIn('Collection cancelled. Completed source files were preserved.', page.status.get())
        dataset, = self.folder.glob('robot-diagnostics-*')
        self.assertIn(str(dataset), self.text())
        self.assertIn('Local folder', self.text())
        self.assertTrue((dataset / 'logs/log_history.txt').is_file())
        self.assertEqual(self.enabled(page.source_button, page.export_button), [True, False])
        self.services.robot_files.refuse = OSError('No route to host')
        self.collect()
        self.finish()
        self.assertIsNone(page.report)
        self.assertIn('No route to host', page.status.get())
        self.assertIn('Collection stopped', self.text())

    @proves('CON-10')
    def test_a_newly_connected_robot_is_offered_once(self):
        page = self.page
        self.assertEqual(page.source.get(), 'Local folder')
        self.connect('192.0.2.1')
        self.assertEqual((page.source.get(), page.source_button.cget('text')), ('Robot', 'Collect & analyze…'))
        self.choose('Local folder')
        self.services.link.changed.emit()
        self.analyze()
        self.assertEqual(page.source.get(), 'Local folder', 'my choice is kept')
        self.services.link.disconnect()
        self.connect('192.0.2.2')
        self.assertEqual(page.source.get(), 'Robot')
        self.assertIn('Using simulator connection: 192.0.2.2', page.connection._shared.cget('text'))
        with patch(DIALOG + 'askdirectory') as ask:
            page.source_button.invoke()
            self.reviewed()
            ask.assert_not_called()
        self.assertEqual(Path(page.folder.get()).parent, self.services.workspace.robot_path('status', '192.0.2.2'))

    @proves('STA-04')
    def test_a_wrong_offset_is_refused_and_a_closed_picker_keeps_the_review(self):
        self.analyze()
        page, report = self.page, self.page.report
        for source in ('Local folder', 'Robot'):
            self.choose(source)
            page.connection.ip.set('192.0.2.1')
            page.connection.password.set(PASSWORD)
            with patch(DIALOG + 'askdirectory', return_value=''):
                page.source_button.invoke()
            self.assertEqual((page.job, page.report), (None, report))
        page.log_offset.set('two hours')
        page.source_button.invoke()
        self.assertIn('Log UTC offset', page.status.get())
        self.assertEqual((page.job, page.report, self.remote.connections), (None, report, 0))
        page.log_offset.set('+02:00')
        self.choose('Local folder')
        self.analyze()
        self.assertIn('Operator-supplied', self.text('sources'))

    @proves('STA-03')
    def test_cancelling_the_review_leaves_the_files(self):
        with patch(DIALOG + 'askdirectory', return_value=str(self.folder)):
            self.page.source_button.invoke()
        self.page.cancel_button.invoke()
        self.finish()
        self.assertIsNone(self.page.report)
        self.assertEqual(self.page.status.get(), 'Cancelled. Source files have been retained.')
        self.assertTrue((self.folder / 'log_history.txt').is_file())

    @proves('NFR-11')
    def test_everything_stays_reachable_at_the_minimum_window_size(self):
        self.analyze()
        page, root = self.page, self.shell.root
        self.choose('Robot')
        page.advanced_button.invoke()
        root.geometry('1120x740')
        self.assertTrue(run_window(self.shell, lambda: (root.winfo_width(), root.winfo_height()) == (1120, 740)))
        root.update()
        bottom = page.winfo_rooty() + page.winfo_height()
        for widget in (page.export_button, page.cancel_button, *page.advanced.winfo_children(), page.tree, page.details,
                       page.progress):
            self.assertTrue(widget.winfo_ismapped() and widget.winfo_rooty() + widget.winfo_height() <= bottom, widget)
        self.assertGreater(page.details.winfo_height(), 120)


if __name__ == '__main__':
    unittest.main()
