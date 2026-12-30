"""Watch the connected robot's telemetry, record it, then save it as a flight report.

The page reads the simulator connection's stream; it opens no connection and sends nothing to the robot.
"""
from pathlib import Path
import time
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.live_stream import DATA_TIMEOUT
from armchair.desktop.charts.live_pane import LiveChartPane
from armchair.desktop.charts.style import joint_colors
from armchair.desktop.kit import dialogs, theme
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.live_readouts import LiveReadouts
from armchair.domain.live_channels import HEADERS, TIMESTAMP
from armchair.domain.live_signals import SIGNALS, TCP_ROTATION, TCP_SIGNALS, TCP_VELOCITY, clock_text, tcp_readouts
from armchair.domain.robots import JOINTS

WINDOWS = {'10 s': 10., '30 s': 30., '60 s': 60., '120 s': 120.}
# Chart tabs, as in Flight reports; each shows a fixed set of panels.
VIEWS = {'All readings': (*SIGNALS, *TCP_SIGNALS), 'Position': ('position',), 'Velocity': ('velocity',),
         'Current': ('current',), 'Torque': ('torque',), 'Temperature': ('temperature',), 'TCP': tuple(TCP_SIGNALS)}
COMBINED, PER_JOINT = 'Combined', 'Per joint'
CONNECT_HINT = 'Connect a robot to watch its telemetry. Recording starts only when you choose Record.'
STREAM_HINT = ('Recording starts only when you choose Record. Saved recordings open in Flight reports. '
               'Red bands mark protective stops.')
TEXT_INTERVAL = .2


