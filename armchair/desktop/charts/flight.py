"""Charts of one recording: full measured traces that stay still while a shared playhead moves over them."""
import numpy as np
from matplotlib.ticker import FuncFormatter, MaxNLocator

from armchair.application.rendering import serialized_render
from armchair.desktop.charts.style import StackedPanels, chart_palette, joint_colors, retheme_figure
from armchair.desktop.kit import theme
from armchair.domain.playback import script_line_at
from armchair.domain.recording_stats import STATE_FIELDS, protective_stops, state_runs
from armchair.domain.recording_text import (ALL_READINGS, DEGREE_UNITS, METRIC_LABELS, SERIES, chosen_metrics,
                                            metric_unit, series_label)
from armchair.domain.robots import JOINTS

X_REFERENCES = {'Recording timestamp': 'Recording timestamp [s]', 'Elapsed time': 'Elapsed time [s]',
                'Script line': 'Script line number · recorded source'}
STOP_LEAD, STOP_TAIL = .10, .05
NORMAL_STATES = {'Safety mode': 1, 'Robot mode': 7, 'Program state': 2}
MAX_STATE_LABELS = 200


def gap_series(report, values):
    """Insert breaks at lost timestamp intervals without removing measured endpoints."""
    x = report.timestamps
    breaks = np.r_[False, np.diff(x) > report.gap_threshold]
    if report.break_before is not None:
        breaks |= report.break_before
    gaps = np.flatnonzero(breaks)
    if not len(gaps):
        return x, values
    return np.insert(x, gaps, np.nan), np.insert(values, gaps, np.nan)


def style_axis(axis, title):
    """One chart card: quiet surface, fine border, title above the plot."""
    axis.set_facecolor(theme.FIELD)
    axis.set_title(title, color=theme.INK, loc='left', fontsize=10, fontweight='bold', pad=8)
    axis.tick_params(colors=theme.MUTED, labelsize=8, length=3)
    axis.grid(color=theme.BORDER, linewidth=.6)
    for spine in axis.spines.values():
        spine.set_edgecolor(theme.BORDER)


