import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from armchair.application.robot_link import make_settings
from armchair.desktop.program_panels import ALL_CHECKS
from armchair.domain.program_checks import CATEGORIES, MANUAL, REVIEW
from armchair.domain.program_review import AUTO, OTHER
from tests.rebuild.fakes import PASSWORD, FakeClient, FakeRemote, FakeRobotFiles, needs_window, open_shell, run_window
from tests.spec import proves

DIALOG = 'armchair.desktop.pages.programs.filedialog.'
URP = b'<URProgram lastSavedIn="5.24" installation="default"/>'
FILES = {'demo.urp': URP, 'demo.script': b'movel(p, a=3)', 'default.installation': b'<Installation/>'}


@needs_window
class ProgramsPageTests(unittest.TestCase):
    def setUp(self):
        self.remote = FakeRemote({f'/programs/{name}': data for name, data in FILES.items()})
        self.shell = self.enterContext(open_shell(FakeRobotFiles(self.remote), lambda ip, rate: FakeClient([])))
        self.services = self.shell.services
        self.page = self.shell.show('programs')
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()

    def write(self, files=FILES, folder=''):
        (self.folder / folder).mkdir(exist_ok=True)
        for name, data in files.items():
            (self.folder / folder / name).write_bytes(data)

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: self.page.job is None, 30))

    def scan(self, path=None):
        self.page.scan(path or self.folder)
        self.finish()

    def choose(self, index=0):
        self.page.programs.current(index)
        self.page.programs.event_generate('<<ComboboxSelected>>')
        self.finish()

    def disabled(self, *widgets):
        return [widget.instate(['disabled']) for widget in widgets]

    @proves('PRG-01', 'PRG-04')
    def test_a_folder_lists_programs_and_reviews_the_chosen_one(self):
        self.write()
        self.write({'demo.urp': b'<URProgram lastSavedIn="5.24" installation="missing"/>', 'demo.script': b'movej(q)'},
                   'cell')
        self.write({'broken.urp': b'not XML', 'extra.script': b'sync()'})
        with patch(DIALOG + 'askdirectory', return_value=str(self.folder)):
            self.page.load_button.invoke()
        self.finish()
        self.assertEqual([label.replace('\\', '/') for label in self.page.programs['values']],
                         ['broken — broken.urp', 'demo — cell/demo.urp', 'demo — demo.urp'])
        self.assertIsNone(self.page.review)
        self.assertEqual(self.disabled(self.page.run_button, self.page.export_button), [True, True])
        self.choose(0)
        self.assertIn('failed', self.page.status.get())
        self.choose(1)
        self.assertEqual(self.page.review.counts, {'movej': 1})
        self.assertIn('Referenced installation not found', self.page.warning.get())
        self.assertIn('without installation settings', self.page.warning.get())
        self.choose(2)
        self.assertEqual((self.page.review.counts, self.page.warning.get()), ({'movel': 1}, ''))
        self.assertIn('health score', self.services.summaries['Program Checker'])

    @proves('PRG-01')
    def test_an_archive_and_two_files_are_other_ways_in(self):
        path = self.folder / 'full-backup.tar'
        with tarfile.open(path, 'w') as archive:
            for name, data in FILES.items():
                info = tarfile.TarInfo('/programs/' + name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        with patch(DIALOG + 'askopenfilename', return_value=str(path)):
            self.page.choose_archive()
        self.finish()
        self.choose()
        self.assertTrue(self.page.review.program.installation_source.endswith('/programs/default.installation'))
        self.write()
        (self.folder / 'demo.script').rename(self.folder / 'other.script')
        with patch(DIALOG + 'askopenfilenames', return_value=(str(self.folder / 'other.script'),
                                                              str(self.folder / 'demo.urp'))):
            self.page.choose_files()
        self.assertTrue(run_window(self.shell, lambda: self.page.review is not None))
        self.assertEqual(self.page.review.program.pair.script.name, 'other.script')

    @proves('PRG-07', 'PRG-09')
    def test_changed_options_or_sources_invalidate_the_shown_review(self):
        self.write()
        self.scan()
        self.choose()
        for change in (lambda: self.page.options.limits['tcp_velocity'].set('0.1'),
                       lambda: self.page.options.profile.set(OTHER),
                       self.page.options.reset):
            self.assertFalse(self.page.export_button.instate(['disabled']))
            change()
            self.assertIsNone(self.page.review)
            self.assertEqual((self.page.panel.tree.get_children(), self.disabled(self.page.export_button)),
                             ((), [True]))
            self.page.run_button.invoke()
            self.finish()
        self.assertEqual(self.page.options.profile.get(), AUTO)
        self.scan()
        self.assertEqual((self.page.review, self.page.panel.tree.get_children()), (None, ()))

    @proves('PRG-07')
    def test_own_limits_are_used_and_a_wrong_one_is_marked(self):
        self.write()
        self.scan()
        self.page.options.limits['tcp_velocity'].set('nan')
        self.choose()
        self.assertIsNone(self.page.review)
        self.assertIn('positive, finite', self.page.status.get())
        self.assertTrue(self.page.options.entries['tcp_velocity'].instate(['invalid']))
        self.assertTrue(self.page.options.winfo_manager(), 'the wrong field is shown')
        self.page.options.limits['tcp_velocity'].set('0.1')
        self.page.run_button.invoke()
        self.finish()
        self.assertTrue(any('Exceeds user-supplied specification ≤0.1 m/s' in found.detail
                            for found in self.page.review.findings))
        self.assertFalse(self.page.options.entries['tcp_velocity'].instate(['invalid']))

    @proves('PRG-09', 'PRG-10')
    def test_the_filter_changes_the_list_but_not_the_pdf(self):
        self.write()
        self.scan()
        self.choose()
        panel, review = self.page.panel, self.page.review
        self.assertEqual(len(panel.tree.get_children()), len(CATEGORIES))
        exported = []
        self.services.adapters.export_program_pdf = lambda shown, path, job: exported.append(shown) or path
        for wanted in (REVIEW, MANUAL):
            panel.filter.set(wanted)
            panel.apply_filter()
            listed = [panel.tree.item(item, 'values')[0] for check in panel.tree.get_children()
                      for item in panel.tree.get_children(check)]
            self.assertEqual(set(listed), {wanted})
            self.assertEqual(len(listed), sum(found.status == wanted for found in review.findings))
        panel.filter.set(ALL_CHECKS)
        panel.apply_filter()
        flagged = next(number for number, found in enumerate(review.findings) if found.status == REVIEW)
        panel.tree.see(f'finding{flagged}')
        panel.tree.selection_set(f'finding{flagged}')
        details = panel.details.text
        self.assertTrue(run_window(self.shell, lambda: 'Script line 1:\nmovel(p, a=3)' in details.get('1.0', 'end')))
        self.assertIn('universal-robots.com', details.get('1.0', 'end'))
        with patch(DIALOG + 'asksaveasfilename', return_value=str(self.folder / 'report.pdf')):
            self.page.export_button.invoke()
        self.finish()
        self.assertIs(exported[0], review)

    @proves('PRG-09')
    def test_a_real_pdf_is_saved(self):
        self.write()
        self.scan()
        self.choose()
        with patch(DIALOG + 'asksaveasfilename', return_value=str(self.folder / 'report.pdf')) as ask:
            self.page.export_button.invoke()
        self.assertEqual(ask.call_args.kwargs['initialfile'], 'demo_program_check.pdf')
        self.finish()
        self.assertIn('report saved', self.page.status.get())
        self.assertTrue((self.folder / 'report.pdf').read_bytes().startswith(b'%PDF'))

    @proves('PRG-02', 'CON-06')
    def test_offline_programs_are_pulled_with_typed_details_into_a_chosen_folder(self):
        self.page.source.set('Robot')
        self.page.change_source()
        with patch(DIALOG + 'askdirectory', return_value=str(self.folder)) as ask:
            self.page.load_button.invoke()
            ask.assert_not_called()
            self.assertIn('valid robot IP', self.page.status.get())
            self.page.connection.ip.set('192.0.2.5')
            self.page.connection.password.set(PASSWORD)
            self.page.load_button.invoke()
        self.assertEqual(self.disabled(self.page.source_choice, self.page.cancel_button), [True, False])
        self.assertTrue(run_window(self.shell, lambda: self.page.pairs and self.page.job is None))
        snapshot, = self.folder.iterdir()
        self.assertEqual(self.page.folder.get(), str(snapshot))
        self.choose()
        self.assertEqual(self.page.review.counts, {'movel': 1})

    @proves('CON-06', 'WRK-05')
    def test_a_connected_robot_is_pulled_into_the_project_without_asking(self):
        self.services.link.connect(make_settings('192.0.2.5', password=PASSWORD))
        with patch(DIALOG + 'askdirectory') as ask:
            self.page.load_button.invoke()
        ask.assert_not_called()
        self.assertTrue(run_window(self.shell, lambda: self.page.pairs and self.page.job is None))
        self.assertEqual(Path(self.page.folder.get()).parent,
                         (self.services.workspace.path('programs') / '192.0.2.5').resolve())

    @proves('PRG-02', 'NFR-06')
    def test_a_failed_or_cancelled_pull_leaves_the_page_usable(self):
        self.services.link.connect(make_settings('192.0.2.5', password=PASSWORD))
        self.services.robot_files.refuse = OSError(f'login {PASSWORD} rejected')
        self.page.load_button.invoke()
        self.finish()
        self.assertEqual(self.page.status.get(), 'Robot download failed: login [redacted] rejected')
        self.services.robot_files.refuse = None
        self.remote.before_download = lambda path: time.sleep(.1)
        self.page.load_button.invoke()
        self.page.cancel_button.invoke()
        self.finish()
        self.assertEqual(self.page.status.get(), 'Robot download cancelled.')
        self.assertEqual(self.disabled(self.page.load_button, self.page.cancel_button), [False, True])
        self.assertEqual(list(self.services.workspace.robot_path('programs', '192.0.2.5').iterdir()), [])

    @proves('CON-10')
    def test_a_new_robot_becomes_the_source_once(self):
        link, page = self.services.link, self.page
        self.assertEqual(page.source.get(), 'Local folder')
        link.connect(make_settings('192.0.2.5'))
        self.assertEqual((page.source.get(), page.load_button.cget('text')), ('Robot', 'Pull programs…'))
        page.source.set('Local folder')
        page.source_choice.event_generate('<<ComboboxSelected>>')
        link.changed.emit()
        link.disconnect()
        link.reconnect()
        self.assertEqual((page.source.get(), page.load_button.cget('text')), ('Local folder', 'Choose folder…'))
        link.disconnect()
        link.connect(make_settings('192.0.2.6'))
        self.assertEqual(page.source.get(), 'Robot')
        page.source.set('Local folder')
        page.change_source()
        self.write()
        self.scan()
        link.disconnect()
        link.connect(make_settings('192.0.2.7'))
        self.assertEqual((page.source.get(), len(page.pairs)), ('Local folder', 1),
                         'loaded programs are never discarded')

    @proves('NFR-11')
    def test_everything_stays_reachable_at_the_minimum_window_size(self):
        self.write()
        self.scan()
        self.choose()
        self.page.source.set('Robot')
        self.page.connection.grid()
        self.shell.root.geometry('1120x740')
        page, controls = self.page, (self.page.export_button, self.page.advanced_button, self.page.cancel_button,
                                     self.page.run_button, self.page.programs)
        self.assert_visible(*controls, page.panel.tree, page.panel.details)
        page.advanced_button.invoke()
        self.assert_visible(*controls, *page.options.entries.values(), *page.options.actions.winfo_children())
        page.run_button.invoke()
        self.assertTrue(run_window(self.shell, lambda: page.review is not None))
        self.assert_visible(*controls, page.panel.tree, page.panel.details)
        self.assertGreater(page.panel.winfo_height(), 200)

    def assert_visible(self, *widgets):
        root = self.shell.root
        self.assertTrue(run_window(self.shell, lambda: (root.winfo_width(), root.winfo_height()) == (1120, 740)))
        root.update()
        right = self.page.winfo_rootx() + self.page.winfo_width()
        bottom = self.page.winfo_rooty() + self.page.winfo_height()
        for widget in widgets:
            with self.subTest(str(widget)):
                self.assertTrue(widget.winfo_viewable())
                self.assertGreater(widget.winfo_height(), 20)
                self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), right)
                self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom)
