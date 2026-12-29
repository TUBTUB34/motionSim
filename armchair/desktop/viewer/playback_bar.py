"""Play, restart, speed and scrubbing of the shared playhead."""
import tkinter as tk
from tkinter import ttk

from armchair.application.playback import SPEEDS
from armchair.desktop.kit import theme

SCRUB_STEP = .001


class PlaybackBar(ttk.Frame):
    def __init__(self, parent, playback):
        super().__init__(parent, style='Toolbar.TFrame', padding=(16, 10))
        self._playback = playback
        self.columnconfigure(3, weight=1)
        self.play = ttk.Button(self, text='Play', width=7, style='Accent.TButton', command=playback.toggle)
        self.play.grid(row=0, column=0)
        self.restart = ttk.Button(self, text='Restart', command=playback.restart)
        self.restart.grid(row=0, column=1, padx=8)
        self.speed = ttk.Combobox(self, values=[f'{speed:g}×' for speed in SPEEDS], state='readonly', width=5)
        self.speed.grid(row=0, column=2, padx=(0, 10))
        self.speed.bind('<<ComboboxSelected>>', lambda _event: playback.set_speed(SPEEDS[self.speed.current()]))
        self.scrubber = tk.Scale(self, from_=0, to=1, resolution=SCRUB_STEP, orient='horizontal', showvalue=False,
                                 command=self._scrubbed, background=theme.PANEL, foreground=theme.INK,
                                 troughcolor=theme.BACKGROUND, highlightthickness=1, sliderlength=15,
                                 highlightbackground=theme.PANEL, highlightcolor=theme.ACCENT, takefocus=True,
                                 activebackground=theme.ACCENT, borderwidth=0)
        self.scrubber.grid(row=0, column=3, sticky='ew')
        self.clock = ttk.Label(self, style='Panel.TLabel', width=20, anchor='e')
        self.clock.grid(row=0, column=4, padx=(10, 0))
        self.set_enabled(False)
        self.follow()

    def set_enabled(self, enabled):
        for control in (self.play, self.restart, self.scrubber):
            control.configure(state='normal' if enabled else 'disabled')

    def follow(self):
        """Show the playhead as it is now."""
        playback = self._playback
        duration = playback.report.duration if playback.report else 0.
        state = str(self.scrubber.cget('state'))
        self.scrubber.configure(state='normal', to=max(duration, SCRUB_STEP))  # a disabled scale ignores set()
        self.scrubber.set(playback.elapsed)
        self.scrubber.configure(state=state)
        self.play.configure(text='Pause' if playback.playing else 'Play')
        self.speed.set(f'{playback.timeline.speed if playback.timeline else 1.:g}×')
        self.clock.configure(text=f'{playback.elapsed:.3f} / {duration:.3f} s')

    def _scrubbed(self, value):
        # Tk calls this later for set() as well. Only a real drag differs from the playhead by a step or more.
        if abs(float(value) - self._playback.elapsed) >= .6 * SCRUB_STEP:
            self._playback.pause()
            self._playback.seek(float(value))
