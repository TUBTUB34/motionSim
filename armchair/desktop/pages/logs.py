"""Robot log analysis: fetch or open a log, filter its incidents, and export them."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.jobs import Refused
from armchair.application.logs import READING, fetch_logs, saved_logs
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH
from armchair.application.robot_pull import RobotPaths
from armchair.desktop.charts.logs import KINDS, IncidentChart
from armchair.desktop.kit import dialogs
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.table import DataTable
from armchair.desktop.kit.theme import ScrollableFrame, status_color
from armchair.desktop.kit.widgets import JobProgress, RobotLine, observe
from armchair.domain.log_charts import ALL_CODES, ALL_INCIDENTS, ALL_SOURCES, chart_series, select_events
from armchair.domain.log_events import CATEGORIES
from armchair.domain.robots import JOINTS

MAX_ROWS = 500
EXPORT_FIELDS = ('time', 'joint', 'code', 'category', 'description', 'message')


class LogsPage(Page):
    title = 'Logs'
    help_topic = 'Logs & graphs'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.data = None
        self._saved = {}         # label -> paths of the logs in the project
        self.selected = []       # incidents that pass the filters, newest first
        self._wrapped = []       # labels that follow the width of the page
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        self.heading().grid(row=0, column=0, columnspan=2, sticky='ew')
        self._build_sidebar()
        body = ttk.Frame(self, padding=(0, 12, 12, 10))
        body.grid(row=1, column=1, sticky='nsew')
        self.totals = self._wrapping_label(body, 'Title.TLabel', 'No log loaded')
        self.totals.pack(anchor='w')
        self.coverage = self._wrapping_label(body, 'Muted.TLabel', 'Your charts will appear here after loading a log.')
        self.coverage.pack(anchor='w', pady=(5, 14))
        self._build_filters(body)
        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill='both', expand=True)
        self._build_trends(self._tab('Incident trends', 8))
        self._build_details(self._tab('Incident details', 8))
        self._build_joints(self._tab('Joint overview', 12))
        self._build_status()
        self.bind('<Configure>', self._resize)
        self.status.set('Ready · Fetch a robot log or open a local file')
        self.summary('No log loaded')
        self.chart.show_text('Fetch or open a robot log to begin')
        observe(self, services.archives.changed, self.list_saved)
        self.list_saved()

    # Building ------------------------------------------------------------------------
    def _build_sidebar(self):
        # It scrolls when a small window or large text leaves too little height.
        scroll = ScrollableFrame(self, style='Panel.TFrame', padding=(16, 10))
        scroll.grid(row=1, column=0, sticky='ns', padx=(12, 14), pady=12)
        side = scroll.content
        side.bind('<Configure>', lambda _event: scroll.canvas.configure(width=side.winfo_reqwidth()), add='+')
        ttk.Label(side, text='SAVED IN THIS PROJECT', style='Section.Panel.TLabel').pack(anchor='w', pady=(0, 4))
        self.saved = ttk.Combobox(side, state='readonly', width=29)
        self.saved.pack(fill='x', pady=(0, 14))
        self.saved.bind('<<ComboboxSelected>>', lambda _event: self.open_saved())
        ttk.Label(side, text='FROM THE ROBOT', style='Section.Panel.TLabel').pack(anchor='w', pady=(0, 4))
        self.robot = RobotLine(side, self.services, stacked=True)
        self.robot.pack(fill='x')
        self.remote_path = tk.StringVar(value=LOG_PATH)
        ttk.Label(side, text='Remote log file', style='Panel.TLabel').pack(anchor='w', pady=(3, 2))
        ttk.Entry(side, textvariable=self.remote_path, width=29).pack(fill='x')
        ttk.Label(side, text='Includes matching .bak history.\nKept in the robot’s backup file.',
                  style='Muted.Panel.TLabel').pack(anchor='w', pady=6)
        self.fetch_button = ttk.Button(side, text='Fetch newest log', style='Accent.TButton', command=self.fetch)
        self.fetch_button.pack(fill='x', pady=(4, 6))
        self.open_button = ttk.Button(side, text='Open local log…', command=self.open_file)
        self.open_button.pack(fill='x')
        activity = ttk.Frame(side, style='Panel.TFrame')
        activity.pack(fill='x', pady=6)
        self.cancel_button = ttk.Button(activity, text='Cancel', command=self.cancel, state='disabled')
        self.cancel_button.pack(side='right')
        self.progress = JobProgress(activity, length=80)
        self.progress.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.export_button = ttk.Button(side, text='Save filtered incidents…', command=self.export, state='disabled')
        self.export_button.pack(fill='x')

    def _build_filters(self, body):
        self.joint, self.category = tk.StringVar(value=ALL_SOURCES), tk.StringVar(value=ALL_INCIDENTS)
        self.code, self.start_date, self.end_date = tk.StringVar(value=ALL_CODES), tk.StringVar(), tk.StringVar()
        row = ttk.Frame(body)
        row.pack(fill='x')
        for column, (label, variable, values) in enumerate((
                ('Joint / controller', self.joint, (ALL_SOURCES, *JOINTS, 'Controller')),
                ('Incident type', self.category, (ALL_INCIDENTS, *CATEGORIES)), ('Code', self.code, (ALL_CODES,)))):
            row.columnconfigure(column, weight=1)
            ttk.Label(row, text=label).grid(row=0, column=column, sticky='w')
            # The last one is the code filter, whose choices come from the loaded log.
            self.codes = self._choice(row, variable, values, 18)
            self.codes.grid(row=1, column=column, sticky='ew', padx=(0, 8), pady=(4, 10))
        dates = ttk.Frame(body)
        dates.pack(fill='x', pady=(0, 12))
        for label, variable in (('From', self.start_date), ('To', self.end_date)):
            ttk.Label(dates, text=label).pack(side='left', padx=(0, 6))
            entry = ttk.Entry(dates, textvariable=variable, width=12)
            entry.pack(side='left', padx=(0, 10))
            entry.bind('<Return>', self.refresh)
        ttk.Button(dates, text='Apply dates', command=self.refresh).pack(side='left')
        ttk.Button(dates, text='Reset filters', command=self.reset).pack(side='right')

    def _build_trends(self, tab):
        self.period, self.kind = tk.StringVar(value='Day'), tk.StringVar(value=KINDS[0])
        self.split_codes, self.aggregate = tk.BooleanVar(), tk.BooleanVar()
        options = ttk.Frame(tab)
        options.pack(fill='x')
        for variable, values in ((self.period, ('Day', 'Week', 'Month')), (self.kind, KINDS)):
            self._choice(options, variable, values, 9).pack(side='left', padx=(0, 8))
        for text, variable in (('Separate codes', self.split_codes), ('Aggregate', self.aggregate)):
            ttk.Checkbutton(options, text=text, variable=variable, command=self.refresh).pack(side='left', padx=(0, 8))
        self.chart = IncidentChart(tab)
        self.chart.pack(fill='both', expand=True)

    def _build_details(self, tab):
        self.message = self._wrapping_label(tab, 'TLabel', 'Select an incident to read its full message. '
                                            f'Showing up to {MAX_ROWS} latest matches.')
        self.message.pack(side='bottom', fill='x', pady=8)
        self.incidents = DataTable(tab, {'Time': 175, 'Joint': 75, 'Code': 80, 'Type': 110, 'Message': 310})
        self.incidents.pack(fill='both', expand=True)
        self.incidents.tree.bind('<<TreeviewSelect>>', self._show_message)

    def _build_joints(self, tab):
        ttk.Label(tab, text='Full-log evidence · Independent of chart filters', style='Section.TLabel').pack(anchor='w')
        self._wrapping_label(tab, 'Muted.TLabel', 'Signals warrant investigation; they do not predict joint failure. '
                             'Counts are not normalized by operating hours.').pack(anchor='w', pady=8)
        self.payload_context = self._wrapping_label(tab, 'TLabel')
        self.payload_context.pack(side='bottom', anchor='w', pady=10)
        self.joints = DataTable(tab,
                                {'Joint': 90, 'Assessment': 220, 'Incidents': 75, 'Health': 65, 'Peak stops / 8h': 130})
        self.joints.pack(fill='both', expand=True)

    def _build_status(self):
        bar = ttk.Frame(self, style='Panel.TFrame')
        bar.grid(row=2, column=0, columnspan=2, sticky='ew')
        bar.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(bar, textvariable=self.status, padding=(18, 10), style='Muted.Panel.TLabel',
                                      wraplength=1100)
        self.status_label.grid(row=0, column=0, sticky='ew')
        ttk.Button(bar, text='Status details…', command=lambda: dialogs.showinfo(
            'Transfer status', self.status.get(), parent=self)).grid(row=0, column=1, padx=(0, 12), pady=8)
        self.status.trace_add('write', lambda *_: self.status_label.configure(
            foreground=status_color(self.status.get())))

    def _tab(self, title, padding):
        tab = ttk.Frame(self.tabs, padding=padding)
        self.tabs.add(tab, text=title)
        return tab

    def _choice(self, parent, variable, values, width):
        choice = ttk.Combobox(parent, textvariable=variable, values=values, state='readonly', width=width)
        choice.bind('<<ComboboxSelected>>', self.refresh)
        return choice

    def _wrapping_label(self, parent, style, text=''):
        self._wrapped.append(ttk.Label(parent, text=text, style=style, wraplength=700))
        return self._wrapped[-1]

    def _resize(self, event):
        if event.widget is self:
            for label in self._wrapped:
                label.configure(wraplength=max(500, event.width - 380))
            self.status_label.configure(wraplength=max(300, event.width - 210))

    def busy_changed(self, busy):
        for button in (self.fetch_button, self.open_button):
            button.configure(state='disabled' if busy else 'normal')
        self.export_button.configure(state='normal' if self.selected and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        (self.progress.begin if busy else self.progress.end)()

    # Loading -------------------------------------------------------------------------
    def list_saved(self):
        """Offer the logs that backups and earlier fetches left in the project."""
        self.services.jobs.start('Saved logs', lambda job: saved_logs(self.services.archives, job.check), background=True,
                                 done=self._listed_saved, failed=self.status.set)

    def _listed_saved(self, found):
        chosen = self.saved.get()
        self._saved = dict(found)
        self.saved.configure(values=tuple(self._saved))
        self.saved.set(chosen if chosen in self._saved else '' if found else 'None yet')
        if found and self.data is None and self.job is None:
            self.saved.current(0)
            self.open_saved()

    def open_saved(self):
        self.saved.selection_clear()
        label = self.saved.get()
        paths, adapters = self._saved[label], self.services.adapters

        def load(job):
            job.status(READING)
            return adapters.load_logs(paths, job.check, source=f'{label} · ' + ' + '.join(path.name for path in paths))
        self._load('Log analysis', load)

    def project_changed(self):
        self.list_saved()

    def fetch(self):
        if self.job is not None:
            return
        try:
            credentials, paths = self.robot.credentials(), RobotPaths(self.remote_path.get(), FLIGHT_FOLDER)
        except (Refused, ValueError) as error:
            self.status.set(f'Log not fetched · {error}')
            return
        services = self.services
        self._load('Log download', lambda job: fetch_logs(services.robot_files, services.archives, credentials, job,
                                                          paths=paths, load_logs=services.adapters.load_logs), credentials)

    def open_file(self):
        path = filedialog.askopenfilename(parent=self, title='Open robot log',
                                          initialdir=self.services.workspace.dialog_start('logs'),
                                          filetypes=[('Robot logs', '*.txt *.bak *.log'), ('All files', '*')])
        if path:
            self.open_path(path)

    def open_path(self, path):
        adapters = self.services.adapters

        def load(job):
            job.status(READING)
            return adapters.load_logs(adapters.with_partner(path), job.check)
        self._load('Log analysis', load)

    def _load(self, name, work, credentials=None):
        self.start(name, work, credentials=credentials, done=self.set_data, progress=self.progress.show,
                   failed=lambda message: self.status.set(f'Log not loaded · {message}'),
                   cancelled=lambda: self.status.set('Cancelled · Previous log retained'))

    def set_data(self, data):
        self.data = data
        self.codes.configure(values=(ALL_CODES, *sorted({event['code'] for event in data.events})))
        report = data.diagnostics['all']
        self.joints.fill((card['joint'], card['status'], card['total'], card['health'],
                          card['peak']) for card in report['cards'])
        self.payload_context.configure(text=f'{report["payload_context"]:,} payload-context records (C162A0). '
                                       'Peak stops use rolling wall-clock windows within each log session.')
        self.summary(f'{len(data.events):,} incidents · {data.source}')
        self.reset()
        if data.metadata.get('saved_in'):
            self.status.set(f'Graph loaded · Logs saved in {data.metadata["saved_in"]}')
            self.saved.set('')
            self.services.archives.changed.emit()

    # Filtering -----------------------------------------------------------------------
    def reset(self):
        for variable, value in ((self.joint, ALL_SOURCES), (self.code, ALL_CODES), (self.category, ALL_INCIDENTS),
                                (self.start_date, ''), (self.end_date, '')):
            variable.set(value)
        self.refresh()

    def refresh(self, _event=None):
        if self.data is None:
            return
        dates = self.start_date.get().strip(), self.end_date.get().strip()
        try:
            self.selected = select_events(self.data.events, self.joint.get(), self.code.get(), self.category.get(),
                                          *dates)
        except ValueError as error:
            self.status.set(f'Date filter error: {error}')
            return
        self._show_totals()
        rows = self.selected[:MAX_ROWS]
        self.incidents.fill(((event['time'], event['joint'], event['code'], event['category'], event['message'])
                             for event in rows), whole='Time')
        self.message.configure(text=f'Showing {len(rows):,} of {len(self.selected):,} matches. Select a row for its '
                               'full message; CSV includes every match.')
        self.export_button.configure(state='normal' if self.selected and self.job is None else 'disabled')
        if self.selected:
            labels, series, bins = chart_series(self.selected, self.period.get(), *dates, self.split_codes.get(),
                                                self.aggregate.get())
            self.chart.show(labels, series, bins=bins, kind=self.kind.get(), cumulative=self.aggregate.get(),
                            hatched=self.split_codes.get())
        else:
            self.chart.show_text('No matching incidents')
        self.status.set(f'Ready · {self.data.skipped:,} malformed records skipped · {self.data.metadata["unmapped"]:,} '
                        'signals without a joint mapping · Monitored joint and controller codes only')

    def _show_totals(self):
        controller = sum(event['joint'] == 'Controller' for event in self.selected)
        joints = {event['joint'] for event in self.selected} - {'Controller'}
        self.totals.configure(text=f'{len(self.selected):,} incidents  ·  {len(joints)} joints  ·  '
                              f'{len({event["code"] for event in self.selected})} codes'
                              + (f'  ·  {controller} controller signals' if controller else ''))
        metadata = self.data.metadata
        first, last = (metadata[key] or 'unavailable' for key in ('first_date', 'last_date'))
        self.coverage.configure(text='\n'.join(filter(None, (
            self.data.source, f'Log coverage: {first} — {last}', metadata.get('warning')))))

    def _show_message(self, _event=None):
        chosen = self.incidents.tree.selection()
        if chosen:
            event = self.selected[int(chosen[0])]
            self.message.configure(text=f'{event["time"]} · {event["joint"]} · {event["code"]} · {event["category"]}\n'
                                   f'{event["description"]}\n{event["message"]}')

    def export(self):
        path = filedialog.asksaveasfilename(parent=self, title='Save filtered incidents', defaultextension='.csv',
                                            initialdir=self.services.workspace.dialog_start('reports', saving=True),
                                            initialfile='robot-incidents.csv', filetypes=[('CSV', '*.csv')])
        if not path or self.attempt(lambda: self.services.workspace.prepare(Path(path).parent)) is None:
            return
        rows = [EXPORT_FIELDS, *([event[field] for field in EXPORT_FIELDS] for event in self.selected)]
        self.start('Log export', lambda job: self.services.adapters.write_csv(path, rows, job.check),
                   done=lambda _: self.status.set(f'Saved {len(rows) - 1:,} incidents to {path}'),
                   failed=lambda message: self.status.set(f'Could not save CSV: {message}'))
