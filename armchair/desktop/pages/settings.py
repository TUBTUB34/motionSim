"""Working folder, projects, appearance and saved robots."""
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, ttk

from armchair import APP_NAME, __version__
from armchair.application.jobs import Refused
from armchair.application.preferences import TEXT_SCALES
from armchair.application.workspace import DEFAULT_PROJECT, FOLDERS, list_projects
from armchair.desktop.kit import dialogs
from armchair.desktop.kit.page import Page
from armchair.desktop.kit.theme import ScrollableFrame

TEXT_SIZES = dict(zip(TEXT_SCALES, ('Small', 'Standard', 'Large', 'Larger', 'Largest')))


def open_folder(path):
    """Show a folder in the system's file manager."""
    if sys.platform == 'win32':
        os.startfile(path)
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])


class SettingsPage(Page):
    title = 'Settings'

    def __init__(self, parent, services):
        super().__init__(parent, services)
        self.heading().pack(fill='x')
        scroll = ScrollableFrame(self, padding=24)
        scroll.pack(fill='both', expand=True)
        self._body = scroll.content
        self._notes = []
        self._build_workspace(self._section('Working folder', 'Holds one folder per project. Everything you save goes '
                                            'into the active project.'))
        self._build_project(self._section('Project', 'Pages save to and open from this project.'))
        self._build_appearance(self._section('Appearance', 'Applies at once. PDFs keep their print colours and sizes.'))
        self._build_robots(self._section('Saved robots', 'Addresses offered in every robot list. Passwords are never saved.'))
        ttk.Label(self._body, textvariable=self.status, style='Muted.TLabel').pack(anchor='w', pady=(4, 16))
        ttk.Label(self._body, text=f'{APP_NAME} {__version__}', style='Muted.TLabel').pack(anchor='w')
        self._body.bind('<Configure>', lambda event: [note.configure(wraplength=max(240, event.width - 40)) for note in self._notes])
        services.preferences.changed.connect(self.refresh)
        self.refresh()

    def _section(self, title, note):
        section = ttk.Frame(self._body)
        section.pack(fill='x', pady=(0, 24))
        ttk.Label(section, text=title, style='Title.TLabel').pack(anchor='w')
        self._notes.append(ttk.Label(section, text=note, style='Muted.TLabel'))
        self._notes[-1].pack(anchor='w', fill='x', pady=(4, 10))
        return section

    def _build_workspace(self, section):
        self.folder_label = ttk.Label(section)
        self.folder_label.pack(anchor='w', pady=(0, 8))
        self.folder_note = ttk.Label(section, style='Muted.TLabel')
        self._notes.append(self.folder_note)
        row = ttk.Frame(section)
        row.pack(anchor='w')
        ttk.Button(row, text='Change folder…', command=self.choose_workspace).pack(side='left')
        ttk.Button(row, text='Open folder', command=self.open_workspace).pack(side='left', padx=8)
        self.legacy_row = ttk.Frame(section)
        self.legacy_label = ttk.Label(self.legacy_row, style='Muted.TLabel')
        self.legacy_label.pack(side='left')
        self.move_button = ttk.Button(self.legacy_row, command=self.move_legacy)
        self.move_button.pack(side='left', padx=12)

    def _build_project(self, section):
        row = ttk.Frame(section)
        row.pack(anchor='w')
        self.project = ttk.Combobox(row, state='readonly', width=32)
        self.project.pack(side='left')
        self.project.bind('<<ComboboxSelected>>', lambda _event: self.select_project(self.project.get()))
        self.new_name = ttk.Entry(row, width=28)
        self.new_name.pack(side='left', padx=(24, 8))
        self.new_name.bind('<Return>', lambda _event: self.create_project())
        ttk.Button(row, text='Create project', command=self.create_project).pack(side='left')
        self._notes.append(ttk.Label(section, style='Muted.TLabel', text='Subfolders: ' + ', '.join(FOLDERS.values())
                                     + '. Each appears when something is first saved in it.'))
        self._notes[-1].pack(anchor='w', fill='x', pady=(8, 0))

    def _build_appearance(self, section):
        preferences = self.services.preferences
        self.theme, self.text_size = tk.StringVar(), tk.IntVar()
        for variable, change, choices in (
                (self.theme, preferences.set_theme, {'dark': 'Dark', 'light': 'Light'}),
                (self.text_size, preferences.set_text_scale, {scale: f'{name} ({scale} %)' for scale, name in TEXT_SIZES.items()})):
            row = ttk.Frame(section)
            row.pack(anchor='w', pady=(0, 8))
            for value, caption in choices.items():
                ttk.Radiobutton(row, text=caption, value=value, variable=variable,
                                command=lambda variable=variable, change=change: self._save(change, variable.get())
                                ).pack(side='left', padx=(0, 16))

    def _build_robots(self, section):
        self.robots = tk.Listbox(section, height=5, exportselection=False)
        self.robots.pack(anchor='w', fill='x')
        self.robots.bind('<<ListboxSelect>>', lambda _event: self._robot_chosen())
        self.remove_button = ttk.Button(section, text='Remove', command=self.remove_robot)
        self.remove_button.pack(anchor='w', pady=(8, 0))

    # State ----------------------------------------------------------------------------
    def shown(self):
        self.refresh()

    def project_changed(self):
        self.refresh()

    def refresh(self):
        workspace, preferences = self.services.workspace, self.services.preferences
        self.folder_label.configure(text=str(workspace.root))
        if workspace.root.is_dir():
            self.folder_note.pack_forget()
        else:
            reachable = Path(workspace.root.anchor).exists()
            self.folder_note.configure(style='Muted.TLabel' if reachable else 'Warning.TLabel', text=(
                'This working folder does not exist yet. It is created the first time you save something.' if reachable else
                'This working folder is not available. Reconnect its drive or choose another working folder; nothing is '
                'saved until then.'))
            self.folder_note.pack(anchor='w', fill='x', pady=(0, 8), after=self.folder_label)
        if preferences.load_error:
            self.status.set(preferences.load_error)
        # The active and the default project are always offered, even before anything is saved in them.
        projects = {name.casefold(): name for name in (DEFAULT_PROJECT, workspace.project, *workspace.projects())}
        self.project.configure(values=sorted(projects.values(), key=str.casefold))
        self.project.set(workspace.project)
        self.theme.set(preferences.theme)
        self.text_size.set(preferences.text_scale)
        self.robots.delete(0, 'end')
        self.robots.insert('end', *preferences.addresses)
        self._robot_chosen()
        if workspace.legacy_folders():
            self.legacy_label.configure(text=f'Files from an earlier version are in {workspace.legacy}.')
            self.move_button.configure(text=f'Move into {workspace.project}', state='disabled' if self.job else 'normal')
            self.legacy_row.pack(anchor='w', pady=(12, 0))
        else:
            self.legacy_row.pack_forget()

    def _robot_chosen(self):
        self.remove_button.configure(state='normal' if self.robots.curselection() else 'disabled')

    # Actions --------------------------------------------------------------------------
    def _save(self, change, *values, **options):
        """Apply a change that is stored; on failure say why and show the settings that are still in effect."""
        try:
            change(*values, **options)
            return True
        except (Refused, ValueError, OSError) as error:
            dialogs.showwarning('Setting not changed', str(error), parent=self)
            self.refresh()
            return False

    def choose_workspace(self):
        workspace = self.services.workspace
        chosen = filedialog.askdirectory(parent=self, title='Working folder for projects', mustexist=True,
                                         initialdir=workspace.root if workspace.root.is_dir() else None)
        if not chosen:
            return
        root = Path(chosen)
        projects = list_projects(root)
        if not projects and root.name in list_projects(root.parent):
            # A project folder was picked: use the folder that holds it, with that project active.
            root, projects = root.parent, [root.name]
        same = next((name for name in projects if name.casefold() == workspace.project.casefold()), None)
        self._save(workspace.switch, same or (projects[0] if projects else DEFAULT_PROJECT), root=root)

    def open_workspace(self):
        root = self.services.workspace.root
        if root.is_dir():
            open_folder(root)
        else:
            self.status.set('The working folder appears when you first save something.')

    def select_project(self, name):
        if name != self.services.workspace.project:
            self._save(self.services.workspace.switch, name)

    def create_project(self):
        if self._save(self.services.workspace.switch, self.new_name.get(), create=True):
            self.new_name.delete(0, 'end')
            self.status.set(f'Created project {self.services.workspace.project}.')

    def remove_robot(self):
        selected = self.robots.curselection()
        if selected:
            self._save(self.services.preferences.remove_address, self.robots.get(selected[0]))

    def move_legacy(self):
        workspace = self.services.workspace

        def moved(result):
            done, skipped, failed = result
            lines = [f'{len(done)} moved into {workspace.project}.']
            lines += [f'Kept, because the project already has it: {name}' for name in skipped]
            lines += [f'Not moved: {name}' for name in failed]
            self.status.set(lines[0])
            self.refresh()
            (dialogs.showwarning if skipped or failed else dialogs.showinfo)('Earlier files', '\n'.join(lines), parent=self)
        self.start('Moving earlier files', workspace.move_legacy, done=moved)
        self.refresh()
