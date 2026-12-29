"""List the recordings on a robot and download them into the flight-report folder."""
from datetime import datetime, timezone
import time
import tkinter as tk
from tkinter import ttk

from armchair.application.flights import RETRIEVAL, FlightRetrieval
from armchair.application.ports import FLIGHT_FOLDER, MIB
from armchair.desktop.kit.flight_folder import choose_flight_folder
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import status_color, style_tree
from armchair.desktop.kit.widgets import ConnectionForm, observe

COLUMNS = {'name': ('Recording', 350), 'date': ('Flight date / modified', 190), 'size': ('Size', 100),
           'state': ('Local status', 160)}
UNKNOWN_ROBOT = 'Robot identity is verified when the file connection opens.'
OTHER_ROBOT = 'Robot connection changed · Refresh to list this robot’s flight reports.'


def byte_text(value):
    return f'{value / MIB:.2f} MiB' if value >= MIB else f'{value / 1024:.1f} KiB'


def flight_date(entry):
    """The date in the robot's file name, else the modification date."""
    try:
        return datetime.strptime(entry.name, 'recording%Y%m%d_%H_%M_%S.zip').strftime('%Y-%m-%d %H:%M:%S')
    except ValueError:
        modified = datetime.fromtimestamp(entry.mtime, timezone.utc)
        return modified.strftime('%Y-%m-%d %H:%M:%S UTC') if entry.mtime else 'Unavailable'


