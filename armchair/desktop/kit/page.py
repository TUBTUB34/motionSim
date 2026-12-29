"""The page contract: a frame that gets ``Services`` and nothing else, and runs its long work as jobs."""
import tkinter as tk
from tkinter import ttk

from armchair.application.jobs import Refused


class Page(ttk.Frame):
    """Subclasses set ``title`` and ``help_topic`` and build their widgets in ``__init__``.

    The shell calls the hooks below. A page has at most one job of its own at a time (``self.job``); its status,
    progress and controls follow that job.
    """
    title = ''
    help_topic = 'Getting started'

    def __init__(self, parent, services):
        super().__init__(parent)
        self.services = services
        self.job = None
        self.status = tk.StringVar()

    # Called by the shell --------------------------------------------------------------
    def shown(self, **request):
        """The page became visible. ``request`` is what ``services.navigate(page, **request)`` was given."""

    def tick(self):
        """UI timer turn while this page is visible."""

    def project_changed(self):
        """Another project is active: destinations that follow the project must move."""

    def unsaved(self):
        """A question to confirm before closing, or None when nothing would be lost."""

    def closed(self):
        """The application is closing. Jobs are cancelled by the shell."""

    # For subclasses ------------------------------------------------------------------
    def heading(self, parent=None):
        """The standard title bar; returns the frame so the page can add actions on its right."""
        bar = ttk.Frame(parent or self, style='Toolbar.TFrame', padding=(20, 14))
        ttk.Label(bar, text=self.title, style='Title.Panel.TLabel').pack(side='left')
        ttk.Button(bar, text='How to', command=lambda: self.services.show_help(self.help_topic)).pack(side='right')
        return bar

    def start(self, name, work, *, done, credentials=None, failed=None, cancelled=None, **handlers):
        """Run ``work(job)`` as this page's job. Without ``failed`` or ``cancelled`` handlers the status says so."""
        if self.job is not None:
            return None

        def finish(handler):
            def deliver(*arguments):
                self.job = None
                self.busy_changed(False)
                handler(*arguments)
            return deliver
        self.job = self.services.jobs.start(
            name, work, secrets=(credentials.password,) if credentials else (), ask=self.services.ask,
            done=finish(done), failed=finish(failed or self.status.set),
            cancelled=finish(cancelled or (lambda: self.status.set(f'{name} cancelled.'))),
            **{'status': self.status.set, **handlers})
        self.busy_changed(True)
        return self.job

    def busy_changed(self, busy):
        """Enable or disable controls while this page's job runs."""

    def cancel(self):
        if self.job is not None:
            self.status.set('Cancelling…')
            self.job.cancel()

    def attempt(self, action):
        """Run a UI action whose Refused, ValueError or OSError message belongs in the status line."""
        try:
            return action()
        except (Refused, ValueError, OSError) as error:
            self.status.set(str(error))
            return None

    def summary(self, text):
        """What this page holds, for Home. State facts, not judgements."""
        self.services.summaries[self.title] = text
