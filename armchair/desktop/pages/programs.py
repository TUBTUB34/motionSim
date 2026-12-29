"""Program check: choose sources, review one program, export its report."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from armchair.application.programs import pull_programs
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.widgets import ConnectionForm
from armchair.desktop.program_panels import OptionsPanel, ReviewPanel
from armchair.domain.program_checks import MANUAL, REVIEW
from armchair.domain.program_findings import program_report
from armchair.domain.program_review import review_program

LOCAL, ROBOT = SOURCES = ('Local folder', 'Robot')
INTRODUCTION = ('Choose a local folder or select Robot and pull its programs.\n\nSelect a URP to generate its report '
                'using the matching script and referenced installation. A missing installation produces a warning; the '
                'script review still runs. Advanced settings are optional.')
ARCHIVE_TYPES = [('Robot archives', '*.zip *.tar *.tar.gz *.tgz'), ('TAR backup', '*.tar *.tar.gz *.tgz'),
                 ('ZIP archive', '*.zip')]


class ProgramsPage(Page):
    title = 'Program Checker'
    help_topic = 'Program Check'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.pairs = []
        self.review = None
        self._reviews = {}         # index in pairs -> ProgramReview made with the current options
        self._offered_ip = None    # the connected robot that was already offered as the source
        self.source = tk.StringVar(value=LOCAL)
        self.folder = tk.StringVar()
        self.origin = tk.StringVar()
        self.warning = tk.StringVar()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        bar = self.heading()
        bar.grid(row=0, column=0, sticky='ew')
        self.export_button = ttk.Button(bar, text='Export report…', command=self.export)
        self.export_button.pack(side='right', padx=8)
        self._build_selectors()
        self._build_notices()
        self.panel = ReviewPanel(self)
        self.toggle_advanced(show=False)
        status = ttk.Label(self, textvariable=self.status, wraplength=850, padding=16, style='Muted.TLabel')
        status.grid(row=4, column=0, sticky='ew')
        self.change_source()
        self.panel.details.set(INTRODUCTION)
        services.link.changed.connect(self._offer_robot)
        self._offer_robot()

    # Building ------------------------------------------------------------------------
    def _build_selectors(self):
        area = ttk.Frame(self, padding=16)
        area.grid(row=1, column=0, sticky='ew')
        area.columnconfigure(1, weight=1)
        actions = ttk.Frame(area)
        actions.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 12))
        self.source_choice = ttk.Combobox(actions, textvariable=self.source, values=SOURCES, state='readonly', width=12)
        self.source_choice.pack(side='left', padx=(0, 8))
        self.source_choice.bind('<<ComboboxSelected>>', lambda _event: self.change_source())
        self.load_button = ttk.Button(actions, style='Accent.TButton', command=self.load)
        self.load_button.pack(side='left', padx=(0, 10))
        self.advanced_button = ttk.Button(actions, text='Advanced…', command=self.toggle_advanced)
        self.advanced_button.pack(side='right')
        self.cancel_button = ttk.Button(actions, text='Cancel', command=self.cancel)
        self.cancel_button.pack(side='right', padx=8)
        ttk.Entry(actions, textvariable=self.folder, state='readonly').pack(side='left', fill='x', expand=True)
        self.connection = ConnectionForm(area, self.services)
        self.connection.grid(row=1, column=0, columnspan=3, sticky='ew', pady=(0, 10))
        ttk.Label(area, text='Program (URP)').grid(row=2, column=0, padx=(0, 10))
        self.programs = ttk.Combobox(area, state='readonly')
        self.programs.grid(row=2, column=1, sticky='ew')
        self.programs.bind('<<ComboboxSelected>>', lambda _event: self.select_program())
        self.run_button = ttk.Button(area, text='Generate report', command=self.run)
        self.run_button.grid(row=2, column=2, padx=(10, 0))
        self.options = OptionsPanel(self, self.invalidate)
        self._inputs = [self.load_button]
        for text, command in (('Backup / configuration archive…', self.choose_archive),
                              ('URP / script files…', self.choose_files),
                              ('Restore automatic guidance', self.options.reset)):
            self._inputs.append(ttk.Button(self.options.actions, text=text, command=command))
            self._inputs[-1].pack(side='left', padx=(0, 8))

    def _build_notices(self):
        notices = ttk.Frame(self, padding=(18, 0, 18, 10))
        notices.grid(row=2, column=0, sticky='ew')
        labels = (ttk.Label(notices, textvariable=self.origin, style='Muted.TLabel'),
                  ttk.Label(notices, textvariable=self.warning, style='Warning.TLabel'))
        for label in labels:
            label.pack(fill='x')
        notices.bind('<Configure>', lambda event: [label.configure(wraplength=max(600, event.width - 36))
                                                   for label in labels])

    def toggle_advanced(self, show=None):
        """The options take the place of the results, which any change to them discards; a small window fits only one."""
        show = not self.options.winfo_manager() if show is None else show
        shown, hidden = (self.options, self.panel) if show else (self.panel, self.options)
        hidden.grid_forget()
        shown.grid(row=3, column=0, sticky='new' if show else 'nsew', padx=18)
        self.advanced_button.configure(text='Hide advanced' if show else 'Advanced…')

    # State ----------------------------------------------------------------------------
    def busy_changed(self, _busy=False):
        busy = self.job is not None
        for button in self._inputs:
            button.configure(state='disabled' if busy else 'normal')
        for choice in (self.source_choice, self.programs):
            choice.configure(state='disabled' if busy else 'readonly')
        self.connection.set_enabled(not busy)
        self.options.set_enabled(not busy)
        self.run_button.configure(state='normal' if self.selected is not None and not busy else 'disabled')
        self.export_button.configure(state='normal' if self.review and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')

    @property
    def selected(self):
        """Index of the chosen program, or None."""
        index = self.programs.current()
        return index if 0 <= index < len(self.pairs) else None

    def _offer_robot(self):
        """Make a newly connected robot the source, once; never at the cost of programs that are already loaded."""
        link = self.services.link
        if not link.active or link.settings.ip == self._offered_ip:
            return
        self._offered_ip = link.settings.ip
        if self.source.get() != ROBOT and not self.pairs and self.job is None:
            self.source.set(ROBOT)
            self.change_source()

    def change_source(self):
        self._set_programs([], 'No program selected')
        self.folder.set('No folder selected')
        if self.source.get() == ROBOT:
            self.connection.grid()
            self.load_button.configure(text='Pull programs…')
            self.status.set('Pull /programs from the robot, then choose a URP. A local copy is kept for later review.')
        else:
            self.connection.grid_remove()
            self.load_button.configure(text='Choose folder…')
            self.status.set('Choose the folder containing your URP, script and installation files.')

    def _set_programs(self, pairs, origin):
        self.pairs = pairs
        self.programs.configure(values=[self._label(pair) for pair in pairs])
        self.programs.set('Select a URP…' if pairs else '')
        self.invalidate()
        self.origin.set(origin)
        self.summary(f'{len(pairs)} program(s) found' if pairs else 'No programs loaded')

    def _label(self, pair):
        """The path tells programs with the same name apart."""
        location, folder = pair.origin.location, Path(self.folder.get())
        return f'{pair.name} — {location.relative_to(folder) if folder in location.parents else location}'

    def invalidate(self):
        """The sources or options changed: nothing reviewed before may be shown or exported any more."""
        self.review = None
        self._reviews = {}
        self.warning.set('')
        text = 'Select a source folder, then choose a URP. Its script and installation will be matched automatically.'
        if self.selected is not None:
            pair = self.pairs[self.selected]
            kinds = 'URP + script' if pair.urp and pair.script else 'URP only' if pair.urp else 'Script only'
            self.origin.set(f'{pair.origin.path.name if pair.origin.member else pair.origin.path.parent} · {kinds} · '
                            f'Confirm the files were saved together.')
            note = ('Settings changed · Generate report to apply them.' if pair.script else
                    'Missing generated .script. Generate report for a limited metadata review.')
            self.status.set(note)
            text = '\n\n'.join((note, '\n'.join(source.identity for source in (pair.urp, pair.script) if source),
                                'Source matching uses the same folder and filename stem. Confirm the URP and script '
                                'were saved together.'))
        self.panel.show(None, text)
        self.busy_changed()

    # Sources ----------------------------------------------------------------------------
    def choose_folder(self):
        path = filedialog.askdirectory(parent=self, title='Choose folder containing URP, script and installation files',
                                       mustexist=True,
                                       initialdir=self.services.workspace.dialog_start('programs'))
        if path:
            self.scan(path)

    def choose_archive(self):
        path = filedialog.askopenfilename(parent=self, title='Select robot backup or configuration archive',
                                          filetypes=ARCHIVE_TYPES,
                                          initialdir=self.services.workspace.dialog_start('backups'))
        if path:
            self.scan(path)

    def choose_files(self):
        paths = filedialog.askopenfilenames(parent=self, title='Select a URP and its saved script (or either file)',
                                            initialdir=self.services.workspace.dialog_start('programs'),
                                            filetypes=[('UR program source', '*.urp *.script')])
        kinds = {Path(path).suffix.lower(): path for path in paths}
        if len(paths) == 1:
            self.scan(paths[0])
        elif len(paths) == 2 and kinds.keys() == {'.urp', '.script'}:
            self.scan(kinds['.urp'], script=kinds['.script'])
        elif paths:
            self.status.set('Select one URP and one script, or use Choose folder for multiple programs.')

    def load(self):
        if self.source.get() == ROBOT:
            self.pull()
        else:
            self.choose_folder()

    def pull(self):
        if self.job is not None:
            return
        credentials = self.attempt(self.connection.credentials)
        if credentials is None:
            return
        workspace = self.services.workspace
        if self.services.link.active:
            folder = workspace.robot_path('programs', credentials.ip)
        else:
            folder = filedialog.askdirectory(parent=self, title='Choose where to save the robot programs folder',
                                             mustexist=True, initialdir=workspace.dialog_start('programs', saving=True))
        folder = self.attempt(lambda: workspace.prepare(folder)) if folder else None
        if folder is None:
            return
        self._set_programs([], 'No program selected')
        self.folder.set(str(folder))
        self.status.set(f'Connecting to robot and retrieving program sources into {folder}…')
        robot_files = self.services.robot_files
        self.start('Robot program download', lambda job: pull_programs(robot_files, credentials, job, folder),
                   credentials=credentials, done=self.scan,
                   failed=lambda message: self.status.set(f'Robot download failed: {message}'),
                   cancelled=lambda: self.status.set('Robot download cancelled.'))

    def scan(self, path, *, script=None):
        """List the programs in ``path``. A URP given together with its script is reviewed at once."""
        if self.job is not None:
            return
        path = Path(path).resolve()
        discover = self.services.adapters.discover_programs

        def find(job):
            return [pair for pair in discover(path, script=script, check=job.check) if pair.urp
                    or path.suffix.lower() == '.script']

        def found(pairs):
            if pairs:
                origin = f'{len(pairs)} program(s) found · Select a URP to generate its report.'
                status = 'Choose a program above. Matching script and installation are loaded automatically.'
            else:
                origin = 'No URP files found'
                status = 'Choose a folder containing URPs, or use Advanced for a standalone script.'
            self._set_programs(pairs, origin)
            self.status.set(status)
            if script:
                self.programs.current(0)
                self.run()
        self.folder.set(str(path))
        self._set_programs([], 'Finding URP, script and installation files…')
        self.status.set('Finding URPs in this folder and its subfolders…')
        self.start('Program search', find, done=found, failed=self._failed, cancelled=self._cancelled)

    # Review -----------------------------------------------------------------------------
    def select_program(self):
        index = self.selected
        if index in self._reviews:
            self._show_review(self._reviews[index])
        elif index is not None:
            self.run()

    def run(self):
        index = self.selected
        if self.job is not None or index is None:
            return
        pair = self.pairs[index]
        self.review = None
        self.warning.set('')
        self.origin.set(pair.origin.identity)
        self.panel.show(None, '')
        self.busy_changed()
        try:
            profile, limits = self.options.read()
        except ValueError as error:
            self.toggle_advanced(show=True)
            self.status.set(str(error))
            return
        load = self.services.adapters.load_program

        def review(job):
            program = load(pair)
            job.check()
            return review_program(program, profile, limits)

        def reviewed(result):
            self._reviews[index] = result
            self._show_review(result)
        self.status.set(f'Reviewing {pair.name} · Matching script and installation…')
        self.start('Program review', review, done=reviewed, failed=self._failed, cancelled=self._cancelled)

    def _failed(self, message):
        self.status.set(f'Program Check failed: {message}')
        self.panel.details.set(message)

    def _cancelled(self):
        self.status.set('Cancelled · Choose a URP or generate its report again.')

    def _show_review(self, review):
        self.review = review
        program, report = review.program, program_report(review)
        warnings = []
        if not program.installation_source:
            warnings.append('Installation unavailable: ' +
                            (program.installation_note or 'No matching installation in the selected files.') +
                            ' Report generated without installation settings.')
        if not program.pair.script:
            warnings.append('Matching .script missing; only a limited metadata review is available.')
        self.warning.set(' '.join(warnings))
        self.origin.set(f'{program.pair.origin.identity} · Installation: '
                        f'{program.installation_source or "not matched"}')
        manual = sum(status == MANUAL for _category, status in review.checklist)
        self.status.set(f'{review.name} · health score {report.score}/100 · {len(report.findings)} findings · '
                        f'{manual} checks need manual review · Export this report or choose another URP.')
        self.summary(f'{review.name} · health score {report.score}/100 · {len(report.findings)} findings')
        self.panel.show(review, _overview(review, report, warnings))
        self.toggle_advanced(show=False)
        self.busy_changed()

    def export(self):
        if self.review is None or self.job is not None:
            return
        destination = filedialog.asksaveasfilename(
            parent=self, title='Export Program Check PDF', defaultextension='.pdf', filetypes=[('PDF report', '*.pdf')],
            initialdir=self.services.workspace.dialog_start('reports', saving=True),
            initialfile=f'{self.review.name}_program_check.pdf')
        if destination:
            review, export = self.review, self.services.adapters.export_program_pdf
            self.status.set('Creating Program Check PDF…')
            self.start('Program report export', lambda job: export(review, destination, job),
                       done=lambda path: self.status.set(f'Program report saved: {path}'),
                       failed=lambda message: self.status.set(f'Program Check failed: {message}'))


def _overview(review, report, warnings):
    """What the details show before a check is selected."""
    flagged = sum(finding.status == REVIEW for finding in review.findings)
    severities = ' · '.join(f'{name} {count}' for name, count in report.counts() if count)
    return '\n\n'.join(filter(None, (
        ' · '.join(filter(None, (f'Review complete · program health score {report.score}/100', severities,
                                 f'{flagged} source lines need attention.'))),
        ' '.join(warnings),
        '\n'.join(f'{finding.id} · {finding.severity} · {finding.location}: {finding.issue}\nFix: {finding.fix}'
                  for finding in report.findings[:3]),
        'Select a check or expand it to inspect the source evidence.', review.profile,
        'Manual review means the source cannot establish the result. Recommendations are not safety limits or '
        'certification.')))
