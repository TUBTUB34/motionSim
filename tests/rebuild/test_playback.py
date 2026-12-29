import math
from pathlib import Path
import unittest

import numpy as np

from armchair.application.playback import Playback
from armchair.domain.playback import interpolate_rotation, sample_at, script_line_at
from armchair.domain.recording import FlightReport
from armchair.domain.robots import forward_kinematics, pose_matrix
from tests.rebuild.recordings import flight
from tests.spec import proves


def moving(times=(0., .1, .2), joints=(0, .1, .2)):
    """All joints move alike, and the TCP stands still at the base."""
    times = np.array(times)
    columns = {f'Actual position j{joint} [rad]': np.array(joints, dtype=float) for joint in range(6)}
    for axis in ('x', 'y', 'z', 'rx', 'ry', 'rz'):
        columns[f"Actual TCP pose {axis} [{'m' if len(axis) == 1 else 'rad'}]"] = np.zeros(len(times))
    return FlightReport(Path('fixture.csv'), 'fixture', {}, times + 100, times, columns, model='UR10e')


@proves('FLT-08')
class InterpolationTests(unittest.TestCase):
    def test_joints_cross_the_angular_boundary_and_keep_their_winding(self):
        self.assertAlmostEqual(sample_at(moving(joints=np.radians([179, -179, -178])), .05).joints[0], math.pi)
        self.assertAlmostEqual(sample_at(moving(joints=[7., 8., 9.]), .05).joints[0], 7.5)

    def test_tcp_rotation_takes_the_shortest_arc(self):
        half = interpolate_rotation([0, 0, math.radians(179)], [0, 0, math.radians(-179)], .5)
        np.testing.assert_allclose(pose_matrix([0, 0, 0, *half])[:3, :3], np.diag([-1., -1., 1.]), atol=1e-10)
        turned = interpolate_rotation([math.pi, 0, 0], [0, math.pi, 0], .5)
        self.assertAlmostEqual(float(np.linalg.norm(turned)), math.pi)

    def test_tcp_position_is_interpolated_and_exact_samples_stay_exact(self):
        report = moving()
        report.columns['Actual TCP pose x [m]'] = np.array([.5, 1.5, 2.5])
        report.columns['Actual TCP pose rz [rad]'] = np.array([3., -3., -2.])
        sample = sample_at(report, .025)
        self.assertAlmostEqual(sample.tcp_pose[0], .75)
        self.assertAlmostEqual(sample.timestamp, 100.025)
        self.assertEqual(sample_at(report, .1).tcp_pose[-1], -3.)

    def test_nothing_is_interpolated_across_a_gap(self):
        report = moving(times=(0., .1, .2, 2., 2.1), joints=[0, 1, 2, 3, 4])
        self.assertIsNone(sample_at(report, 1.))
        report.columns['Actual position j1 [rad]'][1] = np.nan
        self.assertIsNone(sample_at(report, .05))
        self.assertIsNotNone(sample_at(report, 0.))
        report = moving()
        report.break_before = np.array([False, True, False])
        self.assertIsNone(sample_at(report, .05))
        self.assertIsNotNone(sample_at(report, .15))

    def test_a_missing_tcp_is_labelled_derived_and_an_unknown_model_shows_nothing(self):
        report = moving(joints=[0., math.pi, math.pi])
        del report.columns['Actual TCP pose x [m]']
        for elapsed in (0., .05, .1):
            sample = sample_at(report, elapsed)
            self.assertIn('Derived', sample.tcp_source)
            np.testing.assert_allclose(pose_matrix(sample.tcp_pose),
                                       forward_kinematics('UR10e', sample.joints)[-1], atol=1e-12)
        report.model = None
        self.assertIsNone(sample_at(report, .05))

    def test_the_script_line_is_the_nearest_recorded_one(self):
        report = flight()
        report.columns['Script control line'] = np.array([20., 21., 20., 80., np.nan])
        self.assertEqual([script_line_at(report, time) for time in (0., .012, .02, .029, .04, -1.)],
                         [20, 21, 20, 80, None, None])
        report.break_before[2] = True
        self.assertIsNone(script_line_at(report, .015))
        report.columns['Script control line'][0] = 0
        self.assertIsNone(script_line_at(report, 0.))


class PlayheadTests(unittest.TestCase):
    def setUp(self):
        self.now = 50.
        self.playback = Playback(clock=lambda: self.now)
        self.playback.load(moving())

    def wait(self, seconds):
        self.now += seconds
        self.playback.tick()
        return self.playback.elapsed

    @proves('FLT-08')
    def test_speed_pause_end_and_restart(self):
        self.playback.set_speed(2)
        self.playback.play()
        self.assertAlmostEqual(self.wait(.05), .1)
        self.playback.pause()
        self.assertAlmostEqual(self.wait(.05), .1)
        self.playback.toggle()
        self.assertEqual(self.wait(.5), .2)
        self.assertFalse(self.playback.playing)
        self.playback.play()  # at the end: from the start again
        self.assertEqual(self.playback.elapsed, 0.)
        self.playback.seek(.1)
        self.playback.restart()
        self.assertEqual((self.playback.elapsed, self.playback.playing), (0., False))
        self.playback.seek(-2)
        self.assertEqual(self.playback.elapsed, 0.)

    @proves('FLT-02', 'FLT-10')
    def test_every_view_follows_one_playhead_that_a_new_recording_resets(self):
        seen = {'simulator': [], 'flights': []}
        for name, moves in seen.items():
            self.playback.moved.connect(lambda moves=moves: moves.append(self.playback.elapsed))
        self.playback.seek(.15)
        self.playback.set_speed(4)
        self.playback.play()
        self.assertEqual(seen['simulator'], seen['flights'])
        self.assertEqual(seen['flights'][-1], .15)
        self.playback.load(flight('second.csv', offset=.5))
        self.assertEqual((self.playback.elapsed, self.playback.playing, self.playback.timeline.speed), (0., False, 1.))
        self.assertAlmostEqual(self.playback.sample().joints[0], .5)

    def test_a_single_sample_and_bad_clock_values(self):
        self.playback.load(moving(times=(0.,), joints=[0.]))
        self.playback.play()
        self.assertFalse(self.playback.playing)
        self.assertIsNotNone(self.playback.sample())
        self.playback.load(moving())
        with self.assertRaises(ValueError):
            self.playback.seek(math.nan)
        for step in (-1, math.nan, math.inf):
            with self.subTest(step), self.assertRaises(ValueError):
                self.playback.timeline.tick(step)
