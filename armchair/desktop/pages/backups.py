"""Back up robot data. Opening this page never touches the robot."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.backups import CONTENTS, back_up, backup_filename, backup_sources, unique_destination
from armchair.application.jobs import Cancelled
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.widgets import ConnectionForm, JobProgress, TextPanel

CAPTIONS = dict(zip(CONTENTS, ('Programs', 'Apps', 'Logs', 'Flight reports')))
COMPLETE = ('Programs, apps, both log files and all flight reports in one TAR data archive. Missing sources are '
            'skipped and reported. This is not a controller image or the UR Support File.')


class BackupsPage(Page):
    title = 'Backups'
    help_topic = 'Backups'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self._project_folder = str(services.workspace.path('backups'))
        self._outcome = ''
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.heading().grid(row=0, column=0, sticky='ew')
        controls = ttk.Frame(self, padding=20)
        controls.grid(row=1, column=0, sticky='ew')
        controls.columnconfigure(1, weight=1)
        self.connection = ConnectionForm(controls, services)
        self.connection.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 16))
        self._inputs = []        # disabled while a backup runs, with the connection fields
        self._build_contents(controls)
        self._build_destination(controls)
        self._build_actions(controls)
        self._build_activity()
        self.status.set('Choose a destination, then create a backup.')
        self.summary('No backup made in this session')
        self._show_contents()
        self._show_filename()

    # Building ------------------------------------------------------------------------
    def _build_contents(self, controls):
        self.complete = tk.BooleanVar(value=True)
        self.chosen = {name: tk.BooleanVar(value=True) for name in CONTENTS}
        ttk.Label(controls, text='WHAT TO BACK UP', style='Section.TLabel').grid(row=2, column=0, columnspan=3,
                                                                                 sticky='w')
        scope = ttk.Frame(controls)
        scope.grid(row=3, column=0, columnspan=3, sticky='w', pady=(6, 4))
        for text, value in (('Complete backup', True), ('Selected items only', False)):
            choice = ttk.Radiobutton(scope, text=text, variable=self.complete, value=value, command=self._show_contents)
            choice.pack(side='left', padx=(0, 24))
            self._inputs.append(choice)
        self.items = ttk.Frame(controls)
        self.items.grid(row=4, column=0, columnspan=3, sticky='ew')
        self._details = {}
        for column, name in enumerate(CONTENTS):
            self.items.columnconfigure(column, weight=1, uniform='items')
            choice = ttk.Checkbutton(self.items, text=CAPTIONS[name], variable=self.chosen[name],
                                     command=self._show_contents)
            choice.grid(row=0, column=column, sticky='w')
            self._inputs.append(choice)
            self._details[name] = ttk.Label(self.items, style='Muted.TLabel', wraplength=200, justify='left')
            self._details[name].grid(row=1, column=column, sticky='nw', padx=(25, 12))
        self.items.bind('<Configure>', lambda event: [label.configure(wraplength=max(120, event.width // 4 - 40))
                                                      for label in self._details.values()])
        self.contents = ttk.Label(controls, style='Muted.TLabel', wraplength=820)
        self.contents.grid(row=5, column=0, columnspan=3, sticky='w', pady=(4, 0))

    def _build_destination(self, controls):
        self.project_name, self.directory = tk.StringVar(), tk.StringVar(value=self._project_folder)
        ttk.Label(controls, text='SAVE AS', style='Section.TLabel').grid(row=6, column=0, columnspan=3, sticky='w',
                                                                         pady=(16, 6))
        ttk.Label(controls, text='Project name').grid(row=7, column=0, sticky='w', padx=(0, 14))
        name = ttk.Entry(controls, textvariable=self.project_name)
        name.grid(row=7, column=1, columnspan=2, sticky='ew')
        ttk.Label(controls, text='Save in folder').grid(row=8, column=0, sticky='w', padx=(0, 14), pady=(8, 0))
        folder = ttk.Entry(controls, textvariable=self.directory)
        folder.grid(row=8, column=1, sticky='ew', pady=(8, 0))
        browse = ttk.Button(controls, text='Choose folder…', command=self.choose_folder)
        browse.grid(row=8, column=2, padx=(10, 0), pady=(8, 0))
        self._inputs += [name, folder, browse]
        self.filename = ttk.Label(controls, style='Muted.TLabel', wraplength=700)
        self.filename.grid(row=9, column=1, columnspan=2, sticky='w', pady=(4, 0))
        self.project_name.trace_add('write', self._show_filename)

    def _build_actions(self, controls):
        actions = ttk.Frame(controls)
        actions.grid(row=10, column=0, columnspan=3, sticky='ew', pady=(16, 0))
        self.start_button = ttk.Button(actions, text='Create backup', style='Accent.TButton', command=self.create)
        self.start_button.pack(side='left')
        self._inputs.append(self.start_button)
        self.cancel_button = ttk.Button(actions, text='Cancel', command=self.cancel, state='disabled')
        self.cancel_button.pack(side='left', padx=10)
        self.paths_button = ttk.Button(actions, text='Robot paths…', command=self.toggle_paths)
        self.paths_button.pack(side='right')
        self.paths = ttk.Frame(controls)
        self.paths.grid(row=11, column=0, columnspan=3, sticky='ew', pady=(14, 0))
        self.paths.columnconfigure(1, weight=1)
        self.log_path, self.flight_folder = tk.StringVar(value=LOG_PATH), tk.StringVar(value=FLIGHT_FOLDER)
        for row, (caption, variable) in enumerate((('Remote log file', self.log_path),
                                                   ('Remote flight folder', self.flight_folder))):
            ttk.Label(self.paths, text=caption).grid(row=row, column=0, sticky='w', padx=(0, 14))
            entry = ttk.Entry(self.paths, textvariable=variable)
            entry.grid(row=row, column=1, sticky='ew', pady=3)
            self._inputs.append(entry)
            variable.trace_add('write', self._show_contents)
        self.paths.grid_remove()

    def _build_activity(self):
        history = ttk.Frame(self, padding=(20, 0, 20, 12))
        history.grid(row=2, column=0, sticky='nsew')
        ttk.Label(history, text='Activity', style='Section.TLabel').pack(anchor='w', pady=(0, 8))
        self.activity = TextPanel(history, height=6)
        self.activity.pack(fill='both', expand=True)
        footer = ttk.Frame(self, padding=(20, 0, 20, 16))
        footer.grid(row=3, column=0, sticky='ew')
        ttk.Label(footer, textvariable=self.status, wraplength=950).pack(anchor='w')
        self.progress = JobProgress(footer)
        self.progress.pack(fill='x', pady=(10, 0))

    # State ---------------------------------------------------------------------------
    def project_changed(self):
        """Follow the new project unless a different destination was chosen by hand."""
        previous, self._project_folder = self._project_folder, str(self.services.workspace.path('backups'))
        if self.directory.get().strip() in ('', previous):
            self.directory.set(self._project_folder)

    def selected_contents(self):
        return tuple(name for name in CONTENTS if self.complete.get() or self.chosen[name].get())

    def _show_contents(self, *_):
        details = {'programs': '/programs · programs, scripts and installations',
                   'apps': '/apps and /data/apps · URCaps and their data',
                   'logs': f'{self.log_path.get().strip()} and its .bak · one combined log history',
                   'flights': f'{self.flight_folder.get().strip()} · flight recordings'}
        for name, label in self._details.items():
            label.configure(text=details[name])
        names = self.selected_contents()
        if self.complete.get():
            self.items.grid_remove()
            text = COMPLETE
        else:
            self.items.grid()
            chosen = ', '.join(CAPTIONS[name] for name in names)
            text = (f'Includes: {chosen}. Missing sources are skipped and reported.' if names
                    else 'Tick at least one item to back up.')
        self.contents.configure(text=text, style='Muted.TLabel' if names else 'Warning.TLabel')

    def _show_filename(self, *_):
        try:
            text = f'File: {backup_filename(self.project_name.get())} · UTC date'
        except ValueError:
            text = 'Saved as ProjectName-YYYY-MM-DD.tar'
        self.filename.configure(text=text)

    def toggle_paths(self):
        shown = bool(self.paths.winfo_manager())
        (self.paths.grid_remove if shown else self.paths.grid)()
        self.paths_button.configure(text='Robot paths…' if shown else 'Hide robot paths')

    def choose_folder(self):
        folder = self.directory.get()
        start = folder if Path(folder).is_dir() else self.services.workspace.dialog_start('backups')
        path = filedialog.askdirectory(parent=self, title='Save robot backups in folder', mustexist=True,
                                       initialdir=start)
        if path:
            self.directory.set(path)

    def busy_changed(self, busy):
        for widget in self._inputs:
            widget.configure(state='disabled' if busy else 'normal')
        self.connection.set_enabled(not busy)
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        (self.progress.begin if busy else self.progress.end)()

    # Backup --------------------------------------------------------------------------
    def create(self):
        if self.job is None:
            self.attempt(self._start)

    def _start(self):
        """Everything is checked and the destination is settled here, so the job needs no questions."""
        filename = backup_filename(self.project_name.get())
        sources = backup_sources(self.selected_contents(), log_path=self.log_path.get(),
                                 flight_folder=self.flight_folder.get())
        if not self.directory.get().strip():
            self.choose_folder()
        if not self.directory.get().strip():
            raise ValueError('Choose a destination before creating a backup.')
        credentials = self.connection.credentials()
        folder = self.services.workspace.prepare(Path(self.directory.get().strip()).expanduser())
        destination = unique_destination(folder, filename)

        def work(job):
            try:
                self._outcome = back_up(self.services.robot_files, credentials, job, sources=sources,
                                        destination=destination,
                                        atomic_file=self.services.adapters.atomic_file)
            except Cancelled as reason:
                # A cancelled job delivers nothing, but the robot copy it left must be named.
                self._outcome = str(reason)
                raise
            return self._outcome
        self._outcome = 'Backup not saved · Backup cancelled.'
        self._record(f'Starting {destination.name} from {credentials.ip}. The temporary robot archive is removed only '
                     'after a successful local save.')
        self.start('Backup', work, credentials=credentials, status=self._report, progress=self.progress.show,
                   done=self._finished, failed=self._record, cancelled=lambda: self._finished(self._outcome))

    def _finished(self, outcome):
        self._record(outcome)
        if outcome.startswith('Saved'):
            self.summary(outcome)

    def _report(self, text):
        """Download progress repeats several times a second, so the activity list gets it once."""
        if text.startswith('Downloading') and self.status.get().startswith('Downloading'):
            self.status.set(text)
        else:
            self._record(text)

    def _record(self, text):
        self.status.set(text)
        self.activity.append(text)
