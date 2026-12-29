"""The 3D view and its controls in a real window, with a synthetic pose."""
from dataclasses import replace
import math
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

from armchair.application.mountings import LIVE
from armchair.application.view_options import OVERLAYS
from armchair.desktop.viewer import robot_view
from armchair.desktop.viewer.mounting_controls import MountingControls
from armchair.desktop.viewer.options_panel import OptionsPanel
from armchair.desktop.viewer.robot_view import RobotView
from armchair.domain.installation import InstallationData
from armchair.domain.robots import forward_kinematics, mounting_matrix, pose_matrix
from tests.rebuild.fakes import needs_window, open_shell
from tests.rebuild.mock_robot import sample
from tests.spec import proves

SAVED = InstallationData(tcp=(0., 0., .2, 0., 0., 0.), payload_mass=2., payload_cog=(0., 0., .1),
                         mounting=(math.radians(270), math.radians(45)))
RECORDING = 'recording:/somewhere.zip'


@needs_window
class ViewerCase(unittest.TestCase):
    def setUp(self):
        self.shell = self.enterContext(open_shell())
        self.services, self.options = self.shell.services, self.shell.services.view
        self.pose = sample(40)
        self.view = self.open_view()

    def open_view(self, key=LIVE, model='UR10e'):
        window = tk.Toplevel(self.shell.root)
        window.geometry('1000x560')
        view = RobotView(window, self.services, model, mounting_key=key)
        view.pack(fill='both', expand=True)
        self.shell.root.update()
        view.update_robot(self.pose, SAVED)
        return view

    def moved(self, tick):
        self.pose = sample(tick)
        self.view.update_robot(self.pose, SAVED)

    @staticmethod
    def drawn_base(view):
        """The robot-base transform the view draws with."""
        with patch.object(robot_view, 'forward_kinematics', wraps=forward_kinematics) as kinematics:
            view.redraw()
        return kinematics.call_args.args[2]

    @staticmethod
    def texts(view):
        return [view.itemcget(item, 'text') for item in view.find_withtag('scene') if view.type(item) == 'text']


@needs_window
class CameraTests(ViewerCase):
    def drag(self, button, start, end):
        self.view.event_generate(f'<ButtonPress-{button}>', x=start[0], y=start[1])
        self.view.event_generate(f'<B{button}-Motion>', x=end[0], y=end[1])
        self.view.event_generate(f'<ButtonRelease-{button}>', x=end[0], y=end[1])

    @proves('VIEW-04')
    def test_the_mouse_turns_pans_and_zooms_live_and_recorded_views(self):
        for key in (LIVE, RECORDING):
            self.view = self.open_view(key)
            camera = self.view.camera
            self.drag(1, (200, 200), (225, 210))
            self.assertAlmostEqual(camera.yaw, -1.)
            self.assertAlmostEqual(camera.elevation, .53)
            np.testing.assert_array_equal(camera.pan_offset, np.zeros(3))
            target = [camera.anchor]
            before = camera.project(target)[0]
            self.drag(3, (300, 200), (390, 245))
            np.testing.assert_allclose(camera.project(target)[0] - before, [[90, 45]], atol=1e-8)
            self.view.event_generate('<MouseWheel>', delta=120)
            self.assertAlmostEqual(camera.zoom, 1.35 * 1.1)
            self.view.event_generate('<Motion>', x=10, y=10)  # no button: nothing moves
            self.assertAlmostEqual(camera.yaw, -1.)

    @proves('VIEW-04', 'VIEW-05')
    def test_the_target_stays_put_and_reset_recentres_without_a_new_reference(self):
        self.options.update(frame='Live TCP')
        reference = self.view.tcp_reference
        self.assertEqual(reference, self.pose.tcp_pose)
        anchor = self.view.camera.anchor.copy()
        self.moved(90)
        np.testing.assert_array_equal(self.view.camera.anchor, anchor)
        self.drag(3, (100, 100), (400, 250))
        self.view.reset_camera()
        self.assertEqual((self.view.camera.yaw, self.view.camera.elevation, self.view.camera.zoom), (-.8, .45, 1.35))
        np.testing.assert_array_equal(self.view.camera.pan_offset, np.zeros(3))
        self.assertFalse(np.allclose(self.view.camera.anchor, anchor))  # fitted to the pose of now
        self.assertEqual(self.view.tcp_reference, reference)


