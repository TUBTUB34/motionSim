"""Back up robots into the project, one archive per robot."""
from dataclasses import dataclass
from ipaddress import ip_address

from armchair.application.robot_pull import RobotPull
from armchair.application.robot_session import RobotSession

MAX_ROBOTS = 50
MAX_NAMED = 10  # files listed by name in a result


class NoRobot(OSError):
    """Nothing answered at the address."""


@dataclass(frozen=True)
class Outcome:
    """What a backup did, for the page: a short result and what the user should know about it."""
    complete: bool
    text: str
    notes: tuple = ()


def parse_addresses(text):
    """The robot addresses in ``text``, separated by commas, spaces or lines, each once."""
    found = []
    for part in text.replace(',', ' ').replace(';', ' ').split():
        try:
            found.append(str(ip_address(part)))
        except ValueError:
            raise ValueError(f'"{part}" is not a valid robot IP address.') from None
    if not found:
        raise ValueError('Enter the IP address of at least one robot.')
    found = list(dict.fromkeys(found))
    if len(found) > MAX_ROBOTS:
        raise ValueError(f'Back up at most {MAX_ROBOTS} robots at a time.')
    return found


def back_up(robot_files, archives, credentials, job, *, contents, paths):
    """An Outcome. ``job.emit('progress', PullProgress)`` follows the download."""
    job.status(f'Looking for a robot at {credentials.ip}…')
    if not robot_files.reachable(credentials.ip):
        raise NoRobot('No robot found at this address.')
    session = RobotSession(robot_files, credentials)
    with session.working(job):
        pull = RobotPull(archives, session, job, transient=robot_files.transient, ip=credentials.ip, paths=paths,
                         report=lambda progress: job.emit('progress', progress))
        listing = pull.list(contents)
        try:
            result = pull.run(listing, contents)
        finally:
            session.close()
    if not listing.files and not listing.problems:
        raise ValueError('None of the chosen folders and files exist here. Is this a robot?')
    if result.path is None:
        raise OSError('Nothing could be read: ' + '; '.join(f'{path} ({why})' for path, why in result.problems.items()))
    return _outcome(job, listing, result)


def _outcome(job, listing, result):
    notes = []
    if result.stopped is not None:
        notes.append(f'The connection was lost ({job.redact(result.stopped)}). Everything that arrived is saved; back up '
                     'again to download the rest.')
    if listing.missing:
        notes.append('Not on this robot: ' + ', '.join(listing.missing))
    if result.problems:
        named = [f'{path} ({reason})' for path, reason in list(result.problems.items())[:MAX_NAMED]]
        more = len(result.problems) - len(named)
        notes.append('Could not be read: ' + ', '.join(named) + (f' and {more} more' if more else ''))
    saved = f'{result.downloaded:,} files downloaded' + (f', {result.reused:,} already here' if result.reused else '')
    return Outcome(result.complete, f'{"Complete" if result.complete else "Incomplete"} · {saved} · {result.path.name}',
                   tuple(notes))
