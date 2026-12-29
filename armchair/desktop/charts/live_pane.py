"""The scrolling chart area of the Live monitor, painted so that input is never kept waiting."""
import time
import tkinter as tk
from tkinter import ttk

from matplotlib.figure import Figure
from matplotlib.transforms import Bbox

from armchair.desktop.charts.canvas import ChartCanvas
from armchair.desktop.charts.live import PANEL_HEIGHT, LiveCharts
from armchair.desktop.kit import theme

MIN_INTERVAL = .1     # seconds between refreshes
SCROLL_SETTLED = .3   # seconds after the last wheel turn before new data is drawn


class TimedCanvas(ChartCanvas):
    """Remembers how long full renders take, so the pane can back off when drawing is slow."""
    drawn_at = 0.

    def draw(self):
        super().draw()
        self.drawn_at = time.monotonic()


class LiveChartPane(tk.Frame):
    """Panels keep a readable height and scroll. The canvas scrolls its own image, so scrolling renders nothing."""

    def __init__(self, parent):
        super().__init__(parent, background=theme.BACKGROUND, highlightbackground=theme.BORDER, highlightthickness=1)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.charts = LiveCharts(Figure(figsize=(8, 5), dpi=100, facecolor=theme.BACKGROUND))
        self.canvas = TimedCanvas(self.charts.figure, master=self)
        self.canvas.charts = self.charts
        self.canvas.content_height = self._content_height
        self.canvas.visible_region = self._visible_region
        self.plot = plot = self.canvas.get_tk_widget()
        plot.configure(height=180, yscrollincrement=1)
        plot.grid(row=0, column=0, sticky='nsew')
        scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.scroll)
        scrollbar.grid(row=0, column=1, sticky='ns')
        plot.configure(yscrollcommand=scrollbar.set)
        plot.bind('<Configure>', lambda _event: self._show_band(), add='+')
        plot.bind('<MouseWheel>', self._wheel)
        plot.bind('<Button-4>', lambda _event: self.scroll('scroll', -48, 'units'))
        plot.bind('<Button-5>', lambda _event: self.scroll('scroll', 48, 'units'))
        self.painted_at = 0.
        self._updated_at = self._scrolled_at = 0.
        self._paint_seconds = 0.  # what the paints for the latest update took together
        self._pending = None
        self._wheel_rest = 0.

    def destroy(self):
        if self._pending is not None:
            self.after_cancel(self._pending)
        super().destroy()

    def arrange(self, metrics, joints, **options):
        """Choose the panels; see LiveCharts.configure. The next ``show`` fills them."""
        self.charts.configure(metrics, joints, **options)
        self.canvas.fit_content()
        self.plot.yview_moveto(0)
        self._show_band()

    @property
    def scrolling(self):
        return time.monotonic() - self._scrolled_at < SCROLL_SETTLED

    @property
    def due(self):
        """Whether new data may be drawn now.

        Waiting three times the last paint keeps drawing below a quarter of the UI thread on slow machines.
        """
        return not self.scrolling and (time.monotonic() - max(self._updated_at, self.canvas.drawn_at)
                                       >= max(MIN_INTERVAL, 3 * self._paint_seconds))

    def show(self, window, data):
        self.charts.update(window, data)
        self._paint_seconds = 0.
        self._paint()
        self._updated_at = time.monotonic()

    def _paint(self):
        """Repaint one panel. The others follow one per turn, so input and the robot view run in between."""
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None
        start = time.perf_counter()
        scrolling = self.scrolling
        waiting = self.charts.paint(ahead=not scrolling, updates=1)
        self.painted_at = time.monotonic()
        self._paint_seconds += time.perf_counter() - start
        if waiting or scrolling:
            self._pending = self.after(10 if waiting else 300, self._paint)

    # Scrolling -------------------------------------------------------------------------
    def scroll(self, *arguments):
        self.plot.yview(*arguments)
        self._scrolled_at = time.monotonic()
        self._show_band()
        return 'break'

    def _show_band(self):
        """Panels new to the viewport are painted once Tk is idle, after the image has moved."""
        self.charts.band = self.plot.yview()
        if self._pending is None:
            self._pending = self.after_idle(self._paint)

    def _wheel(self, event):
        # Windows uses multiples of 120; macOS trackpads deliver small deltas.
        pixels = self._wheel_rest - event.delta * (3 if self.tk.call('tk', 'windowingsystem') == 'aqua' else .4)
        whole = int(pixels)
        self._wheel_rest = pixels - whole
        if whole:
            self.scroll('scroll', whole, 'units')
        return 'break'

    def _visible_region(self):
        """The scrolled-in part of the tall chart image, in display coordinates."""
        top, bottom = self.plot.yview()
        width, height = self.charts.figure.bbox.size
        return Bbox.from_extents(0, (1 - bottom) * height, width, (1 - top) * height)

    def _content_height(self, viewport):
        """The viewport itself, or a fixed height per panel when they do not fit."""
        height, count = max(180, viewport), len(self.charts.axes)
        return max(height, count * PANEL_HEIGHT + 60) if count > 1 else height
