"""A read-only table that fits its columns to the page instead of scrolling sideways."""
from tkinter import font as font_module, ttk

from armchair.desktop.kit.theme import style_tree


class DataTable(ttk.Frame):
    """``columns`` maps each heading to its share of the width. ``tree`` is the Treeview, for selection and bindings."""

    def __init__(self, parent, columns, *, height=5):
        super().__init__(parent)
        self._shares, self._fixed = dict(columns), {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree = style_tree(ttk.Treeview(self, columns=tuple(columns), show='headings', height=height,
                                            selectmode='browse'))
        for name in columns:
            self.tree.heading(name, text=name)
            self.tree.column(name, width=columns[name], minwidth=60)
        self.tree.grid(row=0, column=0, sticky='nsew')
        for orient, view, setter, place in (
                ('vertical', self.tree.yview, 'yscrollcommand', dict(row=0, column=1, sticky='ns')),
                ('horizontal', self.tree.xview, 'xscrollcommand', dict(row=1, column=0, sticky='ew'))):
            bar = ttk.Scrollbar(self, orient=orient, command=view)
            bar.grid(**place)
            self.tree.configure({setter: bar.set})
        self.tree.bind('<Configure>', lambda event: self._fit(event.width))

    def fill(self, rows, *, whole=None):
        """Replace the rows, identified by index. The column named ``whole`` is never narrower than its text."""
        rows = list(rows)
        self.tree.delete(*self.tree.get_children())
        for index, values in enumerate(rows):
            self.tree.insert('', 'end', iid=str(index), values=values, tags=('odd' if index % 2 else 'even',))
        if whole:
            column = list(self._shares).index(whole)
            measure = font_module.nametofont('TkDefaultFont', root=self).measure
            self._fixed[whole] = max([self._shares[whole], *(measure(values[column]) + 16 for values in rows)])
            self._fit(self.tree.winfo_width())

    def _fit(self, width):
        shares = {name: share for name, share in self._shares.items() if name not in self._fixed}
        available = max(1, width - 4) - sum(self._fixed.values())
        for name in self._shares:
            width = self._fixed.get(name) or max(60, int(available * shares[name] / sum(shares.values())))
            self.tree.column(name, width=width)
