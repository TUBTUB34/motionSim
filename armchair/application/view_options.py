"""How robots are drawn, for every 3D view of the session. Display only."""
from armchair.application.signals import Signal
from armchair.domain.robots import VIEW_FRAMES

OVERLAYS = {'grid': 'Ground grid', 'axes': 'Coordinate axes', 'live_tcp': 'Live TCP', 'saved_tcp': 'Installation TCP',
            'tool_tcp': 'Preview tool TCP', 'payload': 'Payload / center of gravity', 'labels': 'Robot labels',
            'info': 'Viewport information'}


class ViewOptions:
    def __init__(self):
        self.frame = VIEW_FRAMES[0]
        self.alignments = 0  # counts choices of a frame: choosing Live TCP again takes a new reference pose
        self.overlays = {'grid'}
        self.tool = 'None'
        self.tool_tcp_source = 'Installation TCP'
        self.gripper_opening = .5
        self.changed = Signal()

    def update(self, **values):
        for name, value in values.items():
            if not hasattr(self, name):
                raise AttributeError(name)
            setattr(self, name, value)
        self.alignments += 'frame' in values
        self.changed.emit()
