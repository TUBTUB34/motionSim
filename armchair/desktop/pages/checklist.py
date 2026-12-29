"""An operator's commissioning and inspection notes, kept in one file per robot or application."""
from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
import webbrowser

from armchair.desktop.kit import dialogs, theme
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import ScrollableFrame, style_text, style_tree
from armchair.domain.checklist import (DEPLOYMENT_CHECKS, METADATA_FIELDS, RECORD_NOTICE, STATES, new_record,
                                       review_summary, today_utc)

CHECKS = {check.key: check for check in DEPLOYMENT_CHECKS}
FIELD_LABELS = dict(zip(METADATA_FIELDS, ('Project / application', 'Robot model / serial', 'Reviewed by',
                                          'Review date (YYYY-MM-DD)', 'Next review (YYYY-MM-DD)')))
FILTERS = {'All items': None, 'Open actions': 'Action needed', 'Not reviewed': 'Not reviewed'}
JSON_FILES = ('UR review checklist', '*.json')


class ChecklistPage(Page):
    title = 'Checklist'
    help_topic = 'Commissioning & inspection'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.record, self.saved_record = new_record(), new_record()
        self.path = None
        self.selected = None     # key of the topic shown beside the table
        self._loading = False    # fields are being filled from the record, not edited
        self.metadata = {key: tk.StringVar() for key in METADATA_FIELDS}
        self.state = tk.StringVar(value=STATES[0])
        self.error = tk.StringVar()
        self.heading().pack(fill='x')
        self._build_footer()
        scroll = ScrollableFrame(self, padding=(18, 12, 18, 16))
        scroll.pack(fill='both', expand=True)
        body = scroll.content
        introduction = ttk.Label(body, style='Muted.TLabel', text='Keep one review file per robot or application. '
                                 'Record evidence and follow up on open actions.')
        introduction.pack(fill='x', pady=(0, 10))
        self._build_metadata(body)
        self._build_filter(body)
        review = ttk.Frame(body)
        review.pack(fill='both', expand=True)
        review.columnconfigure(0, weight=4, minsize=310)
        review.columnconfigure(1, weight=5, minsize=380)
        self._build_table(review)
        self._build_detail(review)
        notice = ttk.Label(body, text=RECORD_NOTICE, style='Muted.TLabel', justify='left')
        notice.pack(fill='x', pady=(12, 0))
        body.bind('<Configure>', lambda event: [label.configure(wraplength=max(250, event.width - 32))
                                                for label in (introduction, notice)])
        for variable in (*self.metadata.values(), self.state):
            variable.trace_add('write', self._edited)
        self._populate()
        self._edited()

    # Building ------------------------------------------------------------------------
    def _build_footer(self):
        footer = ttk.Frame(self, padding=(18, 10), style='Toolbar.TFrame')
        footer.pack(side='bottom', fill='x')
        actions = ttk.Frame(footer, style='Toolbar.TFrame')
        actions.pack(fill='x')
        ttk.Button(actions, text='New', command=self.new).pack(side='left')
        ttk.Button(actions, text='Open…', command=self.open).pack(side='left', padx=(6, 0))
        ttk.Button(actions, text='Save as…', command=self.save_as).pack(side='right')
        self.save_button = ttk.Button(actions, text='Save checklist', style='Accent.TButton', command=self.save)
        self.save_button.pack(side='right', padx=6)
        ttk.Button(actions, text='Export CSV…', command=self.export).pack(side='right')
        ttk.Label(footer, textvariable=self.status, style='Muted.Panel.TLabel', wraplength=850).pack(anchor='w',
                                                                                                     pady=(7, 0))
        error = ttk.Label(footer, textvariable=self.error, style='Error.TLabel', background=theme.PANEL, wraplength=850)
        self.error.trace_add('write', lambda *_: error.pack(anchor='w', pady=(4, 0)) if self.error.get()
                             else error.pack_forget())

    def _build_metadata(self, body):
        fields = ttk.Frame(body)
        fields.pack(fill='x', pady=(0, 10))
        for index, (key, label) in enumerate(FIELD_LABELS.items()):
            row, column = divmod(index, 3)
            fields.columnconfigure(column, weight=1, uniform='metadata')
            cell = ttk.Frame(fields)
            cell.grid(row=row, column=column, sticky='ew', padx=(0, 12), pady=(0, 8))
            ttk.Label(cell, text=label, style='Muted.TLabel').pack(anchor='w', pady=(0, 4))
            ttk.Entry(cell, textvariable=self.metadata[key], width=20).pack(fill='x')
        ttk.Button(fields, text='Use today (UTC)', command=lambda: self.metadata['review_date'].set(today_utc())).grid(
            row=1, column=2, sticky='w', pady=(10, 0))

    def _build_filter(self, body):
        self.counts = ttk.Label(body, style='Section.TLabel')
        self.counts.pack(anchor='w', pady=(0, 8))
        row = ttk.Frame(body)
        row.pack(fill='x', pady=(0, 8))
        ttk.Label(row, text='Show').pack(side='left', padx=(0, 8))
        self.filter = ttk.Combobox(row, state='readonly', width=22, values=tuple(FILTERS))
        self.filter.set('All items')
        self.filter.pack(side='left')
        self.filter.bind('<<ComboboxSelected>>', lambda _event: self._populate())
        ttk.Label(row, text='Select an item to add notes.', style='Muted.TLabel').pack(side='left', padx=12)

    def _build_table(self, review):
        frame = ttk.Frame(review)
        frame.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        self.table = style_tree(ttk.Treeview(frame, columns=('title', 'status'), show='headings', height=12,
                                             selectmode='browse'))
        for column, title, width, minimum in (('title', 'Review item', 220, 170), ('status', 'Your review', 140, 120)):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=minimum, stretch=True)
        self.table.pack(side='left', fill='both', expand=True)
        bar = ttk.Scrollbar(frame, orient='vertical', command=self.table.yview)
        bar.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=bar.set)
        self.table.bind('<<TreeviewSelect>>', self._select)

    def _build_detail(self, review):
        detail = ttk.Frame(review, padding=12, style='Card.TFrame')
        detail.grid(row=0, column=1, sticky='nsew')
        self.group, self.topic, self.guidance = (ttk.Label(detail, style=f'{style}Panel.TLabel', justify='left')
                                                 for style in ('Section.', 'Title.', ''))
        self.group.pack(anchor='w', pady=(0, 5))
        self.topic.pack(anchor='w')
        self.guidance.pack(fill='x', pady=(8, 10))
        row = ttk.Frame(detail, style='Panel.TFrame')
        row.pack(fill='x')
        ttk.Label(row, text='Your review', style='Panel.TLabel').pack(side='left', padx=(0, 10))
        self.state_choice = ttk.Combobox(row, textvariable=self.state, values=STATES, state='readonly', width=20)
        self.state_choice.pack(side='left')
        ttk.Label(detail, text='Evidence, action owner and follow-up\n(no passwords)', style='Muted.Panel.TLabel').pack(
            anchor='w', pady=(10, 5))
        self.notes = style_text(tk.Text(detail, width=32, height=5, wrap='word', undo=True, font=theme.font(10)))
        self.notes.pack(fill='x')
        self.notes.bind('<<Modified>>', self._notes_edited)
        self.sources = ttk.Label(detail, style='Muted.Panel.TLabel')
        self.sources.pack(anchor='w', pady=(8, 4))
        self.reference_button = ttk.Button(detail, text='Open UR reference',
                                           command=lambda: webbrowser.open(CHECKS[self.selected].url))
        self.reference_button.pack(anchor='w')
        detail.bind('<Configure>', lambda event: [label.configure(wraplength=max(200, event.width - 28))
                                                  for label in (self.topic, self.guidance, self.sources)])

    # Editing -------------------------------------------------------------------------
    @property
    def dirty(self):
        self._sync()
        return self.record != self.saved_record

    def _sync(self):
        """Copy the fields into the record. Tk announces typing late, so this runs before anything reads it."""
        if self._loading:
            return
        self.record['metadata'] = {key: variable.get() for key, variable in self.metadata.items()}
        if self.selected:
            self.record['items'][self.selected] = {'status': self.state.get(), 'note': self.notes.get('1.0', 'end-1c')}

    def _edited(self, *_):
        if self._loading:
            return
        self._sync()
        if self.selected:
            self.table.set(self.selected, 'status', self.state.get())
        self.counts.configure(text=review_summary(self.record))
        state = 'Unsaved changes' if self.dirty else 'Saved' if self.path else 'Save a file to keep this review'
        self.status.set(f'{self.path or "New checklist"} · {state}')
        self.summary(f'{self.path.name if self.path else "New checklist"} · {review_summary(self.record)}')

    def _notes_edited(self, _event=None):
        if self.notes.edit_modified():
            self.notes.edit_modified(False)
            self._edited()

    def _populate(self):
        """List the topics that pass the filter, keeping the selection when it is still listed."""
        self._sync()
        wanted, previous = FILTERS[self.filter.get()], self.selected
        self.selected = None
        self.table.delete(*self.table.get_children())
        for index, check in enumerate(DEPLOYMENT_CHECKS):
            status = self.record['items'][check.key]['status']
            if wanted in (None, status):
                self.table.insert('', 'end', iid=check.key, values=(check.title, status),
                                  tags=('odd' if index % 2 else 'even',))
        rows = self.table.get_children()
        chosen = previous if previous in rows else rows[0] if rows else None
        if chosen:
            self.table.selection_set(chosen)
            self.table.see(chosen)
        self._show_topic(chosen)

    def _select(self, _event=None):
        chosen = self.table.selection()
        if chosen and chosen[0] != self.selected:
            self._sync()
            self._show_topic(chosen[0])

    def _show_topic(self, key):
        self._loading = True
        self.selected = key
        self.notes.configure(state='normal')
        self.notes.delete('1.0', 'end')
        if key:
            check, entry = CHECKS[key], self.record['items'][key]
            texts = check.group, check.title, check.guidance, 'Sources: ' + '; '.join(check.sources)
            self.state.set(entry['status'])
            self.notes.insert('1.0', entry['note'])
        else:
            texts = 'Review items', 'No items match this filter', 'Choose All items to continue your review.', ''
            self.state.set(STATES[0])
        for label, text in zip((self.group, self.topic, self.guidance, self.sources), texts):
            label.configure(text=text)
        self.notes.edit_modified(False)
        self.notes.edit_reset()
        self.notes.configure(state='normal' if key else 'disabled')
        self.state_choice.configure(state='readonly' if key else 'disabled')
        self.reference_button.configure(state='normal' if key else 'disabled')
        self._loading = False

    # Files ---------------------------------------------------------------------------
    def unsaved(self):
        return 'The checklist has unsaved changes. Close without saving them?' if self.dirty else None

    def _may_discard(self):
        return not self.dirty or dialogs.askyesno('Unsaved checklist',
                                                  'Discard unsaved checklist changes? Choose No to return '
                                                  'and save your review.', parent=self, default='no')

    def _replace(self, record, path=None):
        self._loading = True
        self.record, self.saved_record = record, deepcopy(record)
        self.path = path
        self.selected = None
        for key, variable in self.metadata.items():
            variable.set(record['metadata'][key])
        self.filter.set('All items')
        self._populate()
        self._edited()
        self.error.set('')

    def new(self):
        if self._may_discard():
            self._replace(new_record())

    def open(self):
        path = filedialog.askopenfilename(parent=self, title='Open checklist',
                                          filetypes=(JSON_FILES, ('All files', '*.*')),
                                          initialdir=self.services.workspace.dialog_start('checklists'))
        record = self._file_action('open', lambda: self.services.adapters.load_checklist(path)) if path else None
        if record and self._may_discard():
            self._replace(record, Path(path))

    def save(self):
        return self._save(self.path) if self.path else self.save_as()

    def save_as(self):
        path = filedialog.asksaveasfilename(
            parent=self, title='Save checklist', defaultextension='.json', filetypes=(JSON_FILES,),
            initialfile=self.path.name if self.path else 'robot-review.json',
            initialdir=(str(self.path.parent) if self.path
                        else self.services.workspace.dialog_start('checklists', saving=True)))
        return self._save(Path(path)) if path else False

    def _save(self, path):
        def write():
            self.services.workspace.prepare(path.parent)
            self.services.adapters.save_checklist(path, self.record)
            return True
        if not self._file_action('save', write):
            return False
        self.path, self.saved_record = path, deepcopy(self.record)
        self._edited()
        return True

    def export(self):
        path = filedialog.asksaveasfilename(parent=self, title='Export review checklist', defaultextension='.csv',
                                            initialfile='robot-review.csv', filetypes=(('CSV spreadsheet', '*.csv'),),
                                            initialdir=self.services.workspace.dialog_start('reports', saving=True))

        def write():
            self.services.workspace.prepare(Path(path).parent)
            self.services.adapters.export_checklist_csv(path, self.record)
            return True
        if path and self._file_action('export', write):
            self.status.set(f'Exported {path}' + (' · Checklist has unsaved changes' if self.dirty else ''))

    def _file_action(self, verb, action):
        """The result of ``action``, or None after showing why the file could not be used. The draft is not touched."""
        self._sync()
        try:
            result = action()
        except (OSError, ValueError) as error:
            self.error.set(f'Could not {verb} checklist: {error}')
            return None
        self.error.set('')
        return result
