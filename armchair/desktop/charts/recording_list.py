"""The project's recordings, newest first and grouped by day and robot, named by time and program."""
from itertools import groupby
from tkinter import ttk

from armchair.desktop.kit.theme import style_tree
from armchair.domain.recording_text import day_text

WIDTH = 270


class RecordingList(ttk.Frame):
    """``chosen(path)`` is called when the user picks a recording."""

    def __init__(self, parent, chosen):
        super().__init__(parent)
        self._chosen = chosen
        self.recordings = []
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.title = ttk.Label(self, style='Section.TLabel')
        self.title.grid(row=0, column=0, sticky='w', pady=(0, 6))
        self.tree = style_tree(ttk.Treeview(self, show='tree', selectmode='browse', height=5))
        self.tree.column('#0', width=WIDTH, minwidth=WIDTH)
        self.tree.grid(row=1, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(self, command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', self._picked)
        self._shown = None

    def fill(self, recordings):
        self.recordings = recordings
        self.title.configure(text=f'{len(recordings)} IN THIS PROJECT')
        self.tree.delete(*self.tree.get_children())
        several = len({recording.robot for recording in recordings if recording.robot}) > 1
        for day, group in groupby(recordings, lambda recording: recording.time.date()):
            branches = {}
            for recording in group:
                robot = recording.robot if several else ''
                if robot not in branches:
                    branches[robot] = self.tree.insert('', 'end', text=_join(day_text(day), robot), open=True)
                self.tree.insert(branches[robot], 'end', iid=str(recording.path), text=_join(
                    f'{recording.time:%H:%M:%S}', recording.program or _plain_name(recording.path)))
        self.select(self._shown)

    def select(self, path):
        """Mark the recording that is open, which may come from elsewhere."""
        self._shown = path
        if path is not None and self.tree.exists(str(path)):
            self.tree.selection_set(str(path))
            self.tree.see(self.tree.parent(str(path)))  # its heading too, when both fit
            self.tree.see(str(path))
        else:
            self.tree.selection_set(())

    def _picked(self, _event):
        chosen = self.tree.selection()
        if chosen and not self.tree.get_children(chosen[0]) and chosen[0] != str(self._shown):
            path = next(recording.path for recording in self.recordings if str(recording.path) == chosen[0])
            self._shown = path
            self._chosen(path)


def _join(*parts):
    return ' · '.join(filter(None, parts))


def _plain_name(path):
    """The name of a recording that was saved by hand; the controller's own names only repeat the time."""
    return '' if path.stem.startswith(('recording20', 'flight-recording20')) else path.stem
