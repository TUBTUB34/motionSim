"""The one owner of the robot connection. Pages read its state and ask it for credentials at action time."""
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
import time

from armchair.application.jobs import Refused
from armchair.application.live_stream import DATA_TIMEOUT, RATES, STALE_AFTER, LiveStream
from armchair.application.mountings import LIVE
from armchair.application.ports import Credentials, absolute_robot_path
from armchair.application.preferences import normalize_address
from armchair.application.signals import Signal
from armchair.domain.installation import MAX_FILE_SIZE, decode_installation
from armchair.domain.robots import MODELS, identify_models

DEFAULT_USERNAME = 'root'
PASSWORD_NOTICE = 'Payload info will not be loaded without an SSH password. Blank username uses root.'
NO_ROBOT = 'Choose a robot first.'
NO_PASSWORD = 'Enter the SSH password of this robot to download files.'


@dataclass(frozen=True)
class ConnectionSettings:
    ip: str
    username: str = DEFAULT_USERNAME
    password: str = field(default='', repr=False)
    installation: str = 'default'
    directory: str = '/programs'
    model: str = 'UR15'

    @property
    def installation_path(self):
        return str(PurePosixPath(self.directory) / f'{self.installation}.installation')


class InvalidField(ValueError):
    """A connection detail is wrong; ``name`` says which field to mark."""

    def __init__(self, name, message):
        super().__init__(message)
        self.name = name


def make_settings(ip, username='', password='', installation='', directory='', model='UR15'):
    try:
        ip = normalize_address(ip)
    except ValueError as error:
        raise InvalidField('ip', str(error)) from None
    installation = (installation.strip() or 'default').removesuffix('.installation')
    if installation in ('', '.', '..') or any(c in installation for c in '/\\\x00\r\n'):
        raise InvalidField('installation', 'Enter a filename; put its folder in Installation folder.')
    try:
        directory = absolute_robot_path(directory or '/programs', 'Installation folder must be an absolute robot path, '
                                                                  'such as /programs.')
    except ValueError as error:
        raise InvalidField('directory', str(error)) from None
    if model not in MODELS:
        raise InvalidField('model', 'Select a supported robot model.')
    return ConnectionSettings(ip, username.strip() or DEFAULT_USERNAME, password, installation, directory, model)


def fetch_installation(robot_files, settings, job):
    """Download and decode the saved installation. Nothing is kept on disk."""
    from io import BytesIO
    with robot_files.connect(Credentials(settings.ip, settings.username, settings.password), job) as remote:
        size = remote.stat(settings.installation_path).st_size
        if size > MAX_FILE_SIZE:
            raise ValueError('Installation file exceeds 16 MiB.')
        content = BytesIO()
        remote.download(settings.installation_path, content, size)
    return decode_installation(content.getvalue())


