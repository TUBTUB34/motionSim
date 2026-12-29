"""How robots are drawn: alignment, overlays and the tool preview. The choices last for the session."""
import tkinter as tk
from tkinter import ttk

from armchair.application.view_options import OVERLAYS
from armchair.desktop.kit.theme import ScrollableFrame
from armchair.desktop.kit.widgets import observe
from armchair.domain.robots import VIEW_FRAMES
from armchair.domain.tooling import TCP_SOURCES, TOOLS


class OptionsPanel(ScrollableFrame):
    def __init__(self, parent, services):
        super().__init__(parent, padding=16)
        self.options = services.view
        ttk.Label(self.content, text='View options', style='Title.TLabel').pack(anchor='w', padx=12, pady=(0, 4))
        ttk.Label(self.content, text='Camera alignment, recorded overlays and tool visualization',
                  style='Muted.TLabel').pack(anchor='w', padx=12, pady=(0, 16))
        self._build_alignment()
        self._build_overlays()
        self._build_tool()
        observe(self, self.options.changed, self._sync)
        self._sync()

    def _choice(self, parent, option, values, width):
        """A selector whose choice is stored as ``option``, also when the same value is chosen again."""
        box = ttk.Combobox(parent, values=values, state='readonly', width=width)
        box.bind('<<ComboboxSelected>>', lambda _event: self.options.update(**{option: box.get()}))
        return box

    def _build_alignment(self):
        row = ttk.Frame(self.content, padding=(12, 0, 12, 12))
        row.pack(fill='x')
        ttk.Label(row, text='Align view to:').pack(side='left', padx=(0, 8))
        self.frame = self._choice(row, 'frame', VIEW_FRAMES, 20)
        self.frame.pack(side='left')

    def _build_overlays(self):
        box = ttk.LabelFrame(self.content, text='Display overlays', padding=(8, 4))
        box.pack(fill='x', padx=12, pady=(0, 10))
        self.overlays = {name: tk.BooleanVar() for name in OVERLAYS}
        for index, (name, label) in enumerate(OVERLAYS.items()):
            ttk.Checkbutton(box, text=label, variable=self.overlays[name], command=self._overlay_toggled).grid(
                row=index // 2, column=index % 2, sticky='w', padx=(0, 12), pady=2)
        box.columnconfigure((0, 1), weight=1)
        for row, (text, shown) in enumerate((('Hide all overlays', ()), ('Show all overlays', OVERLAYS))):
            ttk.Button(box, text=text, command=lambda shown=shown: self.options.update(overlays=set(shown))).grid(
                row=row, column=2, sticky='ew', pady=2)

    def _overlay_toggled(self):
        self.options.update(overlays={name for name, shown in self.overlays.items() if shown.get()})

    def _build_tool(self):
        box = ttk.LabelFrame(self.content, text='Tool preview', padding=12)
        box.pack(fill='x', padx=12)
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text='Preview tool:').grid(row=0, column=0, sticky='w', padx=(0, 12))
        self.tool = self._choice(box, 'tool', TOOLS, 29)
        self.tool.grid(row=0, column=1, sticky='w')
        ttk.Label(box, text='Gripper: closed').grid(row=1, column=0, sticky='w', padx=(0, 12), pady=12)
        gripper = ttk.Frame(box)
        gripper.grid(row=1, column=1, sticky='ew')
        self.opening = ttk.Scale(gripper, from_=0, to=1, length=180, value=self.options.gripper_opening,
                                 command=lambda value: self.options.update(gripper_opening=float(value)))
        self.opening.pack(side='left')
        ttk.Label(gripper, text='open').pack(side='left', padx=8)
        ttk.Label(gripper, text='Visual preview only', style='Muted.TLabel').pack(side='left', padx=12)
        ttk.Label(box, text='Tool working point:').grid(row=2, column=0, sticky='w', padx=(0, 12))
        self.working_point = self._choice(box, 'tool_tcp_source', TCP_SOURCES, 20)
        self.working_point.grid(row=2, column=1, sticky='w')
        ttk.Label(box, text='Live TCP aligns the working point; tool keeps its flange orientation.',
                  style='Muted.TLabel', wraplength=650).grid(row=3, column=0, columnspan=2, sticky='w', pady=(10, 0))

    def _sync(self):
        options = self.options
        self.frame.set(options.frame)
        self.tool.set(options.tool)
        self.working_point.set(options.tool_tcp_source)
        for name, shown in self.overlays.items():
            shown.set(name in options.overlays)
        self.opening.configure(state='normal' if 'gripper' in options.tool.lower() else 'disabled')
