"""The Live monitor's side column: a small robot view, state tiles and the joint table."""
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from armchair.application.mountings import LIVE
from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.robot_view import RobotView
from armchair.domain.live_signals import DEGREES
from armchair.domain.robots import JOINTS
from armchair.domain.telemetry import ROBOT_MODES, RUNTIME_STATES, SAFETY_MODES, enum_text

TILES = (('robot', 'ROBOT'), ('safety', 'SAFETY'), ('program', 'PROGRAM'), ('speed', 'SPEED SCALING'),
         ('tcp_speed', 'TCP SPEED'), ('tcp_acceleration', 'TCP ACCELERATION'))
COLUMNS = (('position', 76), ('speed', 76), ('current', 58), ('temperature', 50))
VIEW_INTERVAL = .2   # the view is a glance, not the Simulator: at most 5 frames a second
MOVED = 1e-4         # radians; encoder noise is not movement


class LiveReadouts(ttk.Frame):
    def __init__(self, parent, services):
        super().__init__(parent, width=360)
        self.services, self.link = services, services.link
        self.view = None
        self._viewed_at = 0.
        self.grid_propagate(False)
        self.columnconfigure((0, 1), weight=1, uniform='tiles')
        self.rowconfigure(0, weight=1)
        self.host = tk.Frame(self, background=theme.PANEL, highlightbackground=theme.BORDER, highlightthickness=1)
        self.host.grid(row=0, column=0, columnspan=2, sticky='nsew')
        self.notice = ttk.Label(self.host, text='No live robot connection', style='Muted.Panel.TLabel', anchor='center')
        self.notice.pack(fill='both', expand=True)
        self._build_tiles()
        self._build_table()
        observe(self, self.link.changed, self._link_changed)
        observe(self, self.link.sampled, self._feed_hidden_view)
        self._link_changed()

    def _build_tiles(self):
        self.tiles = {}
        for index, (name, caption) in enumerate(TILES):
            tile = ttk.Frame(self, style='Card.TFrame', padding=(12, 8))
            tile.grid(row=1 + index // 2, column=index % 2, sticky='ew', pady=(8, 0),
                      padx=(4, 0) if index % 2 else (0, 4))
            ttk.Label(tile, text=caption, style='Section.Panel.TLabel').pack(anchor='w')
            self.tiles[name] = ttk.Label(tile, text='—', style='Panel.TLabel', font=theme.font(11, 'bold'),
                                         wraplength=150)
            self.tiles[name].pack(anchor='w', pady=(4, 0))

    def _build_table(self):
        self.table = ttk.Treeview(self, columns=[name for name, _width in COLUMNS], show='tree headings', height=6,
                                  selectmode='none')
        self.table.heading('#0', text='Joint')
        self.table.column('#0', width=82, stretch=False)
        for name, width in COLUMNS:
            self.table.column(name, width=width, anchor='e', stretch=True)
            self.table.heading(name, anchor='e')
        self.table.heading('current', text='A')
        self.table.heading('temperature', text='°C')
        for joint in JOINTS:
            self.table.insert('', 'end', iid=joint, text=joint, values=('—',) * len(COLUMNS))
        self.table.grid(row=4, column=0, columnspan=2, sticky='ew', pady=(8, 0))

    # Robot view ------------------------------------------------------------------------
    def _link_changed(self):
        settings = self.link.settings
        if settings is None:
            return
        if self.view is None:
            self.notice.pack_forget()
            self.view = RobotView(self.host, self.services, settings.model, mounting_key=LIVE)
            self.view.show_info = False
            self.view.pack(fill='both', expand=True)
        elif self.view.model != settings.model:
            self.view.set_model(settings.model)
        self.view.update_robot(self.link.sample, self.link.installation)

    def _feed_hidden_view(self, sample):
        """A hidden view draws nothing, but aligning it to the live TCP must take the pose of that moment."""
        if not self.winfo_viewable():
            self.view.update_robot(sample, self.link.installation)

    def follow_robot(self):
        """Draw the pose when the robot moved and the last frame is old enough."""
        sample = self.link.sample
        now = time.monotonic()
        if sample is None or now - self._viewed_at < VIEW_INTERVAL:
            return
        drawn = self.view.sample
        if drawn is None or np.abs(np.subtract(sample.joints, drawn.joints)).max() > MOVED:
            self.view.update_robot(sample, self.link.installation)
            self._viewed_at = now

    # Numbers ---------------------------------------------------------------------------
    def show_values(self, tcp_texts, degrees):
        """``tcp_texts`` are the TCP speed and acceleration, linear or rotational as charted."""
        self.table.heading('position', text='Pos °' if degrees else 'Pos rad')
        self.table.heading('speed', text='°/s' if degrees else 'rad/s')
        sample = self.link.sample
        if sample is None:  # a new connection says nothing until its first sample
            for name in self.tiles:
                self._tile(name, '—')
            for joint in JOINTS:
                self.table.item(joint, values=('—',) * len(COLUMNS))
            return
        values = sample.telemetry
        safety, scaling = values.get('safety_status', values.get('safety_mode')), values.get('speed_scaling')
        self._tile('robot', enum_text(values.get('robot_mode'), ROBOT_MODES))
        self._tile('safety', enum_text(safety, SAFETY_MODES),
                   theme.INK if safety is None else theme.SUCCESS if safety == 1 else theme.WARNING)
        self._tile('program', enum_text(values.get('runtime_state'), RUNTIME_STATES))
        self._tile('speed', 'Unavailable' if scaling is None else f'{scaling * 100:.0f} %')
        self._tile('tcp_speed', tcp_texts[0])
        self._tile('tcp_acceleration', tcp_texts[1])
        scale, angle, rate = (DEGREES, '.2f', '.1f') if degrees else (1., '.4f', '.3f')
        columns = [(sample.joints, scale, angle), (values.get('actual_qd'), scale, rate),
                   (values.get('actual_current'), 1., '.2f'), (values.get('joint_temperatures'), 1., '.1f')]
        for joint, name in enumerate(JOINTS):
            self.table.item(name, values=['—' if column is None else format(column[joint] * factor, digits)
                                          for column, factor, digits in columns])

    def _tile(self, name, text, color=None):
        self.tiles[name].configure(text=text, foreground=color or theme.INK)
