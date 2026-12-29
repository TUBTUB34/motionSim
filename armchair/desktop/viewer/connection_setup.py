"""Connect to a robot, or go straight to offline work."""
import tkinter as tk
from tkinter import ttk

from armchair.application.preferences import normalize_address
from armchair.application.robot_link import DEFAULT_USERNAME, PASSWORD_NOTICE, InvalidField, make_settings
from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import AddressField, HintEntry, observe
from armchair.desktop.viewer.size_catalog import SizeCatalog
from armchair.domain.model_catalog import model_summary
from armchair.domain.robots import MODELS

ADDRESS_NOTICE = 'Type or choose an IP. Save IP keeps it for your next visit.'
FIELDS = (('ip', 'Robot IP address', ''), ('username', 'Username', DEFAULT_USERNAME),
          ('password', 'Password (optional)', ''),
          ('installation', 'Installation name', 'default'), ('directory', 'Installation folder', '/programs'))
OFFLINE = (('Logs & graphs', 'logs'), ('Flight reports & playback', 'flights'), ('Program Check & PDF', 'programs'))
SHORTCUTS = ('Keyboard navigation\nCtrl+1  Simulator / connection\nCtrl+2  Logs & graphs\nCtrl+3  Flight reports\n'
             'Ctrl+4  Program Check\nF1  Help')


