"""Single-roundtrip XComposite staging-pixmap ROI capture for Soulstone Survivors.

Zero-copy MIT-SHM ROI frame capture pattern:
  - Packs all needed Soulstone 2560x1440 regions via batched server-side
    ``XCopyArea`` into a private staging pixmap.
  - Performs **one** compact ``XGetImage`` per frame (two profiles: ultra-small
    ``fast_probe`` and OCR-complete ``full_menu``).
  - Integrates ``XDamage`` tear detection (``changed_during_read``),
    ``FocusChangeMask`` / ``StructureNotifyMask`` draining, and ``zlib.crc32``
    frame deduplication.
  - Exposes PIL / BGRX slices compatible with ``watch.py``, ``rapid.py``,
    ``control_live.py``, and ``pixel_fast.py``, plus a deterministic
    ``SyntheticCaptureBackend`` for offline tests.
"""
from __future__ import annotations

import ctypes as c
from dataclasses import dataclass
from time import monotonic_ns
from typing import Any
import zlib

from PIL import Image


BASE_WIDTH = 2560
BASE_HEIGHT = 1440
WATCH_Y_OFFSET = 300
WATCH_HEIGHT = 970

CENTERS = (712, 1280, 1848)
SLOT_CENTERS = (990, 1105, 1220, 1335, 1450, 1565)

# X11 event masks & event types
_STRUCTURE_NOTIFY_MASK = 1 << 17
_FOCUS_CHANGE_MASK = 1 << 21
_PROPERTY_CHANGE_MASK = 1 << 22
_EVENT_MASK = _STRUCTURE_NOTIFY_MASK | _FOCUS_CHANGE_MASK | _PROPERTY_CHANGE_MASK
_FOCUS_IN = 9
_FOCUS_OUT = 10
_XDAMAGE_REPORT_NON_EMPTY = 3
_ZPIXMAP = 2

# Canonical 2560x1440 full-window ROI rectangles: (x0, y0, x1, y1)
ROIS: dict[str, tuple[int, int, int, int]] = {
    # Full head strip (matches sampler.HEAD shifted by +300)
    "head": (460, 339, 2100, 368),
    # 3 individual card head segments for tight fast_probe packing
    "head_0": (462, 339, 962, 368),
    "head_1": (1030, 339, 1530, 368),
    "head_2": (1598, 339, 2098, 368),
    # 3 card title strips (live.py: (cx-250, 28, cx+250, 82) + 300)
    "title_0": (462, 328, 962, 382),
    "title_1": (1030, 328, 1530, 382),
    "title_2": (1598, 328, 2098, 382),
    # 3 card detail blocks (live.py: (cx-245, 82, cx+245, 430) + 300)
    "detail_0": (467, 382, 957, 730),
    "detail_1": (1035, 382, 1525, 730),
    "detail_2": (1603, 382, 2093, 730),
    # Passive reroll prompt & T button (rapid.py + 300)
    "t_button": (1523, 1028, 1565, 1070),
    "t_prompt": (1010, 1010, 1518, 1080),
    # HUD boxes (exact match to control_live.py full-window boxes)
    "resources": (2112, 658, 2560, 995),
    "hud_label": (2200, 338, 2440, 405),
    "hud_points": (2280, 490, 2360, 580),
    "hud_level": (10, 1388, 78, 1440),
    "hud_timer": (2388, 68, 2512, 119),
    # Wider top-right clock region covering standard maps, Unholy Cathedral, and
    # Titan Hunt (purple emblem + vial counter left of clock, hourglass right).
    "hud_timer_wide": (2312, 60, 2532, 136),
    "hud_select": (2260, 1090, 2445, 1180),
    "hud_key": (2445, 1116, 2504, 1160),
    # Low-health central red bar strip (live.py: y=947,950 x=940..1210 + 300)
    "combat": (1120,560,1440,880),
    "hp_bar": (932, 1247, 1622, 1249),
    "hp_band": (932, 1241, 1622, 1255),
    "hp_strip": (940, 1244, 1210, 1256),
}

# 6 skill bar slots (control_live.bar: (cx-36, 1294, cx+36, 1352))
for _idx, _sx in enumerate(SLOT_CENTERS):
    ROIS[f"slot_{_idx}"] = (_sx - 36, 1294, _sx + 36, 1352)

# 6 vertical card selection & frame rails (dx in 264..279 on each side, y in 400..870)
for _idx, _cx in enumerate(CENTERS):
    ROIS[f"rail_{_idx}l"] = (_cx - 279, 400, _cx - 263, 870)
    ROIS[f"rail_{_idx}r"] = (_cx + 264, 400, _cx + 280, 870)


