"""Flight Recording Report PDFs, drawn on the shared A4 frame.

They cover the complete recording and all six joints, whatever the desktop shows. No limit is inferred and no verdict
is given; missing channels stay unavailable and derived quantities are labelled.
"""
from collections import Counter
import re

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.colors import to_rgba
from matplotlib.patches import Patch
import numpy as np

from armchair import APP_NAME
from armchair.adapters.files import atomic_file
from armchair.adapters.pdf.document import (BAR, BOTTOM, INK, LEFT, MUTED, PAGE_HEIGHT, PAGE_WIDTH, RIGHT,
                                            ReportDocument)
from armchair.domain.recording_stats import Peak, joint_statistics, protective_stops
from armchair.domain.recording_summary import DEGREES, findings, identity, number, plural, program_facts, torque_basis
from armchair.domain.robots import JOINTS

ACTUAL, TARGET, STOP = '#1f7fb5', '#5a8f1f', '#c0392b'
NOTE = ('Recorded measurements only; no limits are inferred and no verdict is given. A current peak or a '
        'protective stop alone does not show a collision or a fault. Missing channels are unavailable, never zero.')
# metric, panel title, display unit, factor from the recorded unit
PANELS = (('position', 'Position', '°', DEGREES), ('velocity', 'Speed', '°/s', DEGREES),
          ('acceleration', 'Acceleration', '°/s²', DEGREES), ('current', 'Current', 'A', 1.),
          ('torque', 'Torque', 'Nm', 1.))
LABEL_WIDTH, ROW_HEIGHT = 128, 30


def export_flight_pdf(report, destination, job):
    if report.sample_count == 0:
        raise ValueError('Cannot export a flight with no timestamped samples.')
    statistics = joint_statistics(report)
    stops = protective_stops(report)
    metadata = {'Title': f'Flight Recording Report - {report.name}', 'Author': APP_NAME,
                'Subject': 'Recorded joint measurements for the complete flight recording'}
    with atomic_file(destination, check=job.check) as stream, PdfPages(stream, metadata=metadata) as pdf:
        doc = ReportDocument(pdf, report.name, 'FLIGHT RECORDING REPORT', NOTE)
        _summary_page(doc, report, statistics)
        _statistics_page(doc, report, statistics)
        uncharted = []
        for joint, name in enumerate(JOINTS):
            job.check()
            if not _chart_page(doc, report, joint, stops):
                uncharted.append(name)
        _notes_page(doc, report, statistics, uncharted)
        doc.close(job.check)
    return destination


def _summary_page(doc, report, statistics):
    doc.new_page('Flight Recording Report')
    doc.rows('Recording', identity(report), label_width=118)
    doc.heading('What the recording shows')
    for finding in findings(report, statistics):
        doc.bullet(finding)
    doc.y += 4
    doc.paragraph('Each statement is read directly from the recorded channels. Peaks are single samples; the joint '
                  'statistics and charts on the following pages give their context.', size=8.5, color=MUTED)


# Joint statistics ----------------------------------------------------------------------
def _cell(value, decimals, factor=1., mark=''):
    """(value, elapsed time) text for a number or a recorded peak; an absent channel stays None."""
    if value is None:
        return None
    if isinstance(value, Peak):
        return number(value.value * factor, decimals) + mark, f'at {value.elapsed:.2f} s'
    return number(value * factor, decimals) + mark, ''


def _qualifier(words):
    """State a basis shared by every joint once; otherwise star the joints it applies to."""
    named = list(dict.fromkeys(word for word in words if word))
    if not named:
        return '', [''] * len(words)
    if len(named) == 1 and all(words):
        return ' · ' + named[0], [''] * len(words)
    return ' · * ' + ' or '.join(named), ['*' if word else '' for word in words]


def _statistics_table(report, statistics):
    """(measurement, unit, one cell per joint) rows."""
    derived, derived_marks = _qualifier(['derived from speed' if row.acceleration_derived else ''
                                         for row in statistics])
    basis, basis_marks = _qualifier([torque_basis(report, joint) for joint in range(len(JOINTS))])
    unmarked = [''] * len(JOINTS)
    return [(label, unit, [_cell(getattr(row, attribute), decimals, factor, mark)
                           for row, mark in zip(statistics, marks)])
            for label, unit, attribute, decimals, factor, marks in (
                ('Lowest position', 'degrees', 'position_min', 1, DEGREES, unmarked),
                ('Highest position', 'degrees', 'position_max', 1, DEGREES, unmarked),
                ('Range of motion', 'degrees', 'travel', 1, DEGREES, unmarked),
                ('Peak speed', '°/s', 'peak_velocity', 1, DEGREES, unmarked),
                ('Peak acceleration', '°/s²' + derived, 'peak_acceleration', 0, DEGREES, derived_marks),
                ('Peak current', 'A', 'peak_current', 2, 1., unmarked),
                ('RMS current', 'A', 'rms_current', 2, 1., unmarked),
                ('Peak torque', 'Nm' + basis, 'peak_torque', 1, 1., basis_marks),
                ('Highest temperature', '°C', 'max_temperature', 1, 1., unmarked),
                ('Lowest voltage', 'V', 'min_voltage', 2, 1., unmarked),
                ('Largest tracking error', 'degrees · actual − target position', 'peak_tracking_error', 3, DEGREES,
                 unmarked))]


