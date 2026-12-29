"""Mounting corrections made on screen, kept per live robot and per recording. They change the display only and are never saved."""
from armchair.application.signals import Signal

LIVE = 'live'


def recording_key(report):
    """Each recording has its own correction, so none is ever drawn with the connected robot's."""
    return f'recording:{report.path}' if report is not None else None


class Mountings:
    def __init__(self):
        self._angles = {}
        self.changed = Signal()

    def get(self, key):
        """(base, tilt) in radians, or None to use the saved mounting."""
        return self._angles.get(key)

    def set(self, key, angles):
        if angles is None:
            self._angles.pop(key, None)
        else:
            self._angles[key] = tuple(angles)
        self.changed.emit(key)
