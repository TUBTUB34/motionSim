"""Browse, chart, replay and report the recordings of the active project."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.flights import project_recordings
from armchair.desktop.charts.flight_panel import FlightChartPanel
from armchair.desktop.charts.recording_list import RecordingList
from armchair.desktop.charts.script_panel import ScriptPanel
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import status_color
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.playback_bar import PlaybackBar
from armchair.desktop.viewer.recording_panel import RecordingPanel
from armchair.domain.playback import script_line_at
from armchair.domain.recording_stats import protective_stops
from armchair.domain.recording_text import headline, nearest_sample

EMPTY = 'No flight recordings in this project yet. Back up a robot, retrieve its reports or record one; Open… reads any file.'
NARROW = 1360             # below this width the list leaves its place to the charts, until the user asks for it
COMPARISON_HEIGHT = 120  # pixels that the joint choices and their legend take from the charts


class FlightsPage(Page):
    title = 'Flight reports'
    help_topic = 'Flight reports'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.playback = services.playback
        self._list_choice = None               # True or False once the user showed or hid the list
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
        observe(self, services.archives.changed, self.scan)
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
        for text, command in (('Reload', self.scan), ('Open…', self.open_file)):
            ttk.Button(bar, text=text, command=command).pack(side='right', padx=(8, 0))
        files = ttk.Frame(self, style='Panel.TFrame', padding=(20, 0, 20, 10))
        files.grid(row=1, column=0, sticky='ew')
        self.list_button = ttk.Button(files, text='Hide list', command=self.toggle_list)
        self.list_button.pack(side='left')
        self.headline = tk.StringVar(value='Open a flight recording to inspect measured robot motion.')
        ttk.Label(files, textvariable=self.headline, style='Panel.TLabel').pack(side='left', padx=12)
        self.file_note = tk.StringVar()
        ttk.Label(files, textvariable=self.file_note, style='Muted.Panel.TLabel').pack(side='right')

    def _build_body(self):
        body = ttk.Frame(self, padding=(12, 10))
        body.grid(row=2, column=0, sticky='nsew')
        body.columnconfigure(1, weight=3, uniform='body')
        body.columnconfigure(2, weight=7, uniform='body')
        body.rowconfigure(0, weight=1)
        self.list = RecordingList(body, self.open_recording)
        self.list.grid(row=0, column=0, rowspan=2, sticky='nsew', padx=(0, 10))
        self.recording = RecordingPanel(body, self.services)
        self.recording.grid(row=0, column=1, rowspan=2, sticky='nsew', padx=(0, 10))
        self.charts = FlightChartPanel(body, self.playback, changed=self._playhead_moved)
        self.charts.grid(row=0, column=2, sticky='nsew')
        self.script = ScriptPanel(body)
        self.script.grid(row=1, column=2, sticky='ew', pady=(6, 0))

    def _resized(self, event, note):
        if event.widget is self:
            note.configure(wraplength=max(600, event.width - 40))
            self._share_height()
            if self._list_choice is None:
                self._show_list(event.width >= NARROW)

    def _share_height(self):
        self.script.fit(self.winfo_height() - (COMPARISON_HEIGHT if self.charts.comparing else 0))

    # The project's recordings --------------------------------------------------------------
    def shown(self, path=None):
        if path is not None:
            self.open_recording(path)

    def toggle_list(self):
        self._list_choice = not self.list.winfo_manager()
        self._show_list(self._list_choice)

    def _show_list(self, show):
        (self.list.grid if show else self.list.grid_remove)()
        self.list_button.configure(text='Hide list' if show else 'Show list')

    def scan(self):
        """List the project's recordings again."""
        if self._scan is not None:
            self._scan.cancel()
        services = self.services
        folder, adapters = services.workspace.path('flights'), services.adapters
        self._scan = services.jobs.start('Recording list', lambda job: project_recordings(
            services.archives, folder, adapters.discover_recordings, adapters.recorded_program, job.check),
                                         background=True, done=self._listed, failed=self._not_listed)

    def _listed(self, recordings):
        self._scan = None
        self.list.fill(recordings)
        if self.playback.report is None and self._load is None:
            if recordings:
                self.open_recording(recordings[0].path)
            else:
                self._explain(EMPTY)

    def _not_listed(self, message):
        self._scan = None
        self.status.set(f'Could not find recordings: {message}')

    def project_changed(self):
        """Nothing of the previous project stays open."""
        self._stop_loading()
        self.list.fill([])
        self.playback.load(None)
        self._explain('Loading the reports of this project…')
        self.scan()

    # Opening a recording -----------------------------------------------------------------
    def open_file(self):
        name = filedialog.askopenfilename(parent=self, title='Open flight recording',
                                          initialdir=self.services.workspace.dialog_start('flights'),
                                          filetypes=[('Flight recordings', '*.zip *.csv'), ('All files', '*.*')])
        if name:
            self.open_recording(name)

    def open_recording(self, path):
        """Load a file in the background. The current recording stays until the new one has been read."""
        self._stop_loading()
        path = Path(path)
        self.playback.pause()
        self.list.select(path)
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
        self.list.select(self.playback.report.path if self.playback.report else None)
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
        self.list.select(report.path if report else None)
        self.file_note.set(report.name if report else '')
        if report is not None:
            stops = len(protective_stops(report))
            text = (f'{stops} recorded protective stop{"" if stops == 1 else "s"} · choose it under Recorded events to '
                    'jump there.' if stops else 'No protective stop in this recording.')
            notes = ' See Recording details for source notes.' if report.warnings else ''
            self.status.set(f'Ready · {text}{notes}')
        self.headline.set(headline(report) if report else 'Choose a flight report from the list.')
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
