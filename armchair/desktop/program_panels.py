"""Parts of the Program check page: the review with its evidence, and the optional settings."""
import tkinter as tk
from tkinter import ttk

from armchair.desktop.kit.widgets import TextPanel
from armchair.domain.program_checks import MANUAL, REFERENCES, REVIEW
from armchair.domain.program_review import AUTO, LIMITS, PROFILES, validate_limits

ALL_CHECKS = 'All checks'
COLUMNS = (('#0', 'Check / source', 265, 245), ('status', 'Result', 180, 165), ('line', 'Line', 50, 45),
           ('summary', 'Finding', 460, 200))
LIST_SHARE = .57


class ReviewPanel(ttk.Panedwindow):
    """Every check of a review with its findings, and the evidence of the selected one."""

    def __init__(self, parent):
        super().__init__(parent, orient='vertical')
        self.review = None
        self._size = None
        self.add(self._build_list(), weight=3)
        self.add(self._build_details(), weight=2)
        self.bind('<Configure>', self._share_height)

    def _build_list(self):
        frame = ttk.Frame(self)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        bar = ttk.Frame(frame)
        bar.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        ttk.Label(bar, text='Show checks').pack(side='left', padx=(0, 8))
        self.filter = tk.StringVar(value=ALL_CHECKS)
        choice = ttk.Combobox(bar, textvariable=self.filter, state='readonly', values=(ALL_CHECKS, REVIEW, MANUAL),
                              width=22)
        choice.pack(side='left')
        choice.bind('<<ComboboxSelected>>', lambda _event: self.apply_filter())
        ttk.Label(bar, text='PDF includes every check', style='Muted.TLabel').pack(side='right')
        self.tree = ttk.Treeview(frame, columns=[name for name, *_ in COLUMNS[1:]], show='tree headings', height=10)
        for name, title, width, minimum in COLUMNS:
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, minwidth=minimum, stretch=name == 'summary')
        self.tree.grid(row=1, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(frame, command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', lambda _event: self._show_selected())
        return frame

    def _build_details(self):
        frame = ttk.Frame(self)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        title = ttk.Label(frame, text='EVIDENCE & UR REFERENCE', style='Section.TLabel', padding=(0, 10))
        title.grid(row=0, column=0, sticky='w')
        self.details = TextPanel(frame, height=9, relief='flat')
        self.details.grid(row=1, column=0, sticky='nsew')
        return frame

    def _share_height(self, event):
        # Only when the window size changed: afterwards the user may drag the divider.
        if (event.width, event.height) != self._size and event.height > 100:
            self._size = (event.width, event.height)
            self.sashpos(0, int(event.height * LIST_SHARE))

    def show(self, review, text):
        """List ``review``, or nothing for None, with ``text`` in the details."""
        self.review = review
        self._list_checks()
        self.details.set(text)

    def apply_filter(self):
        self._list_checks()
        if self.review is not None:
            self.details.set(f'{len(self.tree.get_children())} matching checks. Select a check or source finding to '
                             f'read its evidence.\n\n'
                             'Export always includes the complete report, regardless of this filter.')

    def _list_checks(self):
        self.tree.delete(*self.tree.get_children())
        wanted = self.filter.get()
        for index, (category, status) in enumerate(self.review.checklist if self.review else ()):
            found = [(number, finding) for number, finding in enumerate(self.review.findings)
                     if finding.category == category and wanted in (ALL_CHECKS, finding.status)]
            if wanted not in (ALL_CHECKS, status) and not found:
                continue
            self.tree.insert('', 'end', iid=f'check{index}', text=category, values=(status, '', ''),
                             open=wanted != ALL_CHECKS)
            for number, finding in found:
                self.tree.insert(f'check{index}', 'end', iid=f'finding{number}', text='Source evidence',
                                 values=(finding.status, finding.line or '—', finding.detail))

    def _show_selected(self):
        selected = self.tree.selection()
        if not selected:
            return
        if selected[0].startswith('finding'):
            finding = self.review.findings[int(selected[0].removeprefix('finding'))]
            title, url = REFERENCES[finding.reference]
            source = f'Script line {finding.line}:\n{finding.evidence}\n\n' if finding.line else ''
            self.details.set(f'{finding.category} — {finding.status}\n\n{finding.detail}\n\n{source}{title}\n{url}')
        else:
            category, status = self.review.checklist[int(selected[0].removeprefix('check'))]
            count = sum(finding.category == category for finding in self.review.findings)
            self.details.set(f'{category} — {status}\n\nExpand this check to see {count} source finding(s), including '
                             'line numbers and the applicable UR reference.')


class OptionsPanel(ttk.LabelFrame):
    """The robot family and the user's own limits. ``changed()`` runs whenever one of them is edited."""

    def __init__(self, parent, changed):
        super().__init__(parent, text='Optional overrides and alternate sources', padding=10)
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text='UR guidance').grid(row=0, column=0, padx=(0, 10))
        self.profile = tk.StringVar(value=AUTO)
        self._profiles = ttk.Combobox(self, textvariable=self.profile, state='readonly', values=PROFILES)
        self._profiles.grid(row=0, column=1, sticky='ew')
        limits = ttk.Frame(self)
        limits.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.limits, self.entries = {}, {}
        for index, (name, title) in enumerate(LIMITS.items()):
            row, column = divmod(index, 2)
            self.limits[name] = tk.StringVar()
            ttk.Label(limits, text=title).grid(row=row, column=column * 2, sticky='w', padx=(0, 8), pady=3)
            self.entries[name] = ttk.Entry(limits, textvariable=self.limits[name], width=12)
            self.entries[name].grid(row=row, column=column * 2 + 1, sticky='ew', padx=(0, 18), pady=3)
            limits.columnconfigure(column * 2 + 1, weight=1)
        ttk.Label(limits, text='Optional specifications · Blank velocity: unassessed. Blank acceleration: selected UR '
                               'guidance.',
                  style='Muted.TLabel').grid(row=2, column=0, columnspan=4, sticky='w', pady=(4, 0))
        self.actions = ttk.Frame(self)  # the page adds its alternate sources here
        self.actions.grid(row=2, column=0, columnspan=2, sticky='w', pady=(8, 0))
        for variable in (self.profile, *self.limits.values()):
            variable.trace_add('write', lambda *_: changed())

    def reset(self):
        self.profile.set(AUTO)
        for variable in self.limits.values():
            variable.set('')

    def set_enabled(self, enabled):
        self._profiles.configure(state='readonly' if enabled else 'disabled')
        for entry in self.entries.values():
            entry.configure(state='normal' if enabled else 'disabled')

    def read(self):
        """(profile, limits). A value that is not a positive number is marked, and raises ValueError."""
        limits = {}
        for name, entry in self.entries.items():
            entry.state(['!invalid'])
            text = self.limits[name].get().strip()
            if not text:
                continue
            try:
                limits.update(validate_limits({name: float(text)}))
            except ValueError:
                entry.state(['invalid'])
                entry.focus_set()
                raise ValueError('Enter a positive, finite specification in the labeled units, or leave the field '
                                 'blank.') from None
        return self.profile.get(), limits
