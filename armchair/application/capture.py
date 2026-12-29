"""The rolling window behind the live charts, and the optional recording fed by the same samples.

``add`` runs on the receiver thread; everything else is for the UI thread.
"""
import threading

import numpy as np

from armchair.domain.live_channels import CHANNELS, CLOCK_RESTART, COLUMN, HEADERS, TIMESTAMP


class LiveCapture:
    """``open_recording(available)`` starts a recording file for the streamed columns (adapters.recording_file)."""

    def __init__(self, open_recording, *, window_seconds=120., rate=125.):
        self._open_recording = open_recording
        self._layout = []
        start = 0
        for field, headers in CHANNELS:
            self._layout.append((field, slice(start, start + len(headers)), len(headers)))
            start += len(headers)
        self._ring = np.full((int(window_seconds * rate), len(HEADERS)), np.nan)
        self._count = 0
        self._lock = threading.Lock()
        self.recording = None

    def add(self, sample):
        row = np.full(len(HEADERS), np.nan)
        for field, columns, count in self._layout:
            value = sample.telemetry.get(field)
            if value is not None:
                row[columns] = value
        with self._lock:
            if self._count and row[0] < self._ring[(self._count - 1) % len(self._ring), 0] - CLOCK_RESTART:
                self._ring[:] = np.nan  # the robot restarted: its earlier times mean nothing on the new clock
            self._ring[self._count % len(self._ring)] = row
            self._count += 1
            if self.recording is not None and self.recording.active:
                self.recording.write(row)

    def reset(self):
        """Forget the displayed window: a new connection has a new time base."""
        with self._lock:
            self._ring[:] = np.nan
            self._count = 0

    @property
    def received(self):
        with self._lock:
            return self._count

    def snapshot(self, seconds, headers):
        """Chronological copies of the requested columns for the latest ``seconds``, keyed by header."""
        columns = [COLUMN[header] for header in (TIMESTAMP, *headers)]
        # Copy only these columns, so the receiver waits microseconds and not for the whole window.
        with self._lock:
            size = min(self._count, len(self._ring))
            end = self._count % len(self._ring)
            rows = (self._ring[:size, columns] if size < len(self._ring)
                    else np.concatenate((self._ring[end:, columns], self._ring[:end, columns])))
        if size:
            rows = rows[rows[:, 0] >= rows[-1, 0] - seconds]
        return {header: rows[:, index] for index, header in enumerate((TIMESTAMP, *headers))}

    def sample_rate(self):
        """Measured stream rate in Hz from the most recent samples, or None."""
        steps = np.diff(self.snapshot(2., ())[TIMESTAMP][-64:])
        steps = steps[steps > 0]
        return float(1 / np.median(steps)) if len(steps) else None

    # Recording -------------------------------------------------------------------------
    @property
    def is_recording(self):
        return self.recording is not None and self.recording.active

    @property
    def has_unsaved(self):
        return self.recording is not None and not self.recording.saved

    def start_recording(self):
        with self._lock:
            if self.is_recording:
                return self.recording
            if not self._count:
                raise ValueError('No live data yet. Wait for the robot stream before recording.')
            if self.has_unsaved:
                raise ValueError('Save or discard the previous recording first.')
            latest = self._ring[(self._count - 1) % len(self._ring)]
            self.recording = self._open_recording(np.isfinite(latest))
            return self.recording

    def stop_recording(self, reason=''):
        with self._lock:
            if self.recording is not None:
                self.recording.stop(reason)

    def discard_recording(self):
        with self._lock:
            recording, self.recording = self.recording, None
        if recording is not None:
            recording.discard()
