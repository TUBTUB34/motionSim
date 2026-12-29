import math
import unittest

import numpy as np

from armchair.adapters.meshes import FOLDER, load_robot_mesh
from armchair.desktop.viewer.camera import Camera
from armchair.desktop.viewer.rasterizer import rasterize
from armchair.desktop.viewer.shading import Shader
from armchair.domain.model_catalog import ROBOT_SIZES, model_summary
from armchair.domain.robots import (MODELS, VIEW_FRAMES, forward_kinematics, identify_models, mounting_from_gravity,
                                    mounting_matrix, pose_matrix, view_base_transform)
from armchair.domain.tooling import TOOLS, tool_parts, tool_placement, tool_tcp
from tests.spec import proves

POSE = (.1, -1.2, .3, -.7, .5, .9)


def camera(**aim):
    view = Camera()
    view.aim(**{'width': 800, 'height': 600, 'reach': 2., 'target_height': 0., **aim})
    return view


class KinematicsTests(unittest.TestCase):
    def test_ur15_zero_pose_is_the_sum_of_its_dh_lengths(self):
        frames = forward_kinematics('UR15', [0] * 6)
        self.assertEqual(len(frames), 7)
        np.testing.assert_allclose(frames[-1][:3, 3], [-1.1639, -.3258, .0825], atol=1e-10)

    def test_a_mounting_moves_the_whole_arm(self):
        mounting = mounting_matrix(.3, math.pi)
        np.testing.assert_allclose(mounting[:3, :3] @ [0, 0, 1], [0, 0, -1], atol=1e-12)
        for upright, mounted in zip(forward_kinematics('UR15', POSE), forward_kinematics('UR15', POSE, mounting)):
            np.testing.assert_allclose(mounted, mounting @ upright)

    @proves('CON-04')
    def test_live_geometry_identifies_each_size_despite_calibration(self):
        joints, offset = (.7, -1.2, 1.4, -.9, 1.1, .3), (.01, -.02, .15, 0, .4, 0)
        for model in MODELS:
            tcp = forward_kinematics(model, joints)[-1] @ pose_matrix(offset)
            matches = identify_models(joints, (*(tcp[:3, 3] + [.003, -.002, .001]), 0, 0, 0), offset)
            self.assertIn(model, matches)
            self.assertEqual({MODELS[match] for match in matches}, {MODELS[model]})
        self.assertEqual(identify_models(joints, (.3, .2, .1, 0, 0, 0), offset), ())

    def test_mounting_and_gravity_agree_with_polyscope(self):
        # set_gravity() values PolyScope wrote into real programs for these mountings.
        for base, tilt, gravity in ((0, 0, (0, 0, 9.82)), (270, 45, (-6.9437886, 0, 6.9437886)),
                                    (180, 45, (0, 6.9437886, 6.9437886))):
            up = mounting_matrix(math.radians(base), math.radians(tilt))[:3, :3].T @ [0, 0, 1]
            np.testing.assert_allclose(up, np.array(gravity) / np.linalg.norm(gravity), atol=1e-9)
            if tilt:
                np.testing.assert_allclose(mounting_from_gravity(gravity), np.radians([base, tilt]), atol=1e-7)
        self.assertEqual(mounting_from_gravity((0, 0, 9.82), base_angle=1.), (1., 0.))  # upright says nothing on base
        self.assertIsNone(mounting_from_gravity((0, 0, 0)))

    @proves('VIEW-05')
    def test_each_alignment_puts_its_own_frame_at_the_origin(self):
        mounting, tcp = mounting_matrix(math.pi, math.pi / 4), (.3, -.2, .7, .4, -.5, 1.2)
        world, base, live = (view_base_transform(frame, mounting, tcp) for frame in VIEW_FRAMES)
        np.testing.assert_allclose(world, mounting)
        np.testing.assert_allclose(base, np.eye(4))
        np.testing.assert_allclose(live @ pose_matrix(tcp), np.eye(4), atol=1e-12)
        with self.assertRaises(ValueError):
            view_base_transform('invalid', mounting, tcp)


