"""Program sources: how files are paired, what they contain, and which calls a script makes. Reads no files itself."""
import ast
from dataclasses import dataclass, field
import gzip
import hashlib
import io
import math
import os
from pathlib import Path, PurePosixPath
import posixpath
import re

from defusedxml import ElementTree

from armchair.domain.installation import InstallationData, decode_installation

MAX_SOURCE_BYTES = 16 * 1024 * 1024
SOURCE_SUFFIXES = ('.urp', '.script', '.installation')


# Files ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class ProgramSource:
    """A file, or ``member`` of the archive at ``path``."""
    path: Path
    member: str = ''

    @property
    def name(self):
        return self.member or self.path.name

    @property
    def suffix(self):
        return PurePosixPath(self.name).suffix.lower()

    @property
    def identity(self):
        return f'{self.path} :: {self.member}' if self.member else str(self.path)

    @property
    def location(self):
        """Comparable path; backup TARs legitimately contain absolute and ./ member names."""
        return PurePosixPath(self.member.lstrip('/')) if self.member else self.path


@dataclass(frozen=True)
class ProgramPair:
    name: str
    urp: ProgramSource | None = None
    script: ProgramSource | None = None
    installations: tuple = ()

    @property
    def origin(self):
        return self.urp or self.script


@dataclass(frozen=True)
class LoadedProgram:
    """The contents of a ProgramPair: everything ``review_program`` needs."""
    pair: ProgramPair
    metadata: dict = field(default_factory=dict)        # attributes of the URP document
    script: str = ''
    hashes: dict = field(default_factory=dict)          # source identity -> SHA-256
    installation: InstallationData | None = None
    installation_source: str = ''                       # identity of the matched file
    installation_note: str = ''                         # how it was matched, or why there is none
    installation_version: str = ''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pair_sources(sources):
    """Programs whose URP and script share the exact folder and stem; all of them see every installation."""
    installations = tuple(source for source in sources if source.suffix == '.installation')
    pairs = {}
    for source in sources:
        entry, kind = pairs.setdefault(source.location.with_suffix('').as_posix(), {}), source.suffix[1:]
        if kind in entry:  # demo.urp beside demo.URP is as ambiguous as the same name twice
            raise ValueError(f'Ambiguous duplicate program source: {source.name}')
        entry[kind] = source
    return [ProgramPair(PurePosixPath(key).name, entry.get('urp'), entry.get('script'), installations)
            for key, entry in sorted(pairs.items()) if 'urp' in entry or 'script' in entry]


def match_installation(pair, metadata):
    """(source or None, why). Only supplied files are matched; a path in the URP is never opened."""
    folder = pair.origin.location.parent
    candidates = [source for source in pair.installations if bool(source.member) == bool(pair.origin.member)]
    reference = metadata.get('installationRelativePath') or metadata.get('installation')
    if reference:
        relative = reference.replace('\\', '/')
        if not relative.lower().endswith('.installation'):
            relative += '.installation'
        if relative.startswith('/') and metadata.get('directory', '').startswith('/'):
            relative = posixpath.relpath(relative, metadata['directory'])
        wanted = _normal(folder / relative)
        selected = [source for source in candidates if _normal(source.location) == wanted]
        reason = f'URP references {reference}'
    else:
        selected = [source for source in candidates if source.location.parent == folder]
        reason = 'Only installation in the program folder; no installation reference in URP'
    if len(selected) == 1:
        return selected[0], reason
    return None, ('Referenced installation not found in the selected sources.' if reference and not selected else
                  'Installation missing or ambiguous; no installation was guessed.')


def _normal(location):
    """``a/../b`` as ``b``, compared the way the platform compares names."""
    if isinstance(location, Path):
        return Path(os.path.normpath(location))
    return PurePosixPath(posixpath.normpath(location))


# Contents ------------------------------------------------------------------------------
def _document(data, kind):
    """The XML root, plain or gzip compressed. Entities are refused (NFR-03)."""
    if data.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(MAX_SOURCE_BYTES + 1)
        if len(data) > MAX_SOURCE_BYTES:
            raise ValueError(f'Decompressed {kind} exceeds 16 MiB.')
    return ElementTree.fromstring(data)