class LivePage(Page):
    title = 'Live monitor'
    help_topic = 'Live monitor'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.capture, self.link = services.capture, services.link
        self.view = tk.StringVar(value='All readings')
        self.window = tk.StringVar(value='30 s')
        self.layout = tk.StringVar(value=COMBINED)
        self.tcp_motion = tk.StringVar(value='linear')
        self.joints = [tk.BooleanVar(value=True) for _ in JOINTS]
        self.targets, self.degrees = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
        self.shared_scale, self.components = tk.BooleanVar(), tk.BooleanVar()
        self.note = tk.StringVar()
        self.frozen = None       # the whole window as it was when the charts were frozen
        self.saved_path = None
        self._robot = None       # (settings, installation) of the robot in the recording
        self._record_state = None
        self._next_text = 0.
        self.status.set(CONNECT_HINT)
        self._build()
        observe(self, self.link.changed, self._note_robot)
        observe(self, services.ticked, self._show_recording)  # also while another page is open
        theme.register_theme_callback(self, self.rebuild_charts)
        self.rebuild_charts()
        self._show_recording()

    # Layout ----------------------------------------------------------------------------
    def _build(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        heading = self.heading()
        heading.grid(row=0, column=0, sticky='ew')
        self.state_label = ttk.Label(heading, style='Panel.TLabel')
        self.state_label.pack(side='left', padx=(16, 0))
        self._build_recording_bar()
        body = ttk.Frame(self, padding=(20, 12, 20, 0))
        body.grid(row=2, column=0, sticky='nsew')
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        self._build_tabs(body)
        self._build_options(body)
        self.charts = LiveChartPane(body)
        self.charts.grid(row=2, column=0, sticky='nsew')
        self.readouts = LiveReadouts(body, self.services)
        self.readouts.grid(row=0, column=1, rowspan=3, sticky='ns', padx=(16, 0))
        footer = ttk.Frame(self, padding=(20, 8, 20, 12))
        footer.grid(row=3, column=0, sticky='ew')
        status = ttk.Label(footer, textvariable=self.status, style='Muted.TLabel', wraplength=1000)
        status.pack(anchor='w', fill='x')
        footer.bind('<Configure>', lambda event: status.configure(wraplength=max(300, event.width - 40)))

    def _build_recording_bar(self):
        """One action, its state and a note; Save, Discard and Open appear only when they apply."""
        bar = ttk.Frame(self, padding=(20, 12, 20, 0))
        bar.grid(row=1, column=0, sticky='ew')
        bar.columnconfigure(3, weight=1)
        self.record_button = ttk.Button(bar, style='Accent.TButton', command=self.toggle_recording, width=11)
        self.record_button.grid(row=0, column=0)
        self.record_label = ttk.Label(bar, width=40)
        self.record_label.grid(row=0, column=1, padx=12, sticky='w')
        ttk.Label(bar, text='Note', style='Muted.TLabel').grid(row=0, column=2, padx=(0, 8))
        ttk.Entry(bar, textvariable=self.note).grid(row=0, column=3, sticky='ew')
        self.save_button = ttk.Button(bar, text='Save recording…', command=self.save_recording)
        self.discard_button = ttk.Button(bar, text='Discard', command=self.discard_recording)
        self.open_button = ttk.Button(bar, text='Open in Flight reports',
                                      command=lambda: self.services.navigate('flights', path=self.saved_path))
        for column, button in enumerate((self.save_button, self.discard_button, self.open_button), start=4):
            button.grid(row=0, column=column, padx=(8, 0))

    def _tabs(self, parent, variable, captions, changed, **options):
        """Buttons that choose ``variable``; returns {value: button}."""
        buttons = {}
        for value, caption in captions.items():
            buttons[value] = ttk.Button(parent, text=caption, style='Tab.TButton', **options,
                                        command=lambda value=value: (variable.set(value), changed()))
            buttons[value].pack(side='left', padx=(0, 4))
        self._choices.append((variable, buttons))
        return buttons

    def _build_tabs(self, body):
        """What to chart, as in Flight reports, and the time controls."""
        self._choices = []
        row = tk.Frame(body, background=theme.BACKGROUND)
        row.grid(row=0, column=0, sticky='ew')
        views, times = (tk.Frame(row, background=theme.BACKGROUND) for _ in range(2))
        self._tabs(views, self.view, {name: name for name in VIEWS}, self.rebuild_charts)
        self._tabs(times, self.window, {name: name for name in WINDOWS}, self._show_window, width=5)
        self.freeze_button = ttk.Button(times, text='Freeze', command=self.toggle_freeze, width=8)
        self.freeze_button.pack(side='left', padx=(8, 0))
        theme.flow(row, gap=16)  # in a small window the time controls go below the tabs

    def _build_options(self, body):
        """How to draw it. Each joint's tick box carries its line colour, so it is also the legend."""
        row = tk.Frame(body, background=theme.BACKGROUND)
        row.grid(row=1, column=0, sticky='ew', pady=(12, 8))

        def group(parent=row):
            return tk.Frame(parent, background=theme.BACKGROUND)

        def check(parent, text, variable, **options):
            box = ttk.Checkbutton(parent, text=text, variable=variable, command=self.rebuild_charts, **options)
            box.pack(side='left', padx=(0, 8))
            return box
        self.joint_group, self.layout_group, series = group(), group(), group()
        for index, (name, variable) in enumerate(zip(JOINTS, self.joints)):
            check(self.joint_group, name, variable, style=f'Joint{index}.TCheckbutton')
        self._tabs(self.layout_group, self.layout, {COMBINED: COMBINED, PER_JOINT: PER_JOINT}, self.rebuild_charts)
        self.scale_check = check(self.layout_group, 'Same scale', self.shared_scale)
        # One group, so the row fits; the part that does not apply to a tab is left out.
        self.series_group, self.tcp_group = group(series), group(series)
        check(self.series_group, 'Targets', self.targets)
        check(self.series_group, 'Degrees', self.degrees)
        ttk.Label(self.tcp_group, text='TCP', style='Muted.TLabel').pack(side='left', padx=(0, 6))
        self.tcp_buttons = self._tabs(self.tcp_group, self.tcp_motion, {'linear': 'm/s', 'rotation': '°/s'},
                                      self.rebuild_charts)
        check(self.tcp_group, 'x, y, z', self.components)
        self._arrange_options = theme.flow(row, gap=16)

    def _sync_controls(self):
        for variable, buttons in self._choices:
            for value, button in buttons.items():
                button.configure(style='TabActive.TButton' if value == variable.get() else 'Tab.TButton')
        self.tcp_buttons['rotation'].configure(text='°/s' if self.degrees.get() else 'rad/s')
        style = ttk.Style(self)
        for index, color in enumerate(joint_colors()):
            style.map(f'Joint{index}.TCheckbutton', indicatorforeground=[('selected', theme.BACKGROUND)],
                      indicatorbackground=[('disabled', theme.PANEL), ('selected', color), ('!selected', theme.FIELD)])
        joints, tcp = (any(metric in group for metric in VIEWS[self.view.get()]) for group in (SIGNALS, TCP_SIGNALS))
        self.joint_group.flow_hidden = self.layout_group.flow_hidden = not joints
        for part, shown in ((self.series_group, joints), (self.tcp_group, tcp)):
            part.pack_forget()
            if shown:
                part.pack(side='left')
        self.scale_check.configure(state='normal' if self.layout.get() == PER_JOINT else 'disabled')
        self._arrange_options()

    # Charts ----------------------------------------------------------------------------
    def rebuild_charts(self):
        self._sync_controls()
        self.charts.arrange(VIEWS[self.view.get()], [joint for joint, shown in enumerate(self.joints) if shown.get()],
                            targets=self.targets.get(), degrees=self.degrees.get(),
                            separate=self.layout.get() == PER_JOINT, shared_scale=self.shared_scale.get(),
                            components=self.components.get(), rotation=self.tcp_motion.get() == 'rotation')
        self._next_text = 0.
        self._draw()

    def _show_window(self):
        self._sync_controls()
        self._draw()

    def _draw(self):
        seconds, headers = WINDOWS[self.window.get()], self.charts.charts.headers
        if self.frozen is None:
            data = self.capture.snapshot(seconds, headers)
        else:
            times = self.frozen[TIMESTAMP]
            kept = times >= times[-1] - seconds
            data = {header: self.frozen[header][kept] for header in (TIMESTAMP, *headers)}
        self.charts.show(seconds, data)

    def toggle_freeze(self):
        """Keep the full window, so the frozen moment can still be charted in other ways."""
        if self.frozen is None:
            snapshot = self.capture.snapshot(max(WINDOWS.values()), HEADERS)
            self.frozen = snapshot if len(snapshot[TIMESTAMP]) else None
        else:
            self.frozen = None
        self.freeze_button.configure(text='Freeze' if self.frozen is None else 'Resume')
        self._draw()

    # Recording -------------------------------------------------------------------------
    def _note_robot(self):
        """Remember whose recording it is: another robot may be connected before it is saved."""
        if self.capture.is_recording:
            self._robot = self.link.settings, self.link.installation

    def toggle_recording(self):
        if self.capture.is_recording:
            self.capture.stop_recording()
            self.status.set('Recording stopped. Save it to keep it, or discard it.')
        elif self._confirm_discard():
            self.capture.discard_recording()
            if self.attempt(self.capture.start_recording) is None:
                return
            self.saved_path = None
            self._note_robot()
            self.status.set('Recording every sample of the live stream. Switching pages does not stop it.')
        self._show_recording()

    def unsaved(self):
        recording = self.capture.recording
        if self.capture.has_unsaved and recording.samples:
            return f'The {clock_text(recording.duration)} live recording has not been saved.\n\nDiscard it?'
        return None

    def _confirm_discard(self):
        question = self.unsaved()
        return question is None or dialogs.askyesno('Discard live recording?', question, parent=self, default='no')

    def discard_recording(self):
        if self._confirm_discard():
            self.capture.discard_recording()
            self.status.set('Recording discarded.')
            self._show_recording()

    def save_recording(self):
        recording = self.capture.recording
        settings, installation = self._robot
        path = filedialog.asksaveasfilename(
            parent=self, title='Save live recording', defaultextension='.zip',
            filetypes=[('Flight recording', '*.zip')],
            initialdir=self.services.workspace.dialog_start('flights', saving=True),
            initialfile=f'live_{settings.model.replace(" ", "")}_{recording.started_at:%Y%m%d_%H_%M_%S}.zip')
        if not path:
            return
        details = dict(model=settings.model, robot=settings.ip, notes=self.note.get(), installation=installation)
        self.status.set(f'Saving {Path(path).name}…')
        self.start('Live monitor recording', lambda job: recording.save(job, path, **details),
                   done=self._saved, failed=lambda message: self.status.set(
                       f'Could not save the recording: {message} · It is still available to save again.'))

    def _saved(self, path):
        self.saved_path = path
        self.services.archives.changed.emit()  # Flight reports lists it
        self.capture.discard_recording()
        self.note.set('')
        self.status.set(f'Saved {path} · Open it in Flight reports to analyse, replay or export a PDF.')

    def _show_recording(self):
        recording = self.capture.recording
        if recording is None:
            state = 'saved' if self.saved_path else 'idle'
            text = f'Saved · {self.saved_path.name}' if self.saved_path else 'Not recording'
        elif recording.active:
            state, text = 'recording', f'● REC  {clock_text(recording.duration)} · {recording.samples:,} samples'
        else:
            state = 'saving' if self.job else 'recorded'
            text = f'Recorded {clock_text(recording.duration)} · {recording.samples:,} samples · not saved'
            if recording.stop_reason and self._record_state and self._record_state[0] == 'recording':
                self.status.set(recording.stop_reason)
        if self.record_label.cget('text') != text:
            self.record_label.configure(text=text)
            self.summary(text)
        streaming = self.link.active and self.link.sample is not None
        if self._record_state == (state, streaming):
            return
        self._record_state = state, streaming
        self.record_label.configure(foreground=theme.DANGER if state == 'recording' else theme.INK)
        ready = state == 'recording' or (streaming and state != 'saving')
        self.record_button.configure(text='■ Stop' if state == 'recording' else '● Record',
                                     state='normal' if ready else 'disabled')
        for button in (self.save_button, self.discard_button):
            button.configure(state='normal' if state == 'recorded' else 'disabled')
        self.save_button.configure(style='Accent.TButton' if state == 'recorded' else 'TButton')
        keeping = ('recorded', 'saving')
        for button, states in ((self.save_button, keeping), (self.discard_button, keeping),
                               (self.open_button, ('saved',))):
            button.grid() if state in states else button.grid_remove()

    # Following the stream --------------------------------------------------------------
    def shown(self):
        self._show_state()
        self._next_text = 0.
        self._draw()

    def tick(self):
        self._show_state()
        now = time.monotonic()
        # Never in the same turn as a chart paint, and not while the wheel turns.
        if not self.charts.scrolling and now - self.charts.painted_at >= .02:
            self.readouts.follow_robot()
        if self.link.active and self.frozen is None and self.charts.due:
            self._draw()
        if now >= self._next_text:
            self._next_text = now + TEXT_INTERVAL
            self._show_values()

    def _show_values(self):
        rotation = self.tcp_motion.get() == 'rotation'
        sample = self.link.sample
        self.readouts.show_values(tcp_readouts(sample.telemetry.get('actual_TCP_speed') if sample else None,
                                               self.capture.snapshot(.3, TCP_ROTATION if rotation else TCP_VELOCITY),
                                               rotation, self.degrees.get()), self.degrees.get())

    def _show_state(self):
        link, state = self.link, self.link.state
        robot = f'{link.settings.model} · {link.settings.ip}' if link.settings else ''
        if state == 'offline' or (state == 'disconnected' and link.sample is None):
            text, color = 'Not connected', theme.MUTED
        elif state == 'disconnected':
            text, color = f'Disconnected · {robot} · showing last received data', theme.WARNING
        elif state == 'connecting':
            text, color = f'Connecting to {link.settings.ip}…', theme.ACCENT
        elif state == 'reconnecting':
            text = (f'Reconnecting · {robot} · the robot closed the data stream · '
                    f'retrying for up to {DATA_TIMEOUT:.0f} s')
            color = theme.WARNING
        elif state == 'slow':
            text = (f'Slow link · {robot} · no data for {time.monotonic() - link.sample.received_at:.0f} s · '
                    f'waiting (gives up after {DATA_TIMEOUT:.0f} s)')
            color = theme.WARNING
        else:
            rate = self.capture.sample_rate()
            text, color = f'Live · {robot}' + (f' · {rate:.0f} Hz' if rate else ''), theme.SUCCESS
        if self.state_label.cget('text') != text:
            self.state_label.configure(text=text, foreground=color)
        if self.status.get() in (CONNECT_HINT, STREAM_HINT):
            self.status.set(STREAM_HINT if link.active and link.sample is not None else CONNECT_HINT)