def _statistics_page(doc, report, statistics):
    doc.new_page('Joint statistics')
    doc.paragraph('Complete recording, one column per joint. A peak is the single recorded sample of largest '
                  'magnitude, shown with its sign and the time at which it occurs.', size=9, color=MUTED)
    doc.y += 10
    table = _statistics_table(report, statistics)
    shown = [row for row in table if any(row[2])]
    if shown:
        _draw_table(doc, shown)
    doc.y += 12
    notes = []
    if any(cell is None for row in shown for cell in row[2]):
        notes.append('— means the channel is not recorded for that joint.')
    missing = [row[0] for row in table if row not in shown]
    if missing:
        notes.append(('Not recorded in this file: ' if shown else 'No joint channel is recorded in this file: ')
                     + ', '.join(missing) + '.')
    notes.append('Position, speed and acceleration are converted from the recorded radians to degrees.')
    for note in notes:
        doc.paragraph(note, size=8.5, color=MUTED)
        doc.y += 3


def _draw_table(doc, rows):
    column = (RIGHT - LEFT - LABEL_WIDTH) / len(JOINTS)
    edges = [LEFT + LABEL_WIDTH + index * column - 7 for index in range(1, len(JOINTS) + 1)]
    doc.rect(LEFT, doc.y, RIGHT - LEFT, 20, BAR, BAR)
    doc.text(LEFT + 8, doc.y + 5.5, 'Measurement', 8.5, 'white', 'bold')
    for x, name in zip(edges, JOINTS):
        doc.text(x, doc.y + 5.5, name, 8.5, 'white', 'bold', ha='right')
    doc.y += 20
    for index, (label, unit, cells) in enumerate(rows):
        doc.rect(LEFT, doc.y, RIGHT - LEFT, ROW_HEIGHT, 'white' if index % 2 else '#f0f4f5')
        doc.text(LEFT + 8, doc.y + 6, label, 8.5, INK, 'bold')
        doc.text(LEFT + 8, doc.y + 17.5, unit, 7, MUTED)
        for x, cell in zip(edges, cells):
            if cell is None:
                doc.text(x, doc.y + 6, '—', 8.5, MUTED, ha='right')
                continue
            doc.text(x, doc.y + 6, cell[0], 8.5, INK, ha='right')
            doc.text(x, doc.y + 17.5, cell[1], 7, MUTED, ha='right')
        doc.y += ROW_HEIGHT


# Charts --------------------------------------------------------------------------------
def _traces(report, metric, joint, factor):
    """Every recorded series of one chart panel as (label, colour, line style, values)."""
    basis = (torque_basis(report, joint) if metric == 'torque' else
             'derived from speed' if metric == 'acceleration' and report.source_header(metric, joint) is None else '')
    series = [(f'Actual ({basis})' if basis else 'Actual', ACTUAL, '-', report.series(metric, joint) * factor),
              ('Target', TARGET, (0, (4, 2.5)), report.series(metric, joint, True) * factor)]
    if metric == 'current':
        series += [('Recorded upper limit', STOP, '-', report.series('current_upper', joint)),
                   ('Recorded lower limit', STOP, ':', report.series('current_lower', joint))]
    return [trace for trace in series if np.isfinite(trace[3]).any()]


def _chart_page(doc, report, joint, stops):
    """Full-recording traces for one joint; False when the joint has no recorded channel."""
    panels = [(title, unit, _traces(report, metric, joint, factor)) for metric, title, unit, factor in PANELS]
    missing = [title.lower() for title, _unit, traces in panels if not traces]
    panels = [panel for panel in panels if panel[2]]
    if not panels:
        return False
    doc.new_page(f'{JOINTS[joint]} · joint {joint}')
    doc.paragraph(f'Complete recording, {report.duration:.3f} s. Time is in seconds from the first sample '
                  f'(controller uptime {report.timestamps[0]:.3f} s). Solid: actual. Dashed: target.'
                  + (' Shaded: recorded protective stop.' if stops else '')
                  + (f' Not recorded for this joint: {", ".join(missing)}.' if missing else ''), size=8.5, color=MUTED)
    top, gap, inset = doc.y + 24, 38, 36
    height = min(125., (BOTTOM - 22 - top - gap * (len(panels) - 1)) / len(panels))
    for index, (title, unit, traces) in enumerate(panels):
        bottom = top + index * (height + gap) + height
        axes = doc.figure.add_axes([(LEFT + inset) / PAGE_WIDTH, 1 - bottom / PAGE_HEIGHT,
                                    (RIGHT - LEFT - inset) / PAGE_WIDTH, height / PAGE_HEIGHT])
        _plot(axes, report, traces, stops, name_stops=index == 0)
        axes.set_title(f'{title} [{unit}]', loc='left', fontsize=9.5, color=INK, fontweight='bold', pad=6)
    axes.set_xlabel('Elapsed time [s]', fontsize=8, color=INK, labelpad=3)
    return True


