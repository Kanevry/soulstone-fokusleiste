"""Pure run boundary detection and bounded, read-only T verification."""
from math import isfinite
import time


class RunBoundary:
    """A portal keeps level and slots. A restart resets on clock reset, bar drop, or 2 low reads."""

    def __init__(self):
        self.level = self.slots = 0
        self.timer = None
        self.last = 0.0
        self.hud_last = 0.0
        self.candidate = None
        self.hud_candidate = None

    @staticmethod
    def _is_clock_reset(prev_timer, timer_s):
        return (
            type(timer_s) is int
            and timer_s >= 0
            and prev_timer is not None
            and prev_timer > 0
            and (timer_s == 0 or (timer_s <= 5 and prev_timer >= 15))
        )

    def observe(self, level, slots, captured_at, *, timer_s=None):
        if (type(captured_at) not in (int, float) or not isfinite(captured_at)
                or captured_at <= self.last):
            return "hold"
        self.last = captured_at
        valid_timer = type(timer_s) is int and timer_s >= 0
        known_menu = type(slots) is int and 1 <= slots <= 6
        if self._is_clock_reset(self.timer, timer_s):
            self.level = level if (type(level) is int and 1 <= level <= 5) else 0
            self.slots = slots if known_menu else 0
            self.timer = timer_s
            self.candidate = self.hud_candidate = None
            return "new"
        if type(level) is not int or level < 1:
            return "hold"
        if level < self.level:
            if not (known_menu and level <= 5 and slots <= 2 and slots < self.slots):
                self.candidate = None
                return "hold"
            if self.candidate != (level, slots):
                self.candidate = level, slots
                return "hold"
            self.level, self.slots = level, slots
            self.timer = timer_s if valid_timer else None
            self.candidate = self.hud_candidate = None
            return "new"
        if (known_menu and slots <= 2 and level <= 5
                and (not valid_timer or timer_s <= 90)
                and self.slots > 0 and slots < self.slots):
            self.level = level
            self.slots = slots
            self.timer = timer_s if valid_timer else None
            self.candidate = self.hud_candidate = None
            return "new"
        self.candidate = None
        self.level = level
        if known_menu and (self.slots == 0 or slots >= self.slots):
            self.slots = slots
        if valid_timer:
            self.timer = timer_s
        return "keep"

    def observe_hud(self, slots, timer_s, captured_at, *, level=None):
        """Detect a new run from live HUD clock reset or confirmed early-run slot drop outside menus."""
        if (type(captured_at) not in (int, float) or not isfinite(captured_at)
                or captured_at <= self.hud_last):
            return "hold"
        self.hud_last = captured_at
        valid_timer = type(timer_s) is int and timer_s >= 0
        valid_slots = type(slots) is int and 0 <= slots <= 6
        if self._is_clock_reset(self.timer, timer_s):
            self.level = level if (type(level) is int and 1 <= level <= 5) else 0
            self.slots = slots if (type(slots) is int and 1 <= slots <= 6) else 0
            self.timer = timer_s
            self.candidate = self.hud_candidate = None
            return "new"
        if not valid_slots or slots == 0:
            # Bar occluded by pause/modal/fade or dark frame; never reset outside a clock reset.
            self.hud_candidate = None
            if valid_timer:
                self.timer = timer_s
            return "keep"
        if (type(level) is int and level >= 1
                and (self.slots == 0 or slots >= self.slots)
                and level > self.level):
            self.level = level
        if self.slots > 0 and slots < self.slots:
            if (slots > 2
                    or (valid_timer and timer_s > 90)
                    or (type(level) is int and level > 5)):
                self.hud_candidate = None
                if valid_timer:
                    self.timer = timer_s
                return "keep"
            mid_or_late = self.level > 5 or (self.timer is not None and self.timer > 90)
            if mid_or_late:
                early_evidence = (
                    (valid_timer and timer_s <= 90)
                    or (type(level) is int and 1 <= level <= 5)
                )
                if not early_evidence:
                    self.hud_candidate = None
                    if valid_timer:
                        self.timer = timer_s
                    return "keep"
                if self.hud_candidate != slots:
                    self.hud_candidate = slots
                    return "hold"
            self.level = level if (type(level) is int and 1 <= level <= 5) else 0
            self.slots = slots
            self.timer = timer_s if valid_timer else None
            self.candidate = self.hud_candidate = None
            return "new"
        self.hud_candidate = None
        self.slots = slots
        if valid_timer:
            self.timer = timer_s
        return "keep"


def confirm_switch(before, read, guard, sent_at, *, clock=time.monotonic, pause=time.sleep):
    """No input callback. Only a new, complete passive trio proves a switch."""
    from synergy_catalog import get_synergy_catalog

    deadline = sent_at + 0.35
    latest = sent_at
    if not (0 < before.captured_at <= sent_at and before.t_visible and
            type(before.skill_points) is int and before.skill_points > 0):
        return False
    for attempt in range(4):
        if attempt:
            pause(0.025)
        if not guard() or clock() >= deadline:
            return False
        frame = read()
        now = clock()
        if not guard() or now > deadline:
            return False
        if frame is None:
            continue
        if (not latest < frame.captured_at <= now or frame.source != before.source
                or frame.level != before.level or type(frame.skill_points) is not int
                or frame.skill_points != before.skill_points or not frame.in_menu
                or getattr(frame.banish_signal, "mode", None) in ("overlay", "target")):
            return False
        latest = frame.captured_at
        if (not frame.stable or frame.t_visible or not frame.offer_id
                or frame.offer_id == before.offer_id or len(frame.cards) != 3
                or any(c.get("recognized") is not True for c in frame.cards)):
            continue
        entries = [get_synergy_catalog().resolve(c.get("name")) or {} for c in frame.cards]
        if (all(e.get("kind") == "passive" for e in entries)
                and len({e["name"] for e in entries}) == 3):
            return guard() and clock() <= deadline
    return False
