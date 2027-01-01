"""Structured, privacy-safe JSONL run learning journal for Soulstone Survivors.

Records compact per-offer telemetry to:
    ~/.local/share/soulstone-sentinel/runs/run_<YYYYMMDD_HHMMSS>.jsonl

Strict privacy & safety invariants:
- Stores ONLY whitelisted numeric/structural fields and short sanitized card titles.
- NEVER stores raw images, pixel buffers, OCR dumps, chats, paths, or PII.
- Aggregates live metrics into ``summary()`` for ``GET /api/diagnostics``.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import statistics
import threading
from typing import Any

DEFAULT_RUNS_DIR = Path(os.getenv("SS_RC_DATA") or Path.home() / ".local/share/soulstone-sentinel") / "runs"

VALID_OUTCOMES: frozenset[str] = frozenset(
    {
        "read_only",
        "confirmed",
        "gold_e_recovered",
        "t_switched",
        "rerolled",
        "banished",
        "human_veto",
        "human_yield",
        "abstained",
        "uncertain",
    }
)

CONFIRMED_OUTCOMES: frozenset[str] = frozenset(
    {
        "confirmed",
        "gold_e_recovered",
        "t_switched",
        "rerolled",
        "banished",
    }
)

MAX_UNKNOWN_TITLES = 25
MAX_TITLE_LEN = 64
MAX_REASON_LEN = 240
MAX_LATENCY_SAMPLES = 512


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _run_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _sanitize_text(value: Any, *, max_len: int) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    cleaned = "".join(ch for ch in text if ch.isprintable())
    return cleaned[:max_len]


def _sanitize_stats(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, val in list(raw.items())[:16]:
        k = _sanitize_text(key, max_len=32)
        if not k:
            continue
        if isinstance(val, (int, float, bool)) or val is None:
            out[k] = round(float(val), 4) if isinstance(val, float) else val
        elif isinstance(val, str):
            out[k] = _sanitize_text(val, max_len=64)
        elif isinstance(val, (list, tuple)):
            out[k] = [_sanitize_text(item, max_len=40) for item in val[:6]]
    return out


class RunJournal:
    """Thread-safe JSONL learning journal for live Soulstone Survivors runs."""

    def __init__(
        self,
        *,
        runs_dir: Path | str | None = None,
        enabled: bool = True,
    ) -> None:
        self._runs_dir = Path(runs_dir) if runs_dir is not None else DEFAULT_RUNS_DIR
        self._enabled = bool(enabled)
        self._lock = threading.RLock()

        self._run_id: str | None = None
        self._run_file: Path | None = None
        self._current_pid: int | None = None

        self._reset_summary()

    def _reset_summary(self):
        self._offers_seen = 0
        self._total_cards = 0
        self._recognized_cards = 0
        self._actions_confirmed = 0
        self._gold_recoveries = 0
        self._human_vetoes = 0
        self._human_yields = 0
        self._last_dedup_key: tuple[Any, ...] | None = None
        self._last_level_titles: tuple[int, tuple[str, ...]] | None = None
        self._last_offer_id: str | None = None
        self._unknown_titles: list[str] = []
        self._unknown_seen: set[str] = set()
        self._ocr_samples: deque[float] = deque(maxlen=MAX_LATENCY_SAMPLES)
        self._confirm_samples: deque[float] = deque(maxlen=MAX_LATENCY_SAMPLES)

    @property
    def run_id(self) -> str | None:
        with self._lock:
            return self._run_id

    @property
    def run_file(self) -> Path | None:
        with self._lock:
            return self._run_file

    def _rotate_locked(self, pid: int | None) -> Path | None:
        if not self._enabled:
            return None
        try:
            self._runs_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        stamp = _run_stamp()
        candidate_id = f"run_{stamp}"
        candidate_path = self._runs_dir / f"{candidate_id}.jsonl"
        suffix = 1
        while candidate_path.exists():
            candidate_id = f"run_{stamp}_{suffix}"
            candidate_path = self._runs_dir / f"{candidate_id}.jsonl"
            suffix += 1
        try:
            fd = os.open(candidate_path, os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_WRONLY, 0o600)
            os.close(fd)
        except OSError:
            return None
        self._run_id = candidate_id
        self._run_file = candidate_path
        self._current_pid = pid
        return candidate_path

    def new_run(self, pid: int | None) -> Path | None:
        """Detach the old file lazily without opening an empty JSONL file on disk."""
        with self._lock:
            self._run_id = None
            self._run_file = None
            self._current_pid = pid
            self._reset_summary()
            return None

    def start_or_rotate(self, pid: int | None = None) -> Path | None:
        """Track game PID and detach on PID change; file creation happens lazily on first write."""
        with self._lock:
            if not self._enabled:
                return None
            if pid is not None and self._current_pid is not None and pid != self._current_pid:
                return self.new_run(pid)
            if pid is not None and self._current_pid is None:
                self._current_pid = pid
            return self._run_file

    def record_human_veto(self) -> None:
        """Increment async human-takeover/escape veto counter."""
        with self._lock:
            self._human_vetoes += 1

    def record_human_yield(self) -> None:
        """Increment soft co-play human-yield counter."""
        with self._lock:
            self._human_yields += 1

    def record_offer(
        self,
        *,
        pid: int | None = None,
        profile_id: str = "",
        goal: str = "",
        cycle: str | int | None = None,
        level: int = 1,
        timer: int | None = None,
        hp_ratio: float = 1.0,
        slots_occupied: int = 0,
        cards: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
        decision: dict[str, Any] | None = None,
        latencies_ms: dict[str, Any] | None = None,
        outcome: str = "read_only",
        offer_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Validate, append one JSONL offer record, and update live aggregates."""
        safe_outcome = outcome if outcome in VALID_OUTCOMES else "uncertain"

        safe_cards: list[dict[str, Any]] = []
        rec_count = 0
        new_unknowns: list[str] = []
        for raw_card in cards[:6]:
            if not isinstance(raw_card, dict):
                continue
            title = _sanitize_text(raw_card.get("title") or raw_card.get("name"), max_len=MAX_TITLE_LEN)
            recognized = bool(raw_card.get("recognized", bool(title and title not in ("Unknown", "Unklar"))))
            if recognized:
                rec_count += 1
            elif title:
                new_unknowns.append(title)
            score_val = raw_card.get("score")
            if isinstance(score_val, (int, float)) and not isinstance(score_val, bool):
                score_out: float | None = round(float(score_val), 2)
            else:
                score_out = None
            safe_cards.append(
                {
                    "title": title,
                    "recognized": recognized,
                    "stats": _sanitize_stats(raw_card.get("stats")),
                    "score": score_out,
                    "reason_de": _sanitize_text(raw_card.get("reason_de"), max_len=MAX_REASON_LEN),
                }
            )

        dec_in = decision if isinstance(decision, dict) else {}
        safe_decision = {
            "action": _sanitize_text(dec_in.get("action") or "none", max_len=32),
            "card_index": int(dec_in.get("card_index", -1)),
            "score": round(float(dec_in.get("score") or 0.0), 2),
            "margin": round(float(dec_in.get("margin") or 0.0), 2),
            "phase": _sanitize_text(dec_in.get("phase") or "EARLY_FILL", max_len=32),
            "reason_de": _sanitize_text(dec_in.get("reason_de") or "", max_len=MAX_REASON_LEN),
        }

        safe_decision.update(_sanitize_stats({k: dec_in[k] for k in (
            "strategy_build_id", "profile_scope", "source", "rule_id", "hp_source", "r_remaining", "rerolls_after",
            "rerolls_used_for_scoring", "banishes_used_for_scoring",
            "character", "character_stage", "locks_left", "slots_known", "t_visible", "rerolls_seen", "banishes_seen"
        ) if k in dec_in}))
        bar = dec_in.get("bar_names")
        if isinstance(bar, (tuple, list)):
            safe_decision["bar_names"] = [_sanitize_text(n, max_len=MAX_TITLE_LEN)
                                          for n in bar[:6] if isinstance(n, str)]

        lat_in = latencies_ms if isinstance(latencies_ms, dict) else {}
        safe_latencies = {
            "capture": round(max(0.0, float(lat_in.get("capture") or 0.0)), 3),
            "ocr": round(max(0.0, float(lat_in.get("ocr") or 0.0)), 3),
            "strategy": round(max(0.0, float(lat_in.get("strategy") or 0.0)), 3),
            "dispatch": round(max(0.0, float(lat_in.get("dispatch") or 0.0)), 3),
            "confirm": round(max(0.0, float(lat_in.get("confirm") or 0.0)), 3),
        }

        ratio_clamped = max(0.0, min(1.0, float(hp_ratio)))
        slots_clamped = max(0, min(6, int(slots_occupied)))
        safe_cycle: str | int | None
        if cycle is None or isinstance(cycle, int) and not isinstance(cycle, bool):
            safe_cycle = cycle
        else:
            safe_cycle = _sanitize_text(cycle, max_len=16)

        norm_titles = tuple(c["title"].casefold() for c in safe_cards)
        safe_offer_id = _sanitize_text(offer_id, max_len=96) if offer_id else ""
        if safe_outcome in CONFIRMED_OUTCOMES:
            dedup_key: tuple[Any, ...] = (int(level), norm_titles, safe_outcome, safe_offer_id)
        else:
            dedup_key = (int(level), norm_titles, safe_outcome, safe_cycle, slots_clamped,
                         safe_decision["action"], safe_decision["card_index"], safe_decision["score"],
                         safe_decision["reason_de"], tuple(safe_decision.get("bar_names", ())),
                         tuple(c["score"] for c in safe_cards))

        profile_id = _sanitize_text(profile_id, max_len=64)
        goal = _sanitize_text(goal, max_len=48)
        dedup_key += (profile_id, goal, safe_decision.get("character"),
                      safe_decision.get("character_stage"), safe_decision.get("strategy_build_id"),
                      safe_decision.get("profile_scope"))
        with self._lock:
            if pid is not None and self._current_pid is not None and pid != self._current_pid:
                self.new_run(pid)
            elif pid is not None and self._current_pid is None:
                self._current_pid = pid
            if self._last_dedup_key == dedup_key:
                return None
            self._last_dedup_key = dedup_key

            run_path = self._run_file
            created_now = False
            if self._enabled and run_path is None:
                run_path = self._rotate_locked(pid if pid is not None else self._current_pid)
                created_now = run_path is not None

            level_titles = (int(level), norm_titles)
            is_new_offer = (
                level_titles != self._last_level_titles
                or (
                    bool(safe_offer_id)
                    and bool(self._last_offer_id)
                    and safe_offer_id != self._last_offer_id
                )
            )
            self._last_level_titles = level_titles
            if safe_offer_id:
                self._last_offer_id = safe_offer_id

            entry: dict[str, Any] = {
                "ts": _utc_now_iso(),
                "run_id": self._run_id or "disabled",
                "pid": int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None,
                "profile_id": profile_id,
                "goal": goal,
                "cycle": safe_cycle,
                "level": int(level),
                "timer": int(timer) if isinstance(timer, int) and not isinstance(timer, bool) else None,
                "hp_ratio": round(ratio_clamped, 4),
                "slots_occupied": slots_clamped,
                "cards": safe_cards,
                "decision": safe_decision,
                "latencies_ms": safe_latencies,
                "outcome": safe_outcome,
            }

            if run_path is not None:
                try:
                    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
                    with run_path.open("a", encoding="utf-8") as fh:
                        fh.write(line)
                except OSError:
                    if created_now:
                        try:
                            if run_path.exists() and run_path.stat().st_size == 0:
                                run_path.unlink()
                        except OSError:
                            pass
                        self._run_file = None
                        self._run_id = None

            if is_new_offer:
                self._offers_seen += 1
                self._total_cards += len(safe_cards)
                self._recognized_cards += rec_count
            if safe_outcome in CONFIRMED_OUTCOMES:
                self._actions_confirmed += 1
            if safe_outcome == "gold_e_recovered":
                self._gold_recoveries += 1
            if safe_outcome == "human_veto":
                self._human_vetoes += 1
            if safe_outcome == "human_yield":
                self._human_yields += 1
            for unknown in new_unknowns:
                norm_u = unknown.casefold()
                if norm_u not in self._unknown_seen and len(self._unknown_titles) < MAX_UNKNOWN_TITLES:
                    self._unknown_seen.add(norm_u)
                    self._unknown_titles.append(unknown)
            if safe_latencies["ocr"] > 0.0:
                self._ocr_samples.append(safe_latencies["ocr"])
            if safe_latencies["confirm"] > 0.0:
                self._confirm_samples.append(safe_latencies["confirm"])

            return entry

    def summary(self) -> dict[str, Any]:
        """Return compact aggregated ``learning_summary`` for ``GET /api/diagnostics``."""
        with self._lock:
            ratio = (
                round(self._recognized_cards / self._total_cards, 4)
                if self._total_cards > 0
                else 1.0
            )
            med_ocr = (
                round(float(statistics.median(self._ocr_samples)), 3)
                if self._ocr_samples
                else 0.0
            )
            med_confirm = (
                round(float(statistics.median(self._confirm_samples)), 3)
                if self._confirm_samples
                else 0.0
            )
            return {
                "run_file": str(self._run_file) if self._run_file is not None else None,
                "offers_seen": self._offers_seen,
                "recognized_cards_ratio": ratio,
                "actions_confirmed": self._actions_confirmed,
                "gold_recoveries": self._gold_recoveries,
                "human_vetoes": self._human_vetoes,
                "human_yields": self._human_yields,
                "unknown_titles": list(self._unknown_titles),
                "median_ocr_ms": med_ocr,
                "median_confirm_ms": med_confirm,
            }
