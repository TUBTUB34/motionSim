"""The program script saved with a recording, following the playhead."""
import tkinter as tk
from tkinter import ttk

from armchair.desktop.kit import theme

NO_SCRIPT = 'No program script in this recording'
SHORT = 560  # pixels of page height below which only the heading fits


class ScriptPanel(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, style='Card.TFrame', padding=1)
        self._line, self._count = None, 0
        self.columnconfigure(0, weight=1)
        heading = ttk.Frame(self, style='Panel.TFrame', padding=(12, 6))
        heading.grid(row=0, column=0, sticky='ew')
        heading.columnconfigure(2, weight=1)
        ttk.Label(heading, text='SYNCHRONIZED SCRIPT', style='Panel.TLabel', foreground=theme.ACCENT,
                  font=theme.font(8, 'bold')).grid(row=0, column=0, sticky='w')
        self.name = ttk.Label(heading, style='Panel.TLabel', font=theme.font(10, 'bold'))
        self.name.grid(row=0, column=1, sticky='w', padx=10)
        self.position = ttk.Label(heading, style='Muted.Panel.TLabel', font=theme.font(9), anchor='e')
        self.position.grid(row=0, column=2, sticky='e', padx=(0, 10))
        self.following = tk.BooleanVar(value=True)
        ttk.Checkbutton(heading, text='Follow script', variable=self.following, style='Panel.TCheckbutton',
                        command=self._reveal).grid(row=0, column=3)
        self.text = tk.Text(self, wrap='none', height=4, width=32, font=theme.font(10, mono=True))
        theme.style_text(self.text)
        self.text.grid(row=1, column=0, sticky='ew')
        self.text.tag_configure('number', foreground=theme.MUTED)
        self.text.tag_configure('current', foreground=theme.INK, background=theme.SELECTED)
        self.show('')

    def show(self, script):
        lines = script.splitlines()
        self._count = len(lines)
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        for number, line in enumerate(lines, 1):
            self.text.insert('end', f'{number:5d}  ', 'number', line + '\n')
        if not lines:
            self.text.insert('end', 'This recording does not include a program script.')
        self.text.configure(state='disabled')
        self.name.configure(text='polyscope.in.memory.program' if lines else NO_SCRIPT)
        self._line = None
        self.follow(None)

    def follow(self, line):
        """Highlight the recorded script line, or none where it was not recorded."""
        self.position.configure(text='Script line unavailable' if line is None else f'Script line {line}')
        if line != self._line:
            self._line = line
            self.text.tag_remove('current', '1.0', 'end')
            if line is not None and line <= self._count:
                self.text.tag_add('current', f'{line}.0', f'{line + 1}.0')
                if self.following.get():
                    self._reveal()

    def _reveal(self):
        if self._line is not None and self._line <= self._count:
            self.text.yview(max(self._line - 2, 0))  # keep one line of context above

    def fit(self, height):
        """Give the charts priority on short pages, down to the line number alone, and the script more on tall ones."""
        lines = min(9, max(2, (height - 640) // 70))
        if int(self.text.cget('height')) != lines:
            self.text.configure(height=lines)
        (self.text.grid_remove if height < SHORT else self.text.grid)()
