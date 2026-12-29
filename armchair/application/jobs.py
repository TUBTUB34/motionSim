"""The one place where long work runs: threads, cancellation, questions, redaction and delivery.

A job is a plain function ``work(job)``. It runs on its own thread, calls ``job.check()`` at
checkpoints, and returns its result. Everything it reports is delivered on the UI thread by
``Jobs.pump()``. A cancelled job never delivers a result, however late it finishes.
"""
from dataclasses import dataclass, field
import queue
import threading
import time

QUESTION_TIMEOUT = 60.
REDACTED = '[redacted]'


class Cancelled(Exception):
    """The user cancelled the job, or the application is closing."""


class Refused(Exception):
    """The request cannot start; the message tells the user what to do."""


@dataclass
class Question:
    """Something only the user can answer. ``answer`` stays at the safe default when nobody does.

    ``answered`` is also set when the worker stops waiting, so that a dialog does not stay open for nothing.
    """
    kind: str
    details: object
    answer: object = None
    answered: threading.Event = field(default_factory=threading.Event, repr=False)

    def reply(self, answer):
        self.answer = answer
        self.answered.set()


@dataclass
class Handlers:
    done: object = None
    failed: object = None
    cancelled: object = None
    status: object = None
    progress: object = None
    events: object = None
    ask: object = None


class Job:
    """Handed to the work function (worker thread) and kept by the page (UI thread)."""

    def __init__(self, name, handlers, post, secrets=()):
        self.name = name
        self.handlers = handlers
        self.finished = False
        self.background = False
        self._post = post
        self._secrets = tuple(secret for secret in secrets if secret)
        self._stop = threading.Event()
        self._closers = []
        self._lock = threading.Lock()

    # Worker side -----------------------------------------------------------------
    def check(self):
        if self._stop.is_set():
            raise Cancelled(f'{self.name} cancelled.')

    def wait(self, seconds):
        """Sleep that ends at once, with Cancelled, when the job is cancelled."""
        self._stop.wait(seconds)
        self.check()

    def status(self, text):
        self._post(self, 'status', self.redact(text))

    def progress(self, fraction):
        """0 to 1, or None while the amount of work is unknown."""
        self._post(self, 'progress', fraction)

    def emit(self, kind, value=None):
        """A partial result, such as one finished file of a batch."""
        self._post(self, 'event', (kind, value))

    def ask(self, kind, details, default=None):
        """Block the worker until the user answers; the default stands after a timeout."""
        question = Question(kind, details, default)
        self._post(self, 'ask', question)
        deadline = time.monotonic() + QUESTION_TIMEOUT
        try:
            while not question.answered.wait(.05):
                self.check()
                if time.monotonic() >= deadline:
                    return default
            self.check()
            return question.answer
        finally:
            question.answered.set()

    def on_cancel(self, close):
        """Register a callable that unblocks the worker, such as closing its connection."""
        with self._lock:
            if not self._stop.is_set():
                self._closers.append(close)
                return
        close()

    def redact(self, value):
        text = str(value)
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return text

    # UI side -----------------------------------------------------------------------
    @property
    def stopping(self):
        return self._stop.is_set()

    def cancel(self):
        with self._lock:
            self._stop.set()
            closers, self._closers = self._closers, []
        for close in closers:
            try:
                close()
            except Exception:
                pass  # closing an already broken connection is not news


class Jobs:
    """Starts jobs, knows which are running, and delivers what they report on the UI thread."""

    def __init__(self):
        self._inbox = queue.Queue()
        self._running = []

    def start(self, name, work, *, secrets=(), background=False, done=None, failed=None, cancelled=None,
              status=None, progress=None, events=None, ask=None):
        """Run ``work(job)``. Exactly one of done(result), failed(message) or cancelled() is delivered.

        A ``background`` job saves nothing, so it is not reported as work in progress.
        """
        job = Job(name, Handlers(done, failed, cancelled, status, progress, events, ask), self._put, secrets)
        job.background = background
        self._running.append(job)
        threading.Thread(target=self._run, args=(job, work), name=name, daemon=True).start()
        return job

    def _put(self, job, kind, value):
        self._inbox.put((job, kind, value))

    def _run(self, job, work):
        try:
            job.check()
            outcome = ('done', work(job))
        except Cancelled:
            outcome = ('cancelled', None)
        except Exception as error:
            outcome = ('failed', job.redact(error) or type(error).__name__)
        self._put(job, *outcome)

    def running(self):
        """Names of the jobs that are still saving or analysing, in starting order."""
        return [job.name for job in self._running if not job.background]

    def pump(self, limit=500):
        """Deliver what arrived. Called by the UI timer; bounded so a chatty job cannot freeze the window."""
        for _ in range(limit):
            try:
                job, kind, value = self._inbox.get_nowait()
            except queue.Empty:
                return
            self._deliver(job, kind, value)

    def _deliver(self, job, kind, value):
        handlers = job.handlers
        if kind in ('done', 'failed', 'cancelled'):
            job.finished = True
            self._running.remove(job)
            if job.stopping or kind == 'cancelled':
                kind, arguments = 'cancelled', ()
            else:
                arguments = (value,)
            handler = getattr(handlers, kind)
            if handler:
                handler(*arguments)
        elif kind == 'ask':
            # The worker is waiting: whatever happens in the dialog, it is released.
            try:
                if handlers.ask and not job.stopping:
                    value.answer = handlers.ask(value)
            finally:
                value.answered.set()
        elif job.stopping:
            return
        elif kind == 'event':
            if handlers.events:
                handlers.events(*value)
        else:
            handler = getattr(handlers, kind)
            if handler:
                handler(value)

    def cancel_all(self):
        for job in list(self._running):
            job.cancel()
