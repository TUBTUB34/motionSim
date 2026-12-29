"""Live monitor charts: persistent axes and lines whose refresh repaints single panels, not the figure.

Each panel owns a full-width strip of the figure (its slot). A full draw paints only the static parts (axes, ticks,
titles); the lines, stop shading and latest value are animated artists. After any full draw the static image of every
drawn slot is kept, so ``paint`` restores a slot, draws its animated artists and copies just that strip to the screen.
A panel is rendered from scratch only when its scale or note changes, or when it first scrolls into view.
"""
from dataclasses import dataclass, field

from matplotlib.collections import PolyCollection
from matplotlib.patches import Rectangle
from matplotlib.transforms import Bbox, IdentityTransform
import numpy as np

from armchair.application.rendering import serialized_render
from armchair.desktop.charts.style import StackedPanels, joint_colors
from armchair.desktop.kit import theme
from armchair.domain.live_channels import TIMESTAMP
from armchair.domain.live_signals import (DEGREES, PROTECTIVE_STOP, ROTATION_SIGNALS, SAFETY_MODE, SIGNALS,
                                          TCP_ROTATION, TCP_SIGNALS, TCP_VELOCITY, envelope, latest_text,
                                          settle_limits, settled, stop_spans, tcp_series)
from armchair.domain.robots import JOINTS

PANEL_HEIGHT = 160  # pixels per chart before the chart area starts to scroll


@dataclass(eq=False)
class Panel:
    metric: str
    joints: tuple | None     # None for a TCP panel
    axis: object
    unit: str = ''
    scale: float = 1.
    lines: list = field(default_factory=list)  # (header, or column of a TCP panel; line)
    readout: object = None   # the header or column whose latest value is shown
    value: object = None     # and the text artist showing it
    stops: object = None
    note: object = None
    scale_root: object = None  # the panel whose y range this one shares: itself, or the first of its metric
    limits: tuple | None = None
    background: object = None  # static image of the slot, once drawn
    dirty: bool = False        # the static image no longer matches
    shown: int = 0             # data version on screen

    def dynamic(self):
        artists = [line for _key, line in self.lines] + [self.stops] + ([self.value] if self.value else [])
        return sorted(artists, key=lambda artist: artist.get_zorder())


