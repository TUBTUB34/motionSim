"""The main window: navigation, one persistent page per workflow, the status footer and the UI timer."""
from importlib import import_module
import tkinter as tk
from tkinter import ttk

from armchair import APP_NAME
from armchair.desktop.kit import dialogs, theme
from armchair.desktop.robot_panel import RobotPanel

TICK_MS = 33
WARM_UP_MS = 1000
# name, navigation label, module:class, shortcut. Tabs of one navigation entry share its label, in order.
PAGES = (
    ('home', 'Home', 'home:HomePage', '<Control-Key-0>'),
    ('simulator', 'Simulator', 'simulator:SimulatorPage', '<Control-Key-1>'),
    ('live', 'Live monitor', 'live:LivePage', '<Control-Key-7>'),
    ('flights', 'Flight reports', 'flights:FlightsPage', '<Control-Key-3>'),
    ('retrieval', 'Flight reports', 'retrieval:RetrievalPage', None),
    ('logs', 'Logs', 'logs:LogsPage', '<Control-Key-2>'),
    ('programs', 'Reports', 'programs:ProgramsPage', '<Control-Key-4>'),
    ('status', 'Reports', 'status:StatusPage', None),
    ('backups', 'Backups', 'backups:BackupsPage', '<Control-Key-5>'),
    ('checklist', 'Checklist', 'checklist:ChecklistPage', '<Control-Key-6>'),
    ('settings', 'Settings', 'settings:SettingsPage', '<Control-comma>'),
)
TAB_LABELS = {'flights': 'Analysis & playback', 'retrieval': 'Retrieve from robot',
              'programs': 'Program Checker', 'status': 'Robot Status'}
DOTS = {'live': 'SUCCESS', 'offline': 'DISABLED', 'disconnected': 'DISABLED'}  # anything else is a WARNING
STATES = {'offline': 'Not connected · Local files available', 'connecting': 'Connecting', 'live': 'Connected',
          'slow': 'Slow link · waiting', 'reconnecting': 'Reconnecting', 'disconnected': 'Disconnected'}


def trust_question(question):
    """Title and text for a ports.HostKeyQuestion."""
    if question.previous:
        return ('Replace saved robot SSH key?',
                f'A different robot may now be using {question.hostname}.\n\nOld fingerprint: {question.previous}\n'
                f'New fingerprint: {question.fingerprint}\n\nOnly continue if you expect this robot change. The old key '
                'is replaced after the connection succeeds, and you will not be asked again. Other robots are kept.')
    return ('Verify robot SSH host',
            f'Robot: {question.hostname}\n\n{question.fingerprint}\n\nVerify this fingerprint with your robot '
            'administrator. Trust this robot? Its key is saved, so you will not be asked again unless it changes.')


