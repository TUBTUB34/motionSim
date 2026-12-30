"""One simulator surface: live motion or the loaded recording, with the mounting of the robot that is shown."""
import tkinter as tk
from tkinter import ttk

from armchair import APP_NAME
from armchair.application.mountings import LIVE, recording_key
from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.live_panel import LivePanel
from armchair.desktop.viewer.mounting_controls import MountingControls
from armchair.desktop.viewer.playback_panel import PlaybackPanel

LIVE_ROBOT, RECORDING = SOURCES = ('Live robot', 'Flight report')


class SimulatorPanel(ttk.Frame):
    def __init__(self, parent, services, *, details):
        super().__init__(parent)
        self.services = services
        self.bar = ttk.Frame(self, padding=(12, 8), style='Toolbar.TFrame')
        self.bar.pack(fill='x')
        ttk.Label(self.bar, text='Motion source', style='Panel.TLabel').pack(side='left', padx=(0, 10))
        self.source = ttk.Combobox(self.bar, values=SOURCES, state='readonly', width=18)
        self.source.pack(side='left')
        self.source.bind('<<ComboboxSelected>>', lambda _event: self.show(self.source.get()))
        self.mounting = MountingControls(self, services)
        self.mounting.pack(fill='x')
        self.live = LivePanel(self, services, details=details)
        self.recorded = PlaybackPanel(self, services)
        observe(self, services.link.changed, self._follow_mounting)
        observe(self, services.playback.loaded, self._follow_mounting)
        self.show(LIVE_ROBOT)

    def show(self, source):
        """Going back to live pauses the recording where it is, so it does not run on unseen."""
        if source == LIVE_ROBOT and self.recorded.winfo_manager():
            self.services.playback.pause()
        self.source.set(source)
        shown, hidden = (self.live, self.recorded) if source == LIVE_ROBOT else (self.recorded, self.live)
        hidden.pack_forget()
        shown.pack(fill='both', expand=True)
        self._follow_mounting()

    def _follow_mounting(self):
        report = self.services.playback.report
        if self.source.get() == LIVE_ROBOT:
            self.mounting.show(LIVE, self.services.link.installation)
        else:
            self.mounting.show(recording_key(report), report.installation if report else None)

    def reset_camera(self):
        (self.live if self.source.get() == LIVE_ROBOT else self.recorded).reset_camera()


class SimulatorWindow(tk.Toplevel):
    """A second simulator surface beside other work. It shares the connection and the playhead."""

    def __init__(self, parent, services, source):
        super().__init__(parent, background=theme.BACKGROUND)
        self.title(f'{APP_NAME} · Separate simulator')
        self.geometry('1050x760')
        self.minsize(760, 560)
        self.panel = SimulatorPanel(self, services, details=False)
        self.panel.pack(fill='both', expand=True)
        bar = self.panel.bar
        ttk.Button(bar, text='Flight reports', command=lambda: services.navigate('flights')).pack(side='right')
        ttk.Button(bar, text='Reset camera', command=self.panel.reset_camera).pack(side='right', padx=8)
        self.panel.show(source)
