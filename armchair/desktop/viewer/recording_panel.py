"""The robot column of Flight reports: the recorded pose, its overlays and mounting, events and values."""
import tkinter as tk
from tkinter import ttk

import numpy as np

from armchair.application.mountings import recording_key
from armchair.desktop.kit import theme
from armchair.desktop.viewer.mounting_controls import MountingControls
from armchair.desktop.viewer.robot_view import RobotView
from armchair.domain.recording_text import details, joint_values, recorded_events, stop_evidence
from armchair.domain.robots import JOINTS

TRAILS = {'Off': 0., 'Last 5 s': 5., 'Whole recording': None}  # seconds before the playhead; None is everything
MAX_TRAIL_POINTS = 800
VALUES = {'actual': 'Actual', 'target': 'Target', 'velocity': 'Speed', 'current': 'Current'}
NO_REPORT = 'Load a recording to replay the robot here.'
NO_MODEL = 'Robot model unavailable in this recording; geometry cannot be inferred.'
NO_MOTION = 'No valid recorded motion at this time (missing data or recording gap).'


class RecordingPanel(ttk.Frame):
    """Shows ``playback.report``: ``show`` after loading, ``follow`` when the playhead moved."""

    def __init__(self, parent, services):
        super().__init__(parent, style='Card.TFrame', padding=1)
        self._services, self._playback = services, services.playback
        self.robot = None
        self._trail = None   # (times, points) of the recorded TCP path
        self._events = []
        self._index = 0
        self.columnconfigure(0, weight=1)
        for row in (1, 2):
            self.rowconfigure(row, weight=1, uniform='robot')
        self.sample = ttk.Label(self, style='Panel.TLabel', font=theme.font(11, 'bold'), padding=(12, 8))
        self.sample.grid(row=0, column=0, sticky='ew')
        self._holder = ttk.Frame(self, style='Panel.TFrame')
        self._holder.grid(row=1, column=0, sticky='nsew')
        self._holder.columnconfigure(0, weight=1)
        self._holder.rowconfigure(0, weight=1)
        self.notice = ttk.Label(self._holder, style='Muted.Panel.TLabel', justify='center', wraplength=260)
        self.notice.grid(row=0, column=0)
        scroll = theme.ScrollableFrame(self, style='Panel.TFrame', padding=(12, 8))
        scroll.grid(row=2, column=0, sticky='nsew')
        self._body = scroll.content
        self._build_overlays()
        self.mounting = MountingControls(self._body, services, compact=True)
        self.mounting.pack(fill='x', pady=(8, 0))
        self._build_events()
        ttk.Separator(self._body).pack(fill='x', pady=10)
        self._build_values()
        self.details = self._note(self._body)
        self.details_button = self._section('Recording details', self.details)
        self._body.bind('<Configure>', self._wrap, add='+')
        self.show()

    # Building ----------------------------------------------------------------------------
    def _note(self, parent):
        return ttk.Label(parent, style='Muted.Panel.TLabel', wraplength=280, justify='left')

    def _build_overlays(self):
        row = ttk.Frame(self._body, style='Panel.TFrame')
        row.pack(fill='x')
        self.target = tk.BooleanVar()
        ttk.Checkbutton(row, text='Target overlay', variable=self.target, command=self._overlays_changed,
                        style='Panel.TCheckbutton')
        trail = ttk.Frame(row, style='Panel.TFrame')
        ttk.Label(trail, text='TCP trail', style='Panel.TLabel').pack(side='left', padx=(0, 6))
        self.trail = ttk.Combobox(trail, values=tuple(TRAILS), state='readonly', width=15)
        self.trail.current(0)
        self.trail.pack(side='left')
        self.trail.bind('<<ComboboxSelected>>', lambda _event: self._overlays_changed())
        theme.flow(row)

    def _build_events(self):
        ttk.Separator(self._body).pack(fill='x', pady=10)
        self.events_title = ttk.Label(self._body, style='Panel.TLabel', font=theme.font(10, 'bold'))
        self.events_title.pack(anchor='w')
        self.events = ttk.Combobox(self._body, state='disabled')
        self.events.pack(fill='x', pady=6)
        self.events.bind('<<ComboboxSelected>>', lambda _event: self.choose_event())
        self.evidence = self._note(self._body)
        self.evidence.pack(fill='x')

    def _build_values(self):
        values = ttk.Frame(self._body, style='Panel.TFrame')
        self.joints = ttk.Treeview(values, columns=tuple(VALUES), show='tree headings', height=6, selectmode='none')
        self.joints.heading('#0', text='Joint')
        self.joints.column('#0', width=74, stretch=False)
        for name, caption in VALUES.items():
            self.joints.heading(name, text=caption, anchor='e')
            self.joints.column(name, width=58, anchor='e')
        for joint in JOINTS:
            self.joints.insert('', 'end', iid=joint, text=joint)
        self.joints.pack(fill='x')
        self.reading = self._note(values)
        self.reading.pack(fill='x', pady=(6, 0))
        self.values_button = self._section('Joint values', values)

    def _section(self, caption, widget):
        """A heading that opens and closes ``widget``, which starts closed. Returns its button."""
        def toggle():
            opened = not widget.winfo_manager()
            button.configure(text=('▾ ' if opened else '▸ ') + caption)
            if opened:
                widget.pack(fill='x', pady=(4, 8), after=button)
            else:
                widget.pack_forget()
        button = ttk.Button(self._body, text='▸ ' + caption, style='Nav.TButton', command=toggle)
        button.pack(anchor='w')
        return button

    def _wrap(self, event):
        for note in (self.evidence, self.reading, self.details):
            note.configure(wraplength=max(160, event.width - 30))

    # The recording -----------------------------------------------------------------------
    def show(self):
        report = self._playback.report
        if self.robot is not None:
            self.robot.destroy()
            self.robot = None
        self._trail = _tcp_path(report) if report else None
        self.trail.configure(state='readonly' if self._trail else 'disabled')
        installation = report.installation if report else None
        self.mounting.show(recording_key(report), installation)
        self._list_events(report)
        self.details.configure(text=details(report) if report else '')
        if report is None:
            self.sample.configure(text='No recording loaded')
            self._explain(NO_REPORT)
            self.reading.configure(text='Hover a graph or scrub the timeline to inspect a sample.')
            for joint in JOINTS:
                self.joints.item(joint, values=('—',) * 4)
        elif report.model is None:
            self._explain(NO_MODEL)
        else:
            self.robot = RobotView(self._holder, self._services, report.model, mounting_key=recording_key(report))
            self.robot.configure(width=200, height=160)
            self.robot.show_info = False
            self.robot.zoom_by(1.25)
            self.robot.set_stream_state('Recorded joint geometry')
            self.robot.grid(row=0, column=0, sticky='nsew')

    def follow(self, index, charts):
        """``index`` is the sample nearest to the playhead; ``charts`` says which readings and units are chosen."""
        report = self._playback.report
        self.sample.configure(text=f'Sample {index + 1:,} of {report.sample_count:,} · '
                                   f'{report.timestamps[index]:.3f} s')
        self._index = index
        self._draw_robot()
        degrees = charts.degrees.get()
        for joint, row in zip(JOINTS, joint_values(report, index, degrees)):
            self.joints.item(joint, values=row)
        self.joints.heading('actual', text='Actual °' if degrees else 'Actual rad')
        self.joints.heading('velocity', text='°/s' if degrees else 'rad/s')
        self.joints.heading('current', text='A')
        self.reading.configure(text=charts.reading(index))

    def _draw_robot(self):
        if self.robot is None:
            return
        sample = self._playback.sample()
        if sample is None:
            self.robot.grid_remove()
            self._explain(NO_MOTION)
            return
        self.notice.grid_remove()
        self.robot.grid()
        self._set_overlays()
        self.robot.update_robot(sample, self._playback.report.installation)

    def _explain(self, text):
        self.notice.configure(text=text)
        self.notice.grid()

    # Overlays ------------------------------------------------------------------------------
    def _overlays_changed(self):
        self.trail.selection_clear()
        if self.robot is not None:
            self._draw_robot()
            self.robot.redraw()  # the pose is unchanged, so updating it alone draws nothing

    def _set_overlays(self):
        report, elapsed = self._playback.report, self._playback.elapsed
        target = [report.series('position', joint, True)[self._index] for joint in range(6)]
        self.robot.ghost_joints = target if self.target.get() and np.isfinite(target).all() else None
        seconds = TRAILS[self.trail.get()]
        self.robot.trail = None
        if self._trail and seconds != 0:
            times, points = self._trail
            self.robot.trail = points if seconds is None else points[(times <= elapsed) & (times >= elapsed - seconds)]

    # Events --------------------------------------------------------------------------------
    def _list_events(self, report):
        self._events = recorded_events(report) if report else []
        stops = any(is_stop for _elapsed, _text, is_stop in self._events)
        self.events_title.configure(text='Protective stop evidence' if stops else 'Recorded events')
        self.events.configure(values=[text for _elapsed, text, _is_stop in self._events],
                              state='readonly' if self._events else 'disabled')
        self.events.set('Select stop…' if stops else 'Select event…' if self._events else
                        'No state changes recorded' if report else '')
        if report is None:
            self.evidence.configure(text='Load a recording to list its recorded stops and state changes.')
        else:
            self.evidence.configure(text=f'Controller time starts at {report.timestamps[0]:.3f} s. ' + (
                'Choose a stop to move the playhead there and see what was recorded around it.' if stops else
                'No protective stop was recorded.'))

    def choose_event(self):
        """Jump to the chosen event and show what was recorded around it."""
        report = self._playback.report
        elapsed, text, is_stop = self._events[self.events.current()]
        self._playback.pause()
        self._playback.seek(elapsed)
        self.evidence.configure(text=stop_evidence(report, elapsed) if is_stop else
                                f'{text}\nController time {report.timestamps[0] + elapsed:.3f} s.')
        self.events.selection_clear()


def _tcp_path(report):
    """(times, points) of the recorded TCP positions, thinned for drawing, or None when they were not recorded."""
    headers = [f'Actual TCP pose {axis} [m]' for axis in 'xyz']
    if not all(header in report.columns for header in headers):
        return None
    points = np.column_stack([report.columns[header] for header in headers])
    keep = np.flatnonzero(np.isfinite(points).all(axis=1))[::max(1, report.sample_count // MAX_TRAIL_POINTS)]
    return report.time[keep], points[keep]