@needs_window
class OptionTests(ViewerCase):
    @proves('VIEW-05')
    def test_alignments_and_the_locked_tcp(self):
        np.testing.assert_allclose(self.drawn_base(self.view), mounting_matrix(*SAVED.mounting))
        self.options.update(frame='Robot base')
        np.testing.assert_allclose(self.drawn_base(self.view), np.eye(4))
        self.options.update(frame='Live TCP')
        first = self.drawn_base(self.view)
        np.testing.assert_allclose(first @ pose_matrix(self.pose.tcp_pose), np.eye(4), atol=1e-12)
        self.moved(90)
        np.testing.assert_array_equal(self.drawn_base(self.view), first)  # fixed while the robot moves
        self.options.update(frame='Live TCP')  # chosen again: a new reference
        np.testing.assert_allclose(self.drawn_base(self.view) @ pose_matrix(self.pose.tcp_pose), np.eye(4), atol=1e-12)

    @proves('VIEW-06')
    def test_overlays_change_the_display_only_and_last(self):
        panel = OptionsPanel(self.shell.root, self.services)
        self.assertEqual({name for name, shown in panel.overlays.items() if shown.get()}, {'grid'})
        plain = len(self.view.find_withtag('scene'))
        for name in OVERLAYS:
            panel.overlays[name].set(True)
            panel._overlay_toggled()
        self.assertGreater(len(self.view.find_withtag('scene')), plain)
        texts = ' '.join(self.texts(self.view))
        for expected in ('Live TCP', 'Installation TCP', 'CoG · 2 kg', 'UR10e · e-Series', 'Left-drag to rotate'):
            self.assertIn(expected, texts)
        self.assertEqual((self.view.sample, self.view.installation), (self.pose, SAVED))
        later = self.open_view()  # a view opened later in the session starts with the same choice
        self.assertIn('  Live TCP', self.texts(later))
        panel.destroy()
        self.options.update(overlays=set())
        self.assertEqual([self.view.type(item) for item in self.view.find_withtag('scene')], [])

    @proves('VIEW-07')
    def test_the_tool_preview_is_labelled_and_robot_data_is_untouched(self):
        panel = OptionsPanel(self.shell.root, self.services)
        self.addCleanup(panel.destroy)
        bare = self.view.rendered_triangles
        self.assertFalse(self.view.find_withtag('preview'))
        self.assertTrue(panel.opening.instate(['disabled']))
        panel.tool.set('Parallel gripper')
        panel.tool.event_generate('<<ComboboxSelected>>')
        self.assertGreater(self.view.rendered_triangles, bare)
        self.assertEqual(self.view.itemcget('preview', 'text'), 'Visual preview · Parallel gripper\nInstallation TCP')
        self.assertFalse(panel.opening.instate(['disabled']))
        panel.opening.set(1.)
        self.assertEqual(self.options.gripper_opening, 1.)
        self.view.update_robot(self.pose, replace(SAVED, tcp=None))
        self.assertIn('Installation TCP unavailable · using tool preset', self.view.itemcget('preview', 'text'))
        self.assertEqual(self.view.sample.telemetry['payload'], 2.5)
        self.assertEqual(self.view.installation.payload_mass, 2.)


@needs_window
class MountingTests(ViewerCase):
    def setUp(self):
        super().setUp()
        self.controls = MountingControls(self.shell.root, self.services)
        self.addCleanup(self.controls.destroy)
        self.controls.show(LIVE, SAVED)

    def shown(self):
        return [variable.get() for variable in self.controls.angles]

    @proves('VIEW-08')
    def test_steps_turn_every_view_of_that_robot_only(self):
        second, recorded = self.open_view(model='UR5e'), self.open_view(RECORDING)
        self.assertEqual((self.shown(), self.controls.state_text.get()), (['270', '45'], 'Saved installation'))
        self.controls.step(0, 45)
        self.controls.step(0, 45)
        self.controls.step(1, -45)
        self.controls.step(1, -45)
        self.assertEqual(self.shown(), ['0', '315'])
        for view in (self.view, second):
            np.testing.assert_allclose(self.drawn_base(view), mounting_matrix(0, math.radians(315)), atol=1e-9)
            self.assertIn('Mounting adjusted · base 0°, tilt 315°', self.texts(view))
        np.testing.assert_allclose(self.drawn_base(recorded), mounting_matrix(*SAVED.mounting))
        self.assertFalse(recorded.find_withtag('mounting'))
        self.assertEqual(self.view.installation, SAVED)
        self.controls.reset.invoke()
        np.testing.assert_allclose(self.drawn_base(self.view), mounting_matrix(*SAVED.mounting))
        self.assertFalse(self.view.find_withtag('mounting'))
        self.assertTrue(self.controls.reset.instate(['disabled']))

    @proves('VIEW-08')
    def test_a_typed_angle_applies_and_other_text_is_put_back(self):
        self.controls.angles[1].set('22.5')
        self.controls.apply()
        np.testing.assert_allclose(self.drawn_base(self.view), mounting_matrix(math.radians(270), math.radians(22.5)))
        for text in ('sideways', 'nan', ''):
            self.controls.angles[0].set(text)
            self.controls.apply()
            self.assertEqual(self.shown(), ['270', '22.5'])

    def test_a_half_typed_angle_survives_a_refresh_and_a_visit_is_not_an_adjustment(self):
        self.controls.angles[0].set('18')
        self.controls.show(LIVE, SAVED)
        self.assertEqual(self.shown(), ['18', '45'])
        self.controls.show(LIVE, None)
        self.assertEqual(self.shown(), ['0', '0'])
        self.assertIn('upright', self.controls.state_text.get())
        self.controls.show(LIVE, replace(SAVED, mounting=(.4, 1.2)))  # not a round number of degrees
        self.controls.apply()
        self.assertIsNone(self.services.mountings.get(LIVE))


@needs_window
class HiddenViewTests(ViewerCase):
    @proves('NFR-08')
    def test_a_hidden_view_draws_nothing_and_catches_up_when_shown(self):
        window = self.view.winfo_toplevel()
        window.withdraw()
        self.shell.root.update()
        with patch.object(robot_view, 'forward_kinematics', wraps=forward_kinematics) as kinematics:
            for tick in range(50, 60):
                self.moved(tick)
            self.options.update(overlays={'info'})
            kinematics.assert_not_called()
            window.deiconify()
            self.shell.root.update()
            self.assertTrue(kinematics.called)
        self.assertEqual(kinematics.call_args.args[1], self.pose.joints)
        self.assertTrue(self.view.find_withtag('info'))

    @proves('NFR-08')
    def test_a_view_on_a_hidden_page_catches_up_too(self):
        self.view.pack_forget()
        self.shell.root.update()
        self.moved(60)
        self.assertTrue(self.view._stale)
        self.view.pack(fill='both', expand=True)
        self.shell.root.update()
        self.assertFalse(self.view._stale)
