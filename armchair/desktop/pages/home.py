"""Task entry points and a factual summary of this session."""
import time
from tkinter import ttk

from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import ScrollableFrame

SECTIONS = (
    ('Inspect the robot', 'Watch and record live telemetry, or investigate saved events and motion.', (
        ('Live simulator', 'simulator'), ('Live monitor & recording', 'live'), ('Logs & incidents', 'logs'),
        ('Flight analysis', 'flights'))),
    ('Review and report', 'Use program sources for static checks; use recorded evidence for Robot Status.', (
        ('Program Checker', 'programs'), ('Robot Status report', 'status'))),
    ('Commission and maintain', 'Record inspection evidence and preserve robot files for your next visit.', (
        ('Commissioning checklist', 'checklist'), ('Robot backup', 'backups'))),
)
# Page titles, in the order Home lists what they hold (see Page.summary).
HOLDERS = ('Live monitor', 'Logs', 'Flight reports', 'Retrieve from robot', 'Program Checker', 'Robot Status',
           'Backups', 'Checklist')
REFRESH_SECONDS = .5


class HomePage(Page):
    title = 'Your robot workspace'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self._next_refresh = 0.
        self.heading().pack(fill='x')
        scroll = ScrollableFrame(self, padding=24)
        scroll.pack(fill='both', expand=True)
        body = scroll.content
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        self._build_tasks(body)
        self._build_session(body)

    def _build_tasks(self, body):
        tasks = ttk.Frame(body)
        tasks.grid(row=0, column=0, sticky='nsew', padx=(0, 28))
        self.task_buttons, descriptions = {}, []
        for index, (title, description, actions) in enumerate(SECTIONS):
            if index:
                ttk.Separator(tasks).pack(fill='x', pady=(8, 24))
            ttk.Label(tasks, text=title, style='Title.TLabel').pack(anchor='w')
            descriptions.append(ttk.Label(tasks, text=description, style='Muted.TLabel'))
            descriptions[-1].pack(fill='x', pady=(8, 12))
            for text, page in actions:
                self.task_buttons[page] = ttk.Button(tasks, text=text, command=lambda page=page: self.services.navigate(page))
                self.task_buttons[page].pack(anchor='w', pady=(0, 6))
        tasks.bind('<Configure>', lambda event: _wrap(descriptions, event.width))

    def _build_session(self, body):
        session = ttk.Frame(body, padding=18, style='Panel.TFrame')
        session.grid(row=0, column=1, sticky='new')
        ttk.Label(session, text='This session', style='Title.Panel.TLabel').pack(anchor='w')
        self.facts = {}
        for name in ('Robot', *HOLDERS):
            ttk.Label(session, text=name, style='Panel.TLabel').pack(anchor='w', pady=(12, 4))
            self.facts[name] = ttk.Label(session, style='Muted.Panel.TLabel')
            self.facts[name].pack(fill='x')
        ttk.Separator(session).pack(fill='x', pady=18)
        note = ttk.Label(session, style='Muted.Panel.TLabel', text='Switch pages freely. Loaded evidence and active transfers '
                         'stay available until you close the app. Save reports and checklists to keep them.')
        note.pack(fill='x')
        session.bind('<Configure>', lambda event: _wrap([*self.facts.values(), note], event.width - 36)
                     if event.widget is session else None)

    def shown(self):
        self.refresh()

    def tick(self):
        if time.monotonic() >= self._next_refresh:
            self.refresh()

    def refresh(self):
        self._next_refresh = time.monotonic() + REFRESH_SECONDS
        link = self.services.link
        robot = f'{link.settings.model} · {link.settings.ip} · {link.describe()}' if link.settings else link.describe()
        for name, label in self.facts.items():
            text = robot if name == 'Robot' else self.services.summaries.get(name, 'Not opened')
            if label.cget('text') != text:
                label.configure(text=text)


def _wrap(labels, width):
    for label in labels:
        label.configure(wraplength=max(160, width))
