"""Composition root: the only module that sees every layer."""
from importlib import import_module
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from armchair import APP_NAME

# What features may ask of the outside world: name -> module:function, imported on first use so that
# Matplotlib and the parsers do not slow the start (NFR-08).
ADAPTERS = {
    'load_robot_mesh': 'meshes:load_robot_mesh',
    'atomic_file': 'files:atomic_file',
    'write_text': 'files:write_text',
    'read_bounded': 'files:read_bounded',
    'discover_recordings': 'recordings:discover_recordings',
    'load_recording': 'recordings:load_recording',
    'validate_recording': 'recordings:validate_recording',
    'write_csv': 'csv_file:write_csv',
    'load_logs': 'log_files:load_logs',
    'with_partner': 'log_files:with_partner',
    'save_log_pair': 'log_files:save_log_pair',
    'load_checklist': 'checklist_file:load_checklist',
    'save_checklist': 'checklist_file:save_checklist',
    'export_checklist_csv': 'checklist_file:export_checklist_csv',
    'discover_programs': 'program_files:discover_programs',
    'load_program': 'program_files:load_program',
    'load_evidence': 'evidence_files:load_evidence',
    'export_flight_pdf': 'pdf.flight:export_flight_pdf',
    'export_program_pdf': 'pdf.program:export_program_pdf',
    'export_status_pdf': 'pdf.status:export_status_pdf',
}


def _lazy(target):
    module, _, name = target.partition(':')
    return lambda *args, **kwargs: getattr(import_module(f'armchair.adapters.{module}'), name)(*args, **kwargs)


def build_services(*, preferences_path=None, workspace=None, legacy=None, trust_path=None, robot_files=None,
                   open_client=None):
    """Wire the application without a window. Tests pass temporary paths and fake robots."""
    from armchair.adapters.preferences_file import PreferencesFile
    from armchair.adapters.recording_file import RecordingFile
    from armchair.adapters.rtde import RTDEClient
    from armchair.adapters.ssh.session import SshRobotFiles
    from armchair.application.capture import LiveCapture
    from armchair.application.flights import FlightLibrary
    from armchair.application.jobs import Jobs
    from armchair.application.mountings import Mountings
    from armchair.application.playback import Playback
    from armchair.application.preferences import Preferences
    from armchair.application.robot_link import RobotLink
    from armchair.application.services import Services
    from armchair.application.view_options import ViewOptions
    from armchair.application.workspace import Workspace
    if preferences_path is not None:
        # An isolated run keeps its projects and earlier files beside its own preferences.
        workspace = workspace or Path(preferences_path).parent / 'Projects'
        legacy = legacy or Path(preferences_path).parent
    jobs, mountings = Jobs(), Mountings()
    preferences = Preferences(PreferencesFile(preferences_path))
    capture = LiveCapture(RecordingFile)
    robot_files = robot_files or SshRobotFiles(trust_path=trust_path)
    link = RobotLink(jobs, robot_files, open_client or (lambda ip, rate: RTDEClient(ip, frequency=rate)), capture, mountings)
    adapters = SimpleNamespace(**{name: _lazy(target) for name, target in ADAPTERS.items()})
    projects = Workspace(preferences, root=workspace, legacy=legacy)
    services = Services(jobs=jobs, preferences=preferences, workspace=projects, link=link, capture=capture,
                        playback=Playback(), flights=FlightLibrary(projects, jobs, adapters.discover_recordings),
                        mountings=mountings, view=ViewOptions(), robot_files=robot_files, adapters=adapters)
    services.workspace.busy = services.work_in_progress
    link.remember = services.remember_address
    return services


def open_window(services):
    from armchair.desktop.kit import theme
    from armchair.desktop.shell import Shell
    root = theme.make_root()
    theme.apply_theme(root, services.preferences.theme)
    theme.set_text_scale(root, services.preferences.text_scale)
    root.title(APP_NAME)
    root.geometry('1440x900')
    root.minsize(1120, 740)
    return Shell(root, services)


def main():
    """Start the application; ``--smoke-test`` checks a packaged build offline and exits."""
    if '--smoke-test' not in sys.argv:
        shell = open_window(build_services())
        shell.maximize()
        shell.root.mainloop()
        return
    from armchair.smoke import check
    # A smoke run must never touch the user's saved addresses, projects or SSH keys.
    with TemporaryDirectory(prefix='armchair-smoke-') as folder:
        shell = open_window(build_services(preferences_path=Path(folder) / 'preferences.json',
                                           trust_path=Path(folder) / 'known_hosts'))
        try:
            check(shell)
        except Exception:
            import traceback
            if sys.stderr is not None:
                traceback.print_exc()
            sys.exit(1)
        finally:
            shell.closing or shell.close()
