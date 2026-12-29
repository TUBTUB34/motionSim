"""The camera of every 3D view: orbit, pan and zoom around a target that stays put while the robot moves."""
import math

import numpy as np

YAW, ELEVATION, ZOOM = -.8, .45, 1.35


class Camera:
    """``aim`` is called before each draw; ``project`` then maps display-space metres to pixels and depth."""

    def __init__(self):
        self.width = self.height = 100
        self.reset()

    def reset(self):
        self.yaw, self.elevation, self.zoom = YAW, ELEVATION, ZOOM
        self.refit()

    def refit(self):
        """Aim at the robot afresh on the next draw."""
        self.anchor = self._distance = None
        self.pan_offset = np.zeros(3)

    def orbit(self, dx, dy):
        self.yaw -= dx * .008
        self.elevation = float(np.clip(self.elevation + dy * .008, -1.45, 1.45))

    def pan(self, dx, dy):
        """Move the target in its screen plane; scaling by its depth keeps dragging natural at every zoom level."""
        self.pan_offset = self.pan_offset + (-dx * self.right + dy * self.up) * self.distance / self.focal

    def zoom_by(self, factor):
        self.zoom = float(np.clip(self.zoom * factor, .4, 3.))

    def aim(self, width, height, reach, target_height):
        """Set the viewport. Until ``fit`` has seen the robot, look at ``target_height`` above the origin."""
        self.width, self.height = width, height
        self.focal = min(width, height) * 1.7 * self.zoom
        self.eye_direction = np.array([math.cos(self.elevation) * math.cos(self.yaw),
                                       math.cos(self.elevation) * math.sin(self.yaw), math.sin(self.elevation)])
        self.right = np.array([-math.sin(self.yaw), math.cos(self.yaw), 0])
        self.up = np.cross(self.eye_direction, self.right)
        target = np.array([0., 0., target_height]) if self.anchor is None else self.anchor
        self.center = target + self.pan_offset
        self.distance = 2.7 * reach if self._distance is None else self._distance

    def fit(self, vertices, reach):
        """Frame the robot's actual geometry once; the target then stays stable as samples or playback advance."""
        basis = np.array([self.right, self.up, self.eye_direction])
        points = vertices @ basis.T
        self.anchor = ((points.min(axis=0) + points.max(axis=0)) * .5) @ basis
        radius = np.linalg.norm(vertices - self.anchor, axis=1).max()
        # A bounding sphere leaves 10% margin at the default zoom and stays fitted when resized or orbited.
        self._distance = max(2.7 * reach, radius * math.sqrt(1 + (1.7 * ZOOM / .4) ** 2))
        self.center, self.distance = self.anchor + self.pan_offset, self._distance

    def project(self, points):
        points = np.asarray(points) - self.center
        depth = self.distance - points @ self.eye_direction
        scale = self.focal / np.maximum(depth, .05)
        return np.column_stack((self.width / 2 + (points @ self.right) * scale,
                                self.height / 2 - (points @ self.up) * scale)), depth