class ModelTests(unittest.TestCase):
    @proves('VIEW-02')
    def test_every_model_has_bundled_meshes_and_kinematics(self):
        self.assertEqual(len(MODELS), 14)
        for model in MODELS:
            links = load_robot_mesh(model)
            self.assertEqual(len(links), 7)
            for vertices, normals, colors, shading in links:
                self.assertEqual((vertices.shape, colors.shape), ((len(normals), 3, 3), normals.shape))
                self.assertGreater(len(vertices), 50)
                self.assertTrue(np.isfinite(vertices).all() and np.isfinite(shading).all())
                np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1., atol=1e-5)
                self.assertFalse(vertices.flags.writeable)
        with self.assertRaises(ValueError):
            load_robot_mesh('../unknown')

    @proves('VIEW-02')
    def test_meshes_follow_the_joint_frames_in_any_pose(self):
        # The makers' joint origins against our own kinematics: the meshes stay in place as each joint turns.
        mounting = pose_matrix((.2, -.4, .3, .7, -.2, .5))
        for model in MODELS:
            with np.load(FOLDER / f"{model.lower().replace(' ', '')}.npz", allow_pickle=False) as data:
                origins, to_link = data['source_joint_origins'], data['dh_from_source_link']
            for joints in (np.zeros(6), [.4, -1.2, 1.4, -.8, .6, 2.1], [-2, .8, -.7, 1.8, -.9, -.4]):
                frames, source = forward_kinematics(model, joints, mounting), mounting
                for index, angle in enumerate(joints):
                    source = source @ origins[index] @ pose_matrix((0, 0, 0, 0, 0, angle))
                    np.testing.assert_allclose(frames[index + 1] @ to_link[index + 1], source, atol=2e-7, err_msg=model)

    @proves('VIEW-03')
    def test_the_catalogue_marks_sizes_without_geometry(self):
        self.assertEqual(len(ROBOT_SIZES), 22)
        self.assertTrue(set(MODELS) < set(ROBOT_SIZES))
        for name, size in ROBOT_SIZES.items():
            self.assertGreater(size.reach_mm, 0)
            self.assertIn('kg', size.payload)
            self.assertEqual('reference only' in size.note, name not in MODELS, name)
        for name, reach in {'UR8 Long': 1750, 'UR18': 950, 'UR12e': 1300, 'UR3e': 500, 'UR3e-540': 540}.items():
            self.assertEqual(ROBOT_SIZES[name].reach_mm, reach)
        self.assertIn('850 mm reach', model_summary('UR7e'))


class ToolTests(unittest.TestCase):
    """Tools are drawn at the flange or at a chosen TCP; robot data is only read."""

    @proves('VIEW-07')
    def test_the_working_point_meets_the_chosen_tcp(self):
        flange = pose_matrix((.2, -.3, .6, .4, .7, -.2))
        offset = (.12, -.08, .25, .3, -.5, 1.2)
        live = pose_matrix((.8, -.1, .4, .1, .9, -.6))
        for tool in TOOLS[1:]:
            mount, target, source = tool_placement(tool, flange, 'Installation TCP', offset, live)
            self.assertEqual(source, 'Installation TCP')
            np.testing.assert_allclose(target, flange @ pose_matrix(offset), atol=1e-12)
            np.testing.assert_allclose(mount @ tool_tcp(tool), target, atol=1e-12)
            # The controller's TCP axes may be flipped: only its position is followed, never its direction.
            mount, target, _source = tool_placement(tool, flange, 'Live TCP', offset, live)
            np.testing.assert_allclose(mount[:3, :3], flange[:3, :3], atol=1e-12)
            np.testing.assert_allclose((mount @ tool_tcp(tool))[:3, 3], live[:3, 3], atol=1e-12)

    @proves('VIEW-07')
    def test_an_unavailable_tcp_uses_the_preset_and_says_so(self):
        flange = pose_matrix((.1, .2, .3, .4, .5, .6))
        for source in ('Installation TCP', 'Live TCP'):
            mount, target, label = tool_placement('Suction cup', flange, source)
            np.testing.assert_allclose(mount, flange)
            np.testing.assert_allclose(target, flange @ tool_tcp('Suction cup'))
            self.assertEqual(label, f'{source} unavailable · using tool preset')

    @proves('VIEW-07')
    def test_grippers_open_symmetrically_within_their_travel(self):
        for tool, jaw, closed, opened in (('Parallel gripper', (.02, .025, .07), .01, .05),
                                          ('Flange-down gripper', (.55, .016, .025), .085, .14),
                                          ('Wide frame gripper', (.68, .016, .05), .055, .16)):
            axis = 0 if tool == 'Parallel gripper' else 1
            for opening, gap in ((0, closed), (1, opened), (-1, closed), (2, opened)):
                jaws = [part[1][axis] for part in tool_parts(tool, opening) if part[0] == 'box' and part[2] == jaw]
                np.testing.assert_allclose(sorted(jaws), [-gap, gap], err_msg=tool)

    @proves('VIEW-07')
    def test_the_drawn_suction_face_lies_on_the_live_tcp(self):
        flange, live = pose_matrix((.2, -.3, .6, .4, .7, -.2)), pose_matrix((.8, -.1, .4, .1, .9, -.6))
        mount, _target, _source = tool_placement('Suction cup', flange, 'Live TCP', live_tcp=live)
        shader = Shader(camera())
        drawn = []
        shader.faces = lambda vertices, normals, color, shading=None: drawn.append((vertices, normals))
        shader.tool('Suction cup', .5, mount)
        contact, normals = drawn[-1]  # the end caps of the last cylinder: the cup's contact face
        np.testing.assert_allclose(contact[-1].mean(axis=0), live[:3, 3], atol=1e-12)
        np.testing.assert_allclose(normals[-1], flange[:3, 2], atol=1e-12)

    def test_every_tool_moves_rigidly_with_its_mount(self):
        transform = pose_matrix((.3, -.4, .8, .5, -.7, .2))
        for tool in TOOLS:
            drawn = []
            for mount in (np.eye(4), transform):
                shader = Shader(camera())
                faces = []
                shader.faces = lambda vertices, normals, color, shading=None: faces.append((vertices, normals))
                shader.tool(tool, .5, mount)
                drawn.append(faces)
            self.assertEqual(bool(drawn[0]), tool != 'None')
            for (local, local_normals), (moved, normals) in zip(*drawn):
                if len(local) <= 2:  # flat faces and caps; the seam of a round side depends on its direction
                    np.testing.assert_allclose(moved.mean(axis=1), local.mean(axis=1) @ transform[:3, :3].T
                                               + transform[:3, 3], atol=1e-9)
                    np.testing.assert_allclose(normals, local_normals @ transform[:3, :3].T, atol=1e-9)