class ConnectionSetup(theme.ScrollableFrame):
    """``connected()`` is called after a connection attempt has started."""

    def __init__(self, parent, services, connected):
        super().__init__(parent, padding=(22, 20))
        self.services, self._connected = services, connected
        self.preferences = services.preferences
        self.values = {name: tk.StringVar() for name, _label, _hint in FIELDS}
        self.values['ip'].set(next(iter(self.preferences.addresses), ''))
        self.values['model'] = tk.StringVar(value='UR15')
        self.fields = {}
        self._wrapped = []
        self.content.columnconfigure(0, weight=3)
        self.content.columnconfigure(1, weight=1)
        self.content.rowconfigure(0, weight=1)
        self._build_form()
        self._build_offline()
        for name, action in (('ip', self._sync_forget), ('password', self._sync_password), ('model', self._sync_model)):
            self.values[name].trace_add('write', lambda *_, action=action: action())
            action()
        observe(self, self.preferences.changed, self._sync_forget)
        observe(self, services.link.changed, self._link_changed)

    # Building ------------------------------------------------------------------------
    def _build_form(self):
        panel = ttk.Frame(self.content, padding=20, style='Card.TFrame')
        panel.grid(row=0, column=0, sticky='nsew', padx=(0, 16))
        panel.columnconfigure(1, weight=1)
        panel.bind('<Configure>', lambda event: self._wrap(event.width - 40) if event.widget is panel else None)
        ttk.Label(panel, text='Connect to your robot', style='Title.Panel.TLabel').grid(
            row=0, column=0, columnspan=2, sticky='w', pady=(0, 8))
        self._text(panel, 1, 'Live robot visualization and log analysis in one desktop app.').grid(pady=(0, 18))
        for row, (name, label, hint) in enumerate(FIELDS, start=2):
            ttk.Label(panel, text=label, style='Panel.TLabel').grid(row=row, column=0, sticky='w', padx=(0, 14), pady=7)
            if name == 'ip':
                self._build_address(panel).grid(row=row, column=1, sticky='ew', pady=7)
            else:
                self.fields[name] = HintEntry(panel, textvariable=self.values[name], hint=hint,
                                              show='*' if name == 'password' else '')
                self.fields[name].grid(row=row, column=1, sticky='ew', pady=7)
        ttk.Label(panel, text='Robot model', style='Panel.TLabel').grid(row=7, column=0, sticky='w', pady=7)
        self.fields['model'] = ttk.Combobox(panel, textvariable=self.values['model'], values=tuple(MODELS),
                                            state='readonly')
        self.fields['model'].grid(row=7, column=1, sticky='ew', pady=8)
        self.model_details = self._text(panel, 8)
        ttk.Button(panel, text='Compare robot sizes', command=self.compare_sizes).grid(
            row=9, column=0, columnspan=2, sticky='w', pady=10)
        self.address_notice = self._text(panel, 10, self.preferences.load_error or ADDRESS_NOTICE)
        self.password_notice = self._text(panel, 11, color=theme.WARNING)
        self.error = self._text(panel, 12, color=theme.DANGER)
        ttk.Button(panel, text='Connect to robot', command=self.submit, style='Accent.TButton').grid(
            row=13, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        for name, field in self.fields.items():
            field.bind('<Return>', lambda _event: self.submit())
            self.values[name].trace_add('write', lambda *_, field=field: field.state(['!invalid']))

    def _build_address(self, panel):
        row = ttk.Frame(panel, style='Panel.TFrame')
        row.columnconfigure(0, weight=1)
        self.fields['ip'] = AddressField(row, self.services, textvariable=self.values['ip'], width=18)
        self.fields['ip'].grid(row=0, column=0, sticky='ew')
        ttk.Button(row, text='Save IP', command=self.save_address).grid(row=0, column=1, padx=(6, 0))
        self.forget_button = ttk.Button(row, text='Forget', command=self.forget_address)
        self.forget_button.grid(row=0, column=2, padx=(6, 0))
        return row

    def _text(self, panel, row, text='', color=None):
        label = ttk.Label(panel, text=text, wraplength=430, style='Panel.TLabel' if color else 'Muted.Panel.TLabel')
        if color:
            label.configure(foreground=color)
        label.grid(row=row, column=0, columnspan=2, sticky='w', pady=(0, 6))
        self._wrapped.append(label)
        return label

    def _wrap(self, width):
        for label in self._wrapped:
            label.configure(wraplength=max(240, width))

    def _build_offline(self):
        panel = ttk.Frame(self.content, padding=16, style='Card.TFrame')
        panel.grid(row=0, column=1, sticky='nsew')
        ttk.Label(panel, text='OFFLINE ANALYSIS', style='Section.Panel.TLabel').pack(anchor='w', pady=(0, 12))
        texts = [ttk.Label(panel, text=text, style='Muted.Panel.TLabel', wraplength=210) for text in (
            'Explore recorded data without a robot connection.',
            'Open saved logs or flight recordings. Inspect measurements, replay motion and export reports.')]
        texts[0].pack(anchor='w', fill='x', pady=(0, 8))
        for label, page in OFFLINE:
            button = ttk.Button(panel, text=label, command=lambda page=page: self.services.navigate(page))
            button.pack(fill='x', pady=(10, 0))
        ttk.Separator(panel).pack(fill='x', pady=20)
        texts[1].pack(anchor='w', fill='x')
        ttk.Label(panel, text=SHORTCUTS, style='Muted.Panel.TLabel').pack(anchor='w', pady=(20, 0))
        panel.bind('<Configure>', lambda event: event.widget is panel and [
            text.configure(wraplength=max(150, event.width - 32)) for text in texts])

    # State ---------------------------------------------------------------------------
    def _sync_forget(self):
        try:
            saved = normalize_address(self.values['ip'].get()) in self.preferences.addresses
        except ValueError:
            saved = False
        self.forget_button.configure(state='normal' if saved else 'disabled')

    def _sync_password(self):
        self.password_notice.configure(text='' if self.values['password'].get() else PASSWORD_NOTICE)

    def _sync_model(self):
        self.model_details.configure(text=model_summary(self.values['model'].get()))

    def _link_changed(self):
        """Live geometry may have replaced the selected model; the next connection starts from the right one."""
        link = self.services.link
        if link.active and self.values['model'].get() != link.settings.model:
            self.values['model'].set(link.settings.model)

    # Actions -------------------------------------------------------------------------
    def compare_sizes(self):
        return SizeCatalog(self, self.values['model'].get(), self.values['model'].set)

    def save_address(self):
        """Keep the typed address. False, with the reason on screen, when it cannot be saved."""
        try:
            address = self.preferences.add_address(self.values['ip'].get())
        except (ValueError, OSError) as error:
            self.address_notice.configure(text=str(error))
            self.fields['ip'].state(['invalid'])
            return False
        self.values['ip'].set(address)
        self.fields['ip'].state(['!invalid'])
        self.address_notice.configure(text=f'Saved {address} · Available in every robot IP list.')
        return True

    def forget_address(self):
        try:
            if self.preferences.remove_address(self.values['ip'].get()):
                self.address_notice.configure(text='Removed from saved IPs. The current connection is unchanged.')
        except (ValueError, OSError) as error:
            self.address_notice.configure(text=str(error))

    def submit(self):
        link = self.services.link
        if link.active:
            return
        try:
            settings = make_settings(**{name: value.get() for name, value in self.values.items()})
        except InvalidField as error:
            self.error.configure(text=str(error))
            self.fields[error.name].state(['invalid'])
            self.fields[error.name].focus_set()
            return
        self.error.configure(text='')
        self.save_address()  # a full or read-only list is explained here, and does not stop the connection
        self.fields['ip'].state(['!invalid'])
        link.connect(settings)
        self._connected()
