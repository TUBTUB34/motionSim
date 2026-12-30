"""The connected robot: 3D view, script line and, in the main window, its numbers and installation."""
import math
from tkinter import ttk

from armchair.application.mountings import LIVE
from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import TextPanel, observe, refresh_while_visible
from armchair.desktop.viewer.robot_view import RobotView
from armchair.domain.robots import JOINTS
from armchair.domain.telemetry import RUNTIME_STATES, enum_text, script_line_text

STREAM_STATES = {'offline': 'No live connection', 'live': 'Live joint geometry', 'connecting': 'Waiting for live joints',
                 'disconnected': 'Disconnected · Last received pose', 'reconnecting': 'Slow link · Last received pose',
                 'slow': 'Slow link · Last received pose'}


def describe_installation(data):
    """The saved settings that were read, and what was missing from the file."""
    lines = []
    if data.tcp is not None:
        lines += [f"TCP: {data.tcp_name or 'active'}", 'Offset (m): ' + ', '.join(f'{x:.4f}' for x in data.tcp[:3]),
                  'Rotation vector (rad): ' + ', '.join(f'{x:.3f}' for x in data.tcp[3:])]
    if data.payload_mass is not None:
        lines.append(f'Payload: {data.payload_mass:g} kg' + (f' ({data.payload_name})' if data.payload_name else ''))
    if data.payload_cog is not None:
        lines.append('CoG at flange (m): ' + ', '.join(f'{x:.4f}' for x in data.payload_cog))
    if data.mounting is not None:
        base, tilt = map(math.degrees, data.mounting)
        lines.append(f'Mounting: base {base:.1f}°, tilt {tilt:.1f}°')
    return '\n\n'.join([*lines, *data.warnings, 'Saved settings may differ from the running program.'])


class LivePanel(ttk.Frame):
    """``details`` adds the sidebar; without it a caption names the robot and the state of its stream."""

    def __init__(self, parent, services, *, details):
        super().__init__(parent)
        self.services, self.link = services, services.link
        self.view = None
        self._build_offline()
        self.body = ttk.Frame(self)
        self.caption = None if details else ttk.Label(self.body, wraplength=950, padding=(16, 10))
        if self.caption:
            self.caption.pack(fill='x')
        self._build_program_line()
        if details:
            self._build_sidebar()
        observe(self, self.link.changed, self._link_changed)
        observe(self, self.link.sampled, lambda sample: self.view.update_robot(sample, self.link.installation))
        refresh_while_visible(self, services, self.refresh)
        self._link_changed()

    def _build_offline(self):
        self.offline = ttk.Frame(self, padding=24)
        ttk.Label(self.offline, text='No live robot connection', style='Title.TLabel').pack(pady=(24, 12))
        ttk.Label(self.offline, text='Connect to view live motion, or switch back to Flight report.',
                  style='Muted.TLabel').pack(pady=(0, 16))
        ttk.Button(self.offline, text='Connect robot…', style='Accent.TButton',
                   command=lambda: self.services.choose_robot()).pack()

    def _build_program_line(self):
        bar = ttk.Frame(self.body, padding=(12, 8), style='Toolbar.TFrame')
        bar.pack(side='bottom', fill='x')
        self.program = ttk.Label(bar, style='Section.Panel.TLabel')
        self.program.pack(anchor='w')
        ttk.Label(bar, text='Controller URScript line · Different from the PolyScope program-tree line',
                  style='Muted.Panel.TLabel').pack(anchor='w', pady=(4, 0))

    def _build_sidebar(self):
        self.sidebar = theme.ScrollableFrame(self.body, padding=16, width=300, style='Panel.TFrame')
        self.sidebar.pack(side='right', fill='y')
        self.sidebar.grid_propagate(False)
        side = self.sidebar.content

        def section(title, **options):
            ttk.Label(side, text=title, style='Section.Panel.TLabel', wraplength=235).pack(anchor='w')
            value = ttk.Label(side, justify='left', **options)
            value.pack(anchor='w', pady=(8, 12))
            return value
        self.joints = section('Joint positions (degrees)', style='Panel.TLabel', font=theme.font(10, mono=True))
        self.tcp = section('Live TCP in robot base (m / rad)', style='Panel.TLabel', wraplength=235)
        self.installation_path = section('Installation', style='Muted.Panel.TLabel', wraplength=235)
        self.installation = TextPanel(side, width=28, height=4)
        self.installation.pack(fill='both', expand=True, pady=6)
        self._installation_text = ''
        ttk.Button(side, text='Reset camera', command=self.reset_camera).pack(anchor='w', pady=16)

    def reset_camera(self):
        if self.view:
            self.view.reset_camera()

    def _link_changed(self):
        settings = self.link.settings
        if settings is None:
            self.offline.pack(fill='both', expand=True)
            return
        self.offline.pack_forget()
        self.body.pack(fill='both', expand=True)
        if self.view is None:
            self.view = RobotView(self.body, self.services, settings.model, mounting_key=LIVE)
            self.view.pack(side='left', fill='both', expand=True)
        elif self.view.model != settings.model:
            self.view.set_model(settings.model)
        self.view.update_robot(self.link.sample, self.link.installation)
        self.refresh()

    def refresh(self):
        """Readings and freshness. The pose itself follows every sample."""
        link = self.link
        if link.settings is None:
            return
        self.view.set_stream_state(STREAM_STATES[link.state])
        if self.caption:
            self.caption.configure(text=f'{link.settings.model} · {link.settings.ip} · {link.describe()}')
        sample = link.sample
        if sample is None:
            self.program.configure(text='Waiting for program telemetry…')
        else:
            self.program.configure(text=('' if link.fresh else 'Last received · ')
                                   + enum_text(sample.telemetry.get('runtime_state'), RUNTIME_STATES)
                                   + '  ·  ' + script_line_text(sample.telemetry))
        if not self.caption:
            self._refresh_sidebar(sample)

    def _refresh_sidebar(self, sample):
        link = self.link
        self.joints.configure(text='Waiting for joints…' if sample is None else '\n'.join(
            f'{name:9} {math.degrees(angle):8.2f}°' for name, angle in zip(JOINTS, sample.joints)))
        self.tcp.configure(text='' if sample is None else '\n'.join(
            f'{axis:2}  {value: .5f}' for axis, value in zip(('X', 'Y', 'Z', 'RX', 'RY', 'RZ'), sample.tcp_pose)))
        self.installation_path.configure(text=link.settings.installation_path)
        text = describe_installation(link.installation) if link.installation else link.installation_note
        if text != self._installation_text:  # keep the scroll position while nothing changed
            self._installation_text = text
            self.installation.set(text)
