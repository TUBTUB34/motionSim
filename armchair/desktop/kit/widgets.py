"""Small widgets shared by the pages."""
import time
import tkinter as tk
from tkinter import ttk

from armchair.application.jobs import Refused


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

    def configure(self, cnf=None, **options):
        if 'state' in options:
            self._hint.state(['disabled' if options['state'] == 'disabled' else '!disabled'])
        return super().configure(cnf, **options)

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


class RobotLine(ttk.Frame):
    """Names the robot that a page downloads from (CON-06). ``stacked`` puts the button below, for a sidebar."""

    def __init__(self, parent, services, *, stacked=False):
        surface = 'Panel.' if stacked else ''
        super().__init__(parent, style=f'{surface}TFrame')
        self._services = services
        self.text = ttk.Label(self, style=f'{surface}TLabel', wraplength=220 if stacked else 700)
        self.text.pack(**({'anchor': 'w', 'pady': (0, 6)} if stacked else {'side': 'left'}))
        self.button = ttk.Button(self, command=services.choose_robot)
        self.button.pack(**({'fill': 'x'} if stacked else {'side': 'left', 'padx': 12}))
        observe(self, services.link.changed, self._sync)
        self._sync()

    def credentials(self):
        """The login to use now. Without one, the robot panel opens and Refused says what is missing."""
        try:
            return self._services.link.credentials()
        except Refused as reason:
            self._services.choose_robot(str(reason))
            raise

    def set_enabled(self, enabled):
        self.button.configure(state='normal' if enabled else 'disabled')

    def _sync(self):
        settings = self._services.link.settings
        self.text.configure(text=f'Robot {settings.ip}' + ('' if settings.password else ' · no SSH password')
                            if settings else 'No robot chosen')
        self.button.configure(text='Change robot…' if settings else 'Choose robot…')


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
