"""Connect to a robot and watch it, or replay the loaded recording at full size."""
from tkinter import ttk

from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import status_color
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.connection_setup import ConnectionSetup
from armchair.desktop.viewer.options_panel import OptionsPanel
from armchair.desktop.viewer.simulator_panel import LIVE_ROBOT, RECORDING, SimulatorPanel, SimulatorWindow
from armchair.desktop.viewer.status_panel import StatusPanel

TERMS = ('Nominal model geometry · Read-only visualization · Saved payload is not a dynamics simulation\n'
         '© 2023 Universal Robots A/S. Use hereof is subject to Universal Robots A/S’ Terms and Conditions for Use of '
         'Graphical Documentation.')


class SimulatorPage(Page):
    title = 'Simulator'
    help_topic = 'Connection'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.link = services.link
        self.window = None
        self._build_setup()
        self._build_viewer()
        observe(self, self.link.changed, self._link_changed)
        self._link_changed()
        self._show_setup()

    def _build_setup(self):
        self.setup_frame = ttk.Frame(self)
        heading = self.heading(self.setup_frame)
        heading.pack(fill='x')
        ttk.Label(heading, text='ROBOT CONNECTION', style='Section.Panel.TLabel').pack(side='right', padx=14)
        self.setup = ConnectionSetup(self.setup_frame, self.services, connected=lambda: self._show_viewer(LIVE_ROBOT))
        self.setup.pack(fill='both', expand=True)

    def _build_viewer(self):
        self.viewer_frame = ttk.Frame(self)
        bar = ttk.Frame(self.viewer_frame, padding=(18, 12), style='Toolbar.TFrame')
        bar.pack(fill='x')
        self.robot_label = ttk.Label(bar, style='Title.Panel.TLabel')
        self.robot_label.pack(side='left')
        self.setup_button = ttk.Button(bar, command=self.edit_connection)
        self.setup_button.pack(side='right', padx=6)
        self.connect_button = ttk.Button(bar, command=self.toggle_connection)
        ttk.Button(bar, text='How to', command=lambda: self.services.show_help('Live simulator')).pack(side='right')
        self.status_label = ttk.Label(self.viewer_frame, padding=(18, 8), style='Muted.TLabel')
        self.status_label.pack(fill='x')
        ttk.Label(self.viewer_frame, text=TERMS, padding=(10, 6), wraplength=950, style='Muted.TLabel').pack(
            side='bottom', fill='x')
        self.tabs = ttk.Notebook(self.viewer_frame)
        self.tabs.pack(fill='both', expand=True, padx=12)
        self.simulator = SimulatorPanel(self.tabs, self.services, details=True)
        ttk.Button(self.simulator.bar, text='Choose flight report…',
                   command=lambda: self.services.navigate('flights')).pack(side='right')
        ttk.Button(self.simulator.bar, text='Separate simulator', command=self.open_window).pack(side='right', padx=8)
        self.readings = StatusPanel(self.tabs, self.services)
        self.options = OptionsPanel(self.tabs, self.services)
        for tab, text in ((self.simulator, 'Simulator'), (self.readings, 'Status'), (self.options, 'View options')):
            self.tabs.add(tab, text=text)

    # Navigation ------------------------------------------------------------------------
    def shown(self, connection=False, playback=False):
        if playback:
            self._show_viewer(RECORDING)
        elif connection and self.link.active:
            self._show_viewer(LIVE_ROBOT)
        elif connection:
            self._show_setup()

    def _show_setup(self):
        self.viewer_frame.pack_forget()
        self.setup_frame.pack(fill='both', expand=True)
        self.setup.fields['ip'].focus_set()

    def _show_viewer(self, source):
        self.setup_frame.pack_forget()
        self.viewer_frame.pack(fill='both', expand=True)
        self.simulator.show(source)
        self.tabs.select(self.simulator)

    def open_window(self):
        if self.window is None or not self.window.winfo_exists():
            self.window = SimulatorWindow(self, self.services, self.simulator.source.get())
        self.window.deiconify()
        self.window.lift()

    # Connection ------------------------------------------------------------------------
    def edit_connection(self):
        self.link.disconnect()
        self._show_setup()

    def toggle_connection(self):
        if self.link.active:
            self.link.disconnect()
        else:
            self.link.reconnect()
            self._show_viewer(LIVE_ROBOT)

    def _link_changed(self):
        settings = self.link.settings
        if settings is None:
            self.robot_label.configure(text=self.title)
            self.setup_button.configure(text='Connection setup')
            return
        text = f'{settings.model}  ·  {settings.ip}'
        if self.link.model_was:
            text += f'  ·  model set from live data (was {self.link.model_was})'
        self.robot_label.configure(text=text)
        self.setup_button.configure(text='Edit connection')
        self.connect_button.configure(text='Disconnect' if self.link.active else 'Reconnect')
        self.connect_button.pack(side='right', after=self.setup_button)

    def tick(self):
        text = self.link.describe()
        if self.status_label.cget('text') != text:
            self.status_label.configure(text=text, foreground=status_color(text))
