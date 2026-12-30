"""List the recordings on a robot that the project does not hold yet, and add them to that robot's backup file."""
import time
import tkinter as tk
from tkinter import ttk

from armchair.application.flights import RETRIEVAL, FlightRetrieval
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH
from armchair.application.robot_pull import RobotPaths, size_text
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import status_color, style_tree
from armchair.desktop.kit.widgets import RobotLine, observe
from armchair.domain.recording_text import moment_text

COLUMNS = {'date': ('Recorded', 190), 'size': ('Size', 90), 'state': ('State', 220), 'name': ('File on the robot', 300)}
UNKNOWN_ROBOT = 'Robot identity is verified when the file connection opens.'
OTHER_ROBOT = 'Robot changed · Refresh to list this robot’s flight reports.'


class RetrievalPage(Page):
    title = 'Retrieve from robot'
    help_topic = 'Robot flight retrieval'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.retrieval = None    # the FlightRetrieval behind the listing, with its open connection
        self._robot = self._listed_robot = self._chosen_robot()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.heading().grid(row=0, column=0, sticky='ew')
        self._build_settings()
        self._build_table()
        self._build_transfer()
        note = ttk.Label(self, textvariable=self.status, style='Muted.TLabel', padding=(18, 10), wraplength=870)
        note.grid(row=4, column=0, sticky='ew')
        self.status.trace_add('write', lambda *_: note.configure(foreground=status_color(self.status.get())))
        self.bind('<Configure>', lambda event: event.widget is self
                  and note.configure(wraplength=max(650, event.width - 36)), add='+')
        observe(self, services.link.changed, self._link_changed)
        self._clear('Ready · Remote recordings are read-only.')

    # Building ----------------------------------------------------------------------------
    def _build_settings(self):
        settings = ttk.Frame(self, padding=(18, 12))
        settings.grid(row=1, column=0, sticky='ew')
        settings.columnconfigure(1, weight=1)
        self.robot = RobotLine(settings, self.services)
        self.robot.grid(row=0, column=0, columnspan=2, sticky='w')
        self.identity = tk.StringVar()
        ttk.Label(settings, textvariable=self.identity, style='Muted.TLabel').grid(row=1, column=0, columnspan=2,
                                                                                   sticky='w', pady=(8, 0))
        self.directory = tk.StringVar(value=FLIGHT_FOLDER)
        ttk.Label(settings, text='Robot folder').grid(row=2, column=0, sticky='w', padx=(0, 12), pady=(8, 0))
        self.directory_entry = ttk.Entry(settings, textvariable=self.directory)
        self.directory_entry.grid(row=2, column=1, sticky='ew', pady=(8, 0))

    def _build_table(self):
        body = ttk.Frame(self, padding=(18, 0))
        body.grid(row=2, column=0, sticky='nsew')
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        actions = ttk.Frame(body)
        actions.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        self.refresh_button = ttk.Button(actions, text='Refresh reports', command=self.refresh)
        self.refresh_button.pack(side='left')
        self.new_button = ttk.Button(actions, text='Download all new', style='Accent.TButton', command=self.download)
        self.new_button.pack(side='left', padx=8)
        self.download_button = ttk.Button(actions, text='Download selected',
                                          command=lambda: self.download(self.tree.selection()))
        self.download_button.pack(side='left')
        self.show_saved = tk.BooleanVar()
        ttk.Checkbutton(actions, text='Show reports that are already in the project', variable=self.show_saved,
                        command=self._show_entries).pack(side='right')
        self.count = tk.StringVar()
        ttk.Label(body, textvariable=self.count, style='Muted.TLabel').grid(row=1, column=0, sticky='w', pady=(0, 6))
        self.tree = style_tree(ttk.Treeview(body, columns=tuple(COLUMNS), show='headings', selectmode='extended',
                                            height=5))
        for key, (caption, width) in COLUMNS.items():
            self.tree.heading(key, text=caption, anchor='w')
            self.tree.column(key, width=width, minwidth=80, stretch=key in ('name', 'state'))
        self.tree.grid(row=2, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        scroll.grid(row=2, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', lambda _event: self._sync())
        self.tree.bind('<Control-a>', lambda _event: self.tree.selection_set(self.tree.get_children()) or 'break')
        ttk.Label(body, style='Muted.TLabel', text='Ctrl/Shift selects several. Times are the robot’s own local '
                  'time.').grid(row=3, column=0, sticky='w', pady=(6, 8))

    def _build_transfer(self):
        transfer = ttk.Frame(self, padding=(18, 10), style='Panel.TFrame')
        transfer.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        transfer.columnconfigure(0, weight=1)
        self.progress_text = tk.StringVar()
        ttk.Label(transfer, textvariable=self.progress_text, style='Panel.TLabel').grid(row=0, column=0, sticky='w')
        self.bar = ttk.Progressbar(transfer, maximum=100)
        self.bar.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self.cancel_button = ttk.Button(transfer, text='Cancel transfer', command=self.cancel)
        self.cancel_button.grid(row=0, column=1, rowspan=2, padx=(16, 0))

    # Which robot and project ---------------------------------------------------------------
    def _chosen_robot(self):
        """What makes the chosen robot this one. The model may still change."""
        settings = self.services.link.settings
        return settings and (settings.ip, settings.username, settings.password)

    def _link_changed(self):
        """A listing is only valid for the robot it came from (CON-09)."""
        robot = self._chosen_robot()
        if robot == self._robot:
            return
        self._robot = robot
        if self.job is None:
            self._clear(OTHER_ROBOT)
        else:
            self.cancel()  # and then _cancelled clears the listing

    def project_changed(self):
        self._clear('Project changed · Refresh to check which reports it already holds.')

    def _clear(self, status):
        if self.retrieval is not None:
            self.retrieval.close()
            self.retrieval = None
        self.identity.set(UNKNOWN_ROBOT)
        self._reset_progress()
        self._show_entries()
        self.count.set('Refresh to list the flight reports on the robot.')
        self.status.set(status)

    # Requests ----------------------------------------------------------------------------
    def refresh(self):
        credentials = self.attempt(self.robot.credentials)
        paths = credentials and self.attempt(lambda: RobotPaths(LOG_PATH, self.directory.get()))
        if not paths:
            return
        listed = self.retrieval
        if listed is None or (listed.credentials, listed.paths) != (credentials, paths):
            self._clear('')
            services = self.services
            self.retrieval = FlightRetrieval(services.robot_files, services.archives, credentials, paths=paths,
                                             validate=services.adapters.validate_recording)
        self._listed_robot = self._robot
        self.tree.delete(*self.tree.get_children())
        self.start(RETRIEVAL, self.retrieval.refresh, credentials=credentials, events=self._event,
                   done=lambda _result: self._listed(), failed=self._not_listed,
                   cancelled=lambda: self._cancelled('Cancelled · Refresh to list the reports.'))

    def download(self, paths=None):
        """Download these robot paths, or everything new."""
        if self.retrieval is None or self.directory.get().strip().rstrip('/') != self.retrieval.paths.flight_folder:
            self._clear('Robot folder changed · Refresh and select reports again.')
            return
        self._reset_progress()
        paths, started = None if paths is None else tuple(paths), time.monotonic()
        self.start(RETRIEVAL, lambda job: self.retrieval.download(job, paths), credentials=self.retrieval.credentials,
                   events=self._event, failed=self._failed,
                   done=lambda result: self._finished(result, time.monotonic() - started),
                   cancelled=lambda: self._cancelled('Cancelled · Reports that arrived are saved.'))

    # Results -----------------------------------------------------------------------------
    def _event(self, kind, value):
        if kind == 'identified':
            self.identity.set(f'Robot serial: {self.retrieval.serial or "not available"} · '
                              f'SSH identity: {self.retrieval.fingerprint}')
        elif kind == 'progress':
            self.bar.configure(value=100 * value.fraction)
            self.progress_text.set(value.text)
        elif kind == 'arrived' and self.tree.exists(value.path):
            self.tree.set(value.path, 'state', _state(value))
            self._count_entries()

    def _listed(self):
        self._show_entries()
        entries = self.retrieval.entries
        self.status.set('No flight reports found in this folder. Check the folder and refresh.' if not entries else
                        'Ready · The project already holds every report on this robot.' if all(entry.saved for entry in entries)
                        else 'Ready · Download all new reports, or select some.')

    def _not_listed(self, message):
        self._show_entries()
        self.status.set(f'Failed · {message} · Refresh after resolving the problem.')

    def _finished(self, result, seconds):
        self._show_entries()
        self.services.archives.changed.emit()
        if result.complete and result.path is None:
            self.status.set('Nothing to download · The project already holds these reports.')
        elif result.complete:
            self.status.set(f'Completed · {result.downloaded} reports in {seconds:.1f} s · Saved in {result.path.name} · '
                            'Ready under Analysis & playback.')
        else:
            reason = str(result.stopped or next(iter(result.problems.values())))
            self.status.set(f'Failed · {result.downloaded} reports saved, the others are still listed as new. {reason}')

    def _failed(self, message):
        self._show_entries()
        self.status.set(f'Failed · {message}')

    def _cancelled(self, status):
        self.services.archives.changed.emit()
        if self._robot != self._listed_robot:
            self._clear(OTHER_ROBOT)
            return
        self._show_entries()
        self.status.set(status)

    # Showing -----------------------------------------------------------------------------
    def _show_entries(self):
        self.tree.delete(*self.tree.get_children())
        shown = [entry for entry in (self.retrieval.entries if self.retrieval else ())
                 if self.show_saved.get() or not entry.saved]
        for index, entry in enumerate(shown):
            self.tree.insert('', 'end', iid=entry.path, tags=('even' if index % 2 else 'odd',),
                             values=(moment_text(entry.time), size_text(entry.size), _state(entry), entry.name))
        self._count_entries()
        self._sync()

    def _count_entries(self):
        entries = self.retrieval.entries if self.retrieval else []
        new = [entry for entry in entries if not entry.saved]
        self.count.set(f'{len(new)} new of {len(entries)} reports on the robot · '
                       f'{size_text(sum(entry.size for entry in new))} to download')
        self.summary(f'{len(entries)} reports listed · {len(new)} new' if entries else 'No robot listed')

    def _reset_progress(self):
        self.progress_text.set('No transfer running')
        self.bar.configure(value=0)

    def _sync(self):
        """Offer only what can work now."""
        idle = self.job is None
        new = self.retrieval is not None and any(not entry.saved for entry in self.retrieval.entries)
        for control, available in ((self.refresh_button, idle), (self.download_button, idle and self.tree.selection()),
                                   (self.new_button, idle and new), (self.cancel_button, not idle),
                                   (self.directory_entry, idle)):
            control.configure(state='normal' if available else 'disabled')

    def busy_changed(self, _busy):
        self._sync()

    def cancel(self):
        super().cancel()
        self.status.set('Cancelling · Reports that arrived are saved.')

    def closed(self):
        if self.job is None and self.retrieval is not None:
            self.retrieval.close()


def _state(entry):
    return 'In the project' if entry.saved else f'Failed: {entry.problem}' if entry.problem else 'New'
