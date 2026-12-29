"""Old and new live monitor, viewer and recording rules on the same data. Deleted together with motionstudio."""
from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from armchair.adapters.meshes import load_robot_mesh
from armchair.adapters.recording_file import RecordingFile
from armchair.adapters.recordings import load_recording
from armchair.application.capture import LiveCapture
from armchair.application.view_options import OVERLAYS
from armchair.desktop.viewer.camera import Camera
from armchair.desktop.viewer.shading import Shader
from armchair.domain import live_channels, live_signals, model_catalog, playback, telemetry, tooling
from armchair.domain.installation import decode_installation
from armchair.domain.recording import TELEMETRY_MEMBER
from armchair.domain.robots import MODELS, forward_kinematics, mounting_matrix, pose_matrix, view_base_transform
from motionstudio.app import model_catalog as old_catalog
from motionstudio.core import (installation as old_installation, kinematics as old_kinematics, playback as old_playback,
                               telemetry as old_telemetry)
from motionstudio.flight.charts import script_line_at as old_script_line_at
from motionstudio.flight.data import load_flight
from motionstudio.live import recorder as old_recorder, view as old_live
from motionstudio.viewer.robot_view import RobotView
from tests.rebuild.fakes import DirectJob
from tests.rebuild.mock_robot import FIELDS, sample
from tests.rebuild.recordings import SUPPLIED

ROOT = Path(__file__).resolve().parents[2]


class OldView(RobotView):
    """The old 3D view up to its shaded triangles, without a window."""
    tool, tool_tcp_source, gripper_opening = 'None', 'Tool preset', .5
    yaw, elevation, zoom = -.8, .45, 1.35
    camera_anchor = camera_distance = trail = ghost_joints = installation = tcp_view_reference = None
    stream_state = ''

    def __init__(self, model, sample, installation, **options):
        self.model, self.sample, self.installation = model, sample, installation
        self.robot_links = load_robot_mesh(model)
        self.visibility = dict.fromkeys(OVERLAYS, False)
        self.pan_offset = np.zeros(3)
        vars(self).update(options)
        with patch('motionstudio.viewer.robot_view.mounting_override', return_value=None):
            self.redraw()

    def winfo_width(self):
        return 900

    def winfo_height(self):
        return 640

    def delete(self, *_args, **_options):
        pass

    draw_backdrop = frame_axes = draw_mesh = delete


class ViewerParityTests(unittest.TestCase):
    def test_shaded_triangles_are_identical(self):
        installation = decode_installation((ROOT / 'samples' / 'default.installation').read_bytes())
        pose = sample(40)
        for model, frame, tool, source in (
                *((model, 'World (mounting)', 'None', 'Tool preset') for model in MODELS),
                *(('UR10e', 'Robot base', tool, 'Installation TCP') for tool in tooling.TOOLS),
                *(('UR20', 'Live TCP', tool, 'Live TCP') for tool in tooling.TOOLS)):
            with self.subTest(model=model, frame=frame, tool=tool):
                old = OldView(model, pose, installation, view_frame=frame, tool=tool, tool_tcp_source=source,
                              tcp_view_reference=pose.tcp_pose)
                camera, reach = Camera(), sum(map(abs, MODELS[model]))
                camera.aim(900, 640, reach, 0.)
                base = view_base_transform(frame, mounting_matrix(*installation.mounting), pose.tcp_pose)
                frames, links = forward_kinematics(model, pose.joints, base), load_robot_mesh(model)
                camera.fit(np.concatenate([link[0].reshape(-1, 3) @ joint[:3, :3].T + joint[:3, 3]
                                           for joint, link in zip(frames, links)]), reach)
                shader = Shader(camera)
                shader.robot(frames, links)
                if tool != 'None':
                    mount, _tcp, _label = tooling.tool_placement(tool, frames[-1], source, installation.tcp,
                                                                 base @ pose_matrix(pose.tcp_pose))
                    shader.cylinder(frames[-1][:3, 3], mount[:3, 3], min(.075, reach * .045) * .3, '#667988')
                    shader.tool(tool, .5, mount)
                self.assertEqual(len(shader.batches), len(old.faces))
                for new_batch, old_batch in zip(shader.batches, old.faces):
                    for new, before in zip(new_batch, old_batch):
                        np.testing.assert_allclose(new, before, rtol=1e-9, atol=1e-9)

    def test_catalogue_kinematics_and_installation_are_identical(self):
        self.assertEqual({name: asdict(size) for name, size in model_catalog.ROBOT_SIZES.items()},
                         {name: asdict(size) for name, size in old_catalog.ROBOT_SIZES.items()})
        self.assertEqual(MODELS, old_kinematics.MODELS)
        for model in MODELS:
            self.assertEqual(model_catalog.model_summary(model), old_catalog.model_summary(model))
        raw = (ROOT / 'samples' / 'default.installation').read_bytes()
        self.assertEqual(asdict(decode_installation(raw)), asdict(old_installation.decode_installation(raw)))