FAST_PROBE_NAMES: tuple[str, ...] = (
    "rail_0l",
    "rail_0r",
    "rail_1l",
    "rail_1r",
    "rail_2l",
    "rail_2r",
    "head_0",
    "head_1",
    "head_2",
    "slot_0",
    "slot_1",
    "slot_2",
    "slot_3",
    "slot_4",
    "slot_5",
    "hud_label",
    "hud_points",
    "hud_level",
    "hud_timer",
    "hud_timer_wide",
    "hud_select",
    "hud_key",
    "hp_strip",
    "hp_bar",
    "hp_band",
    "t_button",
)

FULL_MENU_NAMES: tuple[str, ...] = (
    "rail_0l",
    "rail_0r",
    "rail_1l",
    "rail_1r",
    "rail_2l",
    "rail_2r",
    "head",
    "title_0",
    "title_1",
    "title_2",
    "detail_0",
    "detail_1",
    "detail_2",
    "t_prompt",
    "resources",
    "t_button",
    "slot_0",
    "slot_1",
    "slot_2",
    "slot_3",
    "slot_4",
    "slot_5",
    "hud_label",
    "hud_points",
    "hud_level",
    "hud_timer",
    "hud_timer_wide",
    "hud_select",
    "hud_key",
    "hp_strip",
    "hp_bar",
    "hp_band",
)


@dataclass(frozen=True, slots=True)
class PackedRegion:
    """Mapping from source window rectangle to destination atlas rectangle."""

    name: str
    src_x: int
    src_y: int
    w: int
    h: int
    dst_x: int
    dst_y: int

    @property
    def src_box(self) -> tuple[int, int, int, int]:
        return (self.src_x, self.src_y, self.src_x + self.w, self.src_y + self.h)

    @property
    def dst_box(self) -> tuple[int, int, int, int]:
        return (self.dst_x, self.dst_y, self.dst_x + self.w, self.dst_y + self.h)

    @property
    def byte_count(self) -> int:
        return self.w * self.h * 4


@dataclass(frozen=True, slots=True)
class AtlasLayout:
    """Compact non-overlapping staging-pixmap atlas for one capture profile."""

    profile: str
    width: int
    height: int
    regions: tuple[PackedRegion, ...]
    by_name: dict[str, PackedRegion]
    staged_bytes: int

    @property
    def stride(self) -> int:
        return self.width * 4

    @property
    def readback_bytes(self) -> int:
        return self.width * self.height * 4