class CameraTests(unittest.TestCase):
    @proves('VIEW-04')
    def test_panning_moves_the_target_with_the_pointer_at_any_zoom(self):
        for zoom in (1., 1.8):
            view = camera()
            view.zoom_by(zoom)
            view.aim(800, 600, 2., 0.)
            view.fit(np.array([[-.5, -.5, 0.], [.5, .5, 1.]]), 2.)
            before = view.project([view.anchor])[0]
            view.pan(90, 45)
            view.aim(800, 600, 2., 0.)
            np.testing.assert_allclose(view.project([view.anchor])[0] - before, [[90, 45]], atol=1e-8)

    @proves('VIEW-04')
    def test_orbit_and_zoom_stay_within_limits_and_reset(self):
        view = camera()
        view.orbit(25, 10)
        self.assertAlmostEqual(view.yaw, -1.)
        self.assertAlmostEqual(view.elevation, .53)
        for _ in range(50):
            view.orbit(0, 100)
            view.zoom_by(2.)
        self.assertEqual((view.elevation, view.zoom), (1.45, 3.))
        view.reset()
        self.assertEqual((view.yaw, view.elevation, view.zoom, view.anchor), (-.8, .45, 1.35, None))

    def test_fitting_keeps_every_model_on_screen(self):
        for model in MODELS:
            reach = sum(map(abs, MODELS[model]))
            view = camera(reach=reach)
            frames = forward_kinematics(model, POSE)
            vertices = np.concatenate([link[0].reshape(-1, 3) @ frame[:3, :3].T + frame[:3, 3]
                                       for frame, link in zip(frames, load_robot_mesh(model))])
            view.fit(vertices, reach)
            xy, depth = view.project(vertices)
            self.assertTrue((depth > 0).all() and (xy > 0).all() and (xy < [800, 600]).all(), model)


class RasterizerTests(unittest.TestCase):
    TRIANGLE = [[0., 0.], [8., 0.], [0., 8.]]

    def test_the_nearer_surface_wins_per_pixel_in_any_order(self):
        points = np.array([self.TRIANGLE] * 2)
        depths = np.array([[1., 8., 8.], [2., 2., 2.]])
        colors = np.array([[[255., 0., 0.]] * 3, [[0., 0., 255.]] * 3])
        pixels = rasterize(points, depths, colors, 9, 9)
        self.assertEqual(pixels[1, 1].tolist(), [255, 0, 0, 255])
        self.assertEqual(pixels[3, 3].tolist(), [0, 0, 255, 255])
        self.assertEqual(pixels[8, 8, 3], 0)
        np.testing.assert_array_equal(
            pixels, rasterize(points[::-1].copy(), depths[::-1].copy(), colors[::-1].copy(), 9, 9))

    def test_colours_blend_and_unusable_triangles_are_skipped(self):
        pixels = rasterize(np.array([self.TRIANGLE]), np.ones((1, 3)), 255 * np.eye(3)[None], 9, 9)
        self.assertTrue((pixels[2, 2, :3] > 0).all())
        self.assertGreater(pixels[0, 0, 0], pixels[2, 2, 0])
        points = np.array([[[-10., -10.], [-8., -10.], [-9., -8.]], [[1., 1.]] * 3, [[0., 0.], [4., 0.], [0., 4.]]])
        behind = np.array([[1., 1., 1.], [1., 1., 1.], [-1., 1., 1.]])
        self.assertFalse(rasterize(points, behind, np.full((3, 3, 3), 255.), 5, 5).any())
