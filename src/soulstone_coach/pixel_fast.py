"""Sub-millisecond pixel prechecks for Soulstone Survivors (Rust cdylib + Pure Python).

Provides deterministic, OCR-free probes operating directly on packed
``roi_capture.CaptureFrame`` atlases, raw BGRX/RGB buffers, or PIL images:
  - ``menu_present(frame_or_buf, ...)``: structural 3-card border/frame detector
  - ``selected_card(frame_or_buf, ...)``: fast gold highlight rail detector
  - ``count_slots(icons, ...)``: contiguous occupied skill slot counter (0..6)
  - ``same_slots_dimmed(ref_icons, cur_icons, ...)``: cooldown-dimmed slot check (0..6)
  - ``low_health_ratio(hp_strip, ...)`` & ``is_low_health(hp_strip, ...)``

Loads the zero-crate Rust ``native/libss_pixels.so`` via ``ctypes.PyDLL`` when
present and verified at startup, with a 100% equivalent pure-Python fallback.
"""
from __future__ import annotations

import ctypes as c
from dataclasses import dataclass
from math import sumprod
from pathlib import Path
from typing import Any

from PIL import Image


BASE_WIDTH = 2560
BASE_HEIGHT = 1440
WATCH_HEIGHT = 970
WATCH_Y_OFFSET = 300
SELECTED_CROP_W = 1700
SELECTED_CROP_H = 470
CENTERS = (712, 1280, 1848)

RAIL_W = 16
RAIL_H = 470
RAIL_Y_OFFSETS = tuple(range(10, 461, 10))  # 46 rows

SLOT_SIZE = 8 * 6 * 3  # 144 bytes per 8x6 RGB icon
ALL_SLOTS_SIZE = 6 * SLOT_SIZE  # 864 bytes

