"""Conservative six-slot precheck. Never substitutes for final frame verification."""
from dataclasses import dataclass
from math import sumprod

from cathedral import slots


# Peak normalization preserves the positions and relative strengths of RGB channels.
# Precompute once, without retaining session pixels in a global cache.
_SCALE = {peak: bytes(min(255, (v * 255 + peak // 2) // peak) for v in range(256))
          for peak in range(65, 256)}
_SIZE = 8 * 6 * 3


@dataclass(frozen=True, slots=True)
class _Reference:
    raw: tuple
    shapes: tuple


def _distance(a, b):
    # Squared distance between normalized patches.
    return a[1] + b[1] - 2 * sumprod(a[0], b[0])


def prepare_icons(icons):
    """Prepare a session reference, or return None for uncertain occupancy/identity."""
    if (type(icons) not in (tuple, list) or len(icons) != 6
            or any(type(icon) is not bytes or len(icon) != _SIZE for icon in icons)):
        return None
    raw = tuple(icons)
    count = slots(raw)
    if count is None or count < 1:
        return None
    shapes = []
    for icon in raw[:count]:
        pixels = icon.translate(_SCALE[max(icon)])
        # A solid colour or a lone highlight cannot establish spatial identity.
        channels = (sorted(pixels[i::3]) for i in range(3))
        if not any(c[-4] - c[3] >= 32 for c in channels):
            return None
        shape = (pixels, sumprod(pixels, pixels))
        if any(_distance(shape, other) <= _SIZE * 12**2 for other in shapes):
            return None
        shapes.append(shape)
    return _Reference(raw, tuple(shapes))


def same_icons(before, after):
    """Accept only the same ordered icons under modest uniform dimming."""
    ref = before if isinstance(before, _Reference) else prepare_icons(before)
    if ref is None:
        return False
    if type(after) is tuple and all(type(x) is bytes for x in after) and after == ref.raw:
        return True
    current = prepare_icons(after)
    if current is None or len(ref.shapes) != len(current.shapes):
        return False
    for i, (a, b) in enumerate(zip(ref.shapes, current.shapes)):
        lo, hi = sorted((max(ref.raw[i]), max(current.raw[i])))
        if hi > 2 * lo or _distance(a, b) > _SIZE * 4**2:
            return False
        if any(abs(x - y) > 16 for x, y in zip(a[0], b[0])):
            return False
    # Keep the original absolute-difference limit for unoccupied slots.
    return all(sum(abs(x - y) for x, y in zip(a, b)) < 10 * _SIZE
               for a, b in zip(ref.raw[len(ref.shapes):], current.raw[len(ref.shapes):]))
