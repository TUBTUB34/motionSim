"""What a page may use. Built once in bootstrap.py; pages receive this and nothing else."""
from dataclasses import dataclass, field

from armchair.application.archives import Archives
from armchair.application.capture import LiveCapture
from armchair.application.jobs import Jobs
from armchair.application.mountings import Mountings
from armchair.application.playback import Playback
from armchair.application.preferences import Preferences
from armchair.application.robot_link import RobotLink
from armchair.application.signals import Signal
from armchair.application.view_options import ViewOptions
from armchair.application.workspace import Workspace


@dataclass
class Services:
    jobs: Jobs
    preferences: Preferences
    workspace: Workspace
    link: RobotLink
    capture: LiveCapture
    playback: Playback
    archives: Archives           # what the project holds of each robot
    mountings: Mountings
    view: ViewOptions
    robot_files: object          # ports.RobotFiles
    adapters: object             # the file and PDF functions a feature needs, see bootstrap.Adapters
    ask: object = None           # answers job questions, such as trusting a host key; set by the desktop
    navigate: object = None      # navigate(page, **request) shows a page; set by the shell
    choose_robot: object = None  # choose_robot(message) opens the robot panel; set by the shell
    show_help: object = None     # show_help(topic); set by the shell
    summaries: dict = field(default_factory=dict)  # page name -> what is loaded, shown on Home
    ticked: Signal = field(default_factory=Signal)  # after every UI timer turn, for widgets that are not pages

    def tick(self):
        """One turn of the UI timer."""
        self.jobs.pump()
        self.link.tick()
        self.playback.tick()
        self.ticked.emit()

    def remember_address(self, ip):
        """Save an address that was just used. A full or unwritable list must not stop the work."""
        try:
            self.preferences.add_address(ip)
        except (ValueError, OSError):
            pass

    def work_in_progress(self):
        """Everything still saving into the project, by name (WRK-03)."""
        return self.jobs.running() + (['Live monitor recording'] if self.capture.is_recording else [])

    def shut_down(self):
        self.playback.pause()
        self.link.disconnect()
        self.jobs.cancel_all()
        self.capture.discard_recording()