def _build_layout(
    profile: str,
    names: tuple[str, ...],
    *,
    shelf_width: int,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    win_width: int = BASE_WIDTH,
    win_height: int = BASE_HEIGHT,
) -> AtlasLayout:
    """Deterministic two-zone packer: tall rails on the left, shelf-packed ROIs on the right."""
    rail_names = [n for n in names if n.startswith("rail_")]
    other_names = [n for n in names if not n.startswith("rail_")]

    def scaled_rect(name: str) -> tuple[int, int, int, int]:
        x0, y0, x1, y1 = ROIS[name]
        sx0 = max(0, min(win_width - 1, round(x0 * scale_x)))
        sy0 = max(0, min(win_height - 1, round(y0 * scale_y)))
        sx1 = max(sx0 + 1, min(win_width, round(x1 * scale_x)))
        sy1 = max(sy0 + 1, min(win_height, round(y1 * scale_y)))
        return sx0, sy0, sx1 - sx0, sy1 - sy0

    packed: list[PackedRegion] = []
    rail_x = 0
    rail_max_h = 0
    for name in rail_names:
        sx, sy, w, h = scaled_rect(name)
        packed.append(PackedRegion(name, sx, sy, w, h, rail_x, 0))
        rail_x += w
        rail_max_h = max(rail_max_h, h)

    # The 690x2 health bar and 690x14 band fit below the rails instead of
    # forcing the entire fast atlas to be 96 pixels wider.
    footer_names = [
        n for n in ("hp_bar", "hp_band")
        if profile == "fast_probe" and n in other_names
    ]
    for fn in footer_names:
        other_names.remove(fn)

    # Sort non-rail ROIs by descending height for tight shelf packing.
    sized = [(name, *scaled_rect(name)) for name in other_names]
    sized.sort(key=lambda item: (-item[4], -item[3], item[0]))

    # Place shelves starting at x = rail_x; if a wide ROI exceeds shelf_width, expand width.
    max_other_w = max((item[3] for item in sized), default=0)
    right_limit = max(shelf_width, rail_x + max_other_w)
    cur_x = rail_x
    cur_y = 0
    row_h = 0
    max_x = rail_x
    max_y = rail_max_h

    for name, sx, sy, w, h in sized:
        if cur_x + w > right_limit:
            cur_y += row_h
            cur_x = rail_x if cur_y < rail_max_h else 0
            row_h = 0
        if cur_x + w > right_limit:
            right_limit = cur_x + w
        packed.append(PackedRegion(name, sx, sy, w, h, cur_x, cur_y))
        cur_x += w
        row_h = max(row_h, h)
        max_x = max(max_x, cur_x)
        max_y = max(max_y, cur_y + row_h)

    for fn in footer_names:
        sx, sy, w, h = scaled_rect(fn)
        packed.append(PackedRegion(fn, sx, sy, w, h, 0, max_y))
        max_y += h
        max_x = max(max_x, w)

    # Align atlas width to 4 pixels for clean SIMD/stride alignment.
    atlas_w = ((max_x + 3) // 4) * 4
    atlas_h = max_y
    by_name = {r.name: r for r in packed}
    staged = sum(r.byte_count for r in packed)
    return AtlasLayout(
        profile=profile,
        width=atlas_w,
        height=atlas_h,
        regions=tuple(packed),
        by_name=by_name,
        staged_bytes=staged,
    )


FAST_PROBE_LAYOUT = _build_layout("fast_probe", FAST_PROBE_NAMES, shelf_width=608)
FULL_MENU_LAYOUT = _build_layout("full_menu", FULL_MENU_NAMES, shelf_width=2016)


def layout_for(
    profile: str,
    *,
    win_width: int = BASE_WIDTH,
    win_height: int = BASE_HEIGHT,
) -> AtlasLayout:
    """Return the canonical or resolution-scaled ``AtlasLayout`` for ``profile``."""
    if profile not in ("fast_probe", "full_menu"):
        raise ValueError(f"unknown_profile:{profile}")
    if (win_width, win_height) == (BASE_WIDTH, BASE_HEIGHT):
        return FAST_PROBE_LAYOUT if profile == "fast_probe" else FULL_MENU_LAYOUT
    scale_x = win_width / BASE_WIDTH
    scale_y = win_height / BASE_HEIGHT
    names = FAST_PROBE_NAMES if profile == "fast_probe" else FULL_MENU_NAMES
    shelf = round((608 if profile == "fast_probe" else 2016) * scale_x)
    return _build_layout(
        profile,
        names,
        shelf_width=max(64, shelf),
        scale_x=scale_x,
        scale_y=scale_y,
        win_width=win_width,
        win_height=win_height,
    )


@dataclass(slots=True)
class CaptureFrame:
    """One captured staging-atlas snapshot with zero-copy BGRX and PIL accessors."""

    profile: str
    layout: AtlasLayout
    buffer: bytearray
    seq: int
    captured_ns: int
    crc32: int
    duplicate: bool = False
    changed_during_read: bool = False
    focus_changed: bool = False
    window_events: tuple[int, ...] = ()
    staged_bytes: int = 0
    readback_bytes: int = 0
    skipped_clean: bool = False

    @property
    def valid(self) -> bool:
        """True iff the frame is complete, untorn, and free of focus changes."""
        return (
            not self.skipped_clean
            and not self.changed_during_read
            and not self.focus_changed
        )

    def has_region(self, name: str) -> bool:
        return name in self.layout.by_name

    def region_spec(self, name: str) -> PackedRegion:
        return self.layout.by_name[name]

    def bgrx_bytes(self, name: str) -> bytes:
        """Extract contiguous packed BGRX bytes for one named ROI."""
        r = self.layout.by_name[name]
        stride = self.layout.stride
        row_bytes = r.w * 4
        if r.w == self.layout.width:
            start = r.dst_y * stride
            return bytes(memoryview(self.buffer)[start : start + row_bytes * r.h])
        out = bytearray(row_bytes * r.h)
        src_view = memoryview(self.buffer)
        dst_view = memoryview(out)
        src_off = r.dst_y * stride + r.dst_x * 4
        dst_off = 0
        for _ in range(r.h):
            dst_view[dst_off : dst_off + row_bytes] = src_view[src_off : src_off + row_bytes]
            src_off += stride
            dst_off += row_bytes
        return bytes(out)

    def pil_image(self, name: str) -> Image.Image:
        """Return an RGB ``PIL.Image`` for a named ROI (compatible with watch/rapid/OCR)."""
        if name == "head" and "head" not in self.layout.by_name and "head_0" in self.layout.by_name:
            # Reconstruct full 1640x29 head strip from the 3 packed card heads.
            hx0, hy0, hx1, hy1 = ROIS["head"]
            img = Image.new("RGB", (hx1 - hx0, hy1 - hy0))
            for i in range(3):
                sub = self.layout.by_name[f"head_{i}"]
                img.paste(self.pil_image(f"head_{i}"), (sub.src_x - hx0, sub.src_y - hy0))
            return img
        r = self.layout.by_name[name]
        raw = self.bgrx_bytes(name)
        return Image.frombytes("RGB", (r.w, r.h), raw, "raw", "BGRX")

    def slot_icons_rgb(self) -> tuple[bytes, ...]:
        """Return 6× (8x6 RGB = 144 B) icons identical to ``control_live.bar()``."""
        return tuple(
            self.pil_image(f"slot_{i}").resize((8, 6)).tobytes() for i in range(6)
        )

    def to_watch_frame(self) -> Image.Image:
        """Assemble a ``(2560, 970)`` RGB PIL frame compatible with ``watch.py`` / ``live.read()``."""
        frame = Image.new("RGB", (BASE_WIDTH, WATCH_HEIGHT))
        for r in self.layout.regions:
            wy0 = r.src_y - WATCH_Y_OFFSET
            wy1 = wy0 + r.h
            if wy1 <= 0 or wy0 >= WATCH_HEIGHT:
                continue
            patch = self.pil_image(r.name)
            if wy0 < 0 or wy1 > WATCH_HEIGHT:
                crop_top = max(0, -wy0)
                crop_bot = min(r.h, WATCH_HEIGHT - wy0)
                patch = patch.crop((0, crop_top, r.w, crop_bot))
                wy0 = max(0, wy0)
            frame.paste(patch, (r.src_x, wy0))
        return frame

    def crop_window(self, box: tuple[int, int, int, int]) -> Image.Image | None:
        """Crop a full-window ``(x0, y0, x1, y1)`` box from any covering captured ROI."""
        x0, y0, x1, y1 = box
        for r in self.layout.regions:
            if (
                r.src_x <= x0
                and r.src_y <= y0
                and x1 <= r.src_x + r.w
                and y1 <= r.src_y + r.h
            ):
                img = self.pil_image(r.name)
                return img.crop((x0 - r.src_x, y0 - r.src_y, x1 - r.src_x, y1 - r.src_y))
        return None

    def crop(self, box: tuple[int, int, int, int]) -> Image.Image | None:
        """Crop a ``y=300``-relative box compatible with ``Sampler.crop()``."""
        x0, y0, x1, y1 = box
        return self.crop_window((x0, y0 + WATCH_Y_OFFSET, x1, y1 + WATCH_Y_OFFSET))


# --- X11 ctypes backend (XComposite + XCopyArea + XGetImage + XDamage) ---

_P, _U, _I, _L = c.c_void_p, c.c_ulong, c.c_int, c.c_long
_ref = c.byref


def _bind(lib: Any, name: str, restype: Any, *argtypes: Any) -> Any:
    fn = getattr(lib, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


class _XImage(c.Structure):
    _fields_ = [
        ("width", _I),
        ("height", _I),
        ("offset", _I),
        ("format", _I),
        ("data", _P),
        ("order", _I),
        ("unit", _I),
        ("bit_order", _I),
        ("pad", _I),
        ("depth", _I),
        ("stride", _I),
        ("bpp", _I),
    ]


class _XAnyEvent(c.Structure):
    _fields_ = [
        ("type", _I),
        ("serial", _U),
        ("send_event", _I),
        ("display", _P),
        ("window", _U),
    ]


class _XEvent(c.Union):
    _fields_ = [("xany", _XAnyEvent), ("pad", _L * 24)]


class X11StagingBackend:
    """Live Linux X11/XWayland backend using server-side XComposite staging pixmaps."""

    def __init__(self, xid: int, *, display_name: str | None = None) -> None:
        self.xid = int(xid)
        self.x11 = c.CDLL("libX11.so.6")
        self.comp = c.CDLL("libXcomposite.so.1")
        self.dmg = c.CDLL("libXdamage.so.1")

        self._failed = False
        self._err_cb = c.CFUNCTYPE(_I, _P, _P)(self._on_x_error)
        self._set_err = _bind(self.x11, "XSetErrorHandler", _P, _P)
        self._prev_err = self._set_err(self._err_cb)

        open_d = _bind(self.x11, "XOpenDisplay", _P, c.c_char_p)
        d_arg = None if display_name is None else display_name.encode("ascii")
        self.d = open_d(d_arg)
        if not self.d:
            self._set_err(self._prev_err)
            raise RuntimeError("x11_open_failed")

        self._close_d = _bind(self.x11, "XCloseDisplay", _I, _P)
        self._sync = _bind(self.x11, "XSync", _I, _P, _I)
        self._get_geo = _bind(self.x11, "XGetGeometry", _I, _P, _U, *([_P] * 7))
        self._select_input = _bind(self.x11, "XSelectInput", _I, _P, _U, _L)
        self._pending = _bind(self.x11, "XPending", _I, _P)
        self._next_event = _bind(self.x11, "XNextEvent", _I, _P, _P)
        self._create_pixmap = _bind(self.x11, "XCreatePixmap", _U, _P, _U, _I, _I, _I)
        self._free_pixmap = _bind(self.x11, "XFreePixmap", _I, _P, _U)
        self._create_gc = _bind(self.x11, "XCreateGC", _P, _P, _U, _U, _P)
        self._free_gc = _bind(self.x11, "XFreeGC", _I, _P, _P)
        self._set_exposures = _bind(self.x11, "XSetGraphicsExposures", _I, _P, _P, _I)
        self._copy_area = _bind(
            self.x11, "XCopyArea", _I, _P, _U, _U, _P, _I, _I, _I, _I, _I, _I
        )
        self._get_image = _bind(
            self.x11, "XGetImage", c.POINTER(_XImage), _P, _U, _I, _I, _I, _I, _U, _I
        )
        self._destroy_image = _bind(self.x11, "XDestroyImage", _I, _P)
        self._name_pixmap = _bind(self.comp, "XCompositeNameWindowPixmap", _U, _P, _U)
        self._dmg_query = _bind(self.dmg, "XDamageQueryExtension", _I, _P, _P, _P)
        self._dmg_create = _bind(self.dmg, "XDamageCreate", _U, _P, _U, _I)
        self._dmg_subtract = _bind(self.dmg, "XDamageSubtract", None, _P, _U, _U, _U)
        self._dmg_destroy = _bind(self.dmg, "XDamageDestroy", None, _P, _U)

        self.stage = 0
        self.gc = None
        self.damage = 0
        self.damage_event_base = 0
        self._stage_size = (0, 0)
        self.win_width = BASE_WIDTH
        self.win_height = BASE_HEIGHT
        self.depth = 24
        self._closed = False

        try:
            root, x, y, w, h, border, depth = _U(), _I(), _I(), _I(), _I(), _I(), _I()
            ok = self._get_geo(
                self.d, self.xid, *map(_ref, (root, x, y, w, h, border, depth))
            )
            self._sync(self.d, 0)
            if not ok or self._failed or depth.value not in (24, 32):
                raise RuntimeError("x11_geometry_invalid")
            self.win_width = int(w.value)
            self.win_height = int(h.value)
            self.depth = int(depth.value)

            base, err = _I(), _I()
            if not self._dmg_query(self.d, _ref(base), _ref(err)):
                raise RuntimeError("xdamage_unavailable")
            self.damage_event_base = int(base.value)
            self._select_input(self.d, self.xid, _EVENT_MASK)
            self.damage = int(self._dmg_create(self.d, self.xid, _XDAMAGE_REPORT_NON_EMPTY))
            self._sync(self.d, 0)
            if self._failed or not self.damage:
                raise RuntimeError("xdamage_create_failed")
            self._drain_events()
            self._dmg_subtract(self.d, self.damage, 0, 0)
            self._sync(self.d, 0)
        except BaseException:
            self.close()
            raise

    def _on_x_error(self, *_args: Any) -> int:
        self._failed = True
        return 0

    def _ensure_stage(self, width: int, height: int) -> None:
        if self.stage and self._stage_size[0] >= width and self._stage_size[1] >= height:
            return
        if self.gc:
            self._free_gc(self.d, self.gc)
            self.gc = None
        if self.stage:
            self._free_pixmap(self.d, self.stage)
            self.stage = 0
        self.stage = int(self._create_pixmap(self.d, self.xid, width, height, self.depth))
        self.gc = self._create_gc(self.d, self.stage, 0, None)
        if not self.stage or not self.gc:
            raise RuntimeError("staging_pixmap_failed")
        self._set_exposures(self.d, self.gc, 0)
        self._stage_size = (width, height)
        self._sync(self.d, 0)

    def _drain_events(self) -> tuple[bool, bool, tuple[int, ...]]:
        damaged = False
        focus_changed = False
        other: list[int] = []
        ev = _XEvent()
        while self._pending(self.d):
            self._next_event(self.d, _ref(ev))
            etype = int(ev.xany.type)
            if etype == self.damage_event_base:
                damaged = True
            elif etype in (_FOCUS_IN, _FOCUS_OUT):
                focus_changed = True
                other.append(etype)
            else:
                other.append(etype)
        return damaged, focus_changed, tuple(other)

    def read_atlas(
        self,
        layout: AtlasLayout,
        dest: bytearray,
        *,
        skip_if_clean: bool = False,
    ) -> dict[str, Any]:
        self._failed = False
        self._ensure_stage(layout.width, layout.height)
        pre_dmg, pre_focus, pre_events = self._drain_events()
        if skip_if_clean and not pre_dmg and not pre_focus and not pre_events:
            return {
                "skipped_clean": True,
                "changed_during_read": False,
                "focus_changed": False,
                "window_events": (),
                "staged_bytes": 0,
                "readback_bytes": 0,
            }
        self._dmg_subtract(self.d, self.damage, 0, 0)
        self._sync(self.d, 0)

        pix = int(self._name_pixmap(self.d, self.xid))
        if not pix or self._failed:
            raise RuntimeError("named_pixmap_failed")
        try:
            for r in layout.regions:
                self._copy_area(
                    self.d,
                    pix,
                    self.stage,
                    self.gc,
                    r.src_x,
                    r.src_y,
                    r.w,
                    r.h,
                    r.dst_x,
                    r.dst_y,
                )
            self._sync(self.d, 0)
            during_dmg, during_focus, during_events = self._drain_events()
            if during_dmg:
                self._dmg_subtract(self.d, self.damage, 0, 0)
            img = self._get_image(
                self.d,
                self.stage,
                0,
                0,
                layout.width,
                layout.height,
                _U(-1),
                _ZPIXMAP,
            )
            if not img or self._failed:
                raise RuntimeError("xgetimage_failed")
            try:
                v = img.contents
                expected_stride = layout.width * 4
                if (
                    not v.data
                    or v.width != layout.width
                    or v.height != layout.height
                    or v.bpp != 32
                    or v.order != 0
                    or v.stride != expected_stride
                ):
                    raise RuntimeError("ximage_format_mismatch")
                nbytes = expected_stride * layout.height
                src = (c.c_ubyte * nbytes).from_address(v.data)
                memoryview(dest)[:nbytes] = memoryview(src).cast("B")
            finally:
                self._destroy_image(img)
        finally:
            self._free_pixmap(self.d, pix)
            self._sync(self.d, 0)

        return {
            "skipped_clean": False,
            "changed_during_read": bool(during_dmg),
            "focus_changed": bool(pre_focus or during_focus),
            "window_events": pre_events + during_events,
            "staged_bytes": layout.staged_bytes,
            "readback_bytes": layout.readback_bytes,
        }

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.damage:
                self._dmg_destroy(self.d, self.damage)
            if self.gc:
                self._free_gc(self.d, self.gc)
            if self.stage:
                self._free_pixmap(self.d, self.stage)
            if self.d:
                self._close_d(self.d)
        finally:
            self._set_err(self._prev_err)
            self.damage = 0
            self.gc = None
            self.stage = 0
            self.d = None


class SyntheticCaptureBackend:
    """Deterministic offline capture backend executing the exact staging-atlas pack path."""

    def __init__(self, width: int = BASE_WIDTH, height: int = BASE_HEIGHT) -> None:
        self.win_width = int(width)
        self.win_height = int(height)
        self.screen = bytearray(self.win_width * self.win_height * 4)
        self._dirty = True
        self._damage_during_read_count = 0
        self._pending_focus = False
        self._pending_events: list[int] = []
        self.read_calls = 0

    def fill(self, r: int, g: int, b: int) -> None:
        px = bytes((b & 0xFF, g & 0xFF, r & 0xFF, 0xFF))
        self.screen[:] = px * (self.win_width * self.win_height)
        self._dirty = True

    def set_pixel(self, x: int, y: int, r: int, g: int, b: int) -> None:
        if 0 <= x < self.win_width and 0 <= y < self.win_height:
            off = (y * self.win_width + x) * 4
            self.screen[off] = b & 0xFF
            self.screen[off + 1] = g & 0xFF
            self.screen[off + 2] = r & 0xFF
            self.screen[off + 3] = 0xFF
            self._dirty = True

    def fill_rect(
        self,
        box: tuple[int, int, int, int],
        r: int,
        g: int,
        b: int,
    ) -> None:
        x0, y0, x1, y1 = box
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(self.win_width, x1), min(self.win_height, y1)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes((b & 0xFF, g & 0xFF, r & 0xFF, 0xFF)) * (x1 - x0)
        stride = self.win_width * 4
        view = memoryview(self.screen)
        row_len = len(row)
        for y in range(y0, y1):
            off = y * stride + x0 * 4
            view[off : off + row_len] = row
        self._dirty = True

    def paste_pil(self, image: Image.Image, xy: tuple[int, int] = (0, 0)) -> None:
        rgb = image.convert("RGB")
        w, h = rgb.size
        x0, y0 = xy
        raw_bgrx = rgb.tobytes("raw", "BGRX")
        src = memoryview(raw_bgrx)
        dst = memoryview(self.screen)
        src_stride = w * 4
        dst_stride = self.win_width * 4
        copy_w = min(w, self.win_width - x0)
        copy_h = min(h, self.win_height - y0)
        if copy_w <= 0 or copy_h <= 0:
            return
        n = copy_w * 4
        for row in range(copy_h):
            s_off = row * src_stride
            d_off = (y0 + row) * dst_stride + x0 * 4
            dst[d_off : d_off + n] = src[s_off : s_off + n]
        self._dirty = True

    def set_frame_bgrx(self, data: bytes | bytearray | memoryview) -> None:
        expected = self.win_width * self.win_height * 4
        if len(data) != expected:
            raise ValueError(f"expected {expected} BGRX bytes, got {len(data)}")
        self.screen[:] = data
        self._dirty = True

    def set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)

    def inject_damage_during_read(self, count: int = 1) -> None:
        self._damage_during_read_count += max(0, int(count))

    def inject_focus_change(self, event_type: int = _FOCUS_OUT) -> None:
        self._pending_focus = True
        self._pending_events.append(int(event_type))

    def inject_window_event(self, event_type: int) -> None:
        self._pending_events.append(int(event_type))

    def read_atlas(
        self,
        layout: AtlasLayout,
        dest: bytearray,
        *,
        skip_if_clean: bool = False,
    ) -> dict[str, Any]:
        if skip_if_clean and not self._dirty and not self._pending_focus and not self._pending_events:
            return {
                "skipped_clean": True,
                "changed_during_read": False,
                "focus_changed": False,
                "window_events": (),
                "staged_bytes": 0,
                "readback_bytes": 0,
            }
        self.read_calls += 1
        src_view = memoryview(self.screen)
        dst_view = memoryview(dest)
        src_stride = self.win_width * 4
        dst_stride = layout.stride
        for r in layout.regions:
            row_len = r.w * 4
            s_off = r.src_y * src_stride + r.src_x * 4
            d_off = r.dst_y * dst_stride + r.dst_x * 4
            for _ in range(r.h):
                dst_view[d_off : d_off + row_len] = src_view[s_off : s_off + row_len]
                s_off += src_stride
                d_off += dst_stride

        self._dirty = False
        torn = self._damage_during_read_count > 0
        if torn:
            self._damage_during_read_count -= 1
        focus = self._pending_focus
        events = tuple(self._pending_events)
        self._pending_focus = False
        self._pending_events.clear()
        return {
            "skipped_clean": False,
            "changed_during_read": torn,
            "focus_changed": focus,
            "window_events": events,
            "staged_bytes": layout.staged_bytes,
            "readback_bytes": layout.readback_bytes,
        }

    def close(self) -> None:
        pass


class RoiCapture:
    """High-level single-roundtrip ROI capture manager with crc32 deduplication."""

    def __init__(
        self,
        *,
        xid: int | None = None,
        backend: Any = None,
        display_name: str | None = None,
    ) -> None:
        if backend is not None:
            self._backend = backend
            self._owns_backend = False
        elif xid is not None:
            self._backend = X11StagingBackend(xid, display_name=display_name)
            self._owns_backend = True
        else:
            raise ValueError("RoiCapture requires either xid or backend")

        self.win_width = int(getattr(self._backend, "win_width", BASE_WIDTH))
        self.win_height = int(getattr(self._backend, "win_height", BASE_HEIGHT))
        self._layouts: dict[str, AtlasLayout] = {
            "fast_probe": layout_for(
                "fast_probe", win_width=self.win_width, win_height=self.win_height
            ),
            "full_menu": layout_for(
                "full_menu", win_width=self.win_width, win_height=self.win_height
            ),
        }
        if (self.win_width,self.win_height) == (2560,1440):
            self._layouts["combat"] = _build_layout("combat", (*FAST_PROBE_NAMES, "combat"), shelf_width=900)
        self._buffers: dict[str, bytearray] = {
            name: bytearray(layout.readback_bytes)
            for name, layout in self._layouts.items()
        }
        self._last_crc32: dict[str, int | None] = dict.fromkeys(self._layouts)
        self._seq = 0
        self.stats: dict[str, int] = {
            "captures": 0,
            "duplicates": 0,
            "tears": 0,
            "focus_changes": 0,
            "skipped_clean": 0,
            "staged_bytes": 0,
            "readback_bytes": 0,
        }

    def layout(self, profile: str = "fast_probe") -> AtlasLayout:
        return self._layouts[profile]

    def grab(
        self,
        profile: str = "fast_probe",
        *,
        skip_if_clean: bool = False,
        copy_buffer: bool = False,
    ) -> CaptureFrame:
        """Capture one packed atlas in a single roundtrip.

        Args:
            profile: ``"fast_probe"`` (compact 1.1 MB) or ``"full_menu"`` (OCR-complete).
            skip_if_clean: If True and no XDamage/window event occurred since last read,
                return a lightweight skipped frame without invoking XGetImage.
            copy_buffer: If True, return an independent ``bytearray`` copy instead of
                the reused per-profile buffer.
        """
        if profile not in self._layouts:
            raise ValueError(f"unknown_profile:{profile}")
        layout = self._layouts[profile]
        buf = self._buffers[profile]
        self._seq += 1
        meta = self._backend.read_atlas(layout, buf, skip_if_clean=skip_if_clean)
        stamp = monotonic_ns()

        if meta["skipped_clean"]:
            self.stats["skipped_clean"] += 1
            return CaptureFrame(
                profile=profile,
                layout=layout,
                buffer=bytearray(buf) if copy_buffer else buf,
                seq=self._seq,
                captured_ns=stamp,
                crc32=self._last_crc32[profile] or 0,
                duplicate=True,
                skipped_clean=True,
            )

        self.stats["captures"] += 1
        self.stats["staged_bytes"] += meta["staged_bytes"]
        self.stats["readback_bytes"] += meta["readback_bytes"]
        if meta["changed_during_read"]:
            self.stats["tears"] += 1
        if meta["focus_changed"]:
            self.stats["focus_changes"] += 1

        # Zero-copy CRC32 across the exact packed atlas buffer.
        checksum = zlib.crc32(memoryview(buf)[: layout.readback_bytes]) & 0xFFFFFFFF
        is_dup = (
            not meta["changed_during_read"]
            and not meta["focus_changed"]
            and self._last_crc32[profile] == checksum
        )
        if is_dup:
            self.stats["duplicates"] += 1
        if not meta["changed_during_read"]:
            self._last_crc32[profile] = checksum

        return CaptureFrame(
            profile=profile,
            layout=layout,
            buffer=bytearray(buf) if copy_buffer else buf,
            seq=self._seq,
            captured_ns=stamp,
            crc32=checksum,
            duplicate=is_dup,
            changed_during_read=bool(meta["changed_during_read"]),
            focus_changed=bool(meta["focus_changed"]),
            window_events=tuple(meta["window_events"]),
            staged_bytes=int(meta["staged_bytes"]),
            readback_bytes=int(meta["readback_bytes"]),
        )

    def grab_fast_probe(self, *, skip_if_clean: bool = False, copy_buffer: bool = False) -> CaptureFrame:
        return self.grab("fast_probe", skip_if_clean=skip_if_clean, copy_buffer=copy_buffer)

    def grab_full_menu(self, *, skip_if_clean: bool = False, copy_buffer: bool = False) -> CaptureFrame:
        return self.grab("full_menu", skip_if_clean=skip_if_clean, copy_buffer=copy_buffer)

    def reset_dedupe(self) -> None:
        self._last_crc32["fast_probe"] = None
        self._last_crc32["full_menu"] = None

    def close(self) -> None:
        if self._owns_backend:
            self._backend.close()

    def __enter__(self) -> "RoiCapture":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
