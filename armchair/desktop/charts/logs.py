"""The incident trend chart: stacked bars, lines or points per time bin."""
from tkinter import ttk

from matplotlib.backends.backend_tkagg import NavigationToolbar2Tk
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from armchair.application.rendering import serialized_render
from armchair.desktop.charts.canvas import ChartCanvas
from armchair.desktop.charts.style import chart_palette, retheme_figure
from armchair.desktop.kit import theme
from armchair.domain.robots import JOINTS

KINDS = ('Bar', 'Line', 'Scatter')
HATCHES = ('', '//', '..')
MAX_TICKS = 7


class IncidentChart(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.figure = Figure(figsize=(7, 4), dpi=100, layout='constrained')
        self.axes = self.figure.add_subplot()
        self.canvas = ChartCanvas(self.figure, master=self)
        self._palette = chart_palette()
        self._stale = False
        self.toolbar = NavigationToolbar2Tk(self.canvas, self, pack_toolbar=False)
        theme.style_toolbar(self.toolbar)
        self.toolbar.pack(side='bottom', fill='x')
        widget = self.canvas.get_tk_widget()
        widget.pack(fill='both', expand=True, pady=(8, 0))
        # A hidden chart is drawn when it comes into view (NFR-08).
        widget.bind('<Expose>', lambda _event: self._redraw() if self._stale else None, add='+')
        theme.register_theme_callback(self, self._retheme)

    @serialized_render
    def show_text(self, text):
        self._clear()
        self.axes.text(.5, .5, text, ha='center', va='center', transform=self.axes.transAxes, color=theme.MUTED,
                       fontsize=13)
        self.axes.set_axis_off()
        self._changed()

    @serialized_render
    def show(self, labels, series, *, bins, kind='Bar', cumulative=False, hatched=False):
        """Plot ``chart_series`` output; ``bins`` describes one bin. ``hatched`` tells codes apart in bars."""
        self._clear()
        axes = self.axes
        if kind == 'Bar':
            self._stack_bars(series, len(labels), hatched)
        for name, counts in series.items() if kind != 'Bar' else ():
            if kind == 'Line':
                axes.plot(range(len(labels)), counts, color=_color(name), label=name, linewidth=1.8, marker='.',
                          markersize=4)
            else:
                axes.scatter(range(len(labels)), counts, color=_color(name), label=name, s=18)
        ticks = range(0, len(labels), max(1, -(-len(labels) // MAX_TICKS)))
        axes.set_xticks(ticks, [str(labels[index]) for index in ticks], rotation=15, ha='right', fontsize=8)
        axes.set_ylabel('Cumulative incidents' if cumulative else 'Incidents', color=theme.MUTED)
        title = 'Cumulative monitored incidents' if cumulative else 'Monitored incidents'
        axes.set_title(f'{title} · {bins}', loc='left', fontsize=11, color=theme.INK)
        axes.yaxis.set_major_locator(MaxNLocator(integer=True))
        axes.set_ylim(bottom=0)
        axes.grid(axis='y', color=theme.BORDER, linewidth=.7)
        axes.set_axisbelow(True)
        axes.spines[['top', 'right']].set_visible(False)
        axes.legend(loc='upper left', fontsize=8, ncols=min(3, len(series)), framealpha=.9,
                    facecolor=theme.PANEL, edgecolor=theme.BORDER, labelcolor=theme.INK)
        self._changed()

    def _stack_bars(self, series, length, hatched):
        bottom = [0] * length
        for index, (name, counts) in enumerate(series.items()):
            filled = [position for position, count in enumerate(counts) if count]
            self.axes.bar(filled, [counts[position] for position in filled],
                          bottom=[bottom[position] for position in filled],
                          color=_color(name), label=name, width=.8, hatch=HATCHES[index % 3] if hatched else None)
            bottom = [below + count for below, count in zip(bottom, counts)]

    def _clear(self):
        self._palette = chart_palette()
        self.axes.clear()
        self.axes.set_axis_on()
        self.axes.set_facecolor(theme.BACKGROUND)
        self.figure.set_facecolor(theme.BACKGROUND)
        self.axes.tick_params(colors=theme.MUTED)
        for spine in self.axes.spines.values():
            spine.set_edgecolor(theme.BORDER)

    def _changed(self):
        self.toolbar.update()  # forget the zoom history of the previous chart
        self._redraw()

    def _redraw(self):
        self._stale = not self.canvas.get_tk_widget().winfo_viewable()
        if not self._stale:
            self.canvas.draw_idle()

    def _retheme(self):
        self._palette = retheme_figure(self.figure, self._palette)
        self._redraw()


def _color(name):
    joint = name.split(' · ')[0]
    return theme.CHART_SERIES[JOINTS.index(joint)] if joint in JOINTS else theme.MUTED
