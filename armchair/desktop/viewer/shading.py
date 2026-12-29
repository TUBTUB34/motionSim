"""Turns robot links and preview tools into one shaded picture, as seen by a camera. No Tk."""
from functools import lru_cache
import math

import numpy as np
from PIL import Image

from armchair.desktop.viewer.rasterizer import rasterize
from armchair.domain.tooling import tool_parts


def rgb(color):
    return np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)])


@lru_cache(maxsize=256)
def cylinder_geometry(length, radius, end_radius, segments):
    """Local mesh of a bevelled cylinder along +Z; joint motion only changes its rigid transform."""
    angles = np.arange(segments) * (2 * math.pi / segments)
    radial = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(segments)))
    edge = min(radius * .16, length * .15)
    stations = ((0, radius * .87), (edge, radius), (length - edge, end_radius), (length, end_radius * .87))
    rings = np.array([np.array([0, 0, distance]) + radial * r for distance, r in stations])
    vertices = np.concatenate([np.stack((a, np.roll(a, -1, axis=0), np.roll(b, -1, axis=0), b), axis=1)
                               for a, b in zip(rings[:-1], rings[1:])])
    normals = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 3] - vertices[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    return vertices, normals, rings[[0, -1]]


class Shader:
    """Collects lit, camera-facing triangles for one frame; ``picture`` rasterizes them with a depth buffer."""

    def __init__(self, camera):
        self.camera = camera
        light = camera.eye_direction * .35 - camera.right * .45 + camera.up * .82
        self.light = light / np.linalg.norm(light)
        self.batches = []

    @property
    def triangles(self):
        return sum(len(points) for points, _depths, _colors in self.batches)

    def robot(self, frames, links):
        """Pose the model's official link geometry rigidly in its joint frames."""
        for frame, (vertices, normals, colors, shading) in zip(frames, links):
            rotation, origin = frame[:3, :3], frame[:3, 3]
            self.faces(vertices @ rotation.T + origin, normals @ rotation.T, colors, shading @ rotation.T)

    def tool(self, name, opening, mount):
        rotation, origin = mount[:3, :3], mount[:3, 3]
        for kind, *part in tool_parts(name, opening):
            if kind == 'cylinder':
                start, end, radius, end_radius, color = part
                self.cylinder(rotation @ start + origin, rotation @ end + origin, radius, color, end_radius=end_radius)
            else:
                self._box(*part, rotation, origin)

    def _box(self, center, dimensions, color, rotation, origin):
        center, half = np.array(center), np.array(dimensions) / 2
        for axis in range(3):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            for sign in (-1, 1):
                normal = np.eye(3)[axis] * sign
                corners = np.tile(center + normal * half[axis], (4, 1))
                corners[:, u] += np.array([-1, 1, 1, -1]) * half[u]
                corners[:, v] += np.array([-1, -1, 1, 1]) * half[v]
                self.faces((corners @ rotation.T + origin)[None, :, :], (rotation @ normal)[None, :], color)

    def cylinder(self, start, end, radius, color, end_radius=None):
        start, end = np.asarray(start), np.asarray(end)
        axis = end - start
        length = np.linalg.norm(axis)
        if length < 1e-8:
            return
        axis = axis / length
        helper = np.array([0., 0., 1.]) if abs(axis[2]) < .9 else np.array([1., 0., 0.])
        u = np.cross(axis, helper)
        u /= np.linalg.norm(u)
        basis = np.column_stack((u, np.cross(axis, u), axis))
        end_radius = radius if end_radius is None else end_radius
        camera = self.camera
        depth = camera.distance - np.dot((start + end) * .5 - camera.center, camera.eye_direction)
        on_screen = camera.focal * max(radius, end_radius) / max(depth, .05)
        # Spend mesh detail where it is visible; zooming in restores full curves.
        segments = 40 if on_screen > 36 else 32 if on_screen > 20 else 24 if on_screen > 10 else 16
        vertices, normals, caps = cylinder_geometry(round(float(length), 12), radius, end_radius, segments)
        self.faces(vertices @ basis.T + start, normals @ basis.T, color)
        self.faces(caps @ basis.T + start, np.array([-axis, axis]), color)

    def faces(self, vertices, normals, color, shading=None):
        """Light the polygons (n, corners, 3) that face the camera. ``shading`` holds smooth normals per corner."""
        camera = self.camera
        eye = camera.center + camera.eye_direction * camera.distance
        visible = np.sum(normals * (eye - vertices.mean(axis=1)), axis=1) > 0
        if not visible.any():
            return
        base = np.broadcast_to(rgb(color) if isinstance(color, str) else np.asarray(color), (len(vertices), 3))[visible]
        corners = vertices.shape[1]
        smooth = (np.repeat(normals[:, None, :], corners, axis=1) if shading is None else shading)[visible]
        vertices = vertices[visible]
        to_eye = eye - vertices
        to_eye /= np.maximum(np.linalg.norm(to_eye, axis=2)[:, :, None], 1e-9)
        diffuse = np.maximum(0, smooth @ self.light)
        fill = np.maximum(0, smooth @ (-camera.right * .8 + camera.up * .6))
        half = to_eye + self.light
        half /= np.maximum(np.linalg.norm(half, axis=2)[:, :, None], 1e-9)
        highlight = np.maximum(0, np.sum(smooth * half, axis=2))
        metal = ((np.ptp(base, axis=1) < 55) & (base.mean(axis=1) > 115))[:, None]
        reflection = np.where(metal, 32 * highlight ** 18 + 24 * highlight ** 90, 15 * highlight ** 38)
        lit = base[:, None, :] * (.45 + .55 * diffuse + .12 * fill)[:, :, None]
        colors = np.clip(lit + reflection[:, :, None], 0, 255)
        xy, depths = camera.project(vertices.reshape(-1, 3))
        # Robot meshes are triangles; convex preview-tool faces use triangle fans.
        fan = np.array([[0, i, i + 1] for i in range(1, corners - 1)])
        self.batches.append((xy.reshape(-1, corners, 2)[:, fan].reshape(-1, 3, 2),
                             depths.reshape(-1, corners)[:, fan].reshape(-1, 3), colors[:, fan].reshape(-1, 3, 3)))

    def picture(self):
        """(image, left, top) covering only the drawn bounds, or None when nothing is on screen.

        Leaving out the empty viewport makes supersampling affordable even in a large window.
        """
        if not self.batches:
            return None
        points, depths, colors = (np.concatenate(parts) for parts in zip(*self.batches))
        left, top = np.maximum(0, np.floor(points.min(axis=(0, 1))).astype(int) - 2)
        right, bottom = np.minimum((self.camera.width, self.camera.height),
                                   np.ceil(points.max(axis=(0, 1))).astype(int) + 2)
        if right <= left or bottom <= top:
            return None
        size = int(right - left), int(bottom - top)
        scale = min(2., 2400 / max(size))
        width, height = (max(1, int(length * scale)) for length in size)
        pixels = rasterize((points - np.array([left, top])) * scale, depths, colors, width, height)
        return Image.fromarray(pixels).resize(size, Image.Resampling.LANCZOS), int(left), int(top)