def _plot(axes, report, traces, stops, *, name_stops):
    handles = []
    for label, color, style, values in traces:
        # One line per recorded segment: gaps and missing samples are never bridged.
        for segment in report.valid_segments(values):
            line, = axes.plot(report.time[segment], values[segment], color=color, linewidth=.9, linestyle=style,
                              marker='.' if segment.stop - segment.start == 1 else None, label=label)
        handles.append(line)
    shading = dict(facecolor=to_rgba(STOP, .13), edgecolor=to_rgba(STOP, .55), linewidth=.5)
    for start, end in stops:
        axes.axvspan(start, end, **shading)
    if stops and name_stops:
        handles.append(Patch(label='Protective stop', **shading))
    axes.legend(handles=handles, loc='lower right', bbox_to_anchor=(1, 1), borderaxespad=.25, fontsize=7.5,
                frameon=False, ncol=len(handles), labelcolor=INK, handlelength=2.4)
    axes.tick_params(labelsize=7.5, colors=MUTED, length=2.5)
    axes.ticklabel_format(axis='x', style='plain', useOffset=False)
    axes.grid(True, color='#e3e9ea', linewidth=.5)
    axes.set_axisbelow(True)
    for name, spine in axes.spines.items():
        spine.set_visible(name in ('left', 'bottom'))
        spine.set_color('#b9c5c8')
    if report.sample_count > 1:
        axes.set_xlim(0., report.duration)


# Notes ---------------------------------------------------------------------------------
def _notes_page(doc, report, statistics, uncharted):
    doc.new_page('Program context and notes' if report.script else 'Notes')
    if report.script:
        doc.rows('Program context · counted from the recorded script', _program_rows(program_facts(report.script)),
                 label_width=118)
        doc.paragraph('These are counts of statements in the script saved with the recording, including branches and '
                      'helper functions. They do not show which statements ran or whether the payload and TCP match '
                      'the real tool. Use a Program Check report to review the program itself.', size=8.5, color=MUTED)
    doc.heading('How to read this report')
    for note in _reading_notes(report, statistics):
        doc.bullet(note, size=9)
    doc.heading('Data quality')
    quality = [warning for warning in report.warnings if warning != report.metadata.get('acceleration_note', '') + '.']
    if uncharted:
        quality.append('No channel is recorded for ' + ', '.join(uncharted) + '; '
                       + ('this joint has' if len(uncharted) == 1 else 'these joints have') + ' no chart page.')
    for warning in quality or ['The file was read without warnings.']:
        doc.bullet(warning, size=9)


def _program_rows(facts):
    def first_call(*names):
        found = facts.named(*names)
        if not found:
            return 'None found'
        line, name, arguments = found[0]
        return f'{plural(len(found), "call statement")}; first at script line {line}: {name}({arguments})'
    counts = Counter(name for _line, name, _arguments in facts.calls)
    blends = sum(bool(re.search(r'\br\s*=', arguments))
                 for _line, _name, arguments in facts.named('movej', 'movel', 'movep'))
    rows = [('Script', plural(facts.line_count, 'line')),
            ('Move statements', f"{counts['movej']} MoveJ, {counts['movel']} MoveL, {counts['movep']} MoveP; "
                                f'{blends} with a blend radius'),
            ('Payload statements', first_call('set_payload', 'set_target_payload')),
            ('TCP statements', first_call('set_tcp'))]
    if facts.urcaps:
        rows.append(('URCap sources', '\n'.join(f'{source} (script line {line})' for line, source in facts.urcaps)))
    return rows


def _reading_notes(report, statistics):
    yield ('Time is in seconds from the first sample. Controller uptime is not a wall-clock time'
           + ('; the incident time on page 1 is the controller\'s label for the whole recording and is not used '
              'to date individual samples.' if report.metadata.get('incident_time') else '.'))
    yield ('Joint position, speed and acceleration are converted from the recorded radians to degrees. Current (A), '
           'torque (Nm), temperature (°C) and voltage (V) are shown as recorded.')
    if any(row.acceleration_derived and row.peak_acceleration for row in statistics):
        derived = report.metadata.get('acceleration_note', '')
        yield ((derived if 'derived' in derived else
                'Actual acceleration is derived from recorded speed (finite differences)')
               + '. It is a calculated value, not a measurement.')
    bases = {torque_basis(report, joint) for joint, row in enumerate(statistics) if row.peak_torque}
    if 'target' in bases:
        yield ('Torque is the controller\'s target joint torque. Actual torque is not recorded and is not '
               'estimated from current.')
    if 'controller current as torque' in bases:
        yield ('Actual torque is the controller\'s own conversion of motor current to torque, not a torque sensor '
               'reading.')
    yield ('Missing or invalid samples stay as gaps: lines are not drawn across them and the statistics use '
           'recorded samples only.')
    yield ('No limit is applied and no pass/fail verdict is given. A current peak or a protective stop on its own '
           'does not show a collision or a component fault.')
    basis = report.metadata.get('model_basis')
    if basis:
        yield f'Robot model {report.model}: {basis[0].lower()}{basis[1:]}.'