# Precomputed peak-normalization LUTs for 144-byte RGB icons (peak 65..255).
_SCALE_LUT: dict[int, bytes] = {
    peak: bytes(min(255, (v * 255 + peak // 2) // peak) for v in range(256))
    for peak in range(65, 256)
}

# Precomputed canonical rail X coordinates for each standard geometry.
_FULL_RAIL_X = (433, 976, 1001, 1544, 1569, 2112)
_FULL_RAIL_Y = (400, 400, 400, 400, 400, 400)
_WATCH_RAIL_Y = (100, 100, 100, 100, 100, 100)
_CROP_RAIL_X = (3, 546, 571, 1114, 1139, 1682)
_CROP_RAIL_Y = (0, 0, 0, 0, 0, 0)

_DEFAULT_SO_PATH = Path(__file__).resolve().parent / "native" / "libss_pixels.so"
_LAYOUT_RAIL_CACHE: dict[int, tuple[int, tuple[int, ...], tuple[int, ...], int, int]] = {}
_LAYOUT_HP_CACHE: dict[int, tuple[int, int, int, int, int, int]] = {}


@dataclass(frozen=True, slots=True)
class SlotReference:
    """Precomputed normalized reference for a 6-slot skill bar (0..6 occupied)."""

    raw_bytes: bytes
    raw_tuple: tuple[bytes, ...]
    count: int
    peaks: tuple[int, ...]
    shapes: tuple[tuple[bytes, int], ...]


def _extract_buffer_ptr(buf: Any) -> tuple[Any, int] | None:
    """Return a ctypes pointer + length for a contiguous bytes/bytearray/memoryview."""
    if isinstance(buf, bytes):
        return c.c_char_p(buf), len(buf)
    if isinstance(buf, bytearray):
        if not buf:
            return None
        return c.byref(c.c_ubyte.from_buffer(buf)), len(buf)
    try:
        view = memoryview(buf).cast("B")
    except TypeError:
        return None
    if not view or not view.c_contiguous:
        return None
    if not view.readonly:
        return c.byref(c.c_ubyte.from_buffer(view)), len(view)
    if type(view.obj) is bytes and len(view.obj) == len(view):
        return c.c_char_p(view.obj), len(view)
    return None


def _resolve_rail_target(
    frame_or_buf: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
) -> tuple[bytes | bytearray | memoryview, int, int, tuple[int, ...], tuple[int, ...], int, int]:
    """Normalize CaptureFrame, PIL.Image, or raw buffer into rail-sampling coordinates."""
    # Duck-type roi_capture.CaptureFrame to avoid circular import overhead.
    layout = getattr(frame_or_buf, "layout", None)
    if layout is not None and hasattr(frame_or_buf, "buffer"):
        lid = id(layout)
        cached = _LAYOUT_RAIL_CACHE.get(lid)
        if cached is None:
            by_name = layout.by_name
            r0 = by_name["rail_0l"]
            rx = tuple(by_name[f"rail_{i}{s}"].dst_x for i in range(3) for s in ("l", "r"))
            ry = tuple(by_name[f"rail_{i}{s}"].dst_y for i in range(3) for s in ("l", "r"))
            cached = (layout.stride, rx, ry, r0.w, r0.h)
            if len(_LAYOUT_RAIL_CACHE) > 32:
                _LAYOUT_RAIL_CACHE.clear()
            _LAYOUT_RAIL_CACHE[lid] = cached
        stride, rx, ry, rw, rh = cached
        return frame_or_buf.buffer, stride, 4, rx, ry, rw, rh

    if isinstance(frame_or_buf, Image.Image):
        img = frame_or_buf.convert("RGB") if frame_or_buf.mode != "RGB" else frame_or_buf
        w, h = img.size
        raw = img.tobytes()
        bpp = 3
        stride = w * 3
    else:
        raw = frame_or_buf
        fmt_l = fmt.lower()
        if fmt_l == "bgrx":
            bpp = 4
        elif fmt_l == "rgb":
            bpp = 3
        else:
            raise ValueError(f"unsupported_fmt:{fmt}")
        nbytes = len(raw)
        if width is None or height is None:
            if nbytes == BASE_WIDTH * BASE_HEIGHT * bpp:
                w, h = BASE_WIDTH, BASE_HEIGHT
            elif nbytes == BASE_WIDTH * WATCH_HEIGHT * bpp:
                w, h = BASE_WIDTH, WATCH_HEIGHT
            elif nbytes == SELECTED_CROP_W * SELECTED_CROP_H * bpp:
                w, h = SELECTED_CROP_W, SELECTED_CROP_H
            else:
                raise ValueError(f"cannot_infer_dimensions:{nbytes}")
        else:
            w, h = int(width), int(height)
        stride = w * bpp

    if (w, h) == (BASE_WIDTH, BASE_HEIGHT):
        return raw, stride, bpp, _FULL_RAIL_X, _FULL_RAIL_Y, RAIL_W, RAIL_H
    if (w, h) == (BASE_WIDTH, WATCH_HEIGHT):
        return raw, stride, bpp, _FULL_RAIL_X, _WATCH_RAIL_Y, RAIL_W, RAIL_H
    if (w, h) == (SELECTED_CROP_W, SELECTED_CROP_H):
        return raw, stride, bpp, _CROP_RAIL_X, _CROP_RAIL_Y, RAIL_W, RAIL_H
    raise ValueError(f"unsupported_rail_geometry:{w}x{h}")


def _resolve_hp_target(
    hp_strip: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
) -> tuple[bytes | bytearray | memoryview, int, int, int, int, int, int, int]:
    """Normalize HP strip input into ``(buf, stride, bpp, x0, y0, y1, step_x, count_x)``."""
    layout = getattr(hp_strip, "layout", None)
    if layout is not None and hasattr(hp_strip, "buffer"):
        lid = id(layout)
        cached = _LAYOUT_HP_CACHE.get(lid)
        if cached is None:
            r = layout.by_name["hp_strip"]
            y0 = r.dst_y + min(3, max(0, r.h - 1))
            y1 = r.dst_y + min(6, max(0, r.h - 1))
            step_x = max(1, round(5 * r.w / 270))
            count_x = min(54, max(4, (r.w + step_x - 1) // step_x))
            cached = (layout.stride, r.dst_x, y0, y1, step_x, count_x)
            if len(_LAYOUT_HP_CACHE) > 32:
                _LAYOUT_HP_CACHE.clear()
            _LAYOUT_HP_CACHE[lid] = cached
        stride, x0, y0, y1, step_x, count_x = cached
        return hp_strip.buffer, stride, 4, x0, y0, y1, step_x, count_x

    if isinstance(hp_strip, Image.Image):
        img = hp_strip.convert("RGB") if hp_strip.mode != "RGB" else hp_strip
        w, h = img.size
        raw = img.tobytes()
        bpp = 3
        stride = w * 3
    else:
        raw = hp_strip
        fmt_l = fmt.lower()
        if fmt_l == "bgrx":
            bpp = 4
        elif fmt_l == "rgb":
            bpp = 3
        else:
            raise ValueError(f"unsupported_fmt:{fmt}")
        nbytes = len(raw)
        if width is None or height is None:
            if nbytes == BASE_WIDTH * BASE_HEIGHT * bpp:
                w, h = BASE_WIDTH, BASE_HEIGHT
            elif nbytes == BASE_WIDTH * WATCH_HEIGHT * bpp:
                w, h = BASE_WIDTH, WATCH_HEIGHT
            elif nbytes == 270 * 12 * bpp:
                w, h = 270, 12
            else:
                raise ValueError(f"cannot_infer_hp_dimensions:{nbytes}")
        else:
            w, h = int(width), int(height)
        stride = w * bpp

    if (w, h) == (BASE_WIDTH, BASE_HEIGHT):
        return raw, stride, bpp, 940, 1247, 1250, 5, 54
    if (w, h) == (BASE_WIDTH, WATCH_HEIGHT):
        return raw, stride, bpp, 940, 947, 950, 5, 54
    if w >= 20 and h >= 2:
        y0 = min(3, h - 1) if h >= 7 else 0
        y1 = min(6, h - 1) if h >= 7 else h - 1
        step_x = 5 if w >= 270 else max(1, w // 54)
        count_x = min(54, (w + step_x - 1) // step_x)
        return raw, stride, bpp, 0, y0, y1, step_x, count_x
    raise ValueError(f"unsupported_hp_geometry:{w}x{h}")


def _normalize_slots_input(icons: Any) -> tuple[bytes, tuple[bytes, ...]] | None:
    """Validate and normalize 6-slot icons into ``(864B_flat, tuple_of_6_144B)``."""
    if hasattr(icons, "slot_icons_rgb"):
        icons = icons.slot_icons_rgb()
    if isinstance(icons, SlotReference):
        return icons.raw_bytes, icons.raw_tuple
    if isinstance(icons, (bytes, bytearray)) and len(icons) == ALL_SLOTS_SIZE:
        flat = bytes(icons)
        return flat, tuple(flat[i * SLOT_SIZE : (i + 1) * SLOT_SIZE] for i in range(6))
    if type(icons) in (tuple, list) and len(icons) == 6:
        if any(type(icon) is not bytes or len(icon) != SLOT_SIZE for icon in icons):
            return None
        tup = tuple(icons)
        return b"".join(tup), tup
    return None


# --- Pure Python implementations (100% reference + zero-dep fallback) ---


def _py_selected_card(
    data: bytes | bytearray | memoryview,
    stride: int,
    bpp: int,
    rail_x: tuple[int, ...],
    rail_y: tuple[int, ...],
    rail_w: int,
    rail_h: int,
) -> int | None:
    if bpp not in (3, 4) or rail_w <= 0 or rail_h < 461:
        raise ValueError("invalid_rail_geometry")
    row_bytes = rail_w * bpp
    r_off = 2 if bpp == 4 else 0
    b_off = 0 if bpp == 4 else 2
    buf = data if isinstance(data, (bytes, bytearray)) else bytes(data)
    _max = max
    _y_offs = RAIL_Y_OFFSETS

    matched: int | None = None
    for card in range(3):
        c0 = 0
        c1 = 0
        for side in (0, 1):
            idx = card * 2 + side
            x_byte = rail_x[idx] * bpp
            y_base = rail_y[idx]
            cnt = 0
            off = (y_base + 10) * stride + x_byte
            step = 10 * stride
            for _ in _y_offs:
                # Single strided slice C-level reject: skips inner loop if no R > 170.
                if _max(buf[off + r_off : off + row_bytes : bpp]) > 170:
                    end = off + row_bytes
                    p = off
                    while p < end:
                        r = buf[p + r_off]
                        if r > 170:
                            g = buf[p + 1]
                            if g > 120:
                                b = buf[p + b_off]
                                if r - b > 85 and g - b > 60:
                                    cnt += 1
                                    break
                        p += bpp
                off += step
            if side == 0:
                c0 = cnt
            else:
                c1 = cnt
        c_min = c0 if c0 < c1 else c1
        c_max = c1 if c0 < c1 else c0
        if c_min >= 35:
            if matched is not None:
                return None
            matched = card
        elif c_max > 10:
            return None
    return matched


def _py_menu_present(
    data: bytes | bytearray | memoryview,
    stride: int,
    bpp: int,
    rail_x: tuple[int, ...],
    rail_y: tuple[int, ...],
    rail_w: int,
    rail_h: int,
) -> bool:
    if bpp not in (3, 4) or rail_w <= 0 or rail_h < 461:
        raise ValueError("invalid_rail_geometry")
    row_bytes = rail_w * bpp
    r_off = 2 if bpp == 4 else 0
    b_off = 0 if bpp == 4 else 2
    buf = data if isinstance(data, (bytes, bytearray)) else bytes(data)

    gold_counts = [0] * 6
    structured_rails = 0

    for idx in range(6):
        x_byte = rail_x[idx] * bpp
        y0 = rail_y[idx]
        gold_rows = 0
        framed_rows = 0
        coherent = 0
        prev_framed = False
        prev_min = 0
        prev_max = 0

        for y_rel in RAIL_Y_OFFSETS:
            off = (y0 + y_rel) * stride + x_byte
            row = buf[off : off + row_bytes]
            row_min = 255
            row_max = 0
            row_gold = False
            for p in range(0, row_bytes, bpp):
                r = row[p + r_off]
                g = row[p + 1]
                b = row[p + b_off]
                if not row_gold and r > 170 and g > 120 and r - b > 85 and g - b > 60:
                    row_gold = True
                luma = (r * 77 + g * 150 + b * 29) >> 8
                if luma < row_min:
                    row_min = luma
                if luma > row_max:
                    row_max = luma
            if row_gold:
                gold_rows += 1
            is_framed = (row_max - row_min >= 32) and (row_min <= 75)
            if is_framed:
                framed_rows += 1
                if (
                    prev_framed
                    and abs(row_max - prev_max) <= 18
                    and abs(row_min - prev_min) <= 18
                ):
                    coherent += 1
            prev_framed = is_framed
            prev_min = row_min
            prev_max = row_max

        gold_counts[idx] = gold_rows
        if framed_rows >= 30 and coherent >= 26:
            structured_rails += 1

    matched: int | None = None
    gold_ambiguous = False
    for card in range(3):
        a = gold_counts[card * 2]
        b = gold_counts[card * 2 + 1]
        c_min = a if a < b else b
        c_max = b if a < b else a
        if c_min >= 35:
            if matched is not None:
                gold_ambiguous = True
                break
            matched = card
        elif c_max > 10:
            gold_ambiguous = True
            break

    return (not gold_ambiguous and matched is not None) or structured_rails >= 5


def _py_count_slots(icons_tup: tuple[bytes, ...]) -> int | None:
    count = 0
    for index, icon in enumerate(icons_tup):
        mn = min(icon)
        mx = max(icon)
        sm = sum(icon)
        if mn >= 22 and mx <= 39 and 28 * SLOT_SIZE <= sm <= 32 * SLOT_SIZE:
            continue
        contrast = mx - mn
        if (
            count != index
            or contrast < 65
            or (
                sm < 35 * SLOT_SIZE
                and contrast < 130
                and (contrast < 95 or sum(1 for v in icon if v > 65) < 16)
            )
        ):
            return None
        for other in icons_tup[:count]:
            if sum(abs(x - y) for x, y in zip(icon, other)) < 12 * SLOT_SIZE:
                return None
        count += 1
    return count


def prepare_slot_reference(icons: Any) -> SlotReference | None:
    """Build a normalized 6-slot reference supporting ``count in 0..6``."""
    norm = _normalize_slots_input(icons)
    if norm is None:
        return None
    flat, tup = norm
    count = _py_count_slots(tup)
    if count is None:
        return None
    peaks: list[int] = []
    shapes: list[tuple[bytes, int]] = []
    for icon in tup[:count]:
        peak = max(icon)
        if peak < 65:
            return None
        pixels = icon.translate(_SCALE_LUT[peak])
        has_texture = False
        for ch in range(3):
            vals = sorted(pixels[ch::3])
            if vals[-4] - vals[3] >= 32:
                has_texture = True
                break
        if not has_texture:
            return None
        sq_norm = sumprod(pixels, pixels)
        for prev_pixels, prev_sq in shapes:
            if sq_norm + prev_sq - 2 * sumprod(pixels, prev_pixels) <= SLOT_SIZE * 12 * 12:
                return None
        peaks.append(peak)
        shapes.append((pixels, sq_norm))
    return SlotReference(
        raw_bytes=flat,
        raw_tuple=tup,
        count=count,
        peaks=tuple(peaks),
        shapes=tuple(shapes),
    )


def _py_same_slots_dimmed(ref_icons: Any, cur_icons: Any) -> bool:
    ref = ref_icons if isinstance(ref_icons, SlotReference) else prepare_slot_reference(ref_icons)
    if ref is None:
        return False
    norm_cur = _normalize_slots_input(cur_icons)
    if norm_cur is None:
        return False
    cur_flat, cur_tup = norm_cur
    if cur_flat == ref.raw_bytes:
        return True
    cur = cur_icons if isinstance(cur_icons, SlotReference) else prepare_slot_reference(cur_tup)
    if cur is None or cur.count != ref.count:
        return False
    for i in range(ref.count):
        p_a, p_b = ref.peaks[i], cur.peaks[i]
        lo, hi = (p_a, p_b) if p_a <= p_b else (p_b, p_a)
        if hi > 2 * lo:
            return False
        pix_a, sq_a = ref.shapes[i]
        pix_b, sq_b = cur.shapes[i]
        if sq_a + sq_b - 2 * sumprod(pix_a, pix_b) > SLOT_SIZE * 4 * 4:
            return False
        if any(abs(x - y) > 16 for x, y in zip(pix_a, pix_b)):
            return False
    for a_slot, b_slot in zip(ref.raw_tuple[ref.count :], cur.raw_tuple[cur.count :]):
        if sum(abs(x - y) for x, y in zip(a_slot, b_slot)) >= 10 * SLOT_SIZE:
            return False
    return True


def _py_low_health_sum(
    data: bytes | bytearray | memoryview,
    stride: int,
    bpp: int,
    x0: int,
    y0: int,
    y1: int,
    step_x: int,
    count_x: int,
    red_min: int,
    gb_max: int,
    dark_max: int,
) -> int | None:
    if bpp not in (3, 4) or count_x < 4 or count_x > 512 or step_x <= 0:
        raise ValueError("invalid_hp_geometry")
    r_off = 2 if bpp == 4 else 0
    b_off = 0 if bpp == 4 else 2
    buf = data if isinstance(data, (bytes, bytearray)) else bytes(data)

    fills = [0, 0]
    for ri, y in enumerate((y0, y1)):
        base = y * stride
        red_flags = [False] * count_x
        dark_flags = [False] * count_x
        red_count = 0
        last_red = -1
        for j in range(count_x):
            off = base + (x0 + j * step_x) * bpp
            r = buf[off + r_off]
            g = buf[off + 1]
            b = buf[off + b_off]
            is_red = r > red_min and g < gb_max and b < gb_max
            is_dark = (not is_red) and r <= dark_max and g <= dark_max and b <= dark_max
            red_flags[j] = is_red
            dark_flags[j] = is_dark
            if is_red:
                red_count += 1
                last_red = j
        if red_count == 0:
            if sum(1 for d in dark_flags if not d) > 2:
                return None
            fills[ri] = 0
        else:
            if last_red >= 2 and not red_flags[0] and not red_flags[1]:
                return None
            non_red_before = sum(1 for j in range(last_red + 1) if not red_flags[j])
            non_dark_after = sum(1 for j in range(last_red + 2, count_x) if not dark_flags[j])
            if non_red_before > 2 or non_dark_after > 2:
                return None
            fills[ri] = last_red + 1

    if abs(fills[0] - fills[1]) > 3:
        return None
    return fills[0] + fills[1]


# --- Native Rust cdylib loader (ctypes.PyDLL) ---


class _NativePixels:
    """Trusted local Rust cdylib wrapper loaded via ``ctypes.PyDLL``."""

    def __init__(self, path: Path) -> None:
        # PyDLL holds the GIL so borrowing Python buffer pointers is race-free.
        lib = c.PyDLL(str(path.resolve()))
        u32p = c.POINTER(c.c_uint32)
        sz = c.c_size_t
        u32 = c.c_uint32
        u8 = c.c_uint8
        i32 = c.c_int32

        self.selected_fn = lib.ss_selected_card_v1
        self.selected_fn.argtypes = [c.c_void_p, sz, sz, u8, u32p, u32p, u32, u32]
        self.selected_fn.restype = i32

        self.menu_fn = lib.ss_menu_present_v1
        self.menu_fn.argtypes = [c.c_void_p, sz, sz, u8, u32p, u32p, u32, u32]
        self.menu_fn.restype = i32

        self.count_slots_fn = lib.ss_count_slots_v1
        self.count_slots_fn.argtypes = [c.c_void_p, sz]
        self.count_slots_fn.restype = i32

        self.same_slots_fn = lib.ss_same_slots_dimmed_v1
        self.same_slots_fn.argtypes = [c.c_void_p, c.c_void_p, sz]
        self.same_slots_fn.restype = i32

        self.hp_fn = lib.ss_low_health_ratio_v1
        self.hp_fn.argtypes = [c.c_void_p, sz, sz, u8, u32, u32, u32, u32, u32, u8, u8, u8]
        self.hp_fn.restype = i32

        self._rail_cache: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[Any, Any]] = {}
        self._self_test()

    def _rail_arrays(
        self, rx: tuple[int, ...], ry: tuple[int, ...]
    ) -> tuple[Any, Any]:
        key = (rx, ry)
        cached = self._rail_cache.get(key)
        if cached is None:
            cached = ((c.c_uint32 * 6)(*rx), (c.c_uint32 * 6)(*ry))
            self._rail_cache[key] = cached
        return cached

    def selected_card(
        self,
        data: Any,
        stride: int,
        bpp: int,
        rx: tuple[int, ...],
        ry: tuple[int, ...],
        rw: int,
        rh: int,
    ) -> int | None:
        ptr_info = _extract_buffer_ptr(data)
        if ptr_info is None:
            return _py_selected_card(data, stride, bpp, rx, ry, rw, rh)
        ptr, nbytes = ptr_info
        ax, ay = self._rail_arrays(rx, ry)
        rc = int(self.selected_fn(ptr, nbytes, stride, bpp, ax, ay, rw, rh))
        if rc == -2:
            raise ValueError("native_invalid_rail_geometry")
        return None if rc < 0 else rc

    def menu_present(
        self,
        data: Any,
        stride: int,
        bpp: int,
        rx: tuple[int, ...],
        ry: tuple[int, ...],
        rw: int,
        rh: int,
    ) -> bool:
        ptr_info = _extract_buffer_ptr(data)
        if ptr_info is None:
            return _py_menu_present(data, stride, bpp, rx, ry, rw, rh)
        ptr, nbytes = ptr_info
        ax, ay = self._rail_arrays(rx, ry)
        rc = int(self.menu_fn(ptr, nbytes, stride, bpp, ax, ay, rw, rh))
        if rc == -2:
            raise ValueError("native_invalid_rail_geometry")
        return rc == 1

    def count_slots(self, flat: bytes) -> int | None:
        rc = int(self.count_slots_fn(c.c_char_p(flat), len(flat)))
        if rc == -2:
            raise ValueError("native_invalid_slots")
        return None if rc < 0 else rc

    def same_slots_dimmed(self, ref_flat: bytes, cur_flat: bytes) -> bool:
        rc = int(self.same_slots_fn(c.c_char_p(ref_flat), c.c_char_p(cur_flat), len(ref_flat)))
        if rc == -2:
            raise ValueError("native_invalid_slots")
        return rc == 1

    def low_health_sum(
        self,
        data: Any,
        stride: int,
        bpp: int,
        x0: int,
        y0: int,
        y1: int,
        step_x: int,
        count_x: int,
        red_min: int,
        gb_max: int,
        dark_max: int,
    ) -> int | None:
        ptr_info = _extract_buffer_ptr(data)
        if ptr_info is None:
            return _py_low_health_sum(
                data, stride, bpp, x0, y0, y1, step_x, count_x, red_min, gb_max, dark_max
            )
        ptr, nbytes = ptr_info
        rc = int(
            self.hp_fn(
                ptr, nbytes, stride, bpp, x0, y0, y1, step_x, count_x, red_min, gb_max, dark_max
            )
        )
        if rc == -2:
            raise ValueError("native_invalid_hp_geometry")
        return None if rc < 0 else rc

    def _self_test(self) -> None:
        """Verify Rust cdylib matches Pure Python on startup before enabling."""
        # 1. Empty rails test
        buf = bytearray(96 * 470 * 4)
        rx = (0, 16, 32, 48, 64, 80)
        ry = (0, 0, 0, 0, 0, 0)
        if self.selected_card(buf, 96 * 4, 4, rx, ry, 16, 470) is not None:
            raise RuntimeError("native_selftest_selected_empty")
        if self.menu_present(buf, 96 * 4, 4, rx, ry, 16, 470) is not False:
            raise RuntimeError("native_selftest_menu_empty")
        # Paint gold rail on card 1
        for y in RAIL_Y_OFFSETS:
            for x in (32 + 4, 48 + 4):
                off = (y * 96 + x) * 4
                buf[off : off + 4] = bytes((20, 190, 230, 255))
        if self.selected_card(buf, 96 * 4, 4, rx, ry, 16, 470) != 1:
            raise RuntimeError("native_selftest_selected_card1")
        if self.menu_present(buf, 96 * 4, 4, rx, ry, 16, 470) is not True:
            raise RuntimeError("native_selftest_menu_gold")
        # 2. Slots test (count=0)
        empty_bar = bytes((24, 30, 37)) * (48 * 6)
        if self.count_slots(empty_bar) != 0:
            raise RuntimeError("native_selftest_slots_zero")
        if not self.same_slots_dimmed(empty_bar, empty_bar):
            raise RuntimeError("native_selftest_same_zero")
        # 3. HP strip test (6 red + 48 dark -> sum 12)
        hp = bytearray(270 * 12 * 4)
        for y in (3, 6):
            for j in range(54):
                off = (y * 270 + j * 5) * 4
                hp[off : off + 4] = (
                    bytes((10, 15, 180, 255)) if j < 6 else bytes((20, 20, 20, 255))
                )
        if self.low_health_sum(hp, 270 * 4, 4, 0, 3, 6, 5, 54, 85, 45, 75) != 12:
            raise RuntimeError("native_selftest_hp")


_NATIVE: _NativePixels | None = None
_NATIVE_CHECKED = False


def load_native(path: Path | str = _DEFAULT_SO_PATH) -> _NativePixels | None:
    """Explicitly load and self-test a local ``libss_pixels.so`` build."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        return _NativePixels(p)
    except Exception:
        return None


def _get_native(backend: str = "auto") -> _NativePixels | None:
    global _NATIVE, _NATIVE_CHECKED
    if backend == "python":
        return None
    if backend not in ("auto", "rust"):
        raise ValueError(f"unknown_backend:{backend}")
    if not _NATIVE_CHECKED:
        _NATIVE = load_native(_DEFAULT_SO_PATH)
        _NATIVE_CHECKED = True
    if backend == "rust" and _NATIVE is None:
        raise RuntimeError(f"rust_backend_unavailable:{_DEFAULT_SO_PATH}")
    return _NATIVE


def native_available() -> bool:
    """True iff the verified Rust ``cdylib`` is loaded and ready."""
    return _get_native("auto") is not None


def active_backend() -> str:
    """Return ``'rust'`` when the verified native cdylib is active, else ``'python'``."""
    return "rust" if native_available() else "python"


# --- Public API ---


def selected_card(
    frame_or_buf: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
    backend: str = "auto",
) -> int | None:
    """Fast replacement for ``control_live.selected()``. Returns 0, 1, 2, or None."""
    data, stride, bpp, rx, ry, rw, rh = _resolve_rail_target(
        frame_or_buf, width=width, height=height, fmt=fmt
    )
    native = _get_native(backend)
    if native is not None:
        return native.selected_card(data, stride, bpp, rx, ry, rw, rh)
    return _py_selected_card(data, stride, bpp, rx, ry, rw, rh)


def menu_present(
    frame_or_buf: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
    backend: str = "auto",
) -> bool:
    """Structural 3-card menu frame/panel detector (distinguishes menu vs 3D arena without OCR)."""
    data, stride, bpp, rx, ry, rw, rh = _resolve_rail_target(
        frame_or_buf, width=width, height=height, fmt=fmt
    )
    native = _get_native(backend)
    if native is not None:
        return native.menu_present(data, stride, bpp, rx, ry, rw, rh)
    return _py_menu_present(data, stride, bpp, rx, ry, rw, rh)


def count_slots(icons: Any, *, backend: str = "auto") -> int | None:
    """Count contiguous occupied skill slots in ``0..6`` (None if invalid/ambiguous)."""
    norm = _normalize_slots_input(icons)
    if norm is None:
        return None
    flat, tup = norm
    native = _get_native(backend)
    if native is not None:
        return native.count_slots(flat)
    return _py_count_slots(tup)


def same_slots_dimmed(
    ref_icons: Any,
    cur_icons: Any,
    *,
    backend: str = "auto",
) -> bool:
    """Verify two 6-slot bars match under cooldown dimming, supporting ``count in 0..6``."""
    native = _get_native(backend)
    if native is not None:
        norm_a = _normalize_slots_input(ref_icons)
        norm_b = _normalize_slots_input(cur_icons)
        if norm_a is None or norm_b is None:
            return False
        return native.same_slots_dimmed(norm_a[0], norm_b[0])
    return _py_same_slots_dimmed(ref_icons, cur_icons)


def low_health_ratio(
    hp_strip: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
    red_min: int = 85,
    gb_max: int = 45,
    dark_max: int = 75,
    backend: str = "auto",
) -> float | None:
    """Calibratable red/dark HP bar ratio in ``0.0..1.0``, or ``None`` if obscured/invalid."""
    data, stride, bpp, x0, y0, y1, step_x, count_x = _resolve_hp_target(
        hp_strip, width=width, height=height, fmt=fmt
    )
    native = _get_native(backend)
    if native is not None:
        total = native.low_health_sum(
            data, stride, bpp, x0, y0, y1, step_x, count_x, red_min, gb_max, dark_max
        )
    else:
        total = _py_low_health_sum(
            data, stride, bpp, x0, y0, y1, step_x, count_x, red_min, gb_max, dark_max
        )
    if total is None:
        return None
    return max(0.0, min(1.0, total / (2.0 * count_x)))


def is_low_health(
    hp_strip: Any,
    *,
    threshold: float = 12 / 54,
    min_ratio: float = 2 / 54,
    **kwargs: Any,
) -> bool:
    """Boolean low-health predicate calibrated to ``live.py::low_health()``."""
    ratio = low_health_ratio(hp_strip, **kwargs)
    return ratio is not None and min_ratio <= ratio <= threshold


# --- Fast (<50 us) interior pixel/variance bar-slot occupancy detector ---

_SLOT_CENTERS_X = (990, 1105, 1220, 1335, 1450, 1565)
_SLOT_Y0 = 1294
_SLOT_INTERIOR_ROWS = (8, 15, 22, 29, 36, 43)
_UNIT_144 = b"\x01" * 144
_LAYOUT_SLOT_CACHE: dict[int, tuple[bool, Any]] = {}


def _slot_sample_occupied(sample: bytes | bytearray) -> bool | None:
    """Classify one 144-byte interior RGB sample as occupied (True), empty (False), or uncertain (None)."""
    n = len(sample)
    if n == 0:
        return None
    sm = sumprod(sample, _UNIT_144) if n == 144 else sum(sample)
    sq = sumprod(sample, sample)
    n2 = n * n
    var_n2 = n * sq - sm * sm
    contrast = max(sample) - min(sample)
    # Uniform bright flash / overlay: neither dark empty slot box nor textured skill icon.
    if sm > 95 * n and contrast < 32 and var_n2 < 85 * n2:
        return None
    # Dark empty box: low mean, low variance, low contrast.
    if sm < 72 * n and var_n2 < 140 * n2 and contrast < 48:
        return False
    # Textured icon (including Lv 1 icons, dark Void/Shadow icons, and 35% cooldown dim).
    if var_n2 >= 140 * n2 or (contrast >= 48 and var_n2 >= 85 * n2):
        return True
    return False if (sm <= 72 * n and contrast < 48) else None


def _build_layout_slot_spec(layout: Any) -> tuple[bool, Any]:
    stride = layout.stride
    by_name = layout.by_name
    if any(f"slot_{i}" not in by_name for i in range(6)):
        raise ValueError("missing_slot_regions")
    can_fast = all(by_name[f"slot_{i}"].w == 72 and by_name[f"slot_{i}"].h == 58 for i in range(6))
    if can_fast:
        rows_per_slot = []
        for i in range(6):
            r = by_name[f"slot_{i}"]
            base = r.dst_x * 4 + 40  # dx=10 px inside slot box (excludes borders & right gold diamond)
            rows_per_slot.append(tuple((r.dst_y + dy) * stride + base for dy in _SLOT_INTERIOR_ROWS))
        return True, tuple(rows_per_slot)
    scaled_specs = []
    for i in range(6):
        r = by_name[f"slot_{i}"]
        dx0 = max(0, min(r.w - 1, round(10 * r.w / 72)))
        dx1 = max(dx0 + 1, min(r.w, round(58 * r.w / 72)))
        xs = [dx0 + ((dx1 - dx0 - 1) * k) // 23 for k in range(24)]
        ys = [max(0, min(r.h - 1, round(dy * r.h / 58))) for dy in _SLOT_INTERIOR_ROWS]
        scaled_specs.append((r.dst_x, r.dst_y, xs, ys, stride))
    return False, tuple(scaled_specs)


def detect_bar_slots(
    frame_or_buf: Any,
    *,
    width: int | None = None,
    height: int | None = None,
    fmt: str = "bgrx",
) -> tuple[bool, ...] | None:
    """Fast (<50 us) interior pixel/variance occupancy check for all 6 skill-bar slots.

    Excludes slot outer borders and the gold ``+2`` skill-points diamond to the right
    of slot 6. Returns a 6-tuple of booleans (``True`` = occupied, ``False`` = dark
    empty box), or ``None`` when pixels are invalid or obscured by a bright uniform flash.
    """
    _sp = sumprod
    _u = _UNIT_144

    # Fast path 1: packed roi_capture.CaptureFrame (zero copy, layout-cached offsets).
    layout = getattr(frame_or_buf, "layout", None)
    if layout is not None and hasattr(frame_or_buf, "buffer"):
        lid = id(layout)
        spec_entry = _LAYOUT_SLOT_CACHE.get(lid)
        if spec_entry is None:
            try:
                spec_entry = _build_layout_slot_spec(layout)
            except (KeyError, ValueError, AttributeError):
                return None
            if len(_LAYOUT_SLOT_CACHE) > 32:
                _LAYOUT_SLOT_CACHE.clear()
            _LAYOUT_SLOT_CACHE[lid] = spec_entry
        can_fast, spec = spec_entry
        buf = frame_or_buf.buffer
        if can_fast:
            out: list[bool] = []
            for o0, o1, o2, o3, o4, o5 in spec:
                # 6 interior rows * 24 pixels -> 144 pure RGB bytes (48 B, 48 G, 48 R).
                s = (
                    buf[o0 : o0 + 192 : 8]
                    + buf[o1 + 1 : o1 + 193 : 8]
                    + buf[o2 + 2 : o2 + 194 : 8]
                    + buf[o3 + 2 : o3 + 194 : 8]
                    + buf[o4 + 1 : o4 + 193 : 8]
                    + buf[o5 : o5 + 192 : 8]
                )
                sm = _sp(s, _u)
                sq = _sp(s, s)
                var_n2 = 144 * sq - sm * sm
                contrast = max(s) - min(s)
                if sm > 13680 and contrast < 32 and var_n2 < 1762560:
                    return None
                if sm < 10368 and var_n2 < 2903040 and contrast < 48:
                    out.append(False)
                elif var_n2 >= 2903040 or (contrast >= 48 and var_n2 >= 1762560):
                    out.append(True)
                elif sm <= 10368 and contrast < 48:
                    out.append(False)
                else:
                    return None
            return tuple(out)
        out_scaled: list[bool] = []
        for dst_x, dst_y, xs, ys, stride in spec:
            sample = bytearray(144)
            pos = 0
            for ri, ry in enumerate(ys):
                ch_off = (0, 1, 2, 2, 1, 0)[ri]
                row_base = (dst_y + ry) * stride
                for rx in xs:
                    sample[pos] = buf[row_base + (dst_x + rx) * 4 + ch_off]
                    pos += 1
            cls = _slot_sample_occupied(sample)
            if cls is None:
                return None
            out_scaled.append(cls)
        return tuple(out_scaled)

    # Fast path 3: pre-extracted 6x144B RGB tuple/list or 864B flat buffer.
    if (
        (isinstance(frame_or_buf, (bytes, bytearray)) and len(frame_or_buf) == ALL_SLOTS_SIZE)
        or (
            type(frame_or_buf) in (tuple, list)
            and len(frame_or_buf) == 6
            and all(isinstance(ic, (bytes, bytearray)) and len(ic) == SLOT_SIZE for ic in frame_or_buf)
        )
    ):
        norm = _normalize_slots_input(frame_or_buf)
        if norm is None:
            return None
        _, tup = norm
        out_icons: list[bool] = []
        for ic in tup:
            cls = _slot_sample_occupied(ic)
            if cls is None:
                return None
            out_icons.append(cls)
        return tuple(out_icons)

    # Fast path 2: raw 2560x1440 / 2560x970 BGRX/RGB buffer or PIL.Image.
    if isinstance(frame_or_buf, Image.Image):
        img = frame_or_buf.convert("RGB") if frame_or_buf.mode != "RGB" else frame_or_buf
        w, h = img.size
        buf_raw: bytes | bytearray = img.tobytes()
        bpp = 3
    else:
        fmt_l = fmt.lower()
        if fmt_l == "bgrx":
            bpp = 4
        elif fmt_l == "rgb":
            bpp = 3
        else:
            return None
        buf_raw = frame_or_buf if isinstance(frame_or_buf, (bytes, bytearray)) else bytes(frame_or_buf)
        nbytes = len(buf_raw)
        if width is None or height is None:
            if nbytes == BASE_WIDTH * BASE_HEIGHT * bpp:
                w, h = BASE_WIDTH, BASE_HEIGHT
            elif nbytes == BASE_WIDTH * WATCH_HEIGHT * bpp:
                w, h = BASE_WIDTH, WATCH_HEIGHT
            else:
                return None
        else:
            w, h = int(width), int(height)

    if (w, h) == (BASE_WIDTH, BASE_HEIGHT):
        y_base = _SLOT_Y0
    elif (w, h) == (BASE_WIDTH, WATCH_HEIGHT):
        y_base = _SLOT_Y0 - WATCH_Y_OFFSET
    else:
        return None
    stride = w * bpp
    r_off = 2 if bpp == 4 else 0
    b_off = 0 if bpp == 4 else 2
    span = 48 * bpp
    step = 2 * bpp
    out_raw: list[bool] = []
    for sx in _SLOT_CENTERS_X:
        x_byte = (sx - 36 + 10) * bpp
        o0 = (y_base + 8) * stride + x_byte
        o1 = (y_base + 15) * stride + x_byte
        o2 = (y_base + 22) * stride + x_byte
        o3 = (y_base + 29) * stride + x_byte
        o4 = (y_base + 36) * stride + x_byte
        o5 = (y_base + 43) * stride + x_byte
        s = (
            buf_raw[o0 + b_off : o0 + span + b_off : step]
            + buf_raw[o1 + 1 : o1 + span + 1 : step]
            + buf_raw[o2 + r_off : o2 + span + r_off : step]
            + buf_raw[o3 + r_off : o3 + span + r_off : step]
            + buf_raw[o4 + 1 : o4 + span + 1 : step]
            + buf_raw[o5 + b_off : o5 + span + b_off : step]
        )
        cls = _slot_sample_occupied(s)
        if cls is None:
            return None
        out_raw.append(cls)
    return tuple(out_raw)


def count_bar_slots(frame_or_buf: Any, **kwargs: Any) -> int | None:
    """Count left-packed occupied skill-bar slots (0..6), or ``None`` if uncertain/non-contiguous."""
    occ = detect_bar_slots(frame_or_buf, **kwargs)
    if occ is None:
        return None
    seen_empty = False
    count = 0
    for flag in occ:
        if flag:
            if seen_empty:
                return None
            count += 1
        else:
            seen_empty = True
    return count


def format_bar_slots(slots_occupied: int | None, known_names: Any = ()) -> list[str]:
    """Build a clean skill-bar name list without stale overflow names.

    Visibly occupied slots lacking a confirmed template/OCR match use
    ``"occupied_slot_<n>"`` (1-indexed). Empty slots are never populated.
    """
    if slots_occupied is None:
        return [str(n) for n in (known_names or ()) if n][:6]
    n = max(0, min(6, int(slots_occupied)))
    names = [str(x) for x in (known_names or ()) if x]
    if len(names) > n:
        names = []
    out: list[str] = []
    for i in range(n):
        if i < len(names) and names[i] and not names[i].startswith("occupied_slot_"):
            out.append(names[i])
        else:
            out.append(f"occupied_slot_{i + 1}")
    return out
