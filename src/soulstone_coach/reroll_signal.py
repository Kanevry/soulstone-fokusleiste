"""Read-only evidence for the 1.5d2 English reroll row.

Reported menu observations at 1100x619 put the count near (932,300)
and Reroll near (998,300), above Banish (y=337) and Lock Skill (371).
The split into fields is an estimate on the bridge's 2560x1440 canvas.
The bright strip was measured at level 3. Require separate session calibration.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from threading import Lock

REROLL_BOX = (2112, 658, 2536, 740)


_BADGE_PATTERN = r"0|[1-9][0-9]?|∞"


@dataclass(frozen=True)
class RerollSignal:
    available: bool = False
    key: str | None = None
    count: int | None = None
    label_ok: bool = True
    infinite: bool = False

    @property
    def has_infinite_reroll(self) -> bool:
        return self.infinite


UNKNOWN = RerollSignal(False, None, None, False)


def _field(row, ocr, left, right, pattern):
    # Sparse page mode drops isolated digits and letters. Use the same
    # single-line mode and confidence floor as live_bridge._ocr_label.
    crop = row.crop((left, 0, right, row.height))
    words = ocr.words(crop, 7)
    if len(words) != 1:
        return None
    x, y, confidence, word = words[0]
    if (0 <= x < crop.width and 0 <= y < crop.height and 85 <= confidence <= 100
            and re.fullmatch(pattern, word)):
        return word
    return None


def read_reroll(image, ocr) -> RerollSignal:
    """Expose partial evidence for diagnostics, never infer a binding or a zero."""
    try:
        if image.mode != "RGB" or image.size != (2560, 1440):
            return UNKNOWN
        row = image.crop(REROLL_BOX)
        digits = _field(row, ocr, 0, 110, _BADGE_PATTERN)
        label = _field(row, ocr, 110, 305, "Reroll")
        key = _field(row, ocr, 305, 424, "[A-Z]")
        # At 10 the isolated badge includes decorative strokes. In the full
        # row Tesseract separates all three words. Require exact agreement.
        # On level 15 only the isolated 8 survived. A complete row must
        # corroborate at least one independently recognized field.
        if key in (None, "R") and not (digits and label and key):
            strip = row.crop((0, 28, 424, 76)).convert("L")
            bright = strip.point(lambda v: 255 if v > 175 else 0).convert("RGB")
            for sample, offset in ((bright, 28), (row, 0)):
                words = sorted(ocr.words(sample, 7))
                if len(words) != 3:
                    continue
                (x, y, _, n), (lx, ly, _, title), (kx, ky, _, binding) = words
                if (title == "Reroll" and 30 <= x <= 63 and 340 <= kx <= 370
                        and all(85 <= conf <= 100 for _, _, conf, _ in words)
                        and (binding != "R" or (digits is not None and digits != n))):
                    return UNKNOWN
                if (30 <= x <= 63 and 145 <= lx <= 190 and 340 <= kx <= 370
                        and all(32 <= top + offset <= 54 and 85 <= conf <= 100
                                for _, top, conf, _ in words)
                        and max(y, ly, ky) - min(y, ly, ky) <= 10
                        and title == "Reroll" and binding == "R"
                        and (digits is None or n == digits)
                        and re.fullmatch(_BADGE_PATTERN, n)):
                    if digits is None and label is None:
                        # Level 3 decorations corrupt all three raw fields.
                        # Confirm the complete row independently on isolated bright fields.
                        if (_field(bright, ocr, 0, 110, _BADGE_PATTERN) != n
                                or _field(bright, ocr, 110, 305, "Reroll") != title
                                or _field(bright, ocr, 305, 424, "R") != binding):
                            return UNKNOWN
                    digits, label, key = n, title, binding
                    break
            # Variable menu backgrounds can erase an entire field. Require two
            # independent contrast cuts of this same frame, never a cached digit.
            if not (digits and label and key):
                readings = []
                # Exclude the card rail at x=7. Both badge digits lie inside x=25..85.
                for threshold in (150, 200):
                    mask = strip.point(lambda v: 255 if v > threshold else 0).convert("RGB")
                    reading = (_field(mask, ocr, 25, 86, _BADGE_PATTERN),
                               _field(mask, ocr, 110, 305, "Reroll"),
                               _field(mask, ocr, 305, 424, "R"))
                    if not all(reading) or (digits is not None and digits != reading[0]):
                        break
                    readings.append(reading)
                if len(readings) == 2 and readings[0] == readings[1]:
                    digits, label, key = readings[0]
        is_infinite = digits == "∞"
        count = None if (digits is None or is_infinite) else int(digits)
        available = label is not None and key == "R" and (is_infinite or (count is not None and count > 0))
        return RerollSignal(available, key, count, label is not None, is_infinite)
    except Exception:
        # A failed crop or OCR backend must not leave a previous reading active.
        return UNKNOWN


def _names(frame):
    if getattr(getattr(frame, "banish_signal", None), "mode", None) in ("target", "overlay"):
        return None
    signal = frame.reroll_signal
    if not (isinstance(signal, RerollSignal) and signal.label_ok is True
            and signal.key == "R" and type(signal.count) is int and 0 <= signal.count <= 99
            and signal.available is (signal.count > 0)
            and type(frame.rerolls_left) is int and frame.rerolls_left == signal.count
            and frame.stable is True and frame.in_menu is True
            and type(frame.level) is int and frame.level > 0
            and type(frame.skill_points) is int and 0 <= frame.skill_points <= 9
            and type(frame.captured_at) in (float, int) and math.isfinite(frame.captured_at)
            and frame.captured_at > 0 and frame.source in ("live", "simulator", "roi_capture")
            and getattr(frame, "focused", True) is True
            and isinstance(frame.offer_id, str) and frame.offer_id.strip()
            and len(frame.cards) == 3):
        return None
    names = []
    for card in frame.cards:
        name = card.get("name")
        if card.get("recognized") is not True or not isinstance(name, str) or not name.strip():
            return None
        names.append(" ".join(name.casefold().split()))
    # Hover, numerical detail changes and a mere permutation prove nothing.
    if len(set(names)) != 3 or set(names) & {"unklar", "unclear", "unknown", "?"}:
        return None
    return sorted(names)


def reroll_state(before, after) -> str:
    """Classify a pair without accumulating evidence across different frames."""
    try:
        old, new = _names(before), _names(after)
        if (not old or not new or before.rerolls_left <= 0
                or before.source != after.source or before.level != after.level
                or before.skill_points != after.skill_points
                or after.captured_at <= before.captured_at):
            return "unknown"
        spent = before.rerolls_left - after.rerolls_left
        if any(getattr(before, field, None) != getattr(after, field, None)
               for field in ("banishes_left", "locks_left", "bar_names", "slots_occupied", "window_id")):
            return "unknown"
        if spent not in (0, 1):
            return "unknown"
        if old == new:
            return "count_only" if spent else "unchanged"
        if before.offer_id == after.offer_id:
            return "unknown"
        return "confirmed" if spent else "offer_only"
    except (AttributeError, TypeError, ValueError, OverflowError):
        return "unknown"


def verify_reroll(before, after) -> bool:
    """Caller owns focus continuity, the observation deadline and single dispatch."""
    return reroll_state(before, after) == "confirmed" and before.skill_points > 0


class RerollGuard:
    """One attempt. Caller checks session calibration, focus and time budget.

    This object never sends input. Discard it on timeout or target change.
    A delayed observation can only lead to waiting, completion or a veto.
    """

    def __init__(self, before):
        self._lock = Lock()
        self._before = before
        self._last = getattr(before, "captured_at", None)
        self._phase = "ready"

    def next_step(self, current, *, focused=True):
        with self._lock:
            phase, self._phase = self._phase, None
            if phase is None or focused is not True:
                return None
            before = self._before
            state = reroll_state(before, current)
            if state == "unknown" or before.skill_points <= 0 or current.captured_at <= self._last:
                return None
            self._last = current.captured_at
            if phase == "ready":
                if (state != "unchanged" or current.offer_id != before.offer_id
                        or current.reroll_signal != before.reroll_signal
                        or [c["name"] for c in current.cards] != [c["name"] for c in before.cards]):
                    return None
                self._phase = "pending"
                return current.reroll_signal.key
            if state == "confirmed":
                return "done"
            if phase != "pending" and state != phase:
                return None  # partial evidence regressed or contradicted itself
            self._phase = "pending" if state == "unchanged" else state
            return "wait"
