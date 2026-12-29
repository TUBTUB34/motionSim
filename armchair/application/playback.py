"""The loaded recording and its playhead, shared by Flight reports, the Simulator and the separate window."""
import time

from armchair.application.signals import Signal
from armchair.domain.playback import PlaybackTimeline, sample_at

SPEEDS = (.25, .5, 1., 2., 4.)


class Playback:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._last = None
        self.report = None
        self.timeline = None
        self.loaded = Signal()   # another recording (or none) is shown
        self.moved = Signal()    # the playhead moved, or play/pause/speed changed

    @property
    def elapsed(self):
        return self.timeline.elapsed if self.timeline else 0.

    @property
    def playing(self):
        return self.timeline is not None and self.timeline.playing

    def load(self, report):
        self.report = report
        self.timeline = PlaybackTimeline(report) if report is not None else None
        self._last = None
        self.loaded.emit()
        self.moved.emit()

    def sample(self):
        """The recorded pose at the playhead, or None where the recording has a gap."""
        return sample_at(self.report, self.elapsed) if self.report is not None else None

    def seek(self, elapsed):
        if self.timeline:
            self.timeline.seek(elapsed)
            self.moved.emit()

    def toggle(self):
        self.pause() if self.playing else self.play()

    def play(self):
        if self.timeline:
            self.timeline.play()
            self._last = self._clock()
            self.moved.emit()

    def pause(self):
        if self.playing:
            self.timeline.pause()
            self.moved.emit()

    def restart(self):
        if self.timeline:
            self.timeline.restart()
            self.moved.emit()

    def set_speed(self, speed):
        if self.timeline:
            self.timeline.speed = float(speed)
            self.moved.emit()

    def tick(self):
        """Advance by the real time since the last tick. Called by the UI timer."""
        if not self.playing:
            return
        now = self._clock()
        self.timeline.tick(max(0., now - self._last))
        self._last = now
        self.moved.emit()