def decode_urp(data):
    """The attributes PolyScope saves on a URP: its name, version and referenced installation."""
    root = _document(data, 'URP')
    if root.tag != 'URProgram':
        raise ValueError('Selected URP is not a URProgram document.')
    return dict(root.attrib)


def decode_saved_installation(data):
    """(InstallationData, PolyScope version it was saved in or '')."""
    installation = decode_installation(data)
    version = next((element for element in _document(data, 'installation') if element.tag == 'LastSavedInVersion'),
                   None)
    if version is None:
        return installation, ''
    return installation, '.'.join(version.get(part, '') for part in ('major', 'minor', 'bugfix'))


# Calls ---------------------------------------------------------------------------------
# Strings run to their closing quote, comments and PolyScope labels ($) to the end of the line.
_STRING = r'''"(?:\\.|[^"\\])*(?:"|\\?\Z)|'(?:\\.|[^'\\])*(?:'|\\?\Z)'''
_STRING_OR_COMMENT = re.compile(_STRING + r'|[#$][^\n]*', re.S)
_CALL = re.compile(r'\b(movej|movel|movep|movec|optimovej|optimovel|servoj|speedj|speedl|'
                   r'set_payload|set_payload_mass|set_payload_cog|set_target_payload|set_tcp|motion_version_set|'
                   r'sleep|sync|stopj|stopl|socket_open|socket_close|'
                   r'position_deviation_warning|pause_on_error_code)\s*\(')


@dataclass(frozen=True)
class Call:
    name: str
    line: int
    arguments: str

    @property
    def excerpt(self):
        return f'{self.name}({" ".join(self.arguments.split())})'


def masked(script):
    """The script with strings and comments blanked, position for position."""
    return _STRING_OR_COMMENT.sub(lambda match: ' ' * len(match[0]), script)


def without_comments(script):
    return _STRING_OR_COMMENT.sub(lambda match: '' if match[0][0] in '#$' else match[0], script)


def calls_in(script):
    """Calls the reviews know, in source order. Comments, strings, labels and definitions are not calls."""
    clean = masked(script)
    result = []
    for match in _CALL.finditer(clean):
        if re.search(r'\b(def|thread)\s*$', clean[clean.rfind('\n', 0, match.start()) + 1:match.start()]):
            continue
        line = script.count('\n', 0, match.start()) + 1
        depth, end = 1, match.end()
        while end < len(clean) and depth:
            depth += (clean[end] == '(') - (clean[end] == ')')
            end += 1
        if depth:
            raise ValueError(f'Unclosed {match[1]} call at line {line}.')
        result.append(Call(match[1], line, script[match.end():end - 1]))
    return result


def split_arguments(call):
    """({position: text}, {name: text}) without comments; commas inside brackets and strings do not separate."""
    text = without_comments(call.arguments)
    parts, start, depth = [], 0, 0
    for index, char in enumerate(masked(text)):
        depth += (char in '([{') - (char in ')]}')
        if char == ',' and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    positional, named = [], {}
    for part in parts:
        match = re.match(r'^([a-zA-Z_]\w*)\s*=(?!=)(.*)$', part, re.S)
        if match:
            named[match[1]] = match[2].strip()
        else:
            positional.append(part)
    return positional, named


def argument(call, name, index, default=None):
    positional, named = split_arguments(call)
    return named.get(name, positional[index] if len(positional) > index else default)


def literal(text):
    """A finite number or list of numbers written out in the source; None for anything else."""
    try:
        value = ast.literal_eval(text.strip())
        numbers = value if isinstance(value, (list, tuple)) else [value]
        if all(type(number) in (float, int) and math.isfinite(number) for number in numbers):
            return list(value) if isinstance(value, (list, tuple)) else float(value)
    except (ValueError, SyntaxError, TypeError, OverflowError, RecursionError, MemoryError):
        pass
    return None
