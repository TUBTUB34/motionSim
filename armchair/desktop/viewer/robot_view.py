"""Interactive 3D view of one robot: shaded arm, overlays and camera gestures on a Tk canvas. Display only."""
import tkinter as tk

import numpy as np
from PIL import Image, ImageTk

from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import observe
from armchair.desktop.viewer.camera import Camera
from armchair.desktop.viewer.shading import Shader, rgb
from armchair.domain.model_catalog import ROBOT_SIZES
from armchair.domain.robots import MODELS, forward_kinematics, mounting_matrix, pose_matrix, view_base_transform
from armchair.domain.tooling import tool_placement

WORLD, TCP_FRAME = 'World (mounting)', 'Live TCP'
# Overlay colours as (dark, light) theme pairs.
COLORS = {'live_tcp': ('#63e2bb', '#16765d'), 'saved_tcp': ('#c5a0ff', '#7751b5'), 'tool_tcp': ('#ffcf80', '#8a5700'),
          'payload': ('#ffc574', '#8a5700'), 'shadow': ('#04070b', '#c3cfd9')}
AXES = (('#f07178', '#8cce8a', '#7eb8ff'), ('#b93543', '#32783c', '#2867ad'))


def _color(name):
    return COLORS[name][theme.MODE == 'light']


class RobotView(tk.Canvas):
    """Draws ``update_robot`` samples with the session's view options and this robot's mounting correction.

    ``mounting_key`` is mountings.LIVE or a recording_key. A view that is not on screen only remembers that it must
    draw, so a page may keep feeding it while hidden.
    """
    show_info = True     # a small view may leave out the information overlay
    trail = None         # TCP path to draw: N×3, robot-base metres
    ghost_joints = None  # target pose to outline: six joint radians

    def __init__(self, parent, services, model, *, mounting_key):
        super().__init__(parent, background=theme.PANEL, highlightthickness=0, width=700, height=560)
        self.services = services
        self.options = services.view
        self.mounting_key = mounting_key
        self.camera = Camera()
        self.sample = self.installation = None
        self.stream_state = 'Live joint geometry'
        self.tcp_reference = None  # the pose Live TCP alignment is locked to
        self.rendered_triangles = 0
        self._alignments = self.options.alignments
        self._stale = False
        self._drag = None
        self._picture = self._backdrop = self._backdrop_key = None
        self._backdrop_item = self.create_image(0, 0, anchor='nw', tags='backdrop')
        self._mesh_item = self.create_image(0, 0, anchor='nw', tags='mesh')
        self.set_model(model)
        self._bind_gestures()
        observe(self, self.options.changed, self._options_changed)
        observe(self, services.mountings.changed, self._mounting_changed)
        theme.register_theme_callback(self, self._theme_changed)

    def _bind_gestures(self):
        self.bind('<Configure>', lambda _event: self.redraw())
        self.bind('<Visibility>', lambda _event: self._stale and self.redraw())
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<B1-Motion>', lambda event: self._dragged(event, self.camera.orbit))
        self.bind('<ButtonPress-3>', lambda event: self._press(event, 'fleur'))
        self.bind('<B3-Motion>', lambda event: self._dragged(event, self.camera.pan))
        for button in (1, 3):
            self.bind(f'<ButtonRelease-{button}>', lambda _event: self._release())
        self.bind('<MouseWheel>', lambda event: self.zoom_by(1.1 if event.delta > 0 else 1 / 1.1))
        self.bind('<Button-4>', lambda _event: self.zoom_by(1.1))
        self.bind('<Button-5>', lambda _event: self.zoom_by(1 / 1.1))

    # What to draw ----------------------------------------------------------------------
    def update_robot(self, sample, installation):
        """Show this pose; None waits for the first one. Unchanged poses cost nothing."""
        unchanged = (self.installation is installation and self.sample is not None and sample is not None
                     and self.sample.joints == sample.joints and self.sample.tcp_pose == sample.tcp_pose)
        if sample is None or (self.options.frame == WORLD and _saved(self.installation) != _saved(installation)):
            self.camera.refit()
        if sample is None:
            self.tcp_reference = None
        self.sample, self.installation = sample, installation
        if self.options.frame == TCP_FRAME and self.tcp_reference is None and sample is not None:
            self.tcp_reference = tuple(sample.tcp_pose)
        if not unchanged:
            self.redraw()

    def set_model(self, model):
        self.model = model
        self.links = self.services.adapters.load_robot_mesh(model)
        self.camera.refit()
        self.redraw()

    def set_stream_state(self, state):
        if self.stream_state != state:
            self.stream_state = state
            self.redraw()

    def _options_changed(self):
        if self._alignments != self.options.alignments:
            self._alignments = self.options.alignments
            locked = self.options.frame == TCP_FRAME and self.sample is not None
            self.tcp_reference = tuple(self.sample.tcp_pose) if locked else None
            self.camera.refit()
        self.redraw()

    def _mounting_changed(self, key):
        if key == self.mounting_key:
            if self.options.frame == WORLD:
                self.camera.refit()
            self.redraw()

    def _theme_changed(self):
        self.configure(background=theme.PANEL)
        self.redraw()

    # Camera ----------------------------------------------------------------------------
    def _press(self, event, cursor=''):
        self._drag = event.x, event.y
        self.configure(cursor=cursor)

    def _dragged(self, event, move):
        if self._drag is not None:
            move(event.x - self._drag[0], event.y - self._drag[1])
            self._drag = event.x, event.y
            self.redraw()

    def _release(self):
        self._drag = None
        self.configure(cursor='')

    def zoom_by(self, factor):
        self.camera.zoom_by(factor)
        self.redraw()

    def reset_camera(self):
        self._release()
        self.camera.reset()
        self.redraw()

    # Drawing ---------------------------------------------------------------------------
    def redraw(self):
        self._stale = not self.winfo_viewable()
        if self._stale:
            return
        self.delete('scene')
        overlays, camera = self.options.overlays, self.camera
        reach = sum(map(abs, MODELS[self.model]))
        height = 0. if self.options.frame == TCP_FRAME else .15 * reach
        camera.aim(max(self.winfo_width(), 100), max(self.winfo_height(), 100), reach, height)
        frames = None
        if self.sample is not None:
            base = self._base_transform()
            frames = forward_kinematics(self.model, self.sample.joints, base)
            if camera.anchor is None:
                camera.fit(np.concatenate([link[0].reshape(-1, 3) @ frame[:3, :3].T + frame[:3, 3]
                                           for frame, link in zip(frames, self.links)]), reach)
        self._draw_backdrop()
        if 'grid' in overlays:
            self._draw_grid(reach)
        self._draw_axes(np.eye(4), .22 * reach, labels=True)
        if frames is None:
            self.itemconfigure('mesh', state='hidden')
            self.create_text(camera.width / 2, camera.height / 2, text='Waiting for live joint positions…',
                             fill=theme.INK, font=theme.font(13), tags='scene')
            return
        if 'grid' in overlays and abs(base[2, 2] - 1) < 1e-6 and self.options.frame != TCP_FRAME:
            self._draw_shadow(frames, reach)
        live_tcp = base @ pose_matrix(self.sample.tcp_pose)
        saved_tcp = self.installation.tcp if self.installation else None
        mount, tool_tcp, tool_source = tool_placement(self.options.tool, frames[-1], self.options.tool_tcp_source,
                                                      saved_tcp, live_tcp)
        self._draw_mesh(frames, mount, reach)
        self._draw_motion(base)
        self._draw_markers(frames[-1], live_tcp, tool_tcp, tool_source, reach)
        self._draw_captions(tool_source)

    def _base_transform(self):
        """Robot base in the chosen display frame, with the corrected or saved mounting."""
        angles = self.services.mountings.get(self.mounting_key) or _saved(self.installation)
        mounting = mounting_matrix(*angles) if angles is not None else np.eye(4)
        return view_base_transform(self.options.frame, mounting, self.tcp_reference)

    def _draw_mesh(self, frames, mount, reach):
        shader = Shader(self.camera)
        shader.robot(frames, self.links)
        if self.options.tool != 'None':
            # A generic adapter shows any offset introduced by TCP alignment.
            shader.cylinder(frames[-1][:3, 3], mount[:3, 3], min(.075, reach * .045) * .3, '#667988')
            shader.tool(self.options.tool, self.options.gripper_opening, mount)
        self.rendered_triangles = shader.triangles
        picture = shader.picture()
        if picture is None:
            self.itemconfigure(self._mesh_item, state='hidden')
            return
        image, left, top = picture
        self._picture = ImageTk.PhotoImage(image, master=self)
        self.coords(self._mesh_item, left, top)
        self.itemconfigure(self._mesh_item, image=self._picture, state='normal')
        self.tag_raise('mesh')

    def _draw_backdrop(self):
        """Soft vertical falloff behind the scene; rebuilt only on resize or theme change."""
        key = self.camera.width, self.camera.height, theme.MODE
        if key != self._backdrop_key:
            rows = np.linspace(rgb(theme.PANEL), rgb(theme.BACKGROUND), 64).round().astype(np.uint8)
            column = Image.fromarray(rows[:, None, :])
            self._backdrop = ImageTk.PhotoImage(column.resize(key[:2], Image.Resampling.BILINEAR), master=self)
            self.itemconfigure(self._backdrop_item, image=self._backdrop)
            self._backdrop_key = key
        self.tag_lower('backdrop')

    def _draw_grid(self, reach):
        """Floor grid that fades toward its edge, with a stronger line every fifth cell."""
        line, floor = rgb(theme.BORDER), rgb(theme.BACKGROUND)
        for index, step in enumerate(np.linspace(-reach, reach, 21)):
            strength = (1 - .75 * abs(step) / reach) * (1. if index % 5 == 0 else .55)
            color = '#%02x%02x%02x' % tuple((floor + (line - floor) * strength).astype(int))
            self._line([(step, -reach, 0), (step, reach, 0)], color)
            self._line([(-reach, step, 0), (reach, step, 0)], color)

    def _draw_shadow(self, frames, reach):
        """Flat contact shadow of the arm's centre line on the floor plane."""
        ground = np.array([(*frame[:2, 3], 0.) for frame in frames])
        xy, depth = self.camera.project(ground)
        self.create_line(*xy.ravel(), fill=_color('shadow'), capstyle='round', joinstyle='round', tags='scene',
                         width=max(3., self.camera.focal * .055 * reach / float(depth.mean())))

    def _draw_axes(self, transform, size, labels=False):
        if 'axes' not in self.options.overlays:
            return
        origin = transform[:3, 3]
        for index, color in enumerate(AXES[theme.MODE == 'light']):
            end = origin + size * transform[:3, index]
            self._line([origin, end], color, 2)
            if labels:
                self._label(end, ' ' + 'XYZ'[index], color)

    def _draw_motion(self, base):
        """The recorded TCP path and the target pose, when a page set them."""
        if self.trail is not None and len(self.trail) > 1:
            self._line(np.asarray(self.trail) @ base[:3, :3].T + base[:3, 3], _color('live_tcp'), 2)
        if self.ghost_joints is not None:
            points = [frame[:3, 3] for frame in forward_kinematics(self.model, self.ghost_joints, base)]
            self._line(points, theme.TARGET, 2, (5, 3))
            for point in points:
                self._dot(point, 3, outline=theme.TARGET, width=1)

    def _draw_markers(self, flange, live_tcp, tool_tcp, tool_source, reach):
        overlays, data = self.options.overlays, self.installation
        if self.options.tool != 'None' and 'tool_tcp' in overlays:
            self._draw_axes(tool_tcp, .055 * reach)
            self._dot(tool_tcp[:3, 3], 4, outline=_color('tool_tcp'), width=2)
            self._label(tool_tcp[:3, 3], f'  Tool TCP · {tool_source}', _color('tool_tcp'))
        if 'live_tcp' in overlays:
            self._line([flange[:3, 3], live_tcp[:3, 3]], _color('live_tcp'), 3)
            self._draw_axes(live_tcp, .08 * reach)
            self._label(live_tcp[:3, 3], '  Live TCP', _color('live_tcp'))
        if 'saved_tcp' in overlays and data and data.tcp is not None:
            saved = (flange @ pose_matrix(data.tcp))[:3, 3]
            self._line([flange[:3, 3], saved], _color('saved_tcp'), 2, (4, 3))
            self._label(saved, '  Installation TCP', _color('saved_tcp'))
        if 'payload' in overlays and data and data.payload_mass and data.payload_cog is not None:
            center = (flange @ np.array((*data.payload_cog, 1)))[:3]
            self._line([flange[:3, 3], center], _color('payload'), 2, (2, 3))
            self._dot(center, 5, fill=_color('payload'), outline='')
            self._label(center, f'  CoG · {data.payload_mass:g} kg', _color('payload'))

    def _draw_captions(self, tool_source):
        info = self.show_info and 'info' in self.options.overlays
        adjusted = self.services.mountings.get(self.mounting_key)
        if adjusted and self.options.frame == WORLD:
            self.create_text(18, 40 if info else 18, anchor='nw', fill=theme.WARNING, tags=('scene', 'mounting'),
                             text='Mounting adjusted · base {:g}°, tilt {:g}°'.format(*np.degrees(adjusted).round(2)))
        if self.options.tool != 'None':
            self.create_text(self.camera.width - 18, 18, anchor='ne', justify='right', fill=theme.MUTED,
                             tags=('scene', 'preview'), text=f'Visual preview · {self.options.tool}\n{tool_source}')
        if info:
            self.create_text(18, 18, anchor='nw', fill=theme.INK, font=theme.font(11, 'bold'), tags=('scene', 'info'),
                             text=f'{self.model} · {ROBOT_SIZES[self.model].family}   •   {self.stream_state}'
                                  f'   •   {self.options.frame}')
            self.create_text(18, self.camera.height - 18, anchor='sw', fill=theme.MUTED, tags='scene',
                             text='Left-drag to rotate  ·  Right-drag to pan  ·  Scroll to zoom')

    def _line(self, points, color, width=1, dash=None):
        self.create_line(*self.camera.project(points)[0].ravel(), fill=color, width=width, dash=dash, tags='scene')

    def _dot(self, point, radius, **options):
        x, y = self.camera.project([point])[0][0]
        self.create_oval(x - radius, y - radius, x + radius, y + radius, tags='scene', **options)

    def _label(self, point, text, color):
        if 'labels' in self.options.overlays:
            self.create_text(*self.camera.project([point])[0][0], text=text, fill=color, anchor='sw',
                             font=theme.font(10), tags='scene')


def _saved(installation):
    return installation.mounting if installation else None
