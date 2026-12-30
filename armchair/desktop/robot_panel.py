"""The robot panel below the top bar: connect, disconnect or change robot from any page."""
import tkinter as tk
from tkinter import ttk

from armchair.application.robot_link import DEFAULT_USERNAME, InvalidField, make_settings
from armchair.desktop.kit import dialogs, theme
from armchair.desktop.kit.widgets import AddressField, HintEntry, observe
from armchair.desktop.viewer.size_catalog import SizeCatalog
from armchair.domain.robots import MODELS

LOGIN = (('username', 'SSH user', DEFAULT_USERNAME), ('password', 'SSH password', 'needed for downloads'))
MORE = (('installation', 'Installation name', 'default'), ('directory', 'Installation folder', '/programs'))
WIDTH = 340


class RobotPanel(ttk.Frame):
    """Lies over the top right corner of the page while it is open."""

    def __init__(self, parent, services):
        super().__init__(parent, padding=16, style='Card.TFrame')
        self.services, self.link = services, services.link
        self.values = {name: tk.StringVar() for name in ('ip', 'username', 'password', 'installation', 'directory')}
        self.values['ip'].set(next(iter(services.preferences.addresses), ''))
        self.values['model'] = tk.StringVar(value='UR15')
        self.fields = {}
        self._filled = None  # the settings that were filled in, not typed
        self.columnconfigure(1, weight=1)
        self.title = ttk.Label(self, style='Title.Panel.TLabel', wraplength=WIDTH - 32)
        self.title.grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
        self._row(self, 1, 'Robot IP', 'ip', AddressField(self, services, textvariable=self.values['ip'], width=20))
        for row, (name, caption, hint) in enumerate(LOGIN, 2):
            self._row(self, row, caption, name, HintEntry(self, textvariable=self.values[name], hint=hint,
                                                          show='•' if name == 'password' else ''))
        self._build_more()
        self.message = ttk.Label(self, style='Panel.TLabel', foreground=theme.WARNING, wraplength=WIDTH - 32)
        self.message.grid(row=6, column=0, columnspan=2, sticky='w', pady=(8, 0))
        self._build_actions()
        self.values['ip'].trace_add('write', lambda *_: self._address_changed())
        self.bind_all('<Escape>', self._escape, add='+')
        observe(self, self.link.changed, self._sync)
        self._sync()

    # Building ------------------------------------------------------------------------
    def _row(self, parent, row, caption, name, field):
        ttk.Label(parent, text=caption, style='Panel.TLabel').grid(row=row, column=0, sticky='w', padx=(0, 12), pady=4)
        field.grid(row=row, column=1, sticky='ew', pady=4)
        field.bind('<Return>', lambda _event: self.connect())
        self.values[name].trace_add('write', lambda *_: field.state(['!invalid']))
        self.fields[name] = field

    def _build_more(self):
        self.more_button = ttk.Button(self, text='More options', command=self.toggle_more)
        self.more_button.grid(row=4, column=0, sticky='w', pady=(8, 0))
        ttk.Button(self, text='Close', command=self.close).grid(row=4, column=1, sticky='e', pady=(8, 0))
        self.more = ttk.Frame(self, style='Panel.TFrame')
        self.more.grid(row=5, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.more.columnconfigure(1, weight=1)
        for row, (name, caption, hint) in enumerate(MORE):
            self._row(self.more, row, caption, name, HintEntry(self.more, textvariable=self.values[name], hint=hint))
        self._row(self.more, 2, 'Robot model', 'model', ttk.Combobox(self.more, textvariable=self.values['model'],
                                                                     values=tuple(MODELS), state='readonly'))
        ttk.Label(self.more, style='Muted.Panel.TLabel', wraplength=WIDTH - 32,
                  text='The model is corrected by itself when live data identifies the robot.').grid(
            row=3, column=0, columnspan=2, sticky='w', pady=4)
        ttk.Button(self.more, text='Compare robot sizes', command=self.compare_sizes).grid(
            row=4, column=0, columnspan=2, sticky='w', pady=(4, 0))
        self.more.grid_remove()

    def _build_actions(self):
        actions = ttk.Frame(self, style='Panel.TFrame')
        actions.grid(row=7, column=0, columnspan=2, sticky='ew', pady=(14, 0))
        self.connect_button = ttk.Button(actions, style='Accent.TButton', command=self.connect)
        self.connect_button.pack(fill='x')
        self.choose_button = ttk.Button(actions, text='Downloads only, no live view', command=self.choose)
        self.choose_button.pack(fill='x', pady=(8, 0))
        self.disconnect_button = ttk.Button(actions, text='Disconnect', command=self.disconnect)

    # Opening -------------------------------------------------------------------------
    @property
    def shown(self):
        return bool(self.winfo_manager())

    def toggle(self):
        self.close() if self.shown else self.open()

    def open(self, message=''):
        """Show the panel. ``message`` says why a page asked for it."""
        settings = self.link.settings
        if settings is not None:
            self._fill(settings)
        self.message.configure(text=message)
        self.place(relx=1., y=0, anchor='ne', width=WIDTH)
        self.lift()
        self.fields['password' if self.values['ip'].get() and not self.values['password'].get() else 'ip'].focus_set()

    def close(self):
        self.place_forget()

    def _escape(self, _event):
        if self.shown and not dialogs.has_grab(self):
            self.close()

    def toggle_more(self):
        shown = bool(self.more.winfo_manager())
        (self.more.grid_remove if shown else self.more.grid)()
        self.more_button.configure(text='More options' if shown else 'Fewer options')

    # State ---------------------------------------------------------------------------
    def _fill(self, settings):
        self._filled = settings
        for name, variable in self.values.items():
            if variable.get() != getattr(settings, name):
                variable.set(getattr(settings, name))

    def _address_changed(self):
        """A robot that was used before in this session comes with its own login, which no other robot gets."""
        known = self.link.known.get(self.values['ip'].get().strip())
        if known is not None:
            self._fill(known)
        elif self._filled is not None:
            if self.values['password'].get() == self._filled.password:
                self.values['password'].set('')
            self._filled = None
        self._sync()

    def _sync(self):
        link, address = self.link, self.values['ip'].get().strip()
        settings = link.settings
        self.title.configure(text=f'{settings.model} · {settings.ip}' if link.active else 'Connect to a robot')
        same = link.active and address == settings.ip
        self.connect_button.configure(text='Update login' if same else 'Change to this robot' if link.active else 'Connect')
        if link.active:
            self.disconnect_button.pack(fill='x', pady=(8, 0))
            if same and self.values['model'].get() != settings.model:
                self.values['model'].set(settings.model)
        else:
            self.disconnect_button.pack_forget()

    # Actions -------------------------------------------------------------------------
    def compare_sizes(self):
        return SizeCatalog(self, self.values['model'].get(), self.values['model'].set)

    def connect(self):
        self._use(self.link.connect)

    def choose(self):
        self._use(self.link.choose)

    def disconnect(self):
        if self._may_interrupt():
            self.link.disconnect()

    def _use(self, action):
        try:
            settings = make_settings(**{name: value.get() for name, value in self.values.items()})
        except InvalidField as error:
            self.message.configure(text=str(error))
            if error.name in ('installation', 'directory', 'model') and not self.more.winfo_manager():
                self.toggle_more()
            self.fields[error.name].state(['invalid'])
            self.fields[error.name].focus_set()
            return
        keeps_live = action == self.link.connect and self.link.active and settings.ip == self.link.settings.ip
        if keeps_live or self._may_interrupt():
            action(settings)
            self.close()

    def _may_interrupt(self):
        return not self.services.capture.is_recording or dialogs.askyesno(
            'Stop the recording?', 'A live recording is running. It stops when the robot is disconnected, and is kept so '
            'that you can save it in Live monitor.', parent=self, default='no')