class RetrievalPage(Page):
    title = 'Retrieve from robot'
    help_topic = 'Robot flight retrieval'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.library = services.flights
        self.retrieval = None    # the FlightRetrieval behind the listing, with its open connection
        self._robot = self._listed_robot = self._connected_robot()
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
        observe(self, self.library.changed, self._folder_changed)
        self._clear('Ready · Remote recordings are read-only.')

    # Building ----------------------------------------------------------------------------
    def _build_settings(self):
        settings = ttk.Frame(self, padding=(18, 12))
        settings.grid(row=1, column=0, sticky='ew')
        settings.columnconfigure(1, weight=1)
        self.form = ConnectionForm(settings, self.services)
        self.form.grid(row=0, column=0, columnspan=3, sticky='ew')
        self.identity = tk.StringVar()
        ttk.Label(settings, textvariable=self.identity, style='Muted.TLabel').grid(row=1, column=0, columnspan=3,
                                                                                   sticky='w', pady=(8, 0))
        self.directory = tk.StringVar(value=FLIGHT_FOLDER)
        self.folder = tk.StringVar()
        for row, caption in ((2, 'Robot folder'), (3, 'Save in')):
            ttk.Label(settings, text=caption).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=(8, 0))
        self.directory_entry = ttk.Entry(settings, textvariable=self.directory)
        self.directory_entry.grid(row=2, column=1, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Entry(settings, textvariable=self.folder, state='readonly').grid(row=3, column=1, sticky='ew',
                                                                             padx=(0, 12), pady=(8, 0))
        self.folder_button = ttk.Button(settings, text='Choose folder…',
                                        command=lambda: self.attempt(lambda: choose_flight_folder(self)))
        self.folder_button.grid(row=3, column=2, sticky='e', pady=(8, 0))

    def _build_table(self):
        body = ttk.Frame(self, padding=(18, 0))
        body.grid(row=2, column=0, sticky='nsew')
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        actions = ttk.Frame(body)
        actions.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 8))
        self.refresh_button = ttk.Button(actions, text='Refresh reports', command=self.refresh)
        self.refresh_button.pack(side='left')
        self.download_button = ttk.Button(actions, text='Download selected', style='Accent.TButton',
                                          command=lambda: self.download(self.tree.selection()))
        self.download_button.pack(side='left', padx=8)
        self.new_button = ttk.Button(actions, text='Download all new', command=self.download)
        self.new_button.pack(side='left')
        self.retry_button = ttk.Button(actions, text='Retry failed',
                                       command=lambda: self.download(self.retrieval.failed))
        self.retry_button.pack(side='right')
        self.count = tk.StringVar()
        ttk.Label(body, textvariable=self.count, style='Muted.TLabel').grid(row=1, column=0, sticky='w', pady=(0, 6))
        self.tree = style_tree(ttk.Treeview(body, columns=tuple(COLUMNS), show='headings', selectmode='extended',
                                            height=5))
        for key, (caption, width) in COLUMNS.items():
            self.tree.heading(key, text=caption)
            self.tree.column(key, width=width, minwidth=80, stretch=key in ('name', 'state'))
        self.tree.grid(row=2, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        scroll.grid(row=2, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', lambda _event: self._sync())
        self.tree.bind('<Control-a>', lambda _event: self.tree.selection_set(self.tree.get_children()) or 'break')
        ttk.Label(body, style='Muted.TLabel', text='Ctrl/Shift selects multiple files. Flight dates use the robot '
                  'filename; fallback modified dates are UTC.').grid(row=3, column=0, sticky='w', pady=(6, 8))

    def _build_transfer(self):
        transfer = ttk.Frame(self, padding=(18, 10), style='Panel.TFrame')
        transfer.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        transfer.columnconfigure(0, weight=1)
        self.file_text, self.batch_text = tk.StringVar(), tk.StringVar()
        self.file_bar, self.batch_bar = (ttk.Progressbar(transfer, maximum=100) for _ in range(2))
        for row, (text, bar, style) in enumerate(((self.file_text, self.file_bar, 'Panel.TLabel'),
                                                  (self.batch_text, self.batch_bar, 'Muted.Panel.TLabel'))):
            ttk.Label(transfer, textvariable=text, style=style).grid(row=row * 2, column=0, sticky='w')
            bar.grid(row=row * 2 + 1, column=0, sticky='ew', pady=(6, 10 if row == 0 else 0))
        self.cancel_button = ttk.Button(transfer, text='Cancel transfer', command=self.cancel)
        self.cancel_button.grid(row=0, column=1, rowspan=4, padx=(16, 0))

    # Which robot and folder --------------------------------------------------------------
    def _connected_robot(self):
        """What makes the connected robot this one, or None offline. The model may still change."""
        link = self.services.link
        return (link.settings.ip, link.settings.username, link.settings.password) if link.active else None

    def _link_changed(self):
        """A listing is only valid for the connection it came from (CON-09)."""
        robot = self._connected_robot()
        if robot == self._robot:
            return
        lost, self._robot = self._robot is not None, robot
        if self.job is None:
            self._clear(OTHER_ROBOT)
        elif lost:
            self.cancel()  # and then _cancelled clears the listing

    def _folder_changed(self):
        self._clear('Folder changed · Refresh to check which reports are already downloaded here.')

    def _clear(self, status):
        if self.retrieval is not None:
            self.retrieval.close()
            self.retrieval = None
        self.folder.set(str(self.library.folder))
        self.identity.set(UNKNOWN_ROBOT)
        self._reset_progress()
        self._show_entries()
        self.count.set('Refresh to list available flight reports.')
        self.status.set(status)

    def _current(self, credentials):
        """Whether the listing belongs to the robot and folders that are chosen now."""
        listed = self.retrieval
        return listed is not None and (listed.credentials, listed.directory, listed.library) == (
            credentials, self.directory.get().strip(), self.library.folder)

    # Requests ----------------------------------------------------------------------------
    def refresh(self):
        credentials = self.attempt(self.form.credentials)
        if credentials is None:
            return
        if not self._current(credentials):
            self._clear('')
            services = self.services
            self.retrieval = self.attempt(lambda: FlightRetrieval(
                services.robot_files, credentials, self.library.folder, prepare=services.workspace.prepare,
                validate=services.adapters.validate_recording, atomic_file=services.adapters.atomic_file,
                directory=self.directory.get().strip()))
        if self.retrieval is not None:
            self._listed_robot = self._robot
            self.tree.delete(*self.tree.get_children())
            self.start(RETRIEVAL, self.retrieval.refresh, credentials=credentials, events=self._event,
                       done=lambda _result: self._listed(), failed=self._not_listed,
                       cancelled=lambda: self._cancelled('Cancelled · Refresh to list the reports.'))

    def download(self, paths=None):
        """Download these robot paths, or everything new."""
        credentials = self.attempt(self.form.credentials)
        if credentials is None:
            return
        if not self._current(credentials):
            self._clear('Connection settings changed · Refresh and select reports again.')
            return
        self._reset_progress()
        paths, started = None if paths is None else tuple(paths), time.monotonic()
        self.start(RETRIEVAL, lambda job: self.retrieval.download(job, paths), credentials=credentials,
                   events=self._event, failed=self._stopped,
                   done=lambda _result: self._finished(time.monotonic() - started),
                   cancelled=lambda: self._cancelled('Cancelled · Completed reports are available; '
                                                     'refresh or retry the remaining files.'))

    # Results -----------------------------------------------------------------------------
    def _event(self, kind, value):
        if kind == 'identified':
            serial = self.retrieval.serial or 'Not available before reading a recording'
            self.identity.set(f'Robot serial: {serial} · SSH identity: {self.retrieval.fingerprint}')
        elif kind == 'progress':
            self._show_progress(value)
        elif kind == 'downloaded':
            self._set_state(value.path, 'Downloaded · verified')
            self._count_entries()
            self.library.added.emit()
        elif kind == 'failed':
            path, self._reason = value
            self._set_state(path, 'Failed · retry available')

    def _listed(self):
        self._show_entries()
        self.status.set('Ready · Select recordings or download all new reports.' if self.retrieval.entries else
                        'No flight reports found in this folder. Check the folder and refresh.')

    def _not_listed(self, message):
        self._show_entries()
        self.status.set(f'Failed · {message} · Refresh or retry after resolving the problem.')

    def _finished(self, seconds):
        if self.retrieval.failed:
            self._stopped(self._reason)
        else:
            self._show_entries()
            self.status.set(f'Completed · {self.retrieval.completed} reports processed in {seconds:.1f} s. '
                            'Ready in the flight selector.')

    def _stopped(self, message):
        self._show_entries('Failed · retry available')
        self.status.set(f'Failed · {len(self.retrieval.failed)} reports incomplete; {self.retrieval.completed} '
                        f'available. {message} · Retry failed or refresh.')

    def _cancelled(self, status):
        self.library.added.emit()  # a file that finished just before cancelling was not announced
        if self._robot != self._listed_robot:
            self._clear(OTHER_ROBOT)
            return
        self._show_entries('Cancelled · retry available')
        self.status.set(status)

    # Showing -----------------------------------------------------------------------------
    def _show_entries(self, failed_state=''):
        """Rebuild the table from the retrieval, which knows what is verified and what failed."""
        entries = self.retrieval.entries if self.retrieval else []
        failed = self.retrieval.failed if self.retrieval else []
        self.tree.delete(*self.tree.get_children())
        for index, entry in enumerate(entries):
            state = ('Downloaded · verified' if entry.downloaded else
                     failed_state if entry.path in failed else 'New / changed')
            self.tree.insert('', 'end', iid=entry.path, tags=('even' if index % 2 else 'odd',),
                             values=(entry.name, flight_date(entry), byte_text(entry.size), state))
        self._count_entries()
        self._sync()

    def _count_entries(self):
        entries = self.retrieval.entries if self.retrieval else []
        new = sum(not entry.downloaded for entry in entries)
        size = byte_text(sum(entry.size for entry in entries))
        self.count.set(f'{len(entries)} reports · {size} · {new} new or changed')
        self.summary(f'{len(entries)} reports listed · {new} new or changed' if entries else 'No robot listed')

    def _set_state(self, path, text):
        if self.tree.exists(path):
            self.tree.set(path, 'state', text)

    def _reset_progress(self):
        self._reason = 'Transfer interrupted'
        self.file_text.set('No transfer running')
        self.batch_text.set('0 files · 0 bytes')
        for bar in (self.file_bar, self.batch_bar):
            bar.configure(value=0)

    def _show_progress(self, progress):
        self.file_bar.configure(value=100 * progress.received / max(progress.size, 1))
        self.batch_bar.configure(value=100 * progress.batch_received / max(progress.batch_size, 1))
        self.file_text.set(f'{progress.index}/{progress.count} · {progress.name} · '
                           f'{byte_text(progress.received)} / {byte_text(progress.size)}')
        pace = f' · {byte_text(progress.rate)}/s · ~{int(progress.seconds_left)} s remaining' if progress.rate else ''
        self.batch_text.set(f'Overall: {byte_text(progress.batch_received)} / {byte_text(progress.batch_size)}{pace}')

    def _sync(self):
        """Offer only what can work now."""
        idle, listed = self.job is None, self.retrieval is not None
        new = listed and any(not entry.downloaded for entry in self.retrieval.entries)
        failed = listed and self.retrieval.failed
        for control, available in ((self.refresh_button, idle), (self.download_button, idle and self.tree.selection()),
                                   (self.new_button, idle and new), (self.retry_button, idle and failed),
                                   (self.cancel_button, not idle), (self.folder_button, idle),
                                   (self.directory_entry, idle)):
            control.configure(state='normal' if available else 'disabled')
        self.form.set_enabled(idle)

    def busy_changed(self, _busy):
        self._sync()

    def cancel(self):
        super().cancel()
        self.status.set('Cancelling · Incomplete files will not enter the library.')

    def closed(self):
        if self.job is None and self.retrieval is not None:
            self.retrieval.close()
