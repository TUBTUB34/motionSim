"""Keeps one robot stream alive: reads samples, reopens a dropped stream, and slows down for weak links."""
from dataclasses import dataclass, field
import time
from types import MappingProxyType
from typing import Mapping

DATA_TIMEOUT = 60.   # silence, or failed reopening, for this long means the connection is lost
STALE_AFTER = 2.     # silence for this long means the link is slow, not broken
RATES = (125., 50., 25., 10.)
RETRY_EVERY = 2.
STEADY_AFTER = 120.  # a link that drops again sooner than this gets a lower rate


@dataclass(frozen=True)
class RobotSample:
    timestamp: float
    joints: tuple
    tcp_pose: tuple
    received_at: float
    telemetry: Mapping = field(default_factory=lambda: MappingProxyType({}))


class LiveStream:
    """``open_client(ip, rate)`` returns an unconnected client with connect(), receive() and close().

    ``run`` is a job. The controller closes a stream that its client or the link cannot keep up with while
    the robot itself stays up, so only a stream that has worked is reopened: a robot that never streamed
    fails at once with the real reason. "Worked" means a received sample, not an accepted connection.
    """
    def __init__(self, ip, open_client, sink):
        self.ip = ip
        self.latest = None        # replaced whole, so the UI thread can read it without a lock
        self.rate = RATES[0]
        self.reopened = 0
        self.drop_reason = ''     # set while the stream is being reopened
        self._open_client = open_client
        self._sink = sink
        self._client = None
        self._connected_at = 0.
        self._give_up_at = None

    def run(self, job):
        job.on_cancel(self._close)
        try:
            self._connect(job)
            while True:
                job.check()
                try:
                    sample = self._client.receive()
                except ConnectionError as error:
                    job.check()
                    if self.latest is None:
                        raise
                    self._reopen(job, error)
                    continue
                first = self.latest is None
                self._give_up_at = None
                self.latest = sample
                self._sink(sample)
                if first:
                    job.emit('streaming')
        finally:
            self._close()

    def _connect(self, job):
        self._client = self._open_client(self.ip, self.rate)
        job.check()  # a cancel during construction would otherwise miss this client
        self._client.connect()
        self._connected_at = time.monotonic()

    def _close(self):
        client = self._client
        if client is not None:
            client.close()

    def _reopen(self, job, error):
        reason = self.drop_reason = str(error) or type(error).__name__
        now = time.monotonic()
        up_for = now - self._connected_at
        if self.reopened and up_for < STEADY_AFTER:
            self.rate = RATES[min(RATES.index(self.rate) + 1, len(RATES) - 1)]
        if self._give_up_at is None:
            self._give_up_at = now + DATA_TIMEOUT
        if up_for < RETRY_EVERY:
            job.wait(RETRY_EVERY)  # never hammer a robot that accepts and then drops
        while True:
            self._close()
            if time.monotonic() >= self._give_up_at:
                raise ConnectionError(f'{reason} Reconnecting failed for {DATA_TIMEOUT:.0f} s.')
            try:
                self._connect(job)
            except OSError as retry:
                job.check()
                if time.monotonic() + RETRY_EVERY >= self._give_up_at:
                    raise ConnectionError(f'{reason} Reconnecting failed for {DATA_TIMEOUT:.0f} s: {retry}') from retry
                job.wait(RETRY_EVERY)
                continue
            self.reopened += 1
            self.drop_reason = ''
            job.emit('reopened', self.rate)
            return
