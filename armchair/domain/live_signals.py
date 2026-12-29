"""What the Live monitor charts, and the arithmetic behind it. Derived values stay on screen and are never recorded."""
import math

import numpy as np

from armchair.domain.live_channels import TIMESTAMP

# metric -> (title, actual header, target header or None, unit, is an angle)
SIGNALS = {
    'position': ('Position', 'Actual position j{j} [rad]', 'Target position j{j} [rad]', 'rad', True),
    'velocity': ('Velocity', 'Actual velocity j{j} [rad/s]', 'Target velocity j{j} [rad/s]', 'rad/s', True),
    'current': ('Current', 'Actual current j{j} [A]', 'Target current j{j} [A]', 'A', False),
    'torque': ('Torque', 'Actual current as torque j{j} [Nm]', 'Target moment j{j} [Nm]', 'Nm', False),
    'temperature': ('Temperature', 'Temperature j{j} [C]', None, '°C', False),
}
# TCP metric -> (title, unit, magnitude symbol, note), linear and rotational; one panel each, never per joint.
TCP_SIGNALS = {
    'tcp_speed': ('TCP speed', 'm/s', '|v|', ''),
    'tcp_acceleration': ('TCP acceleration', 'm/s²', '|a|', 'derived'),
}
ROTATION_SIGNALS = {
    'tcp_speed': ('TCP rotation speed', 'rad/s', '|ω|', ''),
    'tcp_acceleration': ('TCP angular acceleration', 'rad/s²', '|α|', 'derived'),
}
# actual_TCP_speed is optional in RTDE; older controllers leave these columns NaN.
TCP_VELOCITY = tuple(f'Actual TCP velocity {axis} [m/s]' for axis in 'xyz')
TCP_ROTATION = tuple(f'Actual TCP velocity {axis} [rad/s]' for axis in ('rx', 'ry', 'rz'))
SAFETY_MODE = 'Safety mode'
PROTECTIVE_STOP = 3
# Centred averaging window for derived TCP acceleration: long enough to quiet the
# differentiated 125 Hz velocity, short next to how long a robot move accelerates.
AVERAGE = .08
DEGREES = 180 / math.pi
# Decimals per unit, matching the joint table and the tiles.
DECIMALS = {'°': 2, '°/s': 1, '°/s²': 1, 'rad': 4, 'rad/s': 3, 'rad/s²': 2, 'A': 2, 'Nm': 1, '°C': 1,
            'm/s': 3, 'm/s²': 2}


def latest_text(value, unit):
    return f'{value:.{DECIMALS.get(unit, 2)}f} {unit}' if np.isfinite(value) else ''


def clock_text(seconds):
    return f'{int(seconds // 60):02d}:{seconds % 60:04.1f}'


def envelope(x, y, bins=900):
    """Min/max per pixel-sized bin, so short peaks survive a long window."""
    if len(x) <= 2 * bins:
        return x, y
    step = len(x) // bins
    count = step * bins
    values = y[-count:].reshape(bins, step)
    centers = x[-count:].reshape(bins, step).mean(axis=1)
    pairs = np.column_stack((np.fmin.reduce(values, axis=1), np.fmax.reduce(values, axis=1)))
    return np.repeat(centers, 2), pairs.ravel()


def stop_spans(x, stopped):
    """(left, right) x for each run of protective-stop samples."""
    edges = np.diff(np.r_[0, stopped.astype(np.int8), 0])
    return [(x[first], x[min(last, len(x) - 1)])
            for first, last in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))]


def settle_limits(current, low, high):
    """The y range for data from ``low`` to ``high``: grows at once, shrinks only when under half of it is used.

    Returns ``current`` itself while it still fits; rescaling on every refresh makes live lines jump.
    """
    span = high - low
    pad = span * .08 if span > 0 else max(abs(high) * .05, 1e-3)
    fitted = low - pad, high + pad
    if current is not None and (fitted == current or (
            current[0] <= low and current[1] >= high and span > .5 * (current[1] - current[0]))):
        return current
    return fitted


def tcp_acceleration(times, velocity, average=AVERAGE):
    """TCP acceleration from TCP velocity rows (n, 3) against controller timestamps.

    Differentiation never crosses a missing sample, a non-increasing timestamp or a
    dropout longer than five stream periods, so gaps stay blank instead of spiking.
    Within each run a central difference (np.gradient) is averaged over a centred
    ``average``-second window; the window is set in time, so 125 Hz and 500 Hz
    streams are smoothed alike, and it shrinks at run edges rather than padding.
    """
    times = np.asarray(times, float)
    if not len(times):
        return np.empty((0, 3))
    velocity = np.asarray(velocity, float).reshape(len(times), -1)
    result = np.full(velocity.shape, np.nan)
    valid = np.isfinite(times) & np.isfinite(velocity).all(axis=1)
    steps = np.diff(times)
    good = steps[valid[1:] & valid[:-1] & (steps > 0)]
    if not len(good):
        return result
    period = float(np.median(good))
    breaks = np.flatnonzero(~(steps > 0) | (steps > 5 * period) | ~valid[1:] | ~valid[:-1]) + 1
    half = int(round(average / period / 2))
    for first, last in zip(np.r_[0, breaks], np.r_[breaks, len(times)]):
        if last - first < 3 or not valid[first]:
            continue
        rates = np.gradient(velocity[first:last], times[first:last], axis=0)
        if half:
            total = np.vstack((np.zeros((1, rates.shape[1])), np.cumsum(rates, axis=0)))
            index = np.arange(len(rates))
            low, high = np.maximum(index - half, 0), np.minimum(index + half + 1, len(rates))
            rates = (total[high] - total[low]) / (high - low)[:, None]
        result[first:last] = rates
    return result


def tcp_series(metric, times, velocity):
    """x, y, z and magnitude columns for a TCP panel."""
    vectors = velocity if metric == 'tcp_speed' else tcp_acceleration(times, velocity)
    return np.column_stack((vectors, np.linalg.norm(vectors, axis=1)))


def settled(times, acceleration):
    """The part whose centred average is complete: up to half a window before the newest sample."""
    return acceleration[times <= times[-1] - AVERAGE / 2] if len(times) else acceleration


def tcp_readouts(speed, data, rotation=False, degrees=False):
    """Latest TCP speed and derived acceleration magnitudes as text. ``speed`` is actual_TCP_speed, or None."""
    if speed is None:
        return 'Unavailable', 'Unavailable'
    headers, vector, unit = (TCP_ROTATION, speed[3:6], 'rad/s') if rotation else (TCP_VELOCITY, speed[:3], 'm/s')
    unit, scale = ('°/s', DEGREES) if rotation and degrees else (unit, 1.)
    times = data[TIMESTAMP]
    velocity = np.column_stack([data[name] for name in headers])
    magnitude = settled(times, tcp_series('tcp_acceleration', times, velocity)[:, 3])
    magnitude = magnitude[np.isfinite(magnitude)]
    return (latest_text(math.hypot(*vector) * scale, unit),
            latest_text(magnitude[-1] * scale, unit + '²') if len(magnitude) else '—')
