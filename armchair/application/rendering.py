"""One lock for all Matplotlib rendering: font and render state is shared even by independent figures.

PDF exports take it per page, never for a whole export, so charts stay responsive.
"""
from functools import wraps
from threading import RLock

RENDER_LOCK = RLock()


def serialized_render(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with RENDER_LOCK:
            return function(*args, **kwargs)
    return wrapped