class Shell(ttk.Frame):
    def __init__(self, root, services):
        super().__init__(root)
        self.root, self.services = root, services
        self.pages = {}          # name -> Page, built on first visit
        self.active = None
        self.closing = False
        self._help = None
        self._hosts, self._tabs, self._last_tab = {}, {}, {}
        services.navigate, services.ask, services.show_help = self.show, self.answer, self.show_help
        services.choose_robot = self.choose_robot
        services.link.ask = self.answer
        self.pack(fill='both', expand=True)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._build_navigation()
        self._content = ttk.Frame(self)
        self._content.grid(row=1, column=0, sticky='nsew')
        self.robot_panel = RobotPanel(self._content, services)
        self._build_footer()
        self._build_hosts()
        self._bind_shortcuts()
        services.workspace.changed.connect(self._project_changed)
        services.preferences.changed.connect(self._apply_appearance)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self._project_changed()
        self.show('home')
        self._timer = root.after(TICK_MS, self._tick)
        self._warm_up = root.after(WARM_UP_MS, self._load_pages)

    # Building ------------------------------------------------------------------------
    def _build_navigation(self):
        bar = ttk.Frame(self, padding=(14, 0), style='Panel.TFrame')
        bar.grid(row=0, column=0, sticky='ew')
        self.buttons = {}
        for name, label, _target, _shortcut in PAGES:
            if label not in self.buttons:
                self._last_tab[label] = name
                self.buttons[label] = ttk.Button(bar, text=label, style='Nav.TButton',
                                                 command=lambda label=label: self.show(self._last_tab[label]))
                self.buttons[label].pack(side='left')
        ttk.Button(bar, text='Help', style='Nav.TButton', command=self.show_help).pack(side='left')
        self.connection_button = ttk.Button(bar, text='Connect robot', command=lambda: self.robot_panel.toggle())
        self.connection_button.pack(side='right', pady=7)
        ttk.Separator(self).grid(row=0, column=0, sticky='sew')

    def _build_footer(self):
        footer = ttk.Frame(self, padding=(18, 7), style='Panel.TFrame')
        footer.grid(row=2, column=0, sticky='ew')
        ttk.Separator(self).grid(row=2, column=0, sticky='new')
        footer.columnconfigure(2, weight=1)
        self._indicator = tk.Canvas(footer, width=10, height=10, background=theme.PANEL, highlightthickness=0)
        self._indicator.grid(row=0, column=0, padx=(0, 8))
        self._dot = self._indicator.create_oval(1, 1, 9, 9, outline='')
        self.connection_label = ttk.Label(footer, style='Panel.TLabel')
        self.connection_label.grid(row=0, column=1, sticky='w')
        self.work_label = ttk.Label(footer, style='Muted.Panel.TLabel', anchor='center')
        self.work_label.grid(row=0, column=2, sticky='ew', padx=16)
        # Where saves go is always visible; clicking it opens Settings to switch projects.
        self.project_label = ttk.Label(footer, style='Muted.Panel.TLabel', cursor='hand2')
        self.project_label.grid(row=0, column=3, padx=(0, 18))
        self.project_label.bind('<Button-1>', lambda _event: self.show('settings'))
        ttk.Label(footer, text=APP_NAME.upper(), style='Section.Panel.TLabel').grid(row=0, column=4)

    def _build_hosts(self):
        for name, label, _target, _shortcut in PAGES:
            if name not in TAB_LABELS:
                self._hosts[name] = ttk.Frame(self._content)
                continue
            if label not in self._tabs:
                self._tabs[label] = ttk.Notebook(self._content)
                self._tabs[label].bind('<<NotebookTabChanged>>', lambda _event, label=label: self._tab_chosen(label))
            self._hosts[name] = ttk.Frame(self._tabs[label])
            self._tabs[label].add(self._hosts[name], text=TAB_LABELS[name])

    def _bind_shortcuts(self):
        for name, _label, _target, shortcut in PAGES:
            if shortcut:
                self.root.bind_all(shortcut, lambda _event, name=name: self._shortcut(lambda: self.show(name)))
        self.root.bind_all('<F1>', lambda _event: self._shortcut(self.show_help))
        self.root.bind('<F11>', lambda _event: self.root.attributes('-fullscreen', not self.root.attributes('-fullscreen')))

    def _shortcut(self, action):
        if not dialogs.has_grab(self.root):  # wait while a confirmation is open
            action()
        return 'break'

    # Navigation ----------------------------------------------------------------------
    def page(self, name):
        """The page, built on first use."""
        if name not in self.pages:
            module, _, class_name = next(target for key, _l, target, _s in PAGES if key == name).partition(':')
            page_class = getattr(import_module(f'armchair.desktop.pages.{module}'), class_name)
            self.pages[name] = page_class(self._hosts[name], self.services)
            self.pages[name].pack(fill='both', expand=True)
        return self.pages[name]

    def show(self, name, **request):
        label = next(label for key, label, _t, _s in PAGES if key == name)
        page = self.page(name)
        holder = self._tabs.get(label, self._hosts[name])
        for other in self._content.pack_slaves():
            if other is not holder:
                other.pack_forget()
        self.active = name
        self._last_tab[label] = name
        if label in self._tabs:
            self._tabs[label].select(self._hosts[name])
        if not holder.winfo_manager():
            holder.pack(fill='both', expand=True)
        for key, button in self.buttons.items():
            button.configure(style='NavActive.TButton' if key == label else 'Nav.TButton')
        page.shown(**request)
        self.robot_panel.lift()  # pages are built above it
        return page

    def _tab_chosen(self, label):
        notebook = self._tabs[label]
        name = next(name for name, host in self._hosts.items() if str(host) == notebook.select())
        if notebook.winfo_manager() and name != self.active:
            self.show(name)

    def show_help(self, topic='Getting started'):
        from armchair.desktop.pages.help import HelpWindow
        if self._help is None or not self._help.winfo_exists():
            self._help = HelpWindow(self.root)
        self._help.show_topic(topic)

    def choose_robot(self, message=''):
        self.robot_panel.open(message)

    # State ---------------------------------------------------------------------------
    def answer(self, question):
        """Answer a job's question. Unknown questions keep their safe default."""
        if question.kind == 'host_key':
            self._schedule_tick()  # this runs inside a tick; live data must not wait for the answer
            return dialogs.askyesno(*trust_question(question.details), parent=self.root, default='no',
                                    expired=question.answered.is_set)
        return question.answer

    def _tick(self):
        try:
            self.services.tick()
            if not self.closing:
                self._show_connection()
                self.pages[self.active].tick()
        finally:
            # Also after an error: a stopped timer would freeze every page.
            if not self.closing:
                self._schedule_tick()

    def _schedule_tick(self):
        self.root.after_cancel(self._timer)
        self._timer = self.root.after(TICK_MS, self._tick)

    def _show_connection(self):
        link = self.services.link
        text = STATES[link.state]
        if link.settings is not None:
            text = (f'Not connected · Downloads from {link.settings.ip}' if link.state == 'offline' else
                    f'{text} · {link.settings.model} · {link.settings.ip}')
        working = ' · '.join(self.services.work_in_progress())
        for label, value in ((self.connection_label, text), (self.work_label, working)):
            if label.cget('text') != value:
                label.configure(text=value)
        self.connection_button.configure(text=f'Robot {link.settings.ip}' if link.settings else 'Connect robot')
        self._indicator.itemconfigure(self._dot, fill=getattr(theme, DOTS.get(link.state, 'WARNING')))

    def _project_changed(self):
        self.project_label.configure(text=f'Project · {self.services.workspace.project}')
        for page in self.pages.values():
            page.project_changed()

    def _apply_appearance(self):
        preferences = self.services.preferences
        if theme.MODE != preferences.theme:
            theme.apply_theme(self.root, preferences.theme)
        theme.set_text_scale(self.root, preferences.text_scale)

    def _load_pages(self):
        """Import page code ahead of the first click. Imports only: Tk is never called off the main thread."""
        def load(job):
            for _name, _label, target, _shortcut in PAGES:
                job.wait(.05)  # let the UI thread run between modules
                import_module(f'armchair.desktop.pages.{target.partition(":")[0]}')
        self.services.jobs.start('Page warm-up', load, background=True)

    def maximize(self):
        try:
            self.root.state('zoomed')  # Windows and macOS
        except tk.TclError:
            self.root.attributes('-zoomed', True)  # X11 window managers

    def close(self):
        """Ask about unsaved work first; declining any question keeps everything running."""
        if self.closing:
            return
        for page in self.pages.values():
            question = page.unsaved()
            if question and not dialogs.askyesno(f'Close {APP_NAME}?', question, parent=self.root, default='no'):
                return
        self.closing = True
        self.root.after_cancel(self._timer)
        self.root.after_cancel(self._warm_up)
        for page in self.pages.values():
            page.closed()
        self.services.shut_down()
        self.root.destroy()
