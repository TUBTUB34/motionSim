"""Live monitor arithmetic and its charts, on plain Agg figures without windows."""
import unittest

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_hex
from matplotlib.figure import Figure
import numpy as np

from armchair.desktop.charts.live import PANEL_HEIGHT, LiveCharts
from armchair.desktop.charts.style import joint_colors
from armchair.domain.live_channels import COLUMN, TIMESTAMP
from armchair.domain.live_signals import (PROTECTIVE_STOP, SAFETY_MODE, SIGNALS, TCP_ROTATION, TCP_SIGNALS,
                                          TCP_VELOCITY, envelope, settle_limits, stop_spans, tcp_acceleration,
                                          tcp_readouts)
from tests.spec import proves

METRICS = (*SIGNALS, *TCP_SIGNALS)
MISSING = dict.fromkeys(TCP_VELOCITY, np.nan)


def stream(seconds=10., rate=125., stops=(), **replaced):
    """A snapshot with every live channel. ``replaced`` maps a header to a constant."""
    times = 1000. + np.arange(int(seconds * rate)) / rate
    data = {header: np.sin(times + index) for index, header in enumerate(COLUMN)}
    data.update({TIMESTAMP: times, SAFETY_MODE: np.ones(len(times))})
    for header, value in replaced.items():
        data[header] = np.full(len(times), value)
    for first, last in stops:
        data[SAFETY_MODE][first:last] = PROTECTIVE_STOP
    return data


class DerivedAccelerationTests(unittest.TestCase):
    def test_a_velocity_ramp_is_a_constant_acceleration(self):
        times = np.arange(200) / 125.
        velocity = np.column_stack((2 * times, -.5 * times, 0 * times))
        np.testing.assert_allclose(tcp_acceleration(times, velocity), np.tile([2., -.5, 0.], (200, 1)), atol=1e-9)

    @proves('MON-04')
    def test_gaps_duplicates_and_missing_samples_do_not_spike(self):
        times = np.arange(300) / 125.
        times[150:] += 1.              # one second without data, and another speed after it
        speed = np.where(times > 1.5, 1., 0.)
        velocity = np.column_stack((speed, speed, speed))
        velocity[60] = np.nan
        times[100] = times[99]         # the controller repeated a timestamp
        times[120] = times[110]        # or went backwards
        acceleration = tcp_acceleration(times, velocity)
        self.assertTrue(np.isnan(acceleration[60]).all())
        self.assertFalse(np.isinf(acceleration).any())
        finite = acceleration[np.isfinite(acceleration)]
        self.assertGreater(len(finite), 700)
        self.assertLess(np.abs(finite).max(), 1e-9)

    def test_nothing_is_made_up_from_too_little_data(self):
        times = np.arange(100) / 125.
        self.assertEqual(tcp_acceleration(np.empty(0), np.empty((0, 3))).shape, (0, 3))  # right after a reconnect
        self.assertTrue(np.isnan(tcp_acceleration(times, np.full((100, 3), np.nan))).all())
        self.assertTrue(np.isnan(tcp_acceleration(times[:2], np.zeros((2, 3)))).all())

    def test_noise_is_reduced_alike_at_125_and_500_hz(self):
        generator = np.random.default_rng(1)
        for rate in (125., 500.):
            times = np.arange(int(4 * rate)) / rate
            velocity = np.column_stack((np.sin(times), 0 * times, 0 * times))
            velocity += generator.normal(0, 1e-4, velocity.shape)
            raw = np.gradient(velocity[:, 0], times) - np.cos(times)
            self.assertLess(np.std(tcp_acceleration(times, velocity)[:, 0] - np.cos(times)), np.std(raw) / 2)

    @proves('NFR-10')
    def test_readouts_state_what_is_unavailable(self):
        data = stream(.3)
        self.assertEqual(tcp_readouts(None, data), ('Unavailable', 'Unavailable'))
        self.assertEqual(tcp_readouts((.3, .4, 0., 0., 0., 1.), stream(.3, **MISSING))[1], '—')
        for header in TCP_VELOCITY:
            data[header] = 2 * (data[TIMESTAMP] - 1000.) if header == TCP_VELOCITY[0] else 0 * data[TIMESTAMP]
        self.assertEqual(tcp_readouts((.3, .4, 0., 0., 0., 1.), data), ('0.500 m/s', '2.00 m/s²'))
        self.assertEqual(tcp_readouts((.3, .4, 0., 0., 0., 1.), data, rotation=True, degrees=True)[0], '57.3 °/s')