class RobotLink:
    """States: offline (never connected), connecting, live, slow, reconnecting, disconnected."""

    def __init__(self, jobs, robot_files, open_client, capture, mountings, *, remember=lambda ip: None,
                 ask=None, clock=time.monotonic):
        self._jobs, self._robot_files, self._open_client = jobs, robot_files, open_client
        self._capture, self._mountings = capture, mountings
        self.remember = remember   # called with an address that was just used
        self.ask = ask             # answers trust questions; set by the desktop
        self._clock = clock
        self.changed = Signal()    # connection, model or installation changed
        self.sampled = Signal()    # a newer sample is available, at most once per tick
        self.settings = None       # the chosen robot, also without a live connection
        self.known = {}            # address -> ConnectionSettings used in this session, in memory only
        self.installation = None
        self.installation_note = ''
        self.model_was = ''        # the user's selection, when live geometry replaced it
        self.sample = None
        self.error = ''
        self.fps = None
        self._stream = self._job = None
        self._model_checked = False
        self._mark = (0., 0)

    # State -----------------------------------------------------------------------------
    @property
    def active(self):
        return self._job is not None

    @property
    def state(self):
        if not self.active:
            return 'disconnected' if self.sample or self.error else 'offline'
        if self.sample is None:
            return 'connecting'
        if self._stream.drop_reason:
            return 'reconnecting'
        return 'live' if self.fresh else 'slow'

    @property
    def fresh(self):
        return self.active and self.sample is not None and self._clock() - self.sample.received_at < STALE_AFTER

    def describe(self):
        """One honest sentence on the state of the stream."""
        state = self.state
        if state == 'offline':
            return 'Not connected'
        if state == 'disconnected':
            return f'Connection lost / failed: {self.error}' if self.error else 'Disconnected · Last received pose retained'
        if state == 'connecting':
            return 'Connecting to RTDE…'
        if state == 'reconnecting':
            return (f'Reconnecting · The robot closed the data stream ({self._stream.drop_reason}) · '
                    f'Retrying for up to {DATA_TIMEOUT:.0f} s · Recording continues after the gap')
        if state == 'slow':
            return (f'Slow link · No update for {self._clock() - self.sample.received_at:.0f} s · Still connected, '
                    f'waiting for the robot (gives up after {DATA_TIMEOUT:.0f} s) · Last pose retained')
        text = 'Live · RTDE · ' + ('measuring fps…' if self.fps is None else f'{self.fps:.0f} fps')
        if self._stream.reopened:
            text += f' · Stream reopened {self._stream.reopened}×'
            if self._stream.rate < RATES[0]:
                text += f' · {self._stream.rate:.0f} Hz requested, this link dropped {RATES[0]:.0f} Hz'
        return text

    def credentials(self):
        """The SSH identity of the chosen robot, connected or not."""
        if self.settings is None:
            raise Refused(NO_ROBOT)
        if not self.settings.password:
            raise Refused(NO_PASSWORD)
        return Credentials(self.settings.ip, self.settings.username, self.settings.password)

    # Actions ---------------------------------------------------------------------------
    def choose(self, settings):
        """Make this the robot that every page downloads from, without live data."""
        self.disconnect()
        if self.settings is not None and self.settings.ip != settings.ip:
            self._mountings.set(LIVE, None)  # a correction for the previous robot says nothing about this one
        self.remember(settings.ip)
        self.settings = self.known[settings.ip] = settings
        self.installation = self.sample = None
        self.error = self.model_was = self.installation_note = ''
        self.changed.emit()

    def connect(self, settings):
        """Show live data of this robot. For the robot that is already live, only its login and installation change."""
        if self.active and self.settings.ip == settings.ip:
            self.settings = self.known[settings.ip] = replace(settings, model=self.settings.model)
            if self.sample is not None:
                self._fetch_installation()
            self.changed.emit()
            return
        self.choose(settings)
        self.installation_note = 'Installation will load after RTDE connects.' if settings.password else PASSWORD_NOTICE
        self.fps, self._mark, self._model_checked = None, (self._clock(), 0), False
        self._capture.reset()
        self._stream = stream = LiveStream(settings.ip, self._open_client, self._capture.add)
        # Background: a live stream saves nothing, so it does not hold up a project switch.
        self._job = self._jobs.start('Live robot', stream.run, background=True, secrets=(settings.password,),
                                     events=self._stream_event, failed=self._lost)
        self.changed.emit()

    def reconnect(self):
        if self.settings is not None:
            self.connect(self.settings)

    def disconnect(self):
        job, self._job = self._job, None
        if job is not None:
            job.cancel()
            self._capture.stop_recording('The robot connection ended, so the recording was stopped. Save it to keep it.')
            self.changed.emit()

    def tick(self):
        """Publish the newest sample and measure the received rate. Called by the UI timer."""
        if not self.active:
            return
        now, count = self._clock(), self._capture.received
        since, before = self._mark
        if now - since >= 1.:
            self.fps, self._mark = (count - before) / (now - since), (now, count)
        latest = self._stream.latest
        if latest is not None and latest is not self.sample:
            self.sample = latest
            if not self._model_checked:
                self._check_model(latest)
            self.sampled.emit(latest)

    def _lost(self, message):
        self.error = message
        self.disconnect()

    def _stream_event(self, kind, _value):
        if kind == 'reopened':
            self.fps, self._mark = None, (self._clock(), self._capture.received)
        elif kind == 'streaming':
            self._fetch_installation()
        self.changed.emit()

    def _fetch_installation(self):
        settings = self.settings
        if not settings.password:
            self.installation_note = PASSWORD_NOTICE
            return
        self.installation_note = 'Downloading installation…'
        job = self._jobs.start('Installation download', lambda job: fetch_installation(self._robot_files, settings, job),
                               background=True, secrets=(settings.password,), ask=lambda question: self.ask(question),
                               done=lambda data: self._installed(settings, data),
                               failed=lambda message: self._installed(settings, None, message))
        self._job.on_cancel(job.cancel)

    def _installed(self, settings, data, error=''):
        # The model may have been corrected meanwhile, but another robot or login makes this answer stale.
        if replace(self.settings, model=settings.model) != settings:
            return
        self.installation = data
        self.installation_note = (f'Installation not loaded: {error}\n\nShowing robot base coordinates; '
                                  'saved TCP and payload unavailable.') if error else ''
        self.changed.emit()

    def _check_model(self, sample):
        """Set the model from live geometry once a pose identifies it; an ambiguous match keeps the selection."""
        offset = sample.telemetry.get('tcp_offset')
        matches = identify_models(sample.joints, sample.tcp_pose, offset) if offset is not None else ()
        if not matches:
            return
        self._model_checked = True
        if self.settings.model not in matches:
            self.model_was = self.settings.model
            self.settings = self.known[self.settings.ip] = replace(self.settings, model=matches[0])
            self.changed.emit()
