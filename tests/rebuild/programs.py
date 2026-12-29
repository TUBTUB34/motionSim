"""Program Check inputs without files."""
from pathlib import Path

from armchair.domain.program_sources import LoadedProgram, ProgramPair, ProgramSource, digest


def script_program(name, script, *, saved_in=''):
    """``saved_in`` is the PolyScope version; without it the robot family is unconfirmed and gets no numeric guidance."""
    source = ProgramSource(Path(f'{name}.script'))
    return LoadedProgram(ProgramPair(name, script=source), {'lastSavedIn': saved_in} if saved_in else {}, script,
                         {source.identity: digest(script.encode('utf-8'))})