class FlightCharts(StackedPanels):
    def __init__(self, figure):
        self.figure = figure
        self._palette = chart_palette()
        self._reset()

    def _reset(self):
        self.report = None
        self.axes, self.playheads, self.markers = [], [], []
        self.legend = []         # (text, colour, dashed), shown as chips above the charts
        self.selected_time = 0.
        self.backgrounds = None  # what is under each playhead, once the traces are drawn
        self._layout_key = None

    @serialized_render
    def clear(self, text):
        self._reset()
        self.figure.clear()
        self.figure.set_facecolor(theme.BACKGROUND)
        self.figure.text(.5, .5, text, color=theme.MUTED, ha='center', wrap=True)

    @serialized_render
    def draw(self, report, joint=1, focus=ALL_READINGS, *, compare_joints=None, series='Actual + target',
             separate_joints=False, shared_scale=False, x_reference='Recording timestamp', state_band=None,
             degrees=False):
        """``compare_joints`` overlays those joints instead of showing one; ``series`` applies to a comparison only."""
        self._reset()
        self.report = report
        self._palette = chart_palette()
        self.figure.clear()
        self.figure.set_facecolor(theme.BACKGROUND)
        comparing = compare_joints is not None
        joints = tuple(dict.fromkeys(compare_joints)) if comparing else (joint,)
        separate = comparing and separate_joints and bool(joints)
        metrics = chosen_metrics(focus)
        panels = [(metric, shown) for metric in metrics for shown in ([(j,) for j in joints] if separate else [joints])]
        first_axis, legend = {}, {}
        for index, (metric, shown) in enumerate(panels):
            axis = self.figure.add_subplot(len(panels), 1, index + 1, sharex=self.axes[0] if self.axes else None,
                                           sharey=first_axis.get(metric) if separate and shared_scale else None)
            first_axis.setdefault(metric, axis)
            self.axes.append(axis)
            subject = (f'{JOINTS[shown[0]]} · {series}' if separate else f'Compare joints · {series}' if comparing
                       else f'Joint {joint} {JOINTS[joint]}')
            style_axis(axis, f'{METRIC_LABELS[metric]} · {subject}')
            self._traces(axis, metric, shown, legend, targets=SERIES[series] if comparing else (False, True),
                         comparing=comparing, alone=len(metrics) == 1, degrees=degrees)
            self._stops(axis, labelled=index == 0)
            if index == 0 and state_band in STATE_FIELDS:
                self._state_band(axis, state_band)
            self._scales(axis, metric, degrees, x_reference)
            self._playhead(axis)
        if comparing and len(SERIES[series]) == 2:
            legend['Solid: actual · dashed: target'] = (theme.MUTED, True)
        self.legend = [(label, color, dashed) for label, (color, dashed) in legend.items()]
        self.axes[-1].set_xlabel(X_REFERENCES[x_reference], color=theme.MUTED, fontsize=8)
        self._layout()
        self.selected_time = float(report.timestamps[0])

    def _traces(self, axis, metric, joints, legend, *, targets, comparing, alone, degrees):
        report = self.report
        scale = 180 / np.pi if degrees and metric in DEGREE_UNITS else 1
        for joint in joints:
            for target in targets:
                values = report.series(metric, joint, target=target)
                if not np.isfinite(values).any():
                    continue
                values = values * scale
                color = joint_colors()[joint] if comparing else theme.TARGET if target else theme.ACTUAL
                label = series_label(report, metric, joint, target)
                axis.plot(*gap_series(report, values), color=color, linewidth=1.1, label=label,
                          linestyle='--' if comparing and target else '-',
                          drawstyle='steps-post' if metric == 'control_mode' else 'default')
                # A line cannot show a lone sample between two gaps.
                isolated = [part.start for part in report.valid_segments(values) if part.stop - part.start == 1]
                if isolated:
                    axis.scatter(report.timestamps[isolated], values[isolated], color=color, s=12)
                name = JOINTS[joint] if comparing else f'{label} {METRIC_LABELS[metric]}' if alone else label
                legend.setdefault(name, (color, False))
        if metric == 'current' and not comparing:
            for key, label, style in (('current_upper', 'Current window +', '-'),
                                      ('current_lower', 'Current window −', '--')):
                values = report.series(key, joints[0])
                if np.isfinite(values).any():
                    axis.plot(*gap_series(report, values), color=theme.DANGER, linestyle=style, linewidth=.9,
                              label=label)
                    legend.setdefault(label, (theme.DANGER, style == '--'))
        if not axis.lines:
            axis.text(.5, .5, 'No recorded measurements for this selection' if joints else 'No joints selected',
                      transform=axis.transAxes, ha='center', color=theme.MUTED)

    def _stops(self, axis, *, labelled):
        """Shade each recorded protective stop and frame the instant it began."""
        start = float(self.report.timestamps[0])
        for first, last in protective_stops(self.report):
            onset = start + first
            axis.axvspan(onset, start + last, color=theme.DANGER, alpha=.10, linewidth=0, gid='stop-shade')
            axis.axvspan(onset - STOP_LEAD, onset + STOP_TAIL, facecolor='none', edgecolor=theme.DANGER, linewidth=1.2,
                         gid='stop-onset')
            if labelled:
                axis.annotate('Protective Stop', (onset, 1), xycoords=axis.get_xaxis_transform(), xytext=(0, 3),
                              textcoords='offset points', ha='center', va='bottom', color=theme.DANGER, fontsize=10,
                              fontweight='bold', annotation_clip=True)

    def _state_band(self, axis, field):
        """Label each recorded state along the foot of the first chart."""
        axis.set_ymargin(.12)
        low, high = axis.get_ylim()
        axis.set_ylim(low - .18 * (high - low), high)
        edge = theme.DANGER if field == 'Safety mode' else theme.ACCENT
        for first, last, value in state_runs(self.report, field)[:MAX_STATE_LABELS]:
            left, right = float(self.report.timestamps[first]), float(self.report.timestamps[last])
            normal = value == NORMAL_STATES[field]
            band = axis.axvspan(left, right, ymin=0, ymax=.11, facecolor=theme.PANEL if normal else edge,
                                alpha=1 if normal else .35, edgecolor=edge, linewidth=.8, gid='state-band')
            axis.axvspan(left, right, ymin=0, ymax=.11, facecolor='none', edgecolor=edge, linewidth=.8,
                         gid='state-band')
            text = axis.text((left + right) / 2, .055, STATE_FIELDS[field].get(value, f'Unknown ({value})'),
                             transform=axis.get_xaxis_transform(), ha='center', va='center', fontsize=7.5,
                             color=theme.INK, clip_on=True)
            text.set_clip_path(band)

    def _scales(self, axis, metric, degrees, x_reference):
        report, start = self.report, float(self.report.timestamps[0])
        unit = metric_unit(metric, degrees)
        axis.yaxis.set_major_formatter(FuncFormatter(lambda value, _position: f'{value:g} {unit}'))
        if metric == 'control_mode':
            axis.yaxis.set_major_locator(MaxNLocator(integer=True))
        if x_reference == 'Script line':
            axis.xaxis.set_major_formatter(FuncFormatter(
                lambda timestamp, _position: str(script_line_at(report, timestamp - start) or '—')))
        elif x_reference == 'Elapsed time':
            axis.xaxis.set_major_formatter(FuncFormatter(lambda timestamp, _position: f'{timestamp - start:.6g}'))
        else:
            axis.ticklabel_format(axis='x', style='plain', useOffset=False)
        axis.set_xlim(*self.extent())

    def _playhead(self, axis):
        start = float(self.report.timestamps[0])
        self.playheads.append(axis.axvline(start, color=theme.INK, linewidth=1., linestyle='--', animated=True))
        self.markers.append(axis.scatter([start], [1], marker='v', color=theme.INK, s=36, gid='playhead',
                                         transform=axis.get_xaxis_transform(), clip_on=False, animated=True))

    # Time axis -------------------------------------------------------------------------
    def extent(self):
        """The whole recording; never an empty range."""
        start, end = float(self.report.timestamps[0]), float(self.report.timestamps[-1])
        return start, end if end > start else start + .001

    def window(self):
        """The visible (low, high) timestamps, or None without a chart."""
        return self.axes[0].get_xlim() if self.axes else None

    @serialized_render
    def set_window(self, low, high):
        self.axes[0].set_xlim(low, high)
        self.backgrounds = None

    def pan(self, direction):
        """Move a quarter of the visible span, stopping at the ends of the recording."""
        low, high = self.window()
        start, end = self.extent()
        step = float(np.clip(direction * (high - low) * .25, start - low, end - high))
        self.set_window(low + step, high + step)

    def zoom(self, factor):
        """Zoom about the playhead when it is in view."""
        low, high = self.window()
        start, end = self.extent()
        center = self.selected_time if low <= self.selected_time <= high else (low + high) / 2
        span = float(np.clip((high - low) * factor, min(.02, end - start), end - start))
        low = float(np.clip(center - span * (center - low) / (high - low), start, end - span))
        self.set_window(low, low + span)

    # Playhead --------------------------------------------------------------------------
    def refresh_theme(self):
        previous = self._palette
        self._palette = retheme_figure(self.figure, previous)
        colors = {color: self._palette[name] for name, color in previous.items()}
        self.legend = [(label, colors.get(color, color), dashed) for label, color, dashed in self.legend]
        self.backgrounds = None

    @serialized_render
    def capture_background(self, canvas):
        self.backgrounds = [canvas.copy_from_bbox(self._card(axis)) for axis in self.axes]
        self.move(self.selected_time, canvas)

    @serialized_render
    def move(self, timestamp, canvas):
        """Redraw only the playhead of each chart."""
        self.selected_time = timestamp
        for line, marker in zip(self.playheads, self.markers):
            line.set_xdata([timestamp, timestamp])
            marker.set_offsets([[timestamp, 1]])
        if self.backgrounds is None:
            canvas.draw_idle()
            return
        for axis, line, marker, background in zip(self.axes, self.playheads, self.markers, self.backgrounds):
            canvas.restore_region(background)
            axis.draw_artist(line)
            axis.draw_artist(marker)
            canvas.blit(self._card(axis))

    @staticmethod
    def _card(axis):
        return axis.bbox.expanded(1.02, 1.12)  # the marker sits just above the plot area
