"""Small widgets shared by the pages."""
import time
import tkinter as tk
from tkinter import ttk

from armchair.application.robot_link import DEFAULT_USERNAME


def observe(widget, signal, listener):
    """Listen for as long as ``widget`` exists."""
    disconnect = signal.connect(listener)
    widget.bind('<Destroy>', lambda event: disconnect() if event.widget is widget else None, add='+')


def refresh_while_visible(widget, services, action, interval=.2):
    """Call ``action`` at most every ``interval`` seconds, only while ``widget`` is on screen (NFR-08)."""
    due = 0.

    def tick():
        nonlocal due
        now = time.monotonic()
        if now >= due and widget.winfo_viewable():
            due = now + interval
            action()
    observe(widget, services.ticked, tick)


class HintEntry(ttk.Entry):
    """Shows a hint while empty, without putting it into the value."""

    def __init__(self, parent, *, textvariable, hint='', **options):
        super().__init__(parent, textvariable=textvariable, **options)
        self._variable = textvariable
        self._hint = ttk.Label(self, text=hint, style='Hint.TLabel', cursor='xterm')
        self._hint.bind('<Button-1>', lambda _event: self.focus_set())
        self._trace = textvariable.trace_add('write', self._show_hint)
        self._show_hint()

    def _show_hint(self, *_):
        if self._variable.get():
            self._hint.place_forget()
        else:
            self._hint.place(x=11, rely=.5, anchor='w')

    def destroy(self):
        self._variable.trace_remove('write', self._trace)
        super().destroy()


class AddressField(ttk.Combobox):
    """An editable robot address backed by the saved addresses."""

    def __init__(self, parent, services, **options):
        super().__init__(parent, **options)
        self._preferences = services.preferences
        self._disconnect = self._preferences.changed.connect(self._refresh)
        self.bind('<<ComboboxSelected>>', lambda _event: self.state(['!invalid']), add='+')
        self._refresh()

    def _refresh(self):
        self.configure(values=self._preferences.addresses)

    def destroy(self):
        self._disconnect()
        super().destroy()


class ConnectionForm(ttk.Frame):
    """Robot address and SSH login for a page that downloads.

    While a robot is connected the fields are hidden and its identity is used (CON-06); offline they are shown.
    ``stacked`` puts one field per row, for a sidebar panel.
    """
    def __init__(self, parent, services, *, stacked=False):
        surface = 'Panel.' if stacked else ''
        super().__init__(parent, style=f'{surface}TFrame')
        self._link = services.link
        saved = services.preferences.addresses
        self.ip = tk.StringVar(value=saved[0] if saved else '')
        self.username = tk.StringVar(value=DEFAULT_USERNAME)
        self.password = tk.StringVar()
        self.columnconfigure(0, weight=1)
        self._shared = ttk.Label(self, style=f'Muted.{surface}TLabel', wraplength=250 if stacked else 800)
        self._fields = ttk.Frame(self, style=f'{surface}TFrame')
        self._entries = (AddressField(self._fields, services, textvariable=self.ip, width=16),
                         ttk.Entry(self._fields, textvariable=self.username, width=12),
                         ttk.Entry(self._fields, textvariable=self.password, width=18, show='•'))
        for column, (caption, entry) in enumerate(zip(('Robot IP', 'SSH user', 'Password'), self._entries)):
            label = ttk.Label(self._fields, text=caption, style=f'{surface}TLabel')
            if stacked:
                label.pack(anchor='w', pady=(3, 2))
                entry.pack(fill='x')
                continue
            label.grid(row=0, column=column * 2, padx=(0, 6))
            entry.grid(row=0, column=column * 2 + 1, padx=(0, 12), sticky='ew')
            self._fields.columnconfigure(column * 2 + 1, weight=1)
        self._disconnect = self._link.changed.connect(self._sync)
        self._sync()

    def credentials(self):
        """The identity to use now. Raises Refused or ValueError with a message for the user."""
        return self._link.credentials(self.ip.get(), self.username.get(), self.password.get())

    def set_enabled(self, enabled):
        for entry in self._entries:
            entry.configure(state='normal' if enabled else 'disabled')

    def _sync(self):
        if self._link.active:
            settings = self._link.settings
            text = f'Using simulator connection: {settings.ip} · {settings.username}'
            if not settings.password:
                text += '\nAdd an SSH password in Simulator → Connection to download files.'
            self._shared.configure(text=text)
            self._fields.grid_remove()
            self._shared.grid(row=0, column=0, sticky='w')
        else:
            self._shared.grid_remove()
            self._fields.grid(row=0, column=0, sticky='ew')

    def destroy(self):
        self._disconnect()
        super().destroy()


class JobProgress(ttk.Progressbar):
    """Moves while the amount of work is unknown and fills once it is known."""

    def begin(self):
        self.configure(mode='indeterminate')
        self.start(15)

    def show(self, fraction):
        if fraction is None:
            self.begin()
        else:
            self.stop()
            self.configure(mode='determinate', value=fraction * 100)

    def end(self):
        self.show(0)


class TextPanel(ttk.Frame):
    """Read-only, scrollable text."""

    def __init__(self, parent, **options):
        from armchair.desktop.kit.theme import style_text
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.text = tk.Text(self, wrap='word', padx=12, pady=12, **options)
        style_text(self.text)
        scroll = ttk.Scrollbar(self, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set, state='disabled')
        self.text.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')

    def set(self, content):
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', content)
        self.text.configure(state='disabled')

    def append(self, content):
        self.text.configure(state='normal')
        self.text.insert('end', content + '\n\n')
        self.text.see('end')
        self.text.configure(state='disabled')
