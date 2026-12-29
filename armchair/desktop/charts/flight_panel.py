"""The chart column of Flight reports: which readings are shown and how, and reading the playhead off the charts."""
import time
import tkinter as tk
from tkinter import ttk

from matplotlib.backends.backend_tkagg import NavigationToolbar2Tk
from matplotlib.figure import Figure

from armchair.desktop.charts.canvas import ChartCanvas
from armchair.desktop.charts.flight import X_REFERENCES, FlightCharts
from armchair.desktop.kit import theme
from armchair.domain.recording_stats import STATE_FIELDS
from armchair.domain.recording_text import ALL_READINGS, METRIC_LABELS, SERIES, charted_reading
from armchair.domain.robots import JOINTS

COMPARE = 'Compare joints'
MODES = (*(f'Joint · {name}' for name in JOINTS), COMPARE)
PANEL_HEIGHT = 178     # pixels per chart before the charts start to scroll
SINGLE_HEIGHT = 140    # the same for one chart alone, with its axis labels
HOVER_SECONDS = .06


class FlightChartPanel(ttk.Frame):
    """Shows ``playback.report``. ``changed`` is called when the user picks other readings."""

    def __init__(self, parent, playback, *, changed):
        super().__init__(parent)
        self._playback, self._changed = playback, changed
        self._last_hover = 0.
        self._wheel_rest = 0.
        self._single_focus = 'Position'  # restored when a comparison ends
        self.focus = tk.StringVar(value='Position')
        self.mode = tk.StringVar(value='Joint · Shoulder')
        self.state_band = tk.StringVar(value='Safety mode')
        self.x_reference = tk.StringVar(value='Recording timestamp')
        self.degrees = tk.BooleanVar()
        self.compared = [tk.BooleanVar(value=True) for _ in JOINTS]
        self.series = tk.StringVar(value='Actual + target')
        self.layout = tk.StringVar(value='Combined')
        self.scale = tk.StringVar(value='Per joint')
        self.view_info = tk.StringVar()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)
        self._build_tabs()
        self._build_tools()
        self._build_comparison()
        self._build_canvas()
        self._build_navigation()
        theme.register_theme_callback(self, self._retheme)
        self._sync()

    # Building ----------------------------------------------------------------------------
    def _build_tabs(self):
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky='ew')
        self.tabs = {name: ttk.Button(bar, text=name, style='Tab.TButton',
                                      command=lambda name=name: self.choose_reading(name))
                     for name in (ALL_READINGS, *METRIC_LABELS.values())}
        theme.flow(bar, gap=4)
        self.legend = ttk.Frame(self)
        self.legend.grid(row=1, column=0, sticky='ew', pady=(8, 0))
        self._arrange_legend = theme.flow(self.legend)

    def _group(self, parent, caption):
        holder = ttk.Frame(parent)
        ttk.Label(holder, text=caption, style='Muted.TLabel').pack(side='left', padx=(0, 6))
        return holder

    def _choice(self, parent, caption, variable, values, width, command=None):
        combo = ttk.Combobox(self._group(parent, caption), textvariable=variable, values=values, state='readonly',
                             width=width)
        combo.pack(side='left')
        combo.bind('<<ComboboxSelected>>', lambda _event: (combo.selection_clear(), (command or self.redraw)()))
        return combo

    def _build_tools(self):
        tools = ttk.Frame(self)
        tools.grid(row=2, column=0, sticky='ew', pady=(8, 0))
        band = self._group(tools, 'State band')
        self.bands = {}
        for field in STATE_FIELDS:
            self.bands[field] = ttk.Button(band, text=field.split()[0],
                                           command=lambda field=field: self.toggle_band(field))
            self.bands[field].pack(side='left', padx=(0, 4))
        self.mode_choice = self._choice(tools, 'Chart', self.mode, MODES, 17, self._mode_chosen)
        self._choice(tools, 'X axis', self.x_reference, tuple(X_REFERENCES), 19)
        theme.flow(tools, gap=10)

    def _build_comparison(self):
        self.comparison = ttk.Frame(self)
        self.comparison.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        checks = ttk.Frame(self.comparison)
        for name, variable in zip(JOINTS, self.compared):
            ttk.Checkbutton(checks, text=name, variable=variable, command=self.redraw).pack(side='left', padx=(0, 8))
        self._choice(self.comparison, 'Series', self.series, tuple(SERIES), 15)
        self._choice(self.comparison, 'Graphs', self.layout, ('Combined', 'Separate joints'), 14)
        self.scale_choice = self._choice(self.comparison, 'Scale', self.scale, ('Per joint', 'Shared'), 9)
        theme.flow(self.comparison, gap=10)

    def _build_canvas(self):
        frame = tk.Frame(self, background=theme.BACKGROUND, highlightbackground=theme.BORDER, highlightthickness=1)
        frame.grid(row=4, column=0, sticky='nsew', pady=(8, 0))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        figure = Figure(figsize=(9, 2), dpi=100, facecolor=theme.BACKGROUND)
        self.charts = FlightCharts(figure)
        self.canvas = ChartCanvas(figure, master=frame)
        self.canvas.charts = self.charts
        self.canvas.content_height = self._content_height
        self.plot = plot = self.canvas.get_tk_widget()
        plot.configure(takefocus=True, yscrollincrement=1, width=1, height=1)
        plot.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=plot.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        plot.configure(yscrollcommand=scroll.set)
        plot.bind('<FocusIn>', lambda _event: frame.configure(highlightbackground=theme.ACCENT), add='+')
        plot.bind('<FocusOut>', lambda _event: frame.configure(highlightbackground=theme.BORDER), add='+')
        plot.bind('<MouseWheel>', self._wheel)
        for sequence, amount, unit in (('<Button-4>', -48, 'units'), ('<Button-5>', 48, 'units'),
                                       ('<Prior>', -1, 'pages'), ('<Next>', 1, 'pages')):
            plot.bind(sequence, lambda _event, amount=amount, unit=unit: plot.yview_scroll(amount, unit), add='+')
        self.canvas.mpl_connect('motion_notify_event', self._hover)
        self.canvas.mpl_connect('button_press_event', self._click)
        self.canvas.mpl_connect('draw_event', self._drawn)

    def _build_navigation(self):
        footer = ttk.Frame(self)
        footer.grid(row=5, column=0, sticky='ew')
        for text, action in (('←', lambda: self.charts.pan(-1)), ('+', lambda: self.charts.zoom(.5)),
                             ('−', lambda: self.charts.zoom(2)), ('→', lambda: self.charts.pan(1)),
                             ('Reset zoom', lambda: self.charts.set_window(*self.charts.extent()))):
            ttk.Button(footer, text=text, width=3 if len(text) == 1 else None,
                       command=lambda action=action: self.navigate(action)).pack(side='left', padx=(0, 4), pady=6)
        ttk.Checkbutton(footer, text='Degrees', variable=self.degrees, command=self.redraw).pack(side='left', padx=12)
        ttk.Label(footer, textvariable=self.view_info, style='Muted.TLabel', font=theme.font(8)).pack(side='right')
        # Matplotlib's toolbar reserves the figure width; packed last, it takes only what is left.
        self.toolbar = NavigationToolbar2Tk(self.canvas, footer, pack_toolbar=False)
        self.toolbar.pack(side='left')
        theme.style_toolbar(self.toolbar)

    # What is shown -----------------------------------------------------------------------
    @property
    def comparing(self):
        return self.mode.get() == COMPARE

    @property
    def joints(self):
        if self.comparing:
            return tuple(joint for joint, chosen in enumerate(self.compared) if chosen.get())
        return (MODES.index(self.mode.get()),)

    def choose_reading(self, name):
        self.focus.set(name)
        self.redraw()

    def toggle_band(self, field):
        self.state_band.set('' if self.state_band.get() == field else field)
        self.redraw()

    def _mode_chosen(self):
        if self.comparing:
            self._single_focus = self.focus.get()
            if self._single_focus == ALL_READINGS:
                self.focus.set('Position')
        else:
            self.focus.set(self._single_focus)
        self.redraw()

    def reading(self, index):
        """The charted values at one sample, as text."""
        return charted_reading(self._playback.report, index, self.joints, self.focus.get(), comparing=self.comparing,
                               series=self.series.get())

    def _sync(self):
        """Controls that depend on other controls."""
        for name, tab in self.tabs.items():
            tab.configure(style='TabActive.TButton' if name == self.focus.get() else 'Tab.TButton',
                          state='disabled' if self.comparing and name == ALL_READINGS else 'normal')
        for field, button in self.bands.items():
            button.configure(style='Accent.TButton' if field == self.state_band.get() else 'TButton')
        (self.comparison.grid if self.comparing else self.comparison.grid_remove)()
        self.scale_choice.configure(state='readonly' if self.layout.get() == 'Separate joints' else 'disabled')

    # Drawing -----------------------------------------------------------------------------
    def clear(self, text):
        self.charts.clear(text)
        self._show_legend()
        self.canvas.fit_content()
        self.canvas.draw_idle()

    def redraw(self):
        """Draw the chosen readings over the whole recording; the playhead stays where it is."""
        self._sync()
        report = self._playback.report
        if report is None:
            return
        self.charts.draw(report, self.joints[0] if self.joints else 0, self.focus.get(),
                         compare_joints=self.joints if self.comparing else None, series=self.series.get(),
                         separate_joints=self.layout.get() == 'Separate joints',
                         shared_scale=self.scale.get() == 'Shared', x_reference=self.x_reference.get(),
                         state_band=self.state_band.get(), degrees=self.degrees.get())
        self._show_legend()
        self.plot.yview_moveto(0)
        self.canvas.fit_content()
        self.toolbar.update()
        self.canvas.draw_idle()
        self.follow()
        self._changed()

    def follow(self):
        report = self._playback.report
        if report is not None:
            self.charts.move(float(report.timestamps[0] + self._playback.elapsed), self.canvas)

    def _content_height(self, viewport):
        count = len(self.charts.axes)
        return max(viewport, count * PANEL_HEIGHT + 60 if count > 1 else SINGLE_HEIGHT)

    def _show_legend(self):
        """Colour chips above the charts, in place of legends inside them."""
        for child in self.legend.winfo_children():
            child.destroy()
        for text, color, dashed in self.charts.legend:
            chip = tk.Frame(self.legend, background=theme.PANEL, highlightbackground=theme.BORDER, highlightthickness=1)
            tk.Label(chip, text='┄' if dashed else '●', foreground=color, background=theme.PANEL,
                     font=theme.font(9)).pack(side='left', padx=(8, 2))
            tk.Label(chip, text=text, foreground=theme.INK, background=theme.PANEL,
                     font=theme.font(9)).pack(side='left', padx=(0, 8), pady=2)
        self._arrange_legend()

    def _retheme(self):
        self.charts.refresh_theme()
        self._show_legend()
        self.canvas.draw_idle()

    def _drawn(self, _event):
        """A full draw finished: keep it as the background of the playhead, and say which part it shows."""
        self.charts.capture_background(self.canvas)
        if self.charts.report is None:
            self.view_info.set('')
            return
        (low, high), (start, end) = self.charts.window(), self.charts.extent()
        low, high = max(low, start) - start, min(high, end) - start
        self.view_info.set(f'Showing {low:.2f}–{high:.2f} s of {end - start:.2f} s')

    # Navigation --------------------------------------------------------------------------
    def navigate(self, action):
        if self.charts.report is not None:
            action()
            self.canvas.draw_idle()

    def _wheel(self, event):
        # Windows uses multiples of 120; macOS trackpads deliver small deltas, so fractions are carried over.
        factor = 3 if self.tk.call('tk', 'windowingsystem') == 'aqua' else .4
        pixels = self._wheel_rest - event.delta * factor
        whole = int(pixels)
        self._wheel_rest = pixels - whole
        if whole:
            self.plot.yview_scroll(whole, 'units')
        return 'break'

    def _hover(self, event):
        """Inspect a sample without clicking, except while playing or while a toolbar tool is active."""
        now = time.monotonic()
        if not self._playback.playing and now - self._last_hover >= HOVER_SECONDS:
            self._last_hover = now
            self._seek_to(event)

    def _click(self, event):
        if event.button == 1 and not self.toolbar.mode:
            self._playback.pause()
            self._seek_to(event)

    def _seek_to(self, event):
        if event.inaxes in self.charts.axes and event.xdata is not None and not self.toolbar.mode:
            self._playback.seek(event.xdata - float(self.charts.report.timestamps[0]))
