"""Every controller reading, grouped, as last received."""
from tkinter import ttk

from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import refresh_while_visible
from armchair.domain.telemetry import (BASE_FIELDS, ROBOT_FLAGS, ROBOT_MODES, RUNTIME_STATES, SAFETY_FLAGS,
                                       SAFETY_MODES, STATUS_FIELDS, enum_text, format_value)

FIELDS = BASE_FIELDS + STATUS_FIELDS
GROUPS = ('Controller', 'Safety', 'Motion', 'Joints', 'TCP', 'Electrical', 'I/O', 'Tool', 'Payload')
FLAGS = {'robot_status_bits': ROBOT_FLAGS, 'safety_status_bits': SAFETY_FLAGS}
SUMMARY = (('robot_mode', 'ROBOT', ROBOT_MODES), ('safety_status', 'SAFETY', SAFETY_MODES),
           ('runtime_state', 'PROGRAM', RUNTIME_STATES))
WAITING = 'Waiting for data'


class StatusPanel(ttk.Frame):
    def __init__(self, parent, services):
        super().__init__(parent, padding=16)
        self.link = services.link
        self._texts = {}
        ttk.Label(self, text='Controller status', style='Title.TLabel').pack(anchor='w')
        ttk.Label(self, text='Live RTDE outputs · Unsupported fields are marked unavailable',
                  style='Muted.TLabel').pack(anchor='w', pady=(4, 12))
        self._build_summary()
        ttk.Label(self, text='Values are the last received snapshot. Check connection freshness above before '
                  'interpreting them.', style='Muted.TLabel', wraplength=850).pack(
            side='bottom', anchor='w', pady=(10, 0))
        self._build_tree()
        refresh_while_visible(self, services, self.refresh)

    def _build_summary(self):
        cards = ttk.Frame(self)
        cards.pack(fill='x', pady=(0, 14))
        self.summary = {}
        for column, (name, title, _states) in enumerate(SUMMARY):
            card = ttk.Frame(cards, padding=12, style='Card.TFrame')
            card.grid(row=0, column=column, sticky='nsew', padx=(0, 8))
            cards.columnconfigure(column, weight=1)
            ttk.Label(card, text=title, style='Section.Panel.TLabel').pack(anchor='w')
            label = self.summary[name] = ttk.Label(card, text=WAITING, style='Title.Panel.TLabel', wraplength=250)
            label.pack(anchor='w', pady=(4, 0))
            card.bind('<Configure>', lambda event, label=label: label.configure(wraplength=max(120, event.width - 24)))

    def _build_tree(self):
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree = theme.style_tree(ttk.Treeview(body, columns=('value',), show='tree headings', selectmode='browse'))
        self.tree.heading('#0', text='Signal')
        self.tree.heading('value', text='Controller value')
        self.tree.column('#0', width=310, minwidth=240, stretch=False)
        self.tree.column('value', width=720, minwidth=380)
        vertical = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        horizontal = ttk.Scrollbar(body, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        for group in GROUPS:
            self.tree.insert('', 'end', iid=group, text=group, open=True, tags=('group',))
        for field in FIELDS:
            self.tree.insert(field.group, 'end', iid=field.name, text=field.label, values=(WAITING,))
            for bit, label in enumerate(FLAGS.get(field.name, ())):
                self.tree.insert(field.name, 'end', iid=f'{field.name}.{bit}', text=label, values=(WAITING,))

    def refresh(self):
        """Before the first sample of a connection nothing is known, also when an earlier robot was shown."""
        sample = self.link.sample
        values = sample.telemetry if sample else {}
        for field in FIELDS:
            value = values.get(field.name)
            self._set(field.name, format_value(field, value, values) if sample else WAITING, missing=value is None)
            for bit in range(len(FLAGS.get(field.name, ()))):
                flag = 'Unavailable' if value is None else 'Yes' if value & (1 << bit) else 'No'
                self._set(f'{field.name}.{bit}', flag if sample else WAITING)
        for name, _title, states in SUMMARY:
            value = values.get(name)
            if name == 'safety_status' and value is None:
                value = values.get('safety_mode')
            text, color = enum_text(value, states), theme.INK
            if sample is None:
                text = WAITING
            elif not self.link.fresh:
                text, color = 'Last: ' + text, theme.MUTED
            elif name == 'safety_status' and value is not None:
                color = theme.SUCCESS if value == 1 else theme.WARNING
            self.summary[name].configure(text=text, foreground=color)

    def _set(self, item, text, missing=False):
        if self._texts.get(item) != text:
            self._texts[item] = text
            self.tree.item(item, values=(text,), tags=('unavailable',) if missing else ())
