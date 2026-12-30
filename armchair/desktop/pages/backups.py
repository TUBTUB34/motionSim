"""Back up one or more robots into the project. Opening this page never touches a robot."""
import tkinter as tk
from tkinter import ttk

from armchair.application.backups import back_up, parse_addresses
from armchair.application.jobs import Refused
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, Credentials
from armchair.application.robot_link import DEFAULT_USERNAME
from armchair.application.robot_pull import CONTENTS, RobotPaths
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import style_tree
from armchair.desktop.kit.widgets import HintEntry, TextPanel, observe

AT_ONCE = 3  # robots; each uses several connections of its own
CAPTIONS = dict(zip(CONTENTS, ('Programs', 'Apps', 'Logs', 'Flight reports')))
COMPLETE = ('Programs, apps, both log files and all flight reports in one TAR data archive per robot. Files that the '
            'project already holds are not downloaded again. This is not a controller image or the UR Support File.')
COLUMNS = {'robot': ('Robot', 160), 'progress': ('Progress', 110), 'state': ('State', 620)}


class BackupsPage(Page):
    title = 'Backups'
    help_topic = 'Backups'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self._waiting = []       # Credentials whose backup has not started
        self._running = {}       # address -> Job
        self._results = {}       # address -> True when its backup is complete
        self._suggested = ''     # the address that was filled in without being typed
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.heading().grid(row=0, column=0, sticky='ew')
        controls = ttk.Frame(self, padding=(20, 16))
        controls.grid(row=1, column=0, sticky='ew')
        controls.columnconfigure(1, weight=1)
        self._inputs = []        # disabled while a backup runs
        self._build_robots(controls)
        self._build_contents(controls)
        self._build_actions(controls)
        self._build_results()
        self.status.set('Enter the robots to back up.')
        self.summary('No backup made in this session')
        observe(self, services.link.changed, self._suggest_robot)
        self._suggest_robot()
        self._show_contents()
        self._sync()

    # Building ------------------------------------------------------------------------
    def _build_robots(self, controls):
        self.addresses, self.username, self.password = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(controls, text='Robot IPs').grid(row=0, column=0, sticky='w', padx=(0, 14))
        entry = HintEntry(controls, textvariable=self.addresses, hint='one or more, separated by commas or spaces')
        entry.grid(row=0, column=1, sticky='ew')
        entry.bind('<Return>', lambda _event: self.create())
        saved = ttk.Menubutton(controls, text='Add saved robot')
        saved.grid(row=0, column=2, padx=(10, 0))
        self.saved = tk.Menu(saved, postcommand=self._list_saved)
        saved.configure(menu=self.saved)
        ttk.Label(controls, text='SSH login').grid(row=1, column=0, sticky='w', padx=(0, 14), pady=(8, 0))
        login = ttk.Frame(controls)
        login.grid(row=1, column=1, columnspan=2, sticky='ew', pady=(8, 0))
        user = HintEntry(login, textvariable=self.username, hint=DEFAULT_USERNAME, width=16)
        user.pack(side='left')
        password = HintEntry(login, textvariable=self.password, hint='password', show='•', width=22)
        password.pack(side='left', padx=10)
        password.bind('<Return>', lambda _event: self.create())
        ttk.Label(login, style='Muted.TLabel', text='A robot that you used in this session keeps its own login.').pack(
            side='left')
        self._inputs += [entry, saved, user, password]

    def _build_contents(self, controls):
        self.complete = tk.BooleanVar(value=True)
        self.chosen = {name: tk.BooleanVar(value=True) for name in CONTENTS}
        scope = ttk.Frame(controls)
        scope.grid(row=2, column=0, columnspan=3, sticky='w', pady=(16, 4))
        for text, value in (('Complete backup', True), ('Selected items only', False)):
            choice = ttk.Radiobutton(scope, text=text, variable=self.complete, value=value, command=self._show_contents)
            choice.pack(side='left', padx=(0, 24))
            self._inputs.append(choice)
        self.items = ttk.Frame(controls)
        self.items.grid(row=3, column=0, columnspan=3, sticky='w')
        for name in CONTENTS:
            choice = ttk.Checkbutton(self.items, text=CAPTIONS[name], variable=self.chosen[name],
                                     command=self._show_contents)
            choice.pack(side='left', padx=(0, 24))
            self._inputs.append(choice)
        self.contents = ttk.Label(controls, style='Muted.TLabel', wraplength=900)
        self.contents.grid(row=4, column=0, columnspan=3, sticky='w', pady=(4, 0))

    def _build_actions(self, controls):
        actions = ttk.Frame(controls)
        actions.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(14, 0))
        self.start_button = ttk.Button(actions, text='Back up', style='Accent.TButton', command=self.create)
        self.start_button.pack(side='left')
        self.cancel_button = ttk.Button(actions, text='Cancel', command=self.cancel)
        self.cancel_button.pack(side='left', padx=10)
        ttk.Label(actions, textvariable=self.status, wraplength=620).pack(side='left', padx=(8, 0))
        self.paths_button = ttk.Button(actions, text='Robot paths…', command=self.toggle_paths)
        self.paths_button.pack(side='right')
        self._inputs.append(self.start_button)
        self.paths = ttk.Frame(controls)
        self.paths.grid(row=6, column=0, columnspan=3, sticky='ew', pady=(14, 0))
        self.paths.columnconfigure(1, weight=1)
        self.log_path, self.flight_folder = tk.StringVar(value=LOG_PATH), tk.StringVar(value=FLIGHT_FOLDER)
        for row, (caption, variable) in enumerate((('Remote log file', self.log_path),
                                                   ('Remote flight folder', self.flight_folder))):
            ttk.Label(self.paths, text=caption).grid(row=row, column=0, sticky='w', padx=(0, 14))
            entry = ttk.Entry(self.paths, textvariable=variable)
            entry.grid(row=row, column=1, sticky='ew', pady=3)
            self._inputs.append(entry)
        self.paths.grid_remove()

    def _build_results(self):
        results = ttk.Frame(self, padding=(20, 0, 20, 16))
        results.grid(row=2, column=0, sticky='nsew')
        results.columnconfigure(0, weight=1)
        results.rowconfigure((0, 1), weight=1)
        self.tree = style_tree(ttk.Treeview(results, columns=tuple(COLUMNS), show='headings', height=5))
        for key, (caption, width) in COLUMNS.items():
            self.tree.heading(key, text=caption, anchor='w')
            self.tree.column(key, width=width, minwidth=80, stretch=key == 'state')
        self.tree.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(results, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.tree.configure(yscrollcommand=scroll.set)
        self.notes = TextPanel(results, height=5)
        self.notes.grid(row=1, column=0, columnspan=2, sticky='nsew', pady=(10, 0))

    # State ---------------------------------------------------------------------------
    def _suggest_robot(self):
        """The chosen robot is the likely one, but typed addresses are never replaced."""
        settings = self.services.link.settings
        if settings and self.addresses.get().strip() in ('', self._suggested):
            self._suggested = settings.ip
            self.addresses.set(settings.ip)

    def _list_saved(self):
        self.saved.delete(0, 'end')
        for address in self.services.preferences.addresses:
            self.saved.add_command(label=address, command=lambda address=address: self.add_address(address))
        if not self.services.preferences.addresses:
            self.saved.add_command(label='No saved robots yet', state='disabled')

    def add_address(self, address):
        typed = self.addresses.get().strip().rstrip(',')
        if address not in typed.replace(',', ' ').split():
            self.addresses.set(f'{typed}, {address}' if typed else address)

    def selected_contents(self):
        return tuple(name for name in CONTENTS if self.complete.get() or self.chosen[name].get())

    def _show_contents(self):
        names = self.selected_contents()
        (self.items.grid_remove if self.complete.get() else self.items.grid)()
        text = COMPLETE if self.complete.get() else (
            'Added to the robot’s backup file. Files that the project already holds are not downloaded again.' if names
            else 'Tick at least one item to back up.')
        self.contents.configure(text=text, style='Muted.TLabel' if names else 'Warning.TLabel')

    def toggle_paths(self):
        shown = bool(self.paths.winfo_manager())
        (self.paths.grid_remove if shown else self.paths.grid)()
        self.paths_button.configure(text='Robot paths…' if shown else 'Hide robot paths')

    def _sync(self):
        for widget in self._inputs:
            widget.configure(state='disabled' if self._running else 'normal')
        self.cancel_button.configure(state='normal' if self._running else 'disabled')

    # Backup --------------------------------------------------------------------------
    def create(self):
        if not self._running:
            self.attempt(self._start)

    def _start(self):
        """Everything that could have been mistyped is refused here, before any connection."""
        contents, paths = self.selected_contents(), RobotPaths(self.log_path.get(), self.flight_folder.get())
        paths.roots(contents)
        robots = [self._login(address) for address in parse_addresses(self.addresses.get())]
        self.services.workspace.prepare(self.services.archives.folder)
        self._contents, self._paths = contents, paths
        self._waiting, self._results = robots, {}
        self.tree.delete(*self.tree.get_children())
        self.notes.set('')
        for index, robot in enumerate(robots):
            self.tree.insert('', 'end', iid=robot.ip, values=(robot.ip, '', 'Waiting'),
                             tags=('even' if index % 2 else 'odd',))
        self._start_waiting()

    def _login(self, address):
        known = self.services.link.known.get(address)
        if known is not None and known.password:
            return Credentials(address, known.username, known.password)
        if not self.password.get():
            raise Refused(f'Enter the SSH password for {address}.')
        return Credentials(address, self.username.get().strip() or DEFAULT_USERNAME, self.password.get())

    def _start_waiting(self):
        while self._waiting and len(self._running) < AT_ONCE:
            self._back_up(self._waiting.pop(0))
        done, count = len(self._results), len(self.tree.get_children())
        if self._running:
            self.status.set(f'Backing up · {done} of {count} finished')
        self._sync()

    def _back_up(self, robot):
        services, address = self.services, robot.ip
        contents, paths = self._contents, self._paths
        self._running[address] = services.jobs.start(
            f'Backup {address}', lambda job: back_up(services.robot_files, services.archives, robot, job,
                                                     contents=contents, paths=paths),
            secrets=(robot.password,), ask=services.ask, status=lambda text: self._show(address, text),
            events=lambda _kind, progress: self._show(address, progress.text, f'{progress.fraction:.0%}'),
            done=lambda outcome: self._finished(address, outcome.complete, outcome.text, outcome.notes),
            failed=lambda message: self._finished(address, False, f'Not backed up · {message}'),
            cancelled=lambda: self._finished(address, False, 'Cancelled · Files that arrived are kept'))

    def _show(self, address, state, progress=''):
        self.tree.item(address, values=(address, progress, state))

    def _finished(self, address, complete, text, notes=()):
        del self._running[address]
        self._results[address] = complete
        self._show(address, text, 'Done' if complete else '')
        for note in notes:
            self.notes.append(f'{address} · {note}')
        if text.startswith(('Complete', 'Incomplete')):
            self.services.link.remember(address)
        self.services.archives.changed.emit()
        self._start_waiting()
        if not self._running:
            count = sum(self._results.values())
            self.status.set(f'{count} of {len(self._results)} robots backed up completely · Saved in '
                            f'{self.services.archives.folder}')
            self.summary(f'{count} of {len(self._results)} robots backed up')

    def cancel(self):
        for robot in self._waiting:
            self._results[robot.ip] = False
            self._show(robot.ip, 'Cancelled · Not started')
        self._waiting = []
        self.status.set('Cancelling · Files that arrived are kept.')
        for job in self._running.values():
            job.cancel()
