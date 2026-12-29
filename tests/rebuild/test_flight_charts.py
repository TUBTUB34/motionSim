import unittest

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np

from armchair.desktop.charts.flight import FlightCharts, gap_series
from armchair.desktop.charts.style import joint_colors
from tests.rebuild.recordings import flight
from tests.spec import proves


class FlightChartTests(unittest.TestCase):
    def setUp(self):
        self.report = flight()
        self.charts = FlightCharts(Figure())

    def draw(self, **options):
        self.charts.draw(self.report, **{'focus': 'Position', **options})
        return self.charts.axes[0]

    def legend(self):
        return [text for text, _color, _dashed in self.charts.legend]

    def shapes(self, gid):
        return [patch for patch in self.charts.axes[0].patches if patch.get_gid() == gid]

    @proves('FLT-04')
    def test_a_break_keeps_both_measured_endpoints(self):
        self.report.break_before[2] = True
        times, values = gap_series(self.report, self.report.series('position', 1))
        self.assertTrue(np.isnan(times[2]) and np.isnan(values[2]))
        np.testing.assert_array_equal(times[np.isfinite(times)], self.report.timestamps)

    @proves('FLT-04', 'FLT-06')
    def test_all_readings_share_the_time_axis_and_the_playhead(self):
        self.draw(focus='All readings')
        canvas = FigureCanvasAgg(self.charts.figure)
        canvas.draw()
        self.charts.capture_background(canvas)
        self.charts.move(10.025, canvas)
        self.assertEqual(len(self.charts.axes), 8)
        self.assertEqual({tuple(line.get_xdata()) for line in self.charts.playheads}, {(10.025, 10.025)})
        self.charts.set_window(10.01, 10.03)
        self.assertEqual({axis.get_xlim() for axis in self.charts.axes}, {(10.01, 10.03)})
        self.assertEqual(self.charts.axes[2].lines[0].get_label(), 'Actual (derived dV/dt)')
        # No actual torque is recorded, and it is not made up from the current.
        self.assertEqual([line.get_label() for line in self.charts.axes[4].lines[:-1]], ['Target'])
        self.assertEqual(self.charts.axes[7].lines[0].get_drawstyle(), 'steps-post')
        self.report.columns['Actual acceleration j1 [rad/s^2]'] = np.ones(5)
        self.assertEqual(self.draw(focus='Acceleration').lines[0].get_label(), 'Actual')

    @proves('FLT-06')
    def test_pan_and_zoom_stay_inside_the_recording(self):
        self.draw()
        self.charts.selected_time = 10.02
        self.charts.zoom(.5)
        np.testing.assert_allclose(self.charts.window(), (10.01, 10.03))
        self.charts.pan(1)
        np.testing.assert_allclose(self.charts.window(), (10.015, 10.035))  # a quarter of the visible span
        for _ in range(4):
            self.charts.pan(1)
        np.testing.assert_allclose(self.charts.window(), (10.02, 10.04))
        self.charts.zoom(20)
        np.testing.assert_allclose(self.charts.window(), self.charts.extent())

    @proves('FLT-06')
    def test_x_references_keep_the_order_of_time_and_label_repeated_lines(self):
        self.report.columns['Script control line'] = np.array([20., 21., 20., 80., np.nan])
        axis = self.draw(x_reference='Script line')
        np.testing.assert_array_equal(axis.lines[0].get_xdata(), self.report.timestamps)
        formatter = axis.xaxis.get_major_formatter()
        self.assertEqual([formatter(time) for time in self.report.timestamps], ['20', '21', '20', '80', '—'])
        self.assertIn('Script line number', axis.get_xlabel())
        self.assertEqual(self.draw(x_reference='Elapsed time').xaxis.get_major_formatter()(10.02, 0), '0.02')
        self.assertEqual(self.draw().get_xlabel(), 'Recording timestamp [s]')

    @proves('FLT-06')
    def test_angles_in_degrees(self):
        axis = self.draw(degrees=True)
        np.testing.assert_allclose(axis.lines[0].get_ydata(), np.degrees(self.report.series('position', 1)))
        self.assertEqual(axis.yaxis.get_major_formatter()(1.5, 0), '1.5 °')
        axis = self.draw(degrees=True, focus='Current')
        np.testing.assert_allclose(axis.lines[0].get_ydata(), self.report.series('current', 1))

    @proves('FLT-07')
    def test_a_stop_is_shaded_marked_and_named_in_the_state_band(self):
        self.report.columns['Safety mode'] = np.array([1., 1., 3., 3., 3.])
        axis = self.draw(state_band='Safety mode')
        self.assertEqual(len(self.shapes('stop-shade')), 1)
        self.assertAlmostEqual(self.shapes('stop-onset')[0].get_x() + .10, 10.02)
        self.assertEqual([text.get_text() for text in axis.texts], ['Protective Stop', 'Normal', 'Protective stop'])
        self.assertEqual([text.get_text() for text in self.draw().texts], ['Protective Stop'])

    @proves('FLT-07')
    def test_a_stop_is_not_shaded_across_missing_records(self):
        self.report.columns['Safety mode'] = np.full(5, 3.)
        self.draw()
        self.assertEqual(len(self.shapes('stop-shade')), 1)
        self.report.break_before[2] = True
        self.draw()
        self.assertEqual(len(self.shapes('stop-shade')), 2)

    @proves('FLT-05')
    def test_overlaid_joints_have_their_colour_and_targets_are_dashed(self):
        axis = self.draw(compare_joints=[0, 2, 5])
        self.assertEqual([(line.get_color(), line.get_linestyle()) for line in axis.lines[:-1]],
                         [(joint_colors()[joint], style) for joint in (0, 2, 5) for style in ('-', '--')])
        self.assertEqual(self.legend(), ['Base', 'Elbow', 'Wrist 3', 'Solid: actual · dashed: target'])
        axis = self.draw(focus='Torque', compare_joints=[0, 2], series='Target')
        for line, joint in zip(axis.lines, (0, 2)):
            np.testing.assert_array_equal(line.get_ydata(), np.arange(5.) + joint * 10)

    @proves('FLT-05')
    def test_separate_charts_on_shared_or_own_scales(self):
        self.report.break_before[2] = True
        options = dict(focus='Torque', compare_joints=[0, 2, 5], series='Target', separate_joints=True)
        self.draw(**options, shared_scale=True)
        self.assertEqual([axis.get_title(loc='left') for axis in self.charts.axes],
                         [f'Torque · {name} · Target' for name in ('Base', 'Elbow', 'Wrist 3')])
        self.assertEqual(len({axis.get_ylim() for axis in self.charts.axes}), 1)
        self.assertTrue(all(np.isnan(axis.lines[0].get_ydata()[2]) for axis in self.charts.axes))
        self.draw(**options)
        self.assertEqual(len({axis.get_ylim() for axis in self.charts.axes}), 3)

    @proves('FLT-04', 'FLT-05')
    def test_nothing_recorded_and_nothing_chosen_are_said(self):
        axis = self.draw(focus='Torque', compare_joints=range(6), series='Actual')
        self.assertEqual(len(axis.lines), 1)  # only the playhead
        self.assertIn('No recorded measurements', axis.texts[0].get_text())
        self.assertEqual(self.draw(compare_joints=[], separate_joints=True).texts[0].get_text(), 'No joints selected')

    @proves('FLT-04')
    def test_a_recorded_current_window_is_drawn(self):
        self.draw(focus='Current')
        self.assertEqual(self.legend(), ['Actual Current'])
        self.report.columns['Current upper j1 [A]'] = np.full(5, 8.)
        self.draw(focus='Current')
        self.assertEqual(self.legend(), ['Actual Current', 'Current window +'])
