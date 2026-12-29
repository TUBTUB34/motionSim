"""The loaded recording at full size. It shares its playhead with Flight reports and the separate window."""
from tkinter import ttk

from armchair.application.mountings import recording_key
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.playback_bar import PlaybackBar
from armchair.desktop.viewer.robot_view import RobotView
from armchair.domain.playback import script_line_at
from armchair.domain.robots import VIEW_FRAMES

# In a recording the frame is a mounting on the recorded TCP, not a live one.
FRAME_NAMES = {frame: 'TCP mounting' if frame == 'Live TCP' else frame for frame in VIEW_FRAMES}
NO_MODEL = 'Robot model unavailable in this recording; geometry cannot be inferred.'
NO_MOTION = 'No valid recorded motion at this time (missing data or recording gap).'


class PlaybackPanel(ttk.Frame):
    def __init__(self, parent, services):
        super().__init__(parent)
        self.services, self.playback = services, services.playback
        self.view = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self._build_toolbar()
        self.caption = ttk.Label(self, padding=(16, 10), style='Muted.TLabel', wraplength=900)
        self.caption.grid(row=1, column=0, sticky='ew')
        self.holder = ttk.Frame(self)
        self.holder.grid(row=2, column=0, sticky='nsew')
        self.holder.columnconfigure(0, weight=1)
        self.holder.rowconfigure(0, weight=1)
        self.notice = ttk.Label(self.holder, anchor='center')
        self.notice.grid(row=0, column=0)
        self.controls = PlaybackBar(self, self.playback)
        self.controls.grid(row=3, column=0, sticky='ew')
        self.note = ttk.Label(self, padding=(16, 8), wraplength=900, style='Muted.TLabel')
        self.note.grid(row=4, column=0, sticky='ew')
        self.script_line = ttk.Label(self, padding=(16, 8), style='Section.Panel.TLabel')
        self.script_line.grid(row=5, column=0, sticky='ew')
        observe(self, self.playback.loaded, self._load)
        observe(self, self.playback.moved, self._follow)
        observe(self, services.view.changed, self._show_frame)
        self._show_frame()
        self._load()
        self._follow()

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(16, 10), style='Toolbar.TFrame')
        bar.grid(row=0, column=0, sticky='ew')
        ttk.Label(bar, text='RECORDED PLAYBACK', style='Title.Panel.TLabel').pack(side='left')
        ttk.Button(bar, text='Flight charts', command=lambda: self.services.navigate('flights')).pack(side='right')
        ttk.Button(bar, text='Reset camera', command=self.reset_camera).pack(side='right', padx=8)
        ttk.Label(bar, text='Align view to', style='Panel.TLabel').pack(side='left', padx=(20, 8))
        self.frame = ttk.Combobox(bar, values=tuple(FRAME_NAMES.values()), state='readonly', width=17)
        self.frame.pack(side='left')
        self.frame.bind('<<ComboboxSelected>>',
                        lambda _event: self.services.view.update(frame=VIEW_FRAMES[self.frame.current()]))

    def reset_camera(self):
        if self.view:
            self.view.reset_camera()

    def _show_frame(self):
        self.frame.set(FRAME_NAMES[self.services.view.frame])

    def _load(self):
        report = self.playback.report
        if self.view:
            self.view.destroy()
            self.view = None
        self.controls.set_enabled(report is not None)
        if report is None:
            self.caption.configure(text='No recording loaded')
            return
        self.caption.configure(text=f'{report.name} · {report.model or "Unknown model"} · Recorded data; independent '
                                    'of live robot telemetry')
        if report.model:
            self.view = RobotView(self.holder, self.services, report.model, mounting_key=recording_key(report))
            self.view.set_stream_state('Recorded joint geometry')
            self.view.grid(row=0, column=0, sticky='nsew')

    def _follow(self):
        """Show the shared playhead."""
        report, playback = self.playback.report, self.playback
        self.controls.follow()
        line = script_line_at(report, playback.elapsed) if report else None
        self.script_line.configure(text='Script line unavailable' if line is None else f'Script line {line}')
        if report is None:
            self._explain('Load a recording in Flight reports.', 'Choose a report in the current flight-report folder.')
            return
        sample = playback.sample()
        if self.view and sample is not None:
            self.notice.grid_remove()
            self.view.grid()
            self.view.update_robot(sample, report.installation)
            self.note.configure(text='Left-drag: rotate · Right-drag: pan · Wheel: zoom · ' + sample.tcp_source)
        else:
            text = NO_MOTION if self.view else NO_MODEL
            self._explain(text, text)

    def _explain(self, notice, note):
        if self.view:
            self.view.grid_remove()
        self.notice.configure(text=notice)
        self.notice.grid()
        self.note.configure(text=note)