class ScaleTests(unittest.TestCase):
    def test_the_range_grows_at_once_and_shrinks_only_when_mostly_unused(self):
        first = settle_limits(None, 0., 1.)
        self.assertIs(settle_limits(first, .1, .9), first)
        self.assertGreaterEqual(settle_limits(first, 0., 2.)[1], 2.)
        self.assertLess(settle_limits(first, 0., .2)[1], .5)
        flat = settle_limits(first, 3., 3.)  # a constant temperature is not a change on every refresh
        self.assertIs(settle_limits(flat, 3., 3.), flat)

    def test_short_peaks_survive_a_long_window(self):
        x = np.arange(15000.)
        y = np.zeros(15000)
        y[7001] = 5.
        shown_x, shown_y = envelope(x, y)
        self.assertLess(len(shown_x), 2000)
        self.assertEqual(shown_y.max(), 5.)

    def test_each_run_of_protective_stop_is_one_span(self):
        stopped = np.zeros(10, bool)
        stopped[[2, 3, 9]] = True
        self.assertEqual(stop_spans(np.arange(10.), stopped), [(2., 4.), (9., 9.)])


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.figure = Figure(figsize=(10, 8), dpi=100)
        FigureCanvasAgg(self.figure)
        self.charts = LiveCharts(self.figure)

    def show(self, *metrics, joints=(0, 1, 2), window=10., data=None, **options):
        self.charts.configure(metrics, joints, **options)
        self.charts.update(window, data or stream())
        self.charts.paint()
        return [axis.get_title(loc='left') for axis in self.charts.axes]

    @proves('MON-01')
    def test_actual_is_solid_target_dashed_in_the_joints_own_colour(self):
        for joints in ((0, 2), (2, 5)):
            self.show(*SIGNALS, joints=joints, window=60.)
            for metric, panel in zip(SIGNALS, self.charts.panels):
                styles = [(to_hex(line.get_color()), line.get_linestyle()) for _key, line in panel.lines]
                per_joint = ('-', '--') if metric != 'temperature' else ('-',)
                self.assertEqual(styles, [(to_hex(joint_colors()[joint]), style)
                                          for joint in joints for style in per_joint])
                self.assertTrue(all(len(line.get_xdata()) for _key, line in panel.lines))
                self.assertEqual(panel.axis.get_xlim(), (-60., 0.))
        self.assertTrue(set(self.charts.headers) <= set(COLUMN))
        self.assertIn('solid: actual · dashed: target', self.charts.axes[-1].get_xlabel())

    @proves('MON-01')
    def test_protective_stops_are_shaded_on_every_panel(self):
        self.show('velocity', *TCP_SIGNALS, data=stream(stops=((200, 260),)))
        for panel in self.charts.panels:
            (path,) = panel.stops.get_paths()
            left, right = path.vertices[:, 0].min(), path.vertices[:, 0].max()
            np.testing.assert_allclose([left, right], [-8.392, -7.912], atol=1e-9)
        self.charts.update(10., stream())
        self.assertFalse(any(len(panel.stops.get_paths()) for panel in self.charts.panels))

    @proves('MON-02')
    def test_combined_or_one_panel_per_joint(self):
        self.show(*METRICS)
        self.assertEqual([(panel.metric, panel.joints) for panel in self.charts.panels],
                         [(metric, None if metric in TCP_SIGNALS else (0, 1, 2)) for metric in METRICS])
        titles = self.show(*METRICS, separate=True)
        self.assertEqual(len(titles), 5 * 3 + 2)  # the TCP is one point: never per joint
        self.assertTrue(titles[1].startswith('Position · Shoulder'))
        self.assertTrue(self.charts.axes[0].get_title(loc='right').endswith(' °'))  # room for the latest value
        self.show('position', joints=(), separate=True)
        self.assertEqual(self.charts.panels[0].note.get_text(), 'No joints selected')
        self.assertTrue(self.charts.panels[0].note.get_visible())

    @proves('MON-02')
    def test_a_shared_scale_joins_one_signal_only(self):
        data = stream()
        data['Actual position j1 [rad]'] = data['Actual position j1 [rad]'] * 10
        for shared in (False, True):
            self.show('position', 'current', separate=True, shared_scale=shared, data=data)
            axes = self.charts.axes
            self.assertEqual(axes[0].get_ylim() == axes[1].get_ylim(), shared)
            self.assertNotEqual(axes[1].get_ylim(), axes[4].get_ylim())
            self.assertGreater(axes[1].get_ylim()[1], 570)  # ten radians in degrees fit

    @proves('MON-04')
    def test_acceleration_is_labelled_as_derived(self):
        self.assertEqual(self.show(*TCP_SIGNALS), ['TCP speed · m/s', 'TCP acceleration · m/s² · derived'])
        self.assertEqual(self.show(*TCP_SIGNALS, rotation=True),
                         ['TCP rotation speed · °/s', 'TCP angular acceleration · °/s² · derived'])
        self.assertFalse(set(TCP_VELOCITY) & set(self.charts.headers))
        data = stream()
        magnitude = np.linalg.norm([data[header] for header in TCP_ROTATION], axis=0)
        self.assertAlmostEqual(self.charts.panels[0].lines[0][1].get_ydata().max(), np.degrees(magnitude).max())

    def test_the_tcp_magnitude_leads_its_components(self):
        self.show('tcp_speed', components=True)
        lines = [line for _key, line in self.charts.panels[0].lines]
        self.assertEqual([line.get_label() for line in lines], ['x', 'y', 'z', '|v|'])
        self.assertGreater(lines[3].get_linewidth(), lines[0].get_linewidth())
        self.show('tcp_speed')
        self.assertEqual(len(self.charts.panels[0].lines), 1)

    @proves('NFR-10')
    def test_a_channel_the_controller_does_not_stream_says_so(self):
        self.show('position', 'tcp_acceleration', data=stream(**MISSING))
        self.assertEqual([panel.note.get_visible() for panel in self.charts.panels], [False, True])
        self.assertEqual(self.charts.panels[1].note.get_text(), 'Not streamed by this controller')

    # Painting --------------------------------------------------------------------------
    def screen(self):
        """RGBA rows of the panels in the viewport."""
        slots = [self.charts._slot(panel) for panel in self.charts.on_screen()]
        height = int(self.figure.bbox.height)
        top, bottom = max(slot.y1 for slot in slots), min(slot.y0 for slot in slots)
        return np.asarray(self.figure.canvas.buffer_rgba())[height - int(top):height - int(bottom)].copy()

    def assert_as_drawn_in_full(self, situation):
        while self.charts.paint():
            pass
        partial = self.screen()
        self.figure.canvas.draw()
        np.testing.assert_array_equal(partial, self.screen(), err_msg=situation)

    def tall(self, band):
        self.charts.configure(METRICS, range(6), separate=True)
        self.figure.set_size_inches(10, (len(self.charts.axes) * PANEL_HEIGHT + 60) / 100)
        self.charts.band = band

    def test_only_panels_near_the_viewport_are_rendered(self):
        self.tall((0., .15))
        self.charts.update(30., stream())
        self.charts.paint()
        self.charts._layout()
        visible = [axis.get_visible() for axis in self.charts.axes]
        self.assertTrue(visible[0])
        self.assertFalse(visible[-1])
        self.assertLess(sum(visible), 10)

    def test_partial_paints_show_exactly_what_a_full_draw_shows(self):
        self.tall((0., .12))
        data = stream()
        self.charts.update(30., data)
        self.assertEqual(self.charts.paint(), 0)  # the first paint is a full draw
        self.assert_as_drawn_in_full('first draw')
        later = {header: values if header in (TIMESTAMP, SAFETY_MODE) else np.roll(values, 200)
                 for header, values in data.items()}  # new samples in the same range
        self.charts.update(30., later)
        self.assertFalse([panel for panel in self.charts.on_screen() if panel.dirty])
        self.charts.paint(renders=0)  # only the kept static images are used
        self.assert_as_drawn_in_full('new data')
        self.charts.band = (.45, .57)
        self.assert_as_drawn_in_full('panels scrolled in')
        self.charts.band = (0., .12)
        header = 'Actual position j3 [rad]'
        self.charts.update(30., {**later, header: later[header] * 40})
        self.assertTrue(any(panel.dirty for panel in self.charts.panels))
        self.assert_as_drawn_in_full('range grew')
        self.charts.update(30., stream(stops=((300, 420),)))
        self.assert_as_drawn_in_full('stop shaded')
        self.charts.update(30., stream())
        self.assert_as_drawn_in_full('shading cleared')
        self.charts.band = (.9, 1.)
        self.charts.update(30., stream(**MISSING))
        self.assert_as_drawn_in_full('note shown')
        self.charts.update(60., stream())
        self.assert_as_drawn_in_full('window changed')
