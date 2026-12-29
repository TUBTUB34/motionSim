from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.domain.checklist import RECORD_NOTICE
from tests.rebuild.fakes import needs_window, open_shell
from tests.spec import proves

FILES = 'armchair.desktop.pages.checklist.filedialog'
ASK = 'armchair.desktop.pages.checklist.dialogs.askyesno'


@needs_window
class ChecklistPageTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'review.json'
        self.shell = self.enterContext(open_shell())
        self.page = self.shell.show('checklist')
        self.shell.root.update()

    def draft(self):
        self.page.metadata['project'].set('Application 1')
        self.page.state.set('Action needed')
        self.page.notes.insert('1.0', 'Owner: Alex\nReview the bracket.')

    def save(self, path=None):
        with patch(f'{FILES}.asksaveasfilename', return_value=str(path or self.path)):
            return self.page.save()

    def open(self, path, answer=None):
        with patch(f'{FILES}.askopenfilename', return_value=str(path)), patch(ASK, return_value=answer) as ask:
            self.page.open()
        return ask

    @proves('CHK-01')
    def test_a_new_review_lists_fourteen_open_topics(self):
        rows = [self.page.table.item(key, 'values') for key in self.page.table.get_children()]
        self.assertEqual((len(rows), {status for _title, status in rows}), (14, {'Not reviewed'}))
        page = self.page.table.master.master.master
        shown = [child.cget('text') for child in page.winfo_children() if 'text' in child.keys()]
        self.assertIn(RECORD_NOTICE, shown)
        self.assertIn('Sources: ', self.page.sources.cget('text'))
        self.assertFalse(self.page.dirty)

    @proves('CHK-02', 'WRK-06')
    def test_the_draft_survives_selection_filters_and_page_changes(self):
        self.draft()
        self.page.table.selection_set('electrical')
        self.shell.root.update()
        self.assertEqual(self.page.notes.get('1.0', 'end-1c'), '')
        self.page.filter.set('Open actions')
        self.page._populate()
        self.assertEqual(self.page.table.get_children(), ('mounting',))
        self.assertEqual(self.page.notes.get('1.0', 'end-1c'), 'Owner: Alex\nReview the bracket.')
        self.page.state.set('Recorded')
        self.page._populate()
        self.assertEqual((self.page.table.get_children(), str(self.page.state_choice.cget('state'))), ((), 'disabled'))
        self.shell.show('home')
        self.assertIs(self.shell.show('checklist'), self.page)
        self.assertEqual(self.page.record['items']['mounting'],
                         {'status': 'Recorded', 'note': 'Owner: Alex\nReview the bracket.'})
        self.assertIn('1 recorded', self.page.counts.cget('text'))
        self.assertIn('Unsaved changes', self.page.status.get())

    @proves('CHK-03')
    def test_a_saved_review_opens_the_same(self):
        self.draft()
        self.assertTrue(self.save())
        self.assertFalse(self.page.dirty)
        self.page.new()
        self.assertEqual((self.page.metadata['project'].get(), self.page.notes.get('1.0', 'end-1c')), ('', ''))
        self.open(self.path).assert_not_called()
        self.assertEqual((self.page.metadata['project'].get(), self.page.state.get(),
                          self.page.notes.get('1.0', 'end-1c')),
                         ('Application 1', 'Action needed', 'Owner: Alex\nReview the bracket.'))
        self.assertEqual(self.page.status.get(), f'{self.path} · Saved')

    @proves('CHK-03')
    def test_an_unusable_file_or_a_failed_save_keeps_the_draft(self):
        self.draft()
        self.path.write_text('{"version": 99}')
        self.open(self.path).assert_not_called()
        self.assertIn('Could not open checklist', self.page.error.get())
        self.assertFalse(self.save(self.path.parent / 'missing' / 'review.json'))
        self.assertIn('Could not save checklist', self.page.error.get())
        self.assertEqual((self.page.metadata['project'].get(), self.page.dirty, self.page.path),
                         ('Application 1', True, None))
        self.assertFalse((self.path.parent / 'missing').exists())

    @proves('CHK-04')
    def test_an_export_is_not_a_save(self):
        self.draft()
        table = self.path.with_suffix('.csv')
        with patch(f'{FILES}.asksaveasfilename', return_value=str(table)):
            self.page.export()
        self.assertIn('Review the bracket.', table.read_text(encoding='utf-8-sig'))
        self.assertTrue(self.page.dirty)
        self.assertIn('unsaved changes', self.page.status.get())

    @proves('CHK-05', 'WRK-11')
    def test_unsaved_edits_are_asked_about_before_they_are_lost(self):
        self.save()
        self.assertIsNone(self.page.unsaved())
        self.draft()
        self.assertIn('unsaved', self.page.unsaved())
        with patch(ASK, return_value=False) as ask:
            self.page.new()
        self.assertEqual(ask.call_args.kwargs['default'], 'no')
        self.open(self.path, answer=False).assert_called_once()
        self.assertEqual(self.page.metadata['project'].get(), 'Application 1')
        with patch('armchair.desktop.shell.dialogs.askyesno', return_value=False) as ask:
            self.shell.close()
        self.assertIn('checklist', ask.call_args.args[1])
        self.assertFalse(self.shell.closing)
        self.open(self.path, answer=True)
        self.assertEqual(self.page.metadata['project'].get(), '')

    @proves('NFR-11')
    def test_saving_and_the_notes_stay_reachable_in_the_minimum_window(self):
        self.shell.root.geometry('1120x740')
        self.shell.root.update()
        button = self.page.save_button
        self.assertLess(button.winfo_rooty() + button.winfo_height(),
                        self.shell.root.winfo_rooty() + self.shell.root.winfo_height())
        self.assertGreater(self.page.notes.winfo_rootx(), self.page.table.winfo_rootx())
        self.assertLess(self.page.notes.winfo_rooty(), button.winfo_rooty())