class LiveParityTests(unittest.TestCase):
    def test_every_reading_has_the_same_text(self):
        self.assertEqual([asdict(field) for field in FIELDS],
                         [asdict(field) for field in old_telemetry.BASE_FIELDS + old_telemetry.STATUS_FIELDS])
        for number in (None, 0, 1, 3, 7, 99, 253):
            for field in FIELDS:
                count = int(field.kind[6]) if field.kind.startswith('VECTOR') else 1
                real = field.kind == 'DOUBLE' or field.kind[-1] == 'D'
                value = float(number) if real and number is not None else number
                value = (value,) * count if count > 1 and value is not None else value
                others = {'analog_io_types': 5, 'tool_analog_input_types': 1}
                self.assertEqual(telemetry.format_value(field, value, others),
                                 old_telemetry.format_value(field, value, others), field.name)

    def test_derived_series_of_real_recordings_are_identical(self):
        self.assertTrue(SUPPLIED)
        self.assertEqual((live_channels.CHANNELS, live_signals.SIGNALS), (old_recorder.CHANNELS, old_live.SIGNALS))
        for path in SUPPLIED:
            report = load_recording(path)
            speed = np.column_stack([report.columns[name] for name in live_signals.TCP_VELOCITY])
            for metric in live_signals.TCP_SIGNALS:
                new, old = (module.tcp_series(metric, report.timestamps, speed) for module in (live_signals, old_live))
                np.testing.assert_array_equal(new, old)
                for shown, before in zip(live_signals.envelope(report.time, new[:, 3], 50),
                                         old_live.envelope(report.time, old[:, 3], 50)):
                    np.testing.assert_array_equal(shown, before)
            stopped = report.columns['Safety mode'] == live_signals.PROTECTIVE_STOP
            self.assertEqual(live_signals.stop_spans(report.time, stopped), old_live.stop_spans(report.time, stopped))

    def test_playback_of_real_recordings_is_identical(self):
        for path in SUPPLIED:
            new, old = load_recording(path), load_flight(path)
            for elapsed in np.linspace(0., new.duration, 60):
                self.assertEqual(playback.script_line_at(new, elapsed),
                                 old_script_line_at(old, old.timestamps[0] + elapsed), (path.name, elapsed))
                shown, before = playback.sample_at(new, elapsed), old_playback.sample_at(old, elapsed)
                self.assertEqual(shown and (shown.joints, shown.tcp_pose, shown.tcp_source),
                                 before and (before.joints, before.tcp_pose, before.tcp_source), (path.name, elapsed))

    def test_a_recording_is_written_identically_and_opens_in_both(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        captures = LiveCapture(RecordingFile), old_recorder.LiveCapture()
        members = []
        for name, capture in zip(('new', 'old'), captures):
            capture.add(sample(0, missing=('payload_cog',)))
            recording = capture.start_recording()
            self.addCleanup(capture.discard_recording)
            for tick in range(1, 60):
                capture.add(sample(tick, missing=('payload_cog',)))
            capture.stop_recording()
            job = (DirectJob(),) if name == 'new' else ()
            path = recording.save(*job, folder / f'{name}.zip', model='UR10e', robot='192.0.2.9', notes=' one ')
            with zipfile.ZipFile(path) as archive:
                members.append(archive.read(TELEMETRY_MEMBER))
            for load in (load_recording, load_flight):
                report = load(path)
                self.assertEqual((report.sample_count, report.model, report.metadata['notes']), (59, 'UR10e', 'one'))
        self.assertEqual(*members)
