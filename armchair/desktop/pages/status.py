"""Robot Status: choose or collect evidence, read the review, export the client report."""
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH
from armchair.application.status import analyze_folder
from armchair.application.status_collection import SourceCollection
from armchair.desktop.kit import theme
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.widgets import ConnectionForm, JobProgress, TextPanel
from armchair.desktop.status_outline import INTRODUCTION, IN_PROGRESS, outline
from armchair.domain.incidents import unique
from armchair.domain.matching import log_zone

LOCAL, ROBOT = SOURCES = ('Local folder', 'Robot')


class StatusPage(Page):
    title = 'Robot Status'
    help_topic = 'Robot Status'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.report = None         # the RobotStatusReport on screen
        self._topics = {}
        self._offered_ip = None    # the connected robot that was already offered as the source
        self.source = tk.StringVar(value=LOCAL)
        self.folder = tk.StringVar(value='No dataset selected')
        self.notice = tk.StringVar(value='A client-ready assessment of recorded robot condition, each joint and '
                                         'program areas to review.')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        bar = self.heading()
        bar.grid(row=0, column=0, sticky='ew')
        self.export_button = ttk.Button(bar, text='Export client report…', command=self.export)
        self.export_button.pack(side='right', padx=8)
        self._build_source()
        self._build_review()
        footer = ttk.Frame(self, padding=(16, 10))
        footer.grid(row=3, column=0, sticky='ew')
        ttk.Label(footer, textvariable=self.status, wraplength=1050).pack(anchor='w')
        self.progress = JobProgress(footer)
        self.progress.pack(fill='x', pady=(8, 0))
        self.status.set('Choose a folder containing logs and flight recordings, or collect them from the robot.')
        self.summary('No review made in this session')
        self._display(*INTRODUCTION)
        self.change_source()
        self.busy_changed(False)
        services.link.changed.connect(self._offer_robot)

    # Building ------------------------------------------------------------------------
    def _build_source(self):
        area = ttk.Frame(self, padding=16)
        area.grid(row=1, column=0, sticky='ew')
        area.columnconfigure(0, weight=1)
        controls = ttk.Frame(area)
        controls.grid(row=0, column=0, sticky='ew')
        self.selector = ttk.Combobox(controls, textvariable=self.source, values=SOURCES, width=13, state='readonly')
        self.selector.pack(side='left', padx=(0, 8))
        self.selector.bind('<<ComboboxSelected>>', lambda _event: self.change_source())
        self.source_button = ttk.Button(controls, style='Accent.TButton', command=self.choose_source)
        self.source_button.pack(side='left')
        self.cancel_button = ttk.Button(controls, text='Cancel', command=self.cancel)
        self.cancel_button.pack(side='right')
        self.advanced_button = ttk.Button(controls, text='Advanced…', command=self.toggle_advanced)
        self.advanced_button.pack(side='right', padx=8)
        self.connection = ConnectionForm(area, self.services)
        self.connection.grid(row=1, column=0, sticky='ew', pady=(12, 0))
        self._build_advanced(area)
        ttk.Entry(area, textvariable=self.folder, state='readonly').grid(row=3, column=0, sticky='ew', pady=(12, 6))
        ttk.Label(area, textvariable=self.notice, wraplength=1050).grid(row=4, column=0, sticky='w')

    def _build_advanced(self, area):
        self.advanced = ttk.Frame(area)
        self.advanced.grid(row=2, column=0, sticky='ew', pady=(10, 0))
        self.advanced.columnconfigure((1, 3), weight=1)
        self.client, self.robot_label, self.prepared_by, self.log_offset = (tk.StringVar() for _ in range(4))
        self.log_path, self.flight_folder = tk.StringVar(value=LOG_PATH), tk.StringVar(value=FLIGHT_FOLDER)
        self._inputs = [self.source_button, self.advanced_button]
        for index, (caption, variable) in enumerate((
                ('Client name (optional)', self.client), ('Robot / asset label (optional)', self.robot_label),
                ('Prepared by (optional)', self.prepared_by), ('Remote log file (+ .bak)', self.log_path),
                ('Remote flight folder', self.flight_folder), ('Log UTC offset (optional, e.g. +02:00)',
                                                               self.log_offset))):
            row, column = index % 3, index // 3 * 2
            ttk.Label(self.advanced, text=caption).grid(row=row, column=column, sticky='w', padx=(0, 12), pady=3)
            entry = ttk.Entry(self.advanced, textvariable=variable)
            entry.grid(row=row, column=column + 1, sticky='ew', padx=(0, 12))
            self._inputs.append(entry)
        self.include_evidence = tk.BooleanVar(value=False)
        option = ttk.Checkbutton(self.advanced, text='Include technical incident evidence and charts in the PDF',
                                 variable=self.include_evidence)
        option.grid(row=3, column=0, columnspan=4, sticky='w', pady=(8, 0))
        self._inputs.append(option)
        self.advanced.grid_remove()

    def _build_review(self):
        panes = ttk.Panedwindow(self, orient='horizontal')
        panes.grid(row=2, column=0, sticky='nsew', padx=16)
        navigation = ttk.Frame(panes, width=285)
        navigation.rowconfigure(1, weight=1)
        navigation.columnconfigure(0, weight=1)
        ttk.Label(navigation, text='ROBOT STATUS').grid(row=0, column=0, sticky='w', pady=(0, 8))
        self.tree = ttk.Treeview(navigation, show='tree', selectmode='browse', height=18)
        self.tree.column('#0', width=285, minwidth=170)
        self.tree.grid(row=1, column=0, sticky='nsew')
        self.tree.bind('<<TreeviewSelect>>', self._show_topic)
        scroll = ttk.Scrollbar(navigation, command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.details = TextPanel(panes, font=theme.font(11), spacing3=9)
        self.details.text.tag_configure('title', font=theme.font(19, 'bold'), spacing1=4, spacing3=15)
        self.details.text.tag_configure('heading', font=theme.font(12, 'bold'), spacing1=16, spacing3=8)
        panes.add(navigation, weight=1)
        panes.add(self.details, weight=3)

    # State ---------------------------------------------------------------------------
    def busy_changed(self, busy):
        for widget in self._inputs:
            widget.configure(state='disabled' if busy else 'normal')
        self.selector.configure(state='disabled' if busy else 'readonly')
        self.connection.set_enabled(not busy)
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.export_button.configure(state='normal' if self.report and not busy else 'disabled')
        (self.progress.begin if busy else self.progress.end)()
        if not busy:
            self._offer_robot()  # one may have connected meanwhile

    def _offer_robot(self):
        """Make a newly connected robot the source, once: a folder chosen after that stays chosen."""
        link = self.services.link
        if self.job is None and link.active and link.settings.ip != self._offered_ip:
            self._offered_ip = link.settings.ip
            self.source.set(ROBOT)
            self.change_source()

    def change_source(self):
        robot = self.source.get() == ROBOT
        (self.connection.grid if robot else self.connection.grid_remove)()
        self.source_button.configure(text='Collect & analyze…' if robot else 'Choose folder & analyze…')

    def toggle_advanced(self):
        shown = bool(self.advanced.winfo_manager())
        (self.advanced.grid_remove if shown else self.advanced.grid)()
        self.advanced_button.configure(text='Advanced…' if shown else 'Hide advanced')

    # Evidence ------------------------------------------------------------------------
    def choose_source(self):
        if self.job is not None:
            return
        if self.source.get() == ROBOT:
            self.attempt(self._collect)
            return
        path = filedialog.askdirectory(parent=self, title='Folder with robot logs and flight recordings',
                                       mustexist=True,
                                       initialdir=self.services.workspace.dialog_start('status'))
        if path:
            self.analyze(path)

    def _collect(self):
        """Everything the user could have mistyped is refused here, before minutes of downloading."""
        services, workspace = self.services, self.services.workspace
        log_zone(self.log_offset.get())
        credentials = self.connection.credentials()
        destination = workspace.robot_path('status',
                                           credentials.ip) if services.link.active else filedialog.askdirectory(
            parent=self, title='Save a new robot diagnostic dataset in…', mustexist=True,
            initialdir=workspace.dialog_start('status', saving=True))
        if not destination:
            return
        collection = SourceCollection(services.robot_files, credentials, destination=destination, workspace=workspace,
                                      adapters=services.adapters, log_path=self.log_path.get(),
                                      flight_folder=self.flight_folder.get())

        def stopped(message='Collection stopped.'):
            self.status.set(collection.message or message)
            retained = []
            if collection.folder:
                self.folder.set(str(collection.folder))
                retained = [f'{collection.folder}\nChoose this folder in Local folder mode to analyze retained files.']
            self._display('Collection stopped', [('Result', [self.status.get()]), ('Coverage', collection.warnings),
                                                 ('Retained dataset', retained)])
        self._reset(destination)
        self.notice.set('Files already saved in this project are reused; only what is missing is downloaded. Files on '
                        'the robot are not changed.')
        self.status.set(f'Connecting to robot… Saving into {destination}')
        self.start('Robot Status collection', collection.run, credentials=credentials, failed=stopped,
                   cancelled=stopped,
                   done=lambda _collection: self.analyze(collection.folder, collected=collection.message + ' '))

    def analyze(self, path, *, collected=''):
        services, offset = self.services, self.log_offset.get().strip()

        def failed(message):
            self.status.set(f'Review failed: {message}')
            self._display('Review could not finish', [('Details', [message])])

        def cancelled():
            self.status.set('Cancelled. Source files have been retained.')
            self._display('Review cancelled', [('Result', [self.status.get()])])
        self._reset(path)
        self.notice.set('Comparing controller events with compatible recordings. Missing evidence will be identified '
                        'in the review.')
        self.status.set(collected + 'Analyzing local evidence…')
        self.start('Robot Status review', lambda job: analyze_folder(services.adapters, path, job,
                                                                     log_utc_offset=offset),
                   done=self.show_report, failed=failed, cancelled=cancelled)

    # Review --------------------------------------------------------------------------
    def _reset(self, folder):
        self.report, self._topics = None, {}
        self.tree.delete(*self.tree.get_children())
        self.folder.set(str(folder))
        self._display(*IN_PROGRESS)

    def show_report(self, report):
        self.report = report
        self._topics = {topic.key: topic for topic in outline(report)}
        self.folder.set(report.source)
        for topic in self._topics.values():
            self.tree.insert(topic.parent, 'end', iid=topic.key, text=topic.label, open=topic.key == 'joints')
        self.tree.selection_set('overview')
        self.notice.set('Recorded evidence supports this assessment. It does not replace a physical inspection or '
                        'establish remaining joint life.')
        gaps = ' · Coverage warnings: see Coverage & sources' if report.diagnostic_report.gaps else ''
        self.status.set(f'Robot Status ready · {report.overall_status}{gaps}')
        self.summary(f'{report.overall_status} · {len(report.health.findings)} finding(s)')
        self.busy_changed(False)

    def _show_topic(self, _event=None):
        selected = self.tree.selection()
        if selected:
            topic = self._topics[selected[0]]
            self._display(topic.title, topic.sections)

    def _display(self, title, sections):
        self.details.set(title + '\n')
        text = self.details.text
        text.configure(state='normal')
        text.tag_add('title', '1.0', '2.0')
        for heading, values in sections:
            values = [value for value in unique(values) if value.strip()]
            if values:
                text.insert('end', heading + '\n', 'heading')
                text.insert('end', '\n\n'.join(values) + '\n\n')
        text.configure(state='disabled')
        text.yview_moveto(0)

    # Export --------------------------------------------------------------------------
    def export(self):
        if self.report is None or self.job is not None:
            return
        destination = filedialog.asksaveasfilename(
            parent=self, title='Export Robot Status report', initialfile='robot_status_report.pdf',
            defaultextension='.pdf', filetypes=[('PDF report', '*.pdf')],
            initialdir=self.services.workspace.dialog_start('reports', saving=True))
        if destination:
            report, export, include = self.report, self.services.adapters.export_status_pdf, self.include_evidence.get()
            details = dict(client=self.client.get(), robot_label=self.robot_label.get(),
                           prepared_by=self.prepared_by.get())
            self.status.set('Creating Robot Status PDF…')
            self.start('Robot Status export', lambda job: export(report, destination, job, metadata=details,
                                                                 include_evidence=include),
                       done=lambda path: self.status.set(f'Report saved: {path}'),
                       failed=lambda message: self.status.set(f'Export failed: {message}'))
