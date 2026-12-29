"""Compare published robot sizes and choose the model to connect as."""
import tkinter as tk
from tkinter import ttk

from armchair import APP_NAME
from armchair.desktop.kit import theme
from armchair.domain.model_catalog import ROBOT_SIZES
from armchair.domain.robots import MODELS

NOMINAL = ('Nominal model geometry. Extended payload ratings depend on manufacturer conditions and controller '
           'configuration.')
COLUMNS = (('model', 'Model', 140), ('family', 'Family', 110), ('reach', 'Reach', 100),
           ('payload', 'Rated payload', 190), ('geometry', 'Simulator', 160))


class SizeCatalog(tk.Toplevel):
    """``choose(model)`` is called for a model that can be simulated."""

    def __init__(self, parent, model, choose):
        super().__init__(parent, background=theme.BACKGROUND)
        self._choose = choose
        self.title(f'Robot sizes · {APP_NAME}')
        self.geometry('960x700')
        self.minsize(820, 580)
        self.transient(parent.winfo_toplevel())
        panel = ttk.Frame(self, padding=24)
        panel.pack(fill='both', expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        ttk.Label(panel, text='Find your robot', style='Title.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(panel, style='Muted.TLabel', wraplength=740, text='Published reach and payload · '
                  f'{len(MODELS)} models with verified 3D geometry · Checked 9 Oct 2026').grid(
            row=1, column=0, sticky='w', pady=(6, 18))
        self._build_table(panel)
        self.details = ttk.Label(panel, wraplength=860, style='Muted.TLabel')
        self.details.grid(row=3, column=0, sticky='ew', pady=(12, 8))
        panel.bind('<Configure>', lambda event: self.details.configure(wraplength=max(300, event.width - 48)))
        self.source = tk.StringVar()
        ttk.Entry(panel, state='readonly', textvariable=self.source).grid(row=4, column=0, sticky='ew')
        actions = ttk.Frame(panel)
        actions.grid(row=5, column=0, sticky='ew', pady=(12, 0))
        self.use_button = ttk.Button(actions, text='Use selected model', style='Accent.TButton', command=self.use)
        self.use_button.pack(side='right')
        ttk.Button(actions, text='Close', command=self.destroy).pack(side='left')
        self.bind('<Escape>', lambda _event: self.destroy())
        self.tree.selection_set(model)
        self.tree.see(model)

    def _build_table(self, panel):
        frame = ttk.Frame(panel)
        frame.grid(row=2, column=0, sticky='nsew')
        self.tree = theme.style_tree(ttk.Treeview(frame, columns=[name for name, *_ in COLUMNS], show='headings',
                                                  selectmode='browse'))
        for name, label, width in COLUMNS:
            self.tree.heading(name, text=label)
            self.tree.column(name, width=width, minwidth=75)
        scrollbar = ttk.Scrollbar(frame, command=self.tree.yview)
        scrollbar.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side='left', fill='both', expand=True)
        for model, size in ROBOT_SIZES.items():
            known = model in MODELS
            self.tree.insert('', 'end', iid=model, tags=() if known else ('unavailable',),
                             values=(model, size.family, f'{size.reach_mm:,} mm', size.payload,
                                     'Available' if known else 'Reference only'))
        self.tree.bind('<<TreeviewSelect>>', lambda _event: self._show_details())
        for event in ('<Double-1>', '<Return>'):
            self.tree.bind(event, lambda _event: self.use())

    def _selected(self):
        return next(iter(self.tree.selection()), None)

    def _show_details(self):
        model = self._selected()
        self.use_button.configure(state='normal' if model in MODELS else 'disabled')
        if model:
            self.details.configure(text=ROBOT_SIZES[model].note or NOMINAL)
            self.source.set(ROBOT_SIZES[model].source)

    def use(self):
        model = self._selected()
        if model in MODELS:
            self._choose(model)
            self.destroy()
