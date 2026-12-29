"""Browse, chart, replay and report recordings."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.desktop.charts.flight_panel import FlightChartPanel
from armchair.desktop.charts.script_panel import ScriptPanel
from armchair.desktop.kit.flight_folder import choose_flight_folder
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import status_color
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.playback_bar import PlaybackBar
from armchair.desktop.viewer.recording_panel import RecordingPanel
from armchair.domain.playback import script_line_at
from armchair.domain.recording_stats import protective_stops
from armchair.domain.recording_text import headline, nearest_sample

EMPTY = 'No flight recordings in this project yet. Download or record one, or choose Folder… to open another folder.'
COMPARISON_HEIGHT = 120  # pixels that the joint choices and their legend take from the charts
UNREADABLE = 'Could not read this folder · Choose another folder or reload.'


class FlightsPage(Page):
    title = 'Flight reports'
    help_topic = 'Flight reports'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.playback, self.library = services.playback, services.flights
        self.paths = []
        self._scan = self._load = None         # running background jobs; a newer one replaces them
        self._new_report = self._moved = True  # what the next tick must bring on screen
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self._build_bars()
        self._build_body()
        self.controls = PlaybackBar(self, self.playback)
        self.controls.grid(row=3, column=0, sticky='ew')
        note = ttk.Label(self, textvariable=self.status, style='Muted.TLabel', padding=(16, 6), wraplength=1080)
        note.grid(row=4, column=0, sticky='ew')
        self.status.trace_add('write', lambda *_: note.configure(foreground=status_color(self.status.get())))
        self.bind('<Configure>', lambda event: self._resized(event, note), add='+')
        observe(self, self.library.changed, self._folder_changed)
        observe(self, self.library.added, self.scan)
        observe(self, self.playback.loaded, self._report_changed)
        observe(self, self.playback.moved, self._playhead_moved)
        self.summary('No recording loaded')
        self._sync()
        self.scan()

    # Building ----------------------------------------------------------------------------
    def _build_bars(self):
        bar = self.heading()
        bar.grid(row=0, column=0, sticky='ew')
        ttk.Button(bar, text='Full-size playback', command=self.open_simulator).pack(side='right', padx=(0, 8))
        self.export_button = ttk.Button(bar, style='Accent.TButton', command=self.export_or_cancel)
        self.export_button.pack(side='right', padx=(20, 8))
        for text, command in (('Reload', self.scan),
                              ('Folder…', lambda: self.attempt(lambda: choose_flight_folder(self))),
                              ('Open…', self.open_file)):
            ttk.Button(bar, text=text, command=command).pack(side='right', padx=(8, 0))
        files = ttk.Frame(self, style='Panel.TFrame', padding=(20, 0, 20, 10))
        files.grid(row=1, column=0, sticky='ew')
        self.choice = ttk.Combobox(files, state='readonly', width=36)
        self.choice.pack(side='left')
        self.choice.bind('<<ComboboxSelected>>', lambda _event: self._chosen())
        self.headline = tk.StringVar(value='Open a flight recording to inspect measured robot motion.')
        ttk.Label(files, textvariable=self.headline, style='Panel.TLabel').pack(side='left', padx=12)
        self.folder_note = tk.StringVar()
        ttk.Label(files, textvariable=self.folder_note, style='Muted.Panel.TLabel').pack(side='right')

    def _build_body(self):
        body = ttk.Frame(self, padding=(12, 10))
        body.grid(row=2, column=0, sticky='nsew')
        body.columnconfigure(0, weight=3, uniform='body')
        body.columnconfigure(1, weight=7, uniform='body')
        body.rowconfigure(0, weight=1)
        self.recording = RecordingPanel(body, self.services)
        self.recording.grid(row=0, column=0, rowspan=2, sticky='nsew', padx=(0, 10))
        self.charts = FlightChartPanel(body, self.playback, changed=self._playhead_moved)
        self.charts.grid(row=0, column=1, sticky='nsew')
        self.script = ScriptPanel(body)
        self.script.grid(row=1, column=1, sticky='ew', pady=(6, 0))

    def _resized(self, event, note):
        if event.widget is self:
            note.configure(wraplength=max(600, event.width - 40))
            self._share_height()

    def _share_height(self):
        self.script.fit(self.winfo_height() - (COMPARISON_HEIGHT if self.charts.comparing else 0))

    # The folder --------------------------------------------------------------------------
    def shown(self, path=None):
        if path is not None:
            self.open_recording(path)

    def scan(self):
        """List the folder's recordings again."""
        if self._scan is not None:
            self._scan.cancel()
        self.folder_note.set(f'{self.library.folder} · Loading reports in this folder…')
        self._scan = self.services.jobs.start('Recording list', lambda job: self.library.recordings(job.check),
                                              background=True, done=self._listed, failed=self._not_listed)

    def _listed(self, paths):
        self._scan = None
        self.paths = [Path(path).resolve() for path in paths]
        count = len(self.paths)
        self.folder_note.set(f'{self.library.folder} · {count} {"report" if count == 1 else "reports"} in this folder')
        self._show_choices()
        if self.playback.report is None and self._load is None:
            if self.paths:
                self.open_recording(self.paths[0])
            else:
                self._explain(EMPTY)

    def _not_listed(self, message):
        self._scan = None
        self.folder_note.set(UNREADABLE)
        self.status.set(f'Could not find recordings: {message}')

    def _folder_changed(self):
        """Another folder or project: nothing of the previous one stays selected."""
        self._stop_loading()
        self.paths = []
        self.playback.load(None)
        self._explain('Loading reports in the selected folder…')
        self.scan()

    def _show_choices(self):
        """Offer the folder's recordings and the open one, which may come from elsewhere."""
        report = self.playback.report
        if report is not None and report.path not in self.paths:
            self.paths.append(report.path)
        names = [path.name for path in self.paths]
        self.choice.configure(values=[f'{path.name} · {path.parent}' if names.count(path.name) > 1 else path.name
                                      for path in self.paths])
        if self._load is None:
            self.choice.set('')
            if report is not None:
                self.choice.current(self.paths.index(report.path))

    # Opening a recording -----------------------------------------------------------------
    def _chosen(self):
        self.choice.selection_clear()
        self.open_recording(self.paths[self.choice.current()])

    def open_file(self):
        folder = self.library.folder
        start = str(folder) if folder.is_dir() else self.services.workspace.dialog_start('flights')
        name = filedialog.askopenfilename(parent=self, title='Open flight recording', initialdir=start,
                                          filetypes=[('Flight recordings', '*.zip *.csv'), ('All files', '*.*')])
        if name:
            self.open_recording(name)

    def open_recording(self, path):
        """Load a file in the background. The current recording stays until the new one has been read."""
        self._stop_loading()
        path = Path(path)
        self.playback.pause()
        self.choice.set(path.name)
        self._explain(f'Loading {path.name}…')
        self._load = self.services.jobs.start('Recording load', lambda job: self.services.adapters.load_recording(path),
                                              background=True, done=self._loaded, failed=self._not_loaded)
        self._sync()

    def _stop_loading(self):
        if self._load is not None:
            self._load.cancel()
            self._load = None

    def _loaded(self, report):
        self._load = None
        self.playback.load(report)

    def _not_loaded(self, message):
        self._load = None
        self._show_choices()
        self._sync()
        kept = ' · Previous flight retained.' if self.playback.report else ''
        self._explain(f'Could not load recording: {message}{kept}')

    def _explain(self, text):
        self.status.set(text)
        if self.playback.report is None:
            self.charts.clear(text)

    # Showing it --------------------------------------------------------------------------
    def _report_changed(self):
        """Another recording is loaded, here or by the simulator."""
        self._new_report = True
        report = self.playback.report
        self._show_choices()
        if report is not None:
            stops = len(protective_stops(report))
            text = (f'{stops} recorded protective stop{"" if stops == 1 else "s"} · choose it under Recorded events to '
                    'jump there.' if stops else 'No protective stop in this recording.')
            notes = ' See Recording details for source notes.' if report.warnings else ''
            self.status.set(f'Ready · {text}{notes}')
        self.headline.set(headline(report) if report else 'Choose a flight report from this folder.')
        self.summary(f'{report.name} · {report.duration:.1f} s' if report else 'No recording loaded')
        self._sync()

    def _playhead_moved(self):
        self._moved = True

    def tick(self):
        """Bring the shared playback on screen. Only a visible page is ticked, so hidden charts cost nothing."""
        report = self.playback.report
        if self._new_report:
            self._new_report, self._moved = False, True
            self.recording.show()
            self.script.show(report.script if report else '')
            self.charts.redraw()
        if self._moved:
            self._moved = False
            self._share_height()
            self.controls.follow()
            self.script.follow(script_line_at(report, self.playback.elapsed) if report else None)
            if report is not None:
                self.charts.follow()
                self.recording.follow(nearest_sample(report, self.playback.elapsed), self.charts)

    def _sync(self):
        """Without a recording, or while another is loading, there is nothing to play or export."""
        ready = self.playback.report is not None and self._load is None
        self.controls.set_enabled(ready)
        self.export_button.configure(text='Cancel export' if self.job else 'Export PDF…',
                                     state='normal' if ready or self.job else 'disabled')

    def busy_changed(self, _busy):
        self._sync()

    # Actions -----------------------------------------------------------------------------
    def open_simulator(self):
        if self.playback.report is None:
            self.status.set('Load a flight recording before opening recorded playback.')
        else:
            self.services.navigate('simulator', playback=True)

    def export_or_cancel(self):
        self.cancel() if self.job else self.export_pdf()

    def export_pdf(self):
        report = self.playback.report
        path = filedialog.asksaveasfilename(
            parent=self, title='Export complete flight report', defaultextension='.pdf',
            initialfile=f'{report.path.stem}_report.pdf', filetypes=[('PDF report', '*.pdf')],
            initialdir=self.services.workspace.dialog_start('reports', saving=True))
        if path:
            self.status.set(f'Exporting complete recording: {report.name}…')
            self.start('Flight PDF export', lambda job: self.services.adapters.export_flight_pdf(report, path, job),
                       done=lambda saved: self.status.set(f'PDF saved: {saved}'),
                       failed=lambda message: self.status.set(f'PDF export failed: {message}'))
