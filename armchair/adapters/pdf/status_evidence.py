"""The technical appendix of a Robot Status PDF: every reviewed incident with its sources and recorded traces."""
import hashlib
from pathlib import Path

import numpy as np

from armchair.adapters.pdf.document import INK, LEFT, MUTED, PAGE_HEIGHT, PAGE_WIDTH, RIGHT
from armchair.adapters.recordings import load_recording
from armchair.domain.incidents import unique
from armchair.domain.program_findings import line_ranges
from armchair.domain.robots import JOINTS

TRACES = (('velocity', 'Actual velocity [rad/s]'), ('position', 'Actual − target position [rad]'),
          ('current', 'Actual − target current [A]'))
JOINT_COLORS = ('#176b9c', '#ac4b16', '#3f7a42', '#8b4a8e', '#966d00', '#48596c')
TRACE_HEIGHT, TRACE_PITCH = 122, 166


def paragraphs(document, title, texts, numbered=False):
    """A heading with one paragraph per distinct text, or nothing when there is none."""
    texts = unique(texts)
    if texts:
        document.heading(title)
    for number, text in enumerate(texts, 1):
        if numbered:
            document.bullet(text, f'{number}.', indent=22)
        else:
            document.paragraph(text)
        document.y += 4


def evidence_appendix(document, report, job):
    incidents = report.detailed_incidents
    document.new_page('Technical evidence appendix')
    document.paragraph('Supporting records are included for technical review. Codes and script lines identify '
                       'recorded context; they do not alone establish a physical root cause.')
    document.y += 12
    if len(incidents) < len(report.incidents):
        document.paragraph(f'{len(report.incidents)} incidents were analysed; the {len(incidents)} with a flight '
                           f'recording are shown here. '
                           'The others are counted in the findings table.', size=9, color=MUTED)
        document.y += 8
    document.rows('Incident guide', [(incident.id, f'{incident.time or "Time unavailable"} · {incident.title}')
                                     for incident in incidents])
    for incident in incidents:
        job.check()
        _incident(document, incident)
        for chart in incident.charts:
            job.check()
            _chart(document, chart, incident.id)
    document.new_page('Sources and method')
    paragraphs(document, 'Source inventory', _source_inventory(report.sources))
    paragraphs(document, 'Collection and analysis details', report.coverage + report.warnings)


def _incident(document, incident):
    document.new_page(f'{incident.id} · Incident review')
    document.heading(incident.title)
    document.rows('Evidence context', [('Recorded time', incident.time or 'Unavailable'),
                                       ('Controller codes', ', '.join(incident.codes) or 'No associated log code'),
                                       ('Evidence link', incident.confidence), ('Motion window',
                                                                                incident.window_reason)])
    for title, texts in incident.sections():
        paragraphs(document, title, texts, numbered=title == 'What to check next')
    document.y += 6
    document.rows('Source records', [(str(number), place) for number, place in enumerate(incident.provenance, 1)],
                  label_width=35)


def _source_inventory(sources):
    """One entry per file with its log lines together, not one entry per line."""
    files = {}
    for source in sources:
        path, separator, line = source.rpartition(':')
        if separator and line.isdigit():
            files.setdefault(path, []).append(int(line))
        else:
            files.setdefault(source, [])
    return [path + (f': lines {line_ranges(lines)}' if lines else '') for path, lines in files.items()]


def _chart(document, chart, incident_id):
    """Recorded traces only: gaps stay open, and a stop is marked only where the evidence locates it."""
    document.new_page(f'{incident_id} · Motion evidence')
    document.paragraph(chart.flight_name, size=11, weight='bold')
    document.paragraph(f'{chart.scope}: elapsed {chart.window_start:.3f}–{chart.window_end:.3f} s.', color=MUTED)
    document.paragraph('Dashed line: explicit incident marker.' if chart.marker_elapsed is not None else
                       'No exact fault sample is established. These traces describe the recording, not the instant of '
                       'the stop.', color=MUTED)
    try:
        flight = _unchanged_recording(chart)
    except (OSError, ValueError) as error:
        document.paragraph(f'Traces unavailable: {error}. The analyzed observations remain above.')
        return
    top = document.y + 30
    for row, (metric, label) in enumerate(TRACES):
        y = top + row * TRACE_PITCH
        axes = document.figure.add_axes(((LEFT + 40) / PAGE_WIDTH, 1 - (y + TRACE_HEIGHT) / PAGE_HEIGHT,
                                         (RIGHT - LEFT - 40) / PAGE_WIDTH, TRACE_HEIGHT / PAGE_HEIGHT))
        axes.set_title(label, fontsize=9.5, loc='left', color=INK, fontweight='bold', pad=6)
        _plot_joints(axes, flight, metric, chart)
    axes.set_xlabel('Elapsed recording time [s] · gaps remain unconnected', fontsize=8, color=INK, labelpad=3)


def _unchanged_recording(chart):
    if chart.source_sha256:
        with Path(chart.flight_path).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != chart.source_sha256:
                raise ValueError('source file changed after analysis; analyze the folder again to refresh the traces')
    return load_recording(chart.flight_path)


def _plot_joints(axes, flight, metric, chart):
    found = False
    inside = (flight.time >= chart.window_start) & (flight.time <= chart.window_end)
    for joint, name in enumerate(JOINTS):
        values = flight.series(metric, joint)
        if metric != 'velocity':
            values = values - flight.series(metric, joint, target=True)
        values = np.where(inside, values, np.nan)
        label = name
        for segment in flight.valid_segments(values):
            axes.plot(flight.time[segment], values[segment], color=JOINT_COLORS[joint], linewidth=.85, label=label,
                      marker='.' if segment.stop - segment.start == 1 else None)
            found, label = True, None
    axes.tick_params(labelsize=7.5, colors=MUTED, length=2.5)
    axes.grid(True, color='#e3e9ea', linewidth=.5)
    axes.set_axisbelow(True)
    for name, spine in axes.spines.items():
        spine.set_visible(name in ('left', 'bottom'))
        spine.set_color('#b9c5c8')
    axes.set_xlim(chart.window_start, max(chart.window_end, chart.window_start + .001))
    if chart.marker_elapsed is not None:
        axes.axvline(chart.marker_elapsed, color='#af3939', linestyle='--', linewidth=1)
    if found:
        axes.legend(loc='lower right', bbox_to_anchor=(1, 1), borderaxespad=.25, fontsize=7, ncol=6, frameon=False,
                    labelcolor=INK, handlelength=1.6, columnspacing=1.1)
    else:
        axes.text(.5, .5, 'Required recorded channels are unavailable', ha='center', va='center',
                  transform=axes.transAxes, fontsize=9, color=MUTED)