class LiveCharts(StackedPanels):
    def __init__(self, figure):
        self.figure = figure
        self.panels, self.axes = [], []
        self.headers = ()          # the capture columns ``update`` needs
        self.band = (0., 1.)       # the scrolled viewport, as fractions from the top
        self._layout_key = self._drawn_size = self._window = self._hooked = None
        self._stopped = False
        self._version = 0

    # Building ------------------------------------------------------------------------
    @serialized_render
    def configure(self, metrics, joints, *, targets=True, degrees=True, separate=False, shared_scale=False,
                  components=False, rotation=False):
        """Combined overlays the selected ``joints``; ``separate`` gives each joint its own panel.

        ``components`` adds x, y and z to the TCP panels; the magnitude is always drawn. ``rotation`` charts the
        TCP's rotational speed and its derived angular acceleration instead of the linear ones.
        """
        self.figure.clear()
        self.figure.set_facecolor(theme.BACKGROUND)
        self.panels, self.axes = [], []
        self._layout_key = self._drawn_size = self._window = None
        self._stopped = False
        self._tcp_headers = TCP_ROTATION if rotation else TCP_VELOCITY
        separate = separate and bool(joints)
        rows = []
        for metric in metrics:
            if metric in TCP_SIGNALS:
                rows.append((metric, None))
            else:
                rows += [(metric, (joint,)) for joint in joints] if separate else [(metric, tuple(joints))]
        first = {}
        for row, (metric, panel_joints) in enumerate(rows):
            share = first.get(metric) if separate and shared_scale else None
            axis = self.figure.add_subplot(len(rows), 1, row + 1, sharex=self.axes[0] if self.axes else None,
                                           sharey=share.axis if share else None)
            panel = Panel(metric, panel_joints, axis)
            panel.scale_root = share or panel
            first.setdefault(metric, panel)
            self.panels.append(panel)
            self.axes.append(axis)
            if panel_joints is None:
                self._fill_tcp(panel, degrees, components, rotation)
            else:
                self._fill_joints(panel, targets, degrees, separate)
            self._finish(panel)
        self._hook()
        self._label_time(targets)
        headers = [key for panel in self.panels if panel.joints for key, _line in panel.lines]
        tcp = self._tcp_headers if any(panel.joints is None for panel in self.panels) else ()
        self.headers = tuple(dict.fromkeys((SAFETY_MODE, *tcp, *headers)))

    def _fill_tcp(self, panel, degrees, components, rotation):
        title, unit, magnitude, note = (ROTATION_SIGNALS if rotation else TCP_SIGNALS)[panel.metric]
        if rotation and degrees:
            unit, panel.scale = unit.replace('rad', '°'), DEGREES
        self._title(panel, ' · '.join(filter(None, (title, unit, note))), unit, readout=3)
        # The magnitude leads; components are thin and drawn underneath it.
        names = (*(('rx', 'ry', 'rz') if rotation else ('x', 'y', 'z')), magnitude)
        for column, (name, color) in enumerate(zip(names, (*theme.CHART_SERIES[:3], theme.INK))):
            if column == 3 or components:
                style = dict(linewidth=1.8, zorder=3) if column == 3 else dict(linewidth=.9, zorder=2, alpha=.85)
                panel.lines.append((column, panel.axis.plot([], [], color=color, label=name, **style)[0]))
        if components:
            # On the title line, between the name and the latest value, never over the data.
            panel.axis.legend(loc='lower center', bbox_to_anchor=(.5, 1.), ncol=4, frameon=False, fontsize=8,
                              labelcolor=theme.MUTED, handlelength=1.4, borderaxespad=0., borderpad=.1)

    def _fill_joints(self, panel, targets, degrees, separate):
        title, actual, target, unit, angle = SIGNALS[panel.metric]
        if angle and degrees:
            unit, panel.scale = unit.replace('rad', '°'), DEGREES
        name = f' · {JOINTS[panel.joints[0]]}' if separate else ''
        self._title(panel, f'{title}{name} · {unit}', unit,
                    readout=actual.format(j=panel.joints[0]) if separate else None)
        for joint in panel.joints:
            color = joint_colors()[joint]
            panel.lines.append((actual.format(j=joint), panel.axis.plot([], [], color=color, linewidth=1.1)[0]))
            if targets and target:
                panel.lines.append((target.format(j=joint),
                                    panel.axis.plot([], [], color=color, linewidth=.9, linestyle='--')[0]))

    def _title(self, panel, text, unit, readout):
        panel.unit, panel.readout = unit, readout
        panel.axis.set_title(text, color=theme.INK, loc='left', fontsize=9, fontweight='bold', pad=6)
        if readout is not None:
            panel.value = panel.axis.set_title('', loc='right', color=theme.MUTED, fontsize=9, pad=6)

    def _finish(self, panel):
        axis, empty = panel.axis, panel.joints == ()
        axis.set_facecolor(theme.BACKGROUND)
        shading = PolyCollection([], transform=axis.get_xaxis_transform(), facecolor=theme.DANGER, alpha=.14,
                                 linewidth=0)
        panel.stops = axis.add_collection(shading, autolim=False)
        panel.note = axis.text(.5, .5, 'No joints selected' if empty else 'Not streamed by this controller',
                               transform=axis.transAxes, ha='center', va='center', color=theme.MUTED, fontsize=9,
                               visible=empty)
        axis.tick_params(colors=theme.MUTED, labelsize=8)
        axis.grid(color=theme.BORDER, linewidth=.6)
        for spine in axis.spines.values():
            spine.set_edgecolor(theme.BORDER)
        for artist in panel.dynamic():
            artist.set_animated(True)

    def _label_time(self, targets):
        if not self.axes:
            return
        dashed = targets and any(panel.joints is not None and SIGNALS[panel.metric][2] for panel in self.panels)
        self.axes[-1].set_xlabel('Seconds before now' + (' · solid: actual · dashed: target' if dashed else ''),
                                 color=theme.MUTED, fontsize=8)
        self._layout()

    # Scrolling -------------------------------------------------------------------------
    def _layout(self):
        """Called by the canvas just before each render, when positions are final."""
        changed = super()._layout()
        for axis, visible in zip(self.axes, self._near_viewport()):
            axis.set_visible(visible)
        return changed

    def _near_viewport(self):
        """Which panels overlap the viewport, with a panel of margin."""
        top, bottom = self.band
        margin = PANEL_HEIGHT / max(self.figure.bbox.height, 1.)
        low, high = 1 - bottom - margin, 1 - top + margin
        return [axis.get_position().y1 >= low and axis.get_position().y0 <= high for axis in self.axes]

    def _slot(self, panel):
        """The panel's strip in display pixels: full width, halfway into the gaps to its neighbours."""
        index = self.panels.index(panel)
        width, height = self.figure.bbox.width, self.figure.bbox.height
        box = panel.axis.get_position()
        top = height if index == 0 else round((box.y1 + self.axes[index - 1].get_position().y0) / 2 * height)
        last = panel is self.panels[-1]
        bottom = 0 if last else round((box.y0 + self.axes[index + 1].get_position().y1) / 2 * height)
        return Bbox.from_extents(0, bottom, width, top)

    def on_screen(self):
        """Panels whose strip overlaps the scrolled viewport."""
        top, bottom = self.band
        height = max(self.figure.bbox.height, 1.)
        low, high = (1 - bottom) * height, (1 - top) * height
        return [panel for panel in self.panels if (slot := self._slot(panel)).y1 > low and slot.y0 < high]

    # Data --------------------------------------------------------------------------------
    @serialized_render
    def update(self, window, data):
        """Give every panel the latest ``window`` seconds. Nothing is drawn until ``paint``."""
        times = data[TIMESTAMP]
        if not len(times) or not self.axes:
            return
        self._version += 1
        x = times - times[-1]
        ranges = {}
        for panel in self.panels:
            if panel.joints is None:
                velocity = np.column_stack([data[header] for header in self._tcp_headers])
                series = tcp_series(panel.metric, times, velocity).T
            else:
                series = data
            span = self._fill(panel, x, series)
            if (span is None) != panel.note.get_visible():
                panel.note.set_visible(span is None)
                panel.dirty = True
            if span is not None:
                # Shared y scales need every panel's range before any of them is set.
                low, high = ranges.get(panel.scale_root, span)
                ranges[panel.scale_root] = min(low, span[0]), max(high, span[1])
            if panel.value:
                values = series[panel.readout]
                if panel.metric == 'tcp_acceleration':
                    values = settled(times, values)
                values = values[np.isfinite(values)]
                panel.value.set_text(latest_text(values[-1] * panel.scale, panel.unit) if len(values) else '')
        self._shade_stops(x, data[SAFETY_MODE] == PROTECTIVE_STOP)
        for root, (low, high) in ranges.items():
            limits = settle_limits(root.limits, low, high)
            if limits != root.limits:
                root.limits = limits
                root.axis.set_ylim(*limits)
                for panel in self.panels:
                    panel.dirty |= panel.scale_root is root
        if window != self._window:
            self._window = window
            self.axes[0].set_xlim(-window, 0)
            self._drawn_size = None  # every panel's ticks change: the next paint is a full draw

    @staticmethod
    def _fill(panel, x, series):
        """Set the panel's lines; returns the (low, high) of what they show, or None without any data."""
        spans = []
        for key, line in panel.lines:
            values = series[key]
            if not np.isfinite(values).any():
                line.set_data([], [])
                continue
            shown = envelope(x, values * panel.scale if panel.scale != 1 else values)
            line.set_data(*shown)
            spans.append((np.nanmin(shown[1]), np.nanmax(shown[1])))
        return (min(low for low, _high in spans), max(high for _low, high in spans)) if spans else None

    def _shade_stops(self, x, stopped):
        """Shading uses only the streamed safety mode, as in Flight reports."""
        if stopped.any() or self._stopped:
            corners = [[(left, 0), (left, 1), (right, 1), (right, 0)] for left, right in stop_spans(x, stopped)]
            for panel in self.panels:
                panel.stops.set_verts(corners)
            self._stopped = bool(corners)

    # Painting ----------------------------------------------------------------------------
    def _hook(self):
        canvas = self.figure.canvas
        if canvas is not None and self._hooked is not canvas:
            canvas.mpl_connect('draw_event', self._drawn)
            self._hooked = canvas

    def _drawn(self, _event):
        """After a full draw: keep each drawn panel's static image, then add its live artists."""
        self._drawn_size = tuple(self.figure.bbox.size)
        for panel in self.panels:
            panel.background = None
            if panel.axis.get_visible():
                self._keep(panel)

    def _keep(self, panel):
        panel.background = self.figure.canvas.copy_from_bbox(self._slot(panel))
        panel.dirty = False
        self._draw_dynamic(panel)

    def _draw_dynamic(self, panel):
        for artist in panel.dynamic():
            panel.axis.draw_artist(artist)
        panel.shown = self._version

    def _render(self, panel):
        """Draw one panel's strip from scratch without touching the rest of the figure."""
        canvas, slot = self.figure.canvas, self._slot(panel)
        renderer = canvas.get_renderer()
        Rectangle((slot.x0, slot.y0), slot.width, slot.height, transform=IdentityTransform(), linewidth=0,
                  facecolor=self.figure.get_facecolor(), edgecolor='none', antialiased=False).draw(renderer)
        panel.axis.set_visible(True)
        panel.axis.draw(renderer)
        self._keep(panel)
        canvas.blit(slot)

    @serialized_render
    def paint(self, renders=1, ahead=True, updates=None):
        """Show the latest data on on-screen panels; returns how many panels still wait for a turn.

        Panels with a kept static image are updated in place, at most ``updates`` per call (None: all). At most
        ``renders`` panels are rendered from scratch per call, so a page can yield to input between them. With
        ``ahead``, spare renders go to off-screen panels nearest the viewport, so later scrolling finds them ready.
        """
        canvas = self.figure.canvas
        if not self.axes or canvas is None:
            return 0
        self._hook()
        if self._drawn_size != tuple(self.figure.bbox.size):
            canvas.draw()
            return 0
        updates = len(self.panels) if updates is None else updates
        waiting, on_screen = 0, self.on_screen()
        for panel in on_screen:
            if panel.background is None or panel.dirty:
                if renders > 0:
                    self._render(panel)
                    renders -= 1
                    continue
            elif panel.shown == self._version:
                continue  # already showing this data, e.g. after a scroll
            elif updates > 0:
                canvas.restore_region(panel.background)
                self._draw_dynamic(panel)
                canvas.blit(self._slot(panel))
                updates -= 1
                continue
            waiting += 1
        if ahead:
            later = self._later(on_screen)
            for panel in later[:renders]:
                self._render(panel)
            waiting += max(0, len(later) - renders)
        return waiting

    def _later(self, on_screen):
        """Off-screen panels that need a render, nearest to the viewport first."""
        height = self.figure.bbox.height
        middle = (1 - sum(self.band) / 2) * height
        return sorted((panel for panel in self.panels
                       if panel not in on_screen and (panel.background is None or panel.dirty)),
                      key=lambda panel: abs((self._slot(panel).y0 + self._slot(panel).y1) / 2 - middle))
