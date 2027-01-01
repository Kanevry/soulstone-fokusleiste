"""Local pure-stdlib JSON-RPC 2.0 stdio MCP server (`soulstone-mcp`).

Provides deterministic Patch 1.5d2 ground-truth tools and resources over stdio with zero X11
access, zero synthetic input injection, and graceful offline fallbacks:
- Tools:
  1. evaluate_offer (deterministic score + structured pros and cons bullets)
  2. explain_pros_cons (per-card pros/cons, tag delta, counterexamples, non-pick options)
  3. plan_progression (roadmap, 9-point rune trap validation, Curse 36 vs 44 break-even)
  4. query_15d2_catalog (Dual-FTS5 unicode61 + trigram OCR rescue, or authorized read-only SQL)
  5. get_live_hud_state (read-only loopback GET http://127.0.0.1:8765/api/state w/ offline fallback)
  6. summarize_run_journal (privacy-safe local JSONL summary with traversal protection)
- Resources:
  * soulstone://patch/1.5d2/rules
  * soulstone://catalog/1.5d2/cards
  * soulstone://catalog/1.5d2/stats
  * soulstone://catalog/1.5d2/card/{slug}
  * soulstone://builds/1.5d2
  * soulstone://builds/1.5d2/{build_id}
  * soulstone://titans/1.5d2
  * soulstone://titans/1.5d2/{titan_id}
  * soulstone://hud/state
  * soulstone://journals/latest/summary
"""

from __future__ import annotations

import argparse
from collections import Counter
import http.client
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time
from typing import Any
import urllib.error
import urllib.request

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from coach_language import configure, localize, message, public_fields  # noqa: E402
from knowledge_db import (  # noqa: E402
    DEFAULT_DB_PATH,
    DEFAULT_RUNS_DIR,
    PINNED_BUILDID,
    PINNED_PATCH,
    KnowledgeDB,
    normalize_lookup_text,
)
from progression_advisor import ProgressionAdvisor  # noqa: E402
from run_strategy import RunStrategyEngine  # noqa: E402
from synergy_catalog import get_synergy_catalog  # noqa: E402
import titan_hunt  # noqa: E402

SERVER_NAME = "soulstone-mcp"
SERVER_VERSION = "1.5d2-1.0.0"
DEFAULT_HUD_PORT = int(os.getenv("SS_HUD_PORT", "8765"))
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_RUN_ID_RE = re.compile(r"^(latest|all|run_[0-9_]+|shadow_learn_[0-9_]+)$")
_CARD_SLUG_RE = re.compile(r"^[a-zA-Z0-9_-]{1,96}$")
_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_FORBIDDEN_HUD_KEYS: frozenset[str] = frozenset(
    {
        "pid",
        "xid",
        "window_id",
        "win_id",
        "display",
        "xauthority",
        "path",
        "jsonl_path",
        "exe",
        "cmdline",
        "token",
        "secret",
        "pixels",
        "image",
        "frame",
        "screenshot",
    }
)


class MCPProtocolError(Exception):
    """JSON-RPC 2.0 protocol or parameter validation error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)
        self.data = data


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(float(ordered[0]), 3)
    pos = (len(ordered) - 1) * (pct / 100.0)
    lo = int(pos)
    hi = min(len(ordered) - 1, lo + 1)
    return round(float(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)), 3)


def _sanitize_hud_payload(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return None
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in list(value.items())[:40]:
            ks = str(k)
            if ks.casefold() in _FORBIDDEN_HUD_KEYS:
                continue
            if any(bad in ks.casefold() for bad in ("xauth", "token", "secret", "pixel", "screenshot", "window_id")):
                continue
            out[ks] = _sanitize_hud_payload(v, depth=depth + 1)
        return out
    if isinstance(value, list):
        return [_sanitize_hud_payload(item, depth=depth + 1) for item in value[:30]]
    if isinstance(value, str):
        if value.startswith(("/home/", "/Users/")) or value.startswith("data:image/"):
            return "[redacted]"
        return value[:240]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:120]


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "evaluate_offer",
            "description": (
                "Deterministically evaluate 1-4 offered cards, Cathedral Touches, Titans, Titanic Powers, "
                "or Primordial Portal choices under Patch 1.5d2 rules with automatic Dual-FTS5 OCR typo rescue "
                "and structured pros and cons bullets."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "required": ["offers"],
                "additionalProperties": False,
                "properties": {
                    "screen_type": {
                        "type": "string",
                        "enum": [
                            "skill_offer",
                            "cathedral_touch",
                            "titan_select",
                            "titan_power_draft",
                            "primordial_portal_choice",
                        ],
                        "default": "skill_offer",
                    },
                    "offers": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 4,
                        "items": {
                            "anyOf": [
                                {"type": "string", "minLength": 1, "maxLength": 96},
                                {
                                    "type": "object",
                                    "required": ["name"],
                                    "additionalProperties": False,
                                    "properties": {
                                        "name": {"type": "string", "minLength": 1, "maxLength": 96},
                                        "effect_text": {"type": "string", "maxLength": 240},
                                        "delta_pct": {"type": "number"},
                                        "rarity": {"type": "string", "maxLength": 32},
                                        "target_scope": {"type": "string", "maxLength": 64},
                                    },
                                },
                            ]
                        },
                    },
                    "character": {"type": "string", "default": "sentinel"},
                    "character_stage": {"type": "string", "enum": ["early", "advanced"], "default": "advanced"},
                    "build_id": {"type": "string", "maxLength": 64},
                    "goal": {"type": "string", "default": "farm_prestige_stones"},
                    "owned_skills": {"type": "array", "maxItems": 6, "items": {"type": "string"}, "default": []},
                    "free_slots": {"type": "integer", "minimum": 0, "maximum": 6},
                    "hp_percent": {"type": "number", "minimum": 0, "maximum": 100, "default": 100},
                    "level": {"type": "integer", "minimum": 1, "default": 1},
                    "current_crit_chance": {"type": "number", "minimum": 0, "default": 0},
                    "rerolls_left": {"type": "integer", "minimum": 0, "default": 0},
                    "has_infinite_reroll": {"type": "boolean", "default": False},
                    "banishes_left": {"type": "integer", "minimum": 0, "default": 0},
                    "locks_left": {"type": "integer", "minimum": 0, "default": 0},
                    "can_switch_passive": {"type": "boolean", "default": False},
                    "cathedral_cycle": {"type": ["integer", "null"], "minimum": 1, "maximum": 10},
                    "vials_collected": {"type": "integer", "minimum": 0, "maximum": 4, "default": 0},
                    "target_materials": {"type": "array", "items": {"type": "string"}, "default": []},
                },
            },
        },
        {
            "name": "explain_pros_cons",
            "description": (
                "Generate a structured per-card pros/cons matrix, affected bar skills, "
                "Generalist/Synchrony tag deltas, counterexamples, uncertainties, and non-pick option comparisons."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "required": ["offers"],
                "additionalProperties": False,
                "properties": {
                    "offers": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 4,
                        "items": {
                            "anyOf": [
                                {"type": "string", "minLength": 1, "maxLength": 96},
                                {
                                    "type": "object",
                                    "required": ["name"],
                                    "additionalProperties": False,
                                    "properties": {
                                        "name": {"type": "string", "minLength": 1, "maxLength": 96},
                                        "effect_text": {"type": "string", "maxLength": 240},
                                        "delta_pct": {"type": "number"},
                                    },
                                },
                            ]
                        },
                    },
                    "character": {"type": "string", "default": "sentinel"},
                    "character_stage": {"type": "string", "enum": ["early", "advanced"], "default": "advanced"},
                    "build_id": {"type": "string", "maxLength": 64},
                    "owned_skills": {"type": "array", "maxItems": 6, "items": {"type": "string"}, "default": []},
                    "hp_percent": {"type": "number", "minimum": 0, "maximum": 100, "default": 100},
                    "current_crit_chance": {"type": "number", "minimum": 0, "default": 0},
                    "level": {"type": "integer", "minimum": 1, "default": 1},
                    "resources": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "can_switch_passive": {"type": "boolean", "default": False},
                            "rerolls_left": {"type": "integer", "minimum": 0, "default": 0},
                            "banishes_left": {"type": "integer", "minimum": 0, "default": 0},
                            "locks_left": {"type": "integer", "minimum": 0, "default": 0},
                        },
                    },
                },
            },
        },
        {
            "name": "plan_progression",
            "description": (
                "Compute Patch 1.5d2 progression steps, validate a 9-point rune loadout against 1.5d2 traps, "
                "and compare Curse I-VII (36 pts, +600%) vs. Curse 44 without VII (+420%)."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "required": ["goal"],
                "additionalProperties": False,
                "properties": {
                    "goal": {"type": "string"},
                    "character": {"type": "string", "default": "sentinel"},
                    "character_stage": {"type": "string", "enum": ["early", "advanced"], "default": "advanced"},
                    "build_id": {"type": "string", "maxLength": 64},
                    "proposed_runes": {"type": "array", "maxItems": 10, "items": {"type": "string"}},
                    "active_skills": {"type": "array", "maxItems": 6, "items": {"type": "string"}, "default": []},
                    "distinct_debuffs": {"type": "integer", "minimum": 0},
                    "titan_hunt_unlocked": {"type": "boolean", "default": False},
                    "material_need": {"type": "boolean", "default": False},
                    "curse_current_bonus_pct": {"type": "number", "default": 420.0},
                    "curse_target_bonus_pct": {"type": "number", "default": 600.0},
                    "curse_target_minor_stones_pct": {"type": "number", "default": 365.0},
                    "account_state": {"type": "object"},
                },
            },
        },
        {
            "name": "query_15d2_catalog",
            "description": (
                "Search the Patch 1.5d2 SQLite STRICT knowledge database using Dual-FTS5 (unicode61 exact/BM25 "
                "plus trigram fuzzy OCR typo rescue), or run a strictly authorized read-only SELECT statement."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "query": {"type": "string", "maxLength": 120, "default": ""},
                    "mode": {"type": "string", "enum": ["dual", "unicode61", "trigram"], "default": "dual"},
                    "entity_kind": {
                        "type": "string",
                        "enum": ["all", "card", "titan", "build", "rune", "rule"],
                        "default": "all",
                    },
                    "kind": {"type": "string", "enum": ["active", "passive", "special", "titanic_power"]},
                    "skill_types": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
                    "archetype": {"type": "string", "maxLength": 48},
                    "include_stale": {"type": "boolean", "default": True},
                    "sql": {"type": "string", "maxLength": 1000},
                    "params": {"type": "array", "maxItems": 16, "default": []},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 15},
                },
            },
        },
        {
            "name": "get_live_hud_state",
            "description": (
                "Read-only loopback query to GET http://127.0.0.1:<port>/api/state (default 8765). "
                "Sanitizes system identifiers and returns a clean hud_offline fallback when unreachable."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
                    "include_history": {"type": "boolean", "default": False},
                    "timeout_ms": {"type": "integer", "minimum": 50, "maximum": 1000, "default": 250},
                },
            },
        },
        {
            "name": "summarize_run_journal",
            "description": (
                "Aggregate privacy-safe local JSONL run journals (recognition rate, phase/action counts, "
                "low-HP events, latencies, OCR typo rescue hints, and deterministic coaching takeaways)."
            ),
            "annotations": dict(_READ_ONLY_ANNOTATIONS),
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "run_id": {
                        "type": "string",
                        "pattern": "^(latest|all|run_[0-9_]+|shadow_learn_[0-9_]+)$",
                        "default": "latest",
                    },
                    "max_recent_runs": {"type": "integer", "minimum": 1, "maximum": 20, "default": 1},
                    "include_unknown_ocr": {"type": "boolean", "default": True},
                },
            },
        },
    ]


def _static_resources() -> list[dict[str, Any]]:
    return [
        {
            "uri": "soulstone://patch/1.5d2/rules",
            "name": "Patch 1.5d2 Rules & Traps",
            "description": "Verified Patch 1.5d2 mechanics, rune rules, curse presets, and pre-1.5d traps.",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://catalog/1.5d2/cards",
            "name": "Patch 1.5d2 Card Catalog",
            "description": "Clean-room index of all 524 Soulstone Survivors cards (tags & archetypes, zero tooltip prose).",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://catalog/1.5d2/stats",
            "name": "Knowledge DB Stats & Build ID",
            "description": "SQLite STRICT table counts, active Steam buildid, and staleness summary.",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://builds/1.5d2",
            "name": "Curated 1.5d2 Builds & Runes",
            "description": "Overview of 20 curated builds and 20 runes (personal baseline excluded).",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://titans/1.5d2",
            "name": "Titan Hunt Catalog (12 Pools)",
            "description": "12 Titan Hunt entries with verified vs. heuristic provenance.",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://hud/state",
            "name": "Live Assist-Only HUD State",
            "description": "Sanitized loopback HUD snapshot (graceful hud_offline fallback).",
            "mimeType": "application/json",
        },
        {
            "uri": "soulstone://journals/latest/summary",
            "name": "Latest Run Journal Summary",
            "description": "Aggregated privacy-safe summary of the newest local JSONL run journal.",
            "mimeType": "application/json",
        },
    ]


def _resource_templates() -> list[dict[str, Any]]:
    return [
        {
            "uriTemplate": "soulstone://catalog/1.5d2/card/{slug}",
            "name": "Single Card Details",
            "mimeType": "application/json",
        },
        {
            "uriTemplate": "soulstone://builds/1.5d2/{build_id}",
            "name": "Single Build Preset",
            "mimeType": "application/json",
        },
        {
            "uriTemplate": "soulstone://titans/1.5d2/{titan_id}",
            "name": "Single Titan Hunt Pool",
            "mimeType": "application/json",
        },
    ]


class SoulstoneMCPServer:
    """Pure stdlib JSON-RPC 2.0 MCP server backed by KnowledgeDB and deterministic engines."""

    def __init__(
        self,
        *,
        db: KnowledgeDB | None = None,
        db_path: Path | str = DEFAULT_DB_PATH,
        runs_dir: Path | str = DEFAULT_RUNS_DIR,
        hud_port: int = DEFAULT_HUD_PORT,
        offline_hud: bool = False,
    ) -> None:
        self._owns_db = db is None
        if db is not None:
            self.db = db
        else:
            p = Path(db_path)
            if p.is_file():
                self.db = KnowledgeDB(p, read_only=True)
            else:
                mem = KnowledgeDB(":memory:")
                mem.ingest_all(runs_dir=runs_dir)
                self.db = mem

        self.runs_dir = Path(runs_dir)
        self.hud_port = int(hud_port)
        self.offline_hud = bool(offline_hud)
        self.advisor = ProgressionAdvisor()
        self.strategy = RunStrategyEngine(self.advisor)
        self.synergy = get_synergy_catalog()
        self.initialized = False
        self._strategy_rules_by_target: dict[str, list[dict[str, Any]]] = self._load_strategy_rule_index()

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def _load_strategy_rule_index(self) -> dict[str, list[dict[str, Any]]]:
        index: dict[str, list[dict[str, Any]]] = {}
        rows = self.db.conn.execute(
            "SELECT rule_id, constraint_json FROM patch_rules WHERE entity_kind = 'strategy'"
        ).fetchall()
        for row in rows:
            try:
                data = localize(json.loads(row["constraint_json"]))
            except json.JSONDecodeError:
                continue
            for tgt in data.get("targets", []):
                key = normalize_lookup_text(str(tgt))
                if key:
                    index.setdefault(key, []).append(data)
        return index

    def _normalize_offers(self, raw_offers: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_offers, list) or not (1 <= len(raw_offers) <= 4):
            raise MCPProtocolError(-32602, "offers must be a list of 1 to 4 entries")
        out: list[dict[str, Any]] = []
        for item in raw_offers:
            if isinstance(item, str):
                name = item.strip()
                if not name:
                    raise MCPProtocolError(-32602, "offer name must not be empty")
                out.append({"name": name})
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                clean = dict(item)
                clean["name"] = str(clean["name"]).strip()
                out.append(clean)
            else:
                raise MCPProtocolError(-32602, "Each offer must be a non-empty string or object with 'name'")
        return out

    def _maybe_rescue_name(
        self,
        raw_name: str,
        *,
        entity_kind: str,
        min_similarity: float = 0.52,
    ) -> tuple[str, dict[str, Any] | None]:
        if entity_kind == "card":
            if self.synergy.resolve(raw_name) is not None:
                return raw_name, None
        elif entity_kind == "titan":
            cat = titan_hunt.load_titan_catalog()
            qn = normalize_lookup_text(raw_name)
            for t in cat.get("titans", {}).values():
                names = [t.get("name", ""), t.get("short_name", "")] + list(t.get("aliases", []))
                if any(normalize_lookup_text(str(n)) == qn for n in names if n):
                    return raw_name, None

        rescue = self.db.rescue_ocr_query(raw_name, entity_kind=entity_kind, limit=1, include_stale=True)
        if rescue["results"]:
            top = rescue["results"][0]
            if float(top["similarity"]) >= min_similarity:
                return str(top["canonical_name"]), {
                    "raw": raw_name,
                    "rescued_to": str(top["canonical_name"]),
                    "entity_kind": entity_kind,
                    "similarity": float(top["similarity"]),
                    "query_time_ms": float(rescue["query_time_ms"]),
                }
        return raw_name, None

    def _build_bullets(
        self,
        *,
        action: str,
        chosen_index: int,
        chosen_name: str | None,
        score_delta: float,
        phase: str,
        hp_state: str,
        card_scores: list[dict[str, Any]],
        patch_warnings: list[str],
        build_stale: bool,
        active_buildid: str,
    ) -> tuple[list[str], list[str], str]:
        dafuer: list[str] = []
        dagegen: list[str] = []

        if 0 <= chosen_index < len(card_scores):
            win = card_scores[chosen_index]
            win_score = float(win.get("score") or 0.0)
            affected = [str(x) for x in (win.get("affected_skills") or []) if x]
            dafuer.append(
                message(
                    "{} leads with {} pts (+{} pts ahead, phase {}).",
                    win.get('name', chosen_name),
                    f'{win_score:.1f}',
                    f'{score_delta:.1f}',
                    phase,
                )
            )
            if affected:
                dafuer.append(message("Affects active skills on your bar: {}.", ', '.join(affected[:4])))
            reason = str(win.get("reason") or win.get("reason_de") or "").strip()
            if reason and reason not in " ".join(dafuer):
                dafuer.append(reason)
        elif action == "reroll":
            dafuer.append(message("Reroll (R). No offer fits phase {} well enough.", phase))
        elif action == "switch_passive":
            dafuer.append(message("Switch to passives (T). Other choices may be stronger."))
        else:
            dafuer.append(message("Preferred action '{}' (status {}, phase {}).", action, hp_state, phase))

        for idx, cs in enumerate(card_scores):
            if idx == chosen_index and action in ("pick", "abstain"):
                continue
            cname = str(cs.get("name") or f"Option {idx + 1}")
            cscore = cs.get("score")
            score_txt = message("{} pts", f'{float(cscore):.1f}') if isinstance(cscore, (int, float)) else "unclear"
            warnings = [str(w) for w in (cs.get("warnings") or []) if w]
            reason = str(cs.get("reason") or cs.get("reason_de") or "").strip()
            detail = warnings[0] if warnings else (reason if reason else message("weaker build contribution"))
            dagegen.append(f"{cname} ({score_txt}): {detail}")

        for w in patch_warnings:
            if w and w not in " ".join(dagegen):
                dagegen.append(w)
        if build_stale:
            dagegen.append(
                message("Steam build {} differs from {}. Heuristics marked stale.", active_buildid, PINNED_BUILDID)
            )
        if not dagegen:
            dagegen.append(message("No major drawbacks found for the selected card."))

        summary = message("✓ Pro: {}\n⚠ Con: {}", dafuer[0], dagegen[0])
        return dafuer, dagegen, summary

    def tool_evaluate_offer(self, args: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        screen_type = str(args.get("screen_type") or "skill_offer")
        offers_in = self._normalize_offers(args.get("offers"))
        bstatus = self.db.get_buildid_status()
        build_stale = bool(bstatus["build_changed"])

        character = str(args.get("character") or "sentinel")
        character_stage = str(args.get("character_stage") or "advanced")
        build_id = args.get("build_id")
        goal = str(args.get("goal") or "farm_prestige_stones")
        owned_skills = [str(s) for s in (args.get("owned_skills") or [])][:6]
        free_slots = args.get("free_slots")
        hp_percent = float(args.get("hp_percent", 100.0))
        level = int(args.get("level", 1))
        crit = float(args.get("current_crit_chance", 0.0))
        rerolls_left = int(args.get("rerolls_left", 0))
        has_inf = bool(args.get("has_infinite_reroll", False))
        banishes_left = int(args.get("banishes_left", 0))
        locks_left = int(args.get("locks_left", 0))
        can_switch = bool(args.get("can_switch_passive", False))
        cathedral_cycle = args.get("cathedral_cycle")
        vials = int(args.get("vials_collected", 0))
        target_materials = [str(m) for m in (args.get("target_materials") or [])]

        ocr_rescues: list[dict[str, Any]] = []
        if screen_type == "titan_select":
            names: list[str] = []
            for o in offers_in:
                resolved, rescue = self._maybe_rescue_name(o["name"], entity_kind="titan")
                names.append(resolved)
                if rescue:
                    ocr_rescues.append(rescue)
            rec = titan_hunt.recommend_titan(
                names,
                build_id or character,
                vials,
                target_materials,
                has_infinite_reroll=has_inf,
                hp_pct=hp_percent,
            ).to_dict()
            chosen_idx = int(rec.get("recommended_index", -1))
            chosen_name = rec.get("recommended_titan_name") or (names[chosen_idx] if 0 <= chosen_idx < len(names) else None)
            entries = list(rec.get("entries") or [])
            scores_sorted = sorted((float(e.get("score") or 0.0) for e in entries), reverse=True)
            score_delta = round(scores_sorted[0] - scores_sorted[1], 2) if len(scores_sorted) >= 2 else 0.0
            win_reason = str(rec.get("headline_de") or "")
            if 0 <= chosen_idx < len(entries):
                win_reason = str(entries[chosen_idx].get("reason_de") or win_reason)
            dafuer = [message("Titan '{}' fits best ({}/4 vials, {}).", chosen_name, vials, win_reason)]
            dagegen = [
                message(
                    "{} ({} pts) has weaker arena/material synergy.",
                    e.get('name', nm),
                    f"{float(e.get('score') or 0.0):.1f}",
                )
                for e, nm in ((entries[i] if i < len(entries) else {}, names[i]) for i in range(len(names)))
                if int(e.get("index", -1)) != chosen_idx
            ]
            if build_stale:
                dagegen.append(message("Steam build {} unverified (pinned {}).", bstatus['active_buildid'], PINNED_BUILDID))
            if not dagegen:
                dagegen.append(message("No drawbacks found in the Titan comparison."))
            return {
                "screen_type": screen_type,
                "action": str(rec.get("action") or "select_titan"),
                "card_index": chosen_idx,
                "chosen_card": chosen_name,
                "score": float(rec.get("score") or 0.0),
                "score_delta": score_delta,
                "confidence": 0.85 if score_delta >= 3.0 else 0.65,
                "phase": "TITAN_SELECT",
                "hp_state": "critical" if hp_percent <= 30 else ("cautious" if hp_percent <= 50 else "healthy"),
                "dafuer_de": dafuer,
                "dagegen_de": dagegen,
                "coach_summary_de": message("✓ Pro: {}\n⚠ Con: {}", dafuer[0], dagegen[0]),
                "card_scores": entries,
                "ocr_rescues": ocr_rescues,
                "patch_warnings": list(rec.get("warnings") or []),
                "buildid_status": bstatus,
                "latency_us": round((time.perf_counter() - t0) * 1e6, 2),
            }

        if screen_type == "titan_power_draft":
            names = [o["name"] for o in offers_in]
            rec = titan_hunt.recommend_titanic_power(names, build_id or character, hp_pct=hp_percent).to_dict()
            chosen_idx = int(rec.get("recommended_index", -1))
            chosen_name = rec.get("recommended_power") or (names[chosen_idx] if 0 <= chosen_idx < len(names) else None)
            entries = list(rec.get("entries") or [])
            scores_sorted = sorted((float(e.get("score") or 0.0) for e in entries), reverse=True)
            score_delta = round(scores_sorted[0] - scores_sorted[1], 2) if len(scores_sorted) >= 2 else 0.0
            win_reason = str(rec.get("headline_de") or message("Build synergy"))
            dafuer = [message("Recommended Titanic Power '{}': {}", chosen_name, win_reason)]
            dagegen = [
                message("{} ({} pts) is a weaker archetype match.", e.get('name', nm), f"{float(e.get('score') or 0.0):.1f}")
                for e, nm in ((entries[i] if i < len(entries) else {}, names[i]) for i in range(len(names)))
                if int(e.get("index", -1)) != chosen_idx
            ]
            if not dagegen:
                dagegen.append(message("Some Titanic Power values are estimates."))
            return {
                "screen_type": screen_type,
                "action": str(rec.get("action") or "pick_titanic_power"),
                "card_index": chosen_idx,
                "chosen_card": chosen_name,
                "score": float(rec.get("score") or 0.0),
                "score_delta": score_delta,
                "confidence": 0.65,
                "phase": "TITAN_POWER_DRAFT",
                "hp_state": "critical" if hp_percent <= 30 else ("cautious" if hp_percent <= 50 else "healthy"),
                "dafuer_de": dafuer,
                "dagegen_de": dagegen,
                "coach_summary_de": message("✓ Pro: {}\n⚠ Con: {}", dafuer[0], dagegen[0]),
                "card_scores": entries,
                "ocr_rescues": [],
                "patch_warnings": list(rec.get("warnings") or []) + [message(
                    "Some Titanic Power mappings are heuristic (1.5d2).",
                )],
                "buildid_status": bstatus,
                "latency_us": round((time.perf_counter() - t0) * 1e6, 2),
            }

        if screen_type == "primordial_portal_choice":
            rec = titan_hunt.recommend_portal_or_continue(vials, hp_percent, goal=goal).to_dict()
            action = str(rec.get("action") or "continue_hunting")
            dafuer = [message(
                "Recommended action '{}' at {}/4 vials and {}% HP: {}.",
                action,
                vials,
                f'{hp_percent:.0f}',
                rec.get('reason_de') or rec.get('reason') or '',
            )]
            dagegen = [message("Low HP or missing vials increase the risk of ending the run before the Void King.")]
            return {
                "screen_type": screen_type,
                "action": action,
                "card_index": 0,
                "chosen_card": action,
                "score": float(rec.get("score") or 0.0),
                "score_delta": 0.0,
                "confidence": float(rec.get("confidence") or 0.8),
                "phase": "PRIMORDIAL_PORTAL",
                "hp_state": "critical" if hp_percent <= 30 else ("cautious" if hp_percent <= 50 else "healthy"),
                "dafuer_de": dafuer,
                "dagegen_de": dagegen,
                "coach_summary_de": message("✓ Pro: {}\n⚠ Con: {}", dafuer[0], dagegen[0]),
                "card_scores": [],
                "ocr_rescues": [],
                "patch_warnings": [],
                "buildid_status": bstatus,
                "latency_us": round((time.perf_counter() - t0) * 1e6, 2),
            }

        # Standard skill_offer / cathedral_touch path with Dual-FTS5 OCR typo rescue
        rescued_offers: list[dict[str, Any]] = []
        for o in offers_in:
            resolved_name, rescue = self._maybe_rescue_name(o["name"], entity_kind="card")
            co = dict(o)
            co["name"] = resolved_name
            rescued_offers.append(co)
            if rescue:
                ocr_rescues.append(rescue)

        scored = self.advisor.score_offer(
            rescued_offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            goal=goal,
            active_skills=owned_skills,
            free_slots=free_slots,
            hp_percent=hp_percent,
            rerolls_left=rerolls_left,
            passive_available=can_switch,
            current_crit_chance=crit,
            level=level,
        )
        decision = self.strategy.recommend_action(
            rescued_offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            goal=goal,
            owned_skills=owned_skills,
            free_slots=free_slots,
            hp_percent=hp_percent,
            rerolls_left=rerolls_left,
            banishes_left=banishes_left,
            locks_left=locks_left,
            can_switch_passive=can_switch,
            cathedral_cycle=cathedral_cycle,
            current_crit_chance=crit,
            level=level,
        ).to_dict()

        card_scores = list(scored.get("card_scores") or [])
        chosen_idx = int(decision.get("card_index", scored.get("chosen_index", -1)))
        chosen_name = decision.get("card_name") or scored.get("chosen_card")
        score_delta = float(scored.get("score_delta") or 0.0)
        phase = str(decision.get("phase") or "EARLY_FILL")
        hp_state = str(decision.get("hp_state") or "healthy")
        patch_warnings = [str(w) for w in (scored.get("patch_warnings") or []) if w]

        dafuer, dagegen, summary = self._build_bullets(
            action=str(decision.get("action") or "abstain"),
            chosen_index=chosen_idx,
            chosen_name=str(chosen_name) if chosen_name else None,
            score_delta=score_delta,
            phase=phase,
            hp_state=hp_state,
            card_scores=card_scores,
            patch_warnings=patch_warnings,
            build_stale=build_stale,
            active_buildid=bstatus["active_buildid"],
        )

        return {
            "screen_type": screen_type,
            "action": str(decision.get("action") or "abstain"),
            "card_index": chosen_idx,
            "chosen_card": chosen_name,
            "score": float(decision.get("score") or 0.0),
            "score_delta": score_delta,
            "confidence": float(decision.get("confidence") or 0.0),
            "phase": phase,
            "hp_state": hp_state,
            "build_id": scored.get("build_id"),
            "dafuer_de": dafuer,
            "dagegen_de": dagegen,
            "coach_summary_de": summary,
            "card_scores": card_scores,
            "ocr_rescues": ocr_rescues,
            "patch_warnings": patch_warnings,
            "buildid_status": bstatus,
            "latency_us": round((time.perf_counter() - t0) * 1e6, 2),
        }

    def tool_explain_pros_cons(self, args: dict[str, Any]) -> dict[str, Any]:
        offers_in = self._normalize_offers(args.get("offers"))
        character = str(args.get("character") or "sentinel")
        character_stage = str(args.get("character_stage") or "advanced")
        build_id = args.get("build_id")
        owned_skills = [str(s) for s in (args.get("owned_skills") or [])][:6]
        hp_percent = float(args.get("hp_percent", 100.0))
        crit = float(args.get("current_crit_chance", 0.0))
        level = int(args.get("level", 1))
        resources = args.get("resources") if isinstance(args.get("resources"), dict) else {}

        rescued_offers: list[dict[str, Any]] = []
        ocr_rescues: list[dict[str, Any]] = []
        for o in offers_in:
            rname, rescue = self._maybe_rescue_name(o["name"], entity_kind="card")
            co = dict(o)
            co["name"] = rname
            rescued_offers.append(co)
            if rescue:
                ocr_rescues.append(rescue)

        scored = self.advisor.score_offer(
            rescued_offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            active_skills=owned_skills,
            hp_percent=hp_percent,
            rerolls_left=int(resources.get("rerolls_left", 0)),
            passive_available=bool(resources.get("can_switch_passive", False)),
            current_crit_chance=crit,
            level=level,
        )
        base_metrics = self.advisor.compute_skill_type_metrics(owned_skills)
        base_distinct = int(base_metrics.get("distinct_skill_types", 0))
        base_repeated = int(base_metrics.get("repeated_skill_types", 0))

        cards_out: list[dict[str, Any]] = []
        for cs in scored.get("card_scores", []):
            cname = str(cs.get("name") or "")
            kind = str(cs.get("kind") or "passive")
            affected = [str(x) for x in (cs.get("affected_skills") or []) if x]
            pros: list[str] = []
            cons: list[str] = []
            counterexamples: list[str] = []
            uncertainties: list[str] = []

            reason = str(cs.get("reason") or "").strip()
            if cs.get("score") is not None and float(cs["score"]) >= 50:
                pros.append(message("High deterministic score ({} pts).", f"{float(cs['score']):.1f}"))
            if affected:
                pros.append(message("Boosts {} active skills: {}.", len(affected), ', '.join(affected[:4])))
            if reason and not cs.get("warnings"):
                pros.append(reason)
            for w in cs.get("warnings") or []:
                cons.append(str(w))
            if cs.get("off_build_filler"):
                cons.append(message("Off-build filler for this profile."))

            # Tag delta for active cards
            if kind == "active" and cname not in owned_skills and len(owned_skills) < 6:
                after = self.advisor.compute_skill_type_metrics(owned_skills + [cname])
                d_dist = int(after.get("distinct_skill_types", 0)) - base_distinct
                d_rep = int(after.get("repeated_skill_types", 0)) - base_repeated
                gen_ready = bool(int(after.get("distinct_skill_types", 0)) >= 20)
                sync_pct = min(30.0, round(int(after.get("repeated_skill_types", 0)) * 1.5, 1))
            else:
                d_dist = 0
                d_rep = 0
                gen_ready = bool(base_distinct >= 20)
                sync_pct = min(30.0, round(base_repeated * 1.5, 1))

            # Attach matching strategy rules (rationale/counterexample/uncertainty)
            skill_types = list(self.synergy.get_skill_types(cname))
            statuses = sorted(self.synergy.get_status_synergies(cname))
            lookup_keys = [normalize_lookup_text(cname)] + [normalize_lookup_text(t) for t in skill_types]
            seen_rat: set[str] = set()
            for lk in lookup_keys:
                for rule in self._strategy_rules_by_target.get(lk, []):
                    rat = str(rule.get("rationale") or "").strip()
                    ce = str(rule.get("counterexample") or "").strip()
                    unc = str(rule.get("uncertainty") or "").strip()
                    if rat and rat not in seen_rat:
                        seen_rat.add(rat)
                        pros.append(rat)
                    if ce and ce not in counterexamples:
                        counterexamples.append(ce)
                    if unc and unc not in uncertainties:
                        uncertainties.append(unc)

            if not pros:
                pros.append(message("No clear synergy benefits found."))
            if not cons:
                cons.append(message("No direct conflicts or inactive scopes found."))

            cards_out.append(
                {
                    "name": cname,
                    "kind": kind,
                    "score": cs.get("score"),
                    "pros": pros,
                    "cons": cons,
                    "affected_bar_skills": affected,
                    "tag_delta": {
                        "distinct_types_delta": d_dist,
                        "repeated_types_delta": d_rep,
                        "generalist_ready": gen_ready,
                        "synchrony_bonus_pct": sync_pct,
                    },
                    "status_synergies": statuses,
                    "counterexamples": counterexamples,
                    "uncertainties": uncertainties,
                }
            )

        patch_rows = self.db.conn.execute(
            "SELECT entity_id, warning_de FROM patch_rules WHERE entity_kind IN ('rune', 'mechanic') ORDER BY entity_id"
        ).fetchall()
        patch_notes = [f"{r['entity_id']}: {localize(r['warning_de'])}" for r in patch_rows if r["warning_de"]]

        return {
            "build_id": scored.get("build_id"),
            "cards": cards_out,
            "ocr_rescues": ocr_rescues,
            "non_pick_options": {
                "switch_passive_t": {
                    "available": bool(resources.get("can_switch_passive", False)),
                    "note": message("T switches a full bar to passives. Recheck the new offer."),
                },
                "reroll_r": {
                    "remaining": int(resources.get("rerolls_left", 0)),
                    "note": message("Save R for weak offers or missing core skills."),
                },
                "banish_f": {
                    "remaining": int(resources.get("banishes_left", 0)),
                    "note": message("Use F for recurring unwanted or off-build passives."),
                },
                "lock_c": {
                    "remaining": int(resources.get("locks_left", 0)),
                    "note": message("C saves a strong card for the next level."),
                },
            },
            "patch_1_5d2_notes": patch_notes,
            "buildid_status": self.db.get_buildid_status(),
        }

    def tool_plan_progression(self, args: dict[str, Any]) -> dict[str, Any]:
        goal = str(args.get("goal") or "").strip()
        if not goal:
            raise MCPProtocolError(-32602, "goal must be a non-empty string")
        character = str(args.get("character") or "sentinel")
        character_stage = str(args.get("character_stage") or "advanced")
        build_id = args.get("build_id")
        active_skills = [str(s) for s in (args.get("active_skills") or [])][:6]
        proposed_runes = args.get("proposed_runes")

        plan = self.advisor.plan_next_step(
            goal,
            account_state=args.get("account_state"),
            material_need=bool(args.get("material_need", False)),
            titan_hunt_unlocked=bool(args.get("titan_hunt_unlocked", False)),
        )
        curse = self.advisor.compare_curse_setup(
            current_bonus_pct=float(args.get("curse_current_bonus_pct", 420.0)),
            target_bonus_pct=float(args.get("curse_target_bonus_pct", 600.0)),
            target_minor_stones_pct=float(args.get("curse_target_minor_stones_pct", 365.0)),
        )
        rune_validation = None
        if isinstance(proposed_runes, list):
            rune_validation = self.advisor.validate_runes(
                [str(r) for r in proposed_runes],
                active_skills=active_skills,
                distinct_debuffs=args.get("distinct_debuffs"),
                character_stage=character_stage,
                account_state=args.get("account_state"),
            )

        resolved_bid, preset = self.advisor.get_build_profile(
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            active_skills=tuple(active_skills),
        )
        meta_summary = self.advisor.get_meta_summary()
        return {
            "goal": goal,
            "plan": plan,
            "mode_benchmarks": meta_summary.get("mode_benchmarks") or {},
            "rune_validation": rune_validation,
            "curse_comparison": curse,
            "recommended_build_preset": {"build_id": resolved_bid, "profile": preset} if preset else None,
            "buildid_status": self.db.get_buildid_status(),
        }

    def tool_query_15d2_catalog(self, args: dict[str, Any]) -> dict[str, Any]:
        sql = args.get("sql")
        if sql is not None and str(sql).strip():
            try:
                return self.db.execute_readonly_sql(
                    str(sql),
                    params=args.get("params") or (),
                    limit=int(args.get("limit", 25)),
                )
            except Exception as exc:
                raise MCPProtocolError(-32602, f"Read-only SQL rejected: {exc}") from exc

        return self.db.search_catalog(
            str(args.get("query") or ""),
            mode=str(args.get("mode") or "dual"),
            entity_kind=args.get("entity_kind"),
            kind=args.get("kind"),
            skill_types=args.get("skill_types"),
            archetype=args.get("archetype"),
            include_stale=bool(args.get("include_stale", True)),
            limit=int(args.get("limit", 15)),
        )

    def tool_get_live_hud_state(self, args: dict[str, Any]) -> dict[str, Any]:
        port = int(args.get("port") if args.get("port") is not None else self.hud_port)
        if not (1024 <= port <= 65535):
            raise MCPProtocolError(-32602, "port must be between 1024 and 65535")
        include_history = bool(args.get("include_history", False))
        timeout_ms = max(50, min(1000, int(args.get("timeout_ms", 250))))
        endpoint = f"http://127.0.0.1:{port}/api/state"

        if self.offline_hud:
            return {
                "connected": False,
                "status": "hud_offline",
                "mode": "offline",
                "endpoint": endpoint,
                "profile": None,
                "run_context": None,
                "current_offer": None,
                "resources": None,
                "latencies_ms": None,
                "history": [],
                "reason": "offline_hud_enabled",
            }

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(endpoint, headers={"Accept": "application/json"}, method="GET")
        try:
            with opener.open(req, timeout=timeout_ms / 1000.0) as resp:
                raw_bytes = resp.read(262_144)
                payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException) as exc:
            return {
                "connected": False,
                "status": "hud_offline",
                "mode": "offline",
                "endpoint": endpoint,
                "profile": None,
                "run_context": None,
                "current_offer": None,
                "resources": None,
                "latencies_ms": None,
                "history": [],
                "reason": type(exc).__name__,
            }

        clean = _sanitize_hud_payload(payload) if isinstance(payload, dict) else {}
        history_out = clean.get("history", []) if include_history and isinstance(clean.get("history"), list) else []
        raw_status = str(clean.get("game_status") or clean.get("status") or "connected")
        return {
            "connected": True,
            "status": raw_status,
            "mode": str(clean.get("mode") or "read_only"),
            "endpoint": endpoint,
            "profile": clean.get("profile"),
            "run_context": clean.get("run_context") or {
                "level": clean.get("level"),
                "hp_percent": clean.get("hp_percent"),
                "slots_occupied": clean.get("slots_occupied"),
                "bar": clean.get("bar") or [],
            },
            "current_offer": clean.get("current_offer") or clean.get("decision"),
            "resources": clean.get("resources"),
            "latencies_ms": clean.get("latencies_ms"),
            "history": history_out,
        }

    def tool_summarize_run_journal(self, args: dict[str, Any]) -> dict[str, Any]:
        run_id = str(args.get("run_id") or "latest").strip()
        if not _RUN_ID_RE.match(run_id):
            raise MCPProtocolError(-32602, f"Invalid run_id format or path traversal rejected: {run_id}")
        max_recent = max(1, min(20, int(args.get("max_recent_runs", 1))))
        include_unknown = bool(args.get("include_unknown_ocr", True))

        rdir_resolved = self.runs_dir.resolve()
        selected_files: list[Path] = []
        if rdir_resolved.is_dir():
            if run_id == "latest":
                candidates = sorted(rdir_resolved.glob("run_*.jsonl"), key=lambda p: p.name, reverse=True)
                selected_files = [p for p in candidates if p.stat().st_size > 0][:max_recent]
            elif run_id == "all":
                candidates = sorted(rdir_resolved.glob("run_*.jsonl"), key=lambda p: p.name, reverse=True)
                selected_files = [p for p in candidates if p.stat().st_size > 0][:max_recent]
            else:
                target = (rdir_resolved / f"{run_id}.jsonl").resolve()
                if not target.is_relative_to(rdir_resolved):
                    raise MCPProtocolError(-32602, "Path traversal blocked")
                if target.is_file():
                    selected_files = [target]

        analyzed_ids: list[str] = []
        offers_seen = 0
        total_cards = 0
        recognized_cards = 0
        max_level = 0
        min_hp_ratio = 1.0
        low_hp_events = 0
        phase_counter: Counter[str] = Counter()
        action_counts = {
            "picks": 0,
            "t_switches_recommended": 0,
            "rerolls_recommended": 0,
            "banishes_recommended": 0,
            "abstentions": 0,
        }
        ocr_samples: list[float] = []
        strategy_samples: list[float] = []
        unknown_titles: list[str] = []
        unknown_seen: set[str] = set()

        for fp in selected_files:
            resolved_fp = fp.resolve()
            if not resolved_fp.is_relative_to(rdir_resolved):
                raise MCPProtocolError(-32602, "Path traversal blocked")
            analyzed_ids.append(fp.stem)
            with resolved_fp.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    offers_seen += 1
                    lvl = row.get("level")
                    if isinstance(lvl, int) and not isinstance(lvl, bool):
                        max_level = max(max_level, lvl)
                    hp = row.get("hp_ratio")
                    if isinstance(hp, (int, float)) and not isinstance(hp, bool):
                        hpf = max(0.0, min(1.0, float(hp)))
                        min_hp_ratio = min(min_hp_ratio, hpf)
                        if hpf <= 0.40:
                            low_hp_events += 1
                    for card in (row.get("cards") or [])[:6]:
                        if not isinstance(card, dict):
                            continue
                        total_cards += 1
                        if card.get("recognized"):
                            recognized_cards += 1
                        elif include_unknown:
                            title = str(card.get("title") or card.get("name") or "").strip()
                            if title and "/" not in title and len(title) <= 64:
                                key = title.casefold()
                                if key not in unknown_seen and len(unknown_titles) < 25:
                                    unknown_seen.add(key)
                                    unknown_titles.append(title)
                    dec = row.get("decision") or {}
                    if isinstance(dec, dict):
                        ph = str(dec.get("phase") or "UNKNOWN")
                        phase_counter[ph] += 1
                        act = str(dec.get("action") or "").casefold()
                        if act == "pick":
                            action_counts["picks"] += 1
                        elif act in ("switch_passive", "switch", "t_switch"):
                            action_counts["t_switches_recommended"] += 1
                        elif act == "reroll":
                            action_counts["rerolls_recommended"] += 1
                        elif act == "banish":
                            action_counts["banishes_recommended"] += 1
                        elif act in ("abstain", "uncertain", "none"):
                            action_counts["abstentions"] += 1
                    lat = row.get("latencies_ms") or {}
                    if isinstance(lat, dict):
                        ov = lat.get("ocr")
                        if isinstance(ov, (int, float)) and not isinstance(ov, bool) and float(ov) > 0:
                            ocr_samples.append(float(ov))
                        sv = lat.get("strategy")
                        if isinstance(sv, (int, float)) and not isinstance(sv, bool) and float(sv) > 0:
                            strategy_samples.append(float(sv))

        rec_ratio = round(recognized_cards / total_cards, 4) if total_cards > 0 else 0.0
        ocr_rescues: list[dict[str, Any]] = []
        if include_unknown:
            for ut in unknown_titles[:10]:
                rescue = self.db.rescue_ocr_query(ut, entity_kind="card", limit=1, include_stale=True)
                if rescue["results"] and float(rescue["results"][0]["similarity"]) >= 0.50:
                    top = rescue["results"][0]
                    ocr_rescues.append(
                        {
                            "raw": ut,
                            "rescued_to": str(top["canonical_name"]),
                            "entity_kind": "card",
                            "similarity": float(top["similarity"]),
                            "query_time_ms": float(rescue["query_time_ms"]),
                        }
                    )

        takeaways: list[str] = []
        if not analyzed_ids:
            takeaways.append(message("No matching local run journals found."))
        else:
            takeaways.append(message(
                "Analyzed {} run(s) with {} offers ({}% recognition).",
                len(analyzed_ids),
                offers_seen,
                f'{rec_ratio * 100:.1f}',
            ))
            if total_cards > 0 and rec_ratio < 0.90:
                takeaways.append(message("OCR recognition below 90%. Use Dual-FTS5 trigram search for unknown titles."))
            if low_hp_events > 0:
                takeaways.append(message("Recorded {} offers at low or critical HP (<= 40%).", low_hp_events))
            if action_counts["abstentions"] > 0:
                takeaways.append(message(
                    "{} abstentions, often due to uncertain stat changes or close ties.",
                    action_counts['abstentions'],
                ))

        return {
            "runs_analyzed": len(analyzed_ids),
            "run_ids": analyzed_ids,
            "max_level": max_level if analyzed_ids else None,
            "offers_seen": offers_seen,
            "recognized_cards_ratio": rec_ratio,
            "phase_breakdown": dict(sorted(phase_counter.items())),
            "action_breakdown": action_counts,
            "min_hp_ratio": round(min_hp_ratio, 4) if analyzed_ids else None,
            "low_hp_events": low_hp_events,
            "unknown_titles": unknown_titles if include_unknown else [],
            "ocr_rescue_suggestions": ocr_rescues,
            "latency_ms": {
                "ocr_p50": _percentile(ocr_samples, 50.0),
                "ocr_p95": _percentile(ocr_samples, 95.0),
                "strategy_p50": _percentile(strategy_samples, 50.0),
                "strategy_p95": _percentile(strategy_samples, 95.0),
            },
            "coaching_takeaways": takeaways,
        }

    def read_resource(self, uri: str) -> dict[str, Any]:
        u = str(uri or "").strip()
        if u == "soulstone://patch/1.5d2/rules":
            rows = self.db.conn.execute("SELECT * FROM patch_rules ORDER BY entity_kind, rule_id").fetchall()
            data: Any = {
                "patch": PINNED_PATCH,
                "build_status": self.db.get_buildid_status(),
                "rules": [
                    {
                        "rule_id": r["rule_id"],
                        "entity_kind": r["entity_kind"],
                        "entity_id": r["entity_id"],
                        "constraint": json.loads(r["constraint_json"]),
                        "warning_de": r["warning_de"],
                        "provenance": r["provenance"],
                        "is_stale": bool(r["is_stale"]),
                    }
                    for r in rows
                ],
            }
        elif u == "soulstone://catalog/1.5d2/cards":
            rows = self.db.conn.execute("SELECT * FROM cards ORDER BY canonical_name").fetchall()
            data = {
                "patch": PINNED_PATCH,
                "count": len(rows),
                "cards": [
                    {
                        "card_id": r["card_id"],
                        "native_id": r["native_id"],
                        "canonical_name": r["canonical_name"],
                        "kind": r["kind"],
                        "target_scope": r["target_scope"],
                        "skill_types": json.loads(r["skill_types_json"]),
                        "archetypes": json.loads(r["archetypes_json"]),
                        "is_stale": bool(r["is_stale"]),
                    }
                    for r in rows
                ],
            }
        elif u == "soulstone://catalog/1.5d2/stats":
            data = {
                "patch": PINNED_PATCH,
                "counts": self.db.get_counts(),
                "build_status": self.db.get_buildid_status(),
                "run_aggregates": self.db.get_run_aggregates(),
            }
        elif u == "soulstone://builds/1.5d2":
            b_rows = self.db.conn.execute("SELECT * FROM builds ORDER BY build_id").fetchall()
            r_rows = self.db.conn.execute("SELECT * FROM runes ORDER BY rune_id").fetchall()
            data = {
                "patch": PINNED_PATCH,
                "build_count": len(b_rows),
                "rune_count": len(r_rows),
                "builds": [self.db._hydrate_entity("build", r["build_id"]) for r in b_rows],
                "runes": [self.db._hydrate_entity("rune", r["rune_id"]) for r in r_rows],
            }
        elif u == "soulstone://titans/1.5d2":
            t_rows = self.db.conn.execute("SELECT titan_id FROM titan_pools ORDER BY titan_id").fetchall()
            data = {
                "patch": PINNED_PATCH,
                "count": len(t_rows),
                "titans": [self.db._hydrate_entity("titan", r["titan_id"]) for r in t_rows],
            }
        elif u == "soulstone://hud/state":
            data = self.tool_get_live_hud_state({})
        elif u == "soulstone://journals/latest/summary":
            data = self.tool_summarize_run_journal({"run_id": "latest", "max_recent_runs": 1})
        elif u.startswith("soulstone://catalog/1.5d2/card/"):
            slug = u.removeprefix("soulstone://catalog/1.5d2/card/").strip()
            if not _CARD_SLUG_RE.match(slug):
                raise MCPProtocolError(-32602, f"Invalid card slug: {slug}")
            res = self.db.search_catalog(slug.replace("_", " ").replace("-", " "), entity_kind="card", limit=1)
            if not res["results"]:
                raise MCPProtocolError(-32002, f"Card not found: {slug}")
            data = res["results"][0]
        elif u.startswith("soulstone://builds/1.5d2/"):
            bid = u.removeprefix("soulstone://builds/1.5d2/").strip()
            item = self.db._hydrate_entity("build", bid)
            if item is None:
                raise MCPProtocolError(-32002, f"Build not found: {bid}")
            data = item
        elif u.startswith("soulstone://titans/1.5d2/"):
            tid = u.removeprefix("soulstone://titans/1.5d2/").strip()
            item = self.db._hydrate_entity("titan", tid)
            if item is None:
                raise MCPProtocolError(-32002, f"Titan not found: {tid}")
            data = item
        else:
            raise MCPProtocolError(-32002, f"Unknown resource URI: {u}")

        return {
            "contents": [
                {
                    "uri": u,
                    "mimeType": "application/json",
                    "text": json.dumps(public_fields(localize(data)), ensure_ascii=False),
                }
            ]
        }

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        """Process one decoded JSON-RPC 2.0 request/notification dict."""
        if not isinstance(msg, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id"),
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 Request"},
            }

        method = msg["method"]
        has_id = "id" in msg
        req_id = msg.get("id")
        params = msg.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if not has_id:
                return None
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "params must be an object"},
            }

        # Notifications (no id) produce zero response frames.
        if method == "notifications/initialized":
            self.initialized = True
            return None
        if method.startswith("notifications/") and not has_id:
            return None
        if not has_id:
            return None

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or "2024-11-05")
                proto = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
                result: Any = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "Assist-Only deterministic ground-truth MCP server for Soulstone Survivors Patch 1.5d2. "
                        "Read-only; sends zero game inputs."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": _tool_definitions()}
            elif method == "tools/call":
                tname = params.get("name")
                targs = params.get("arguments")
                if targs is None:
                    targs = {}
                if not isinstance(tname, str) or not isinstance(targs, dict):
                    raise MCPProtocolError(-32602, "tools/call requires string 'name' and object 'arguments'")
                dispatch = {
                    "evaluate_offer": self.tool_evaluate_offer,
                    "explain_pros_cons": self.tool_explain_pros_cons,
                    "plan_progression": self.tool_plan_progression,
                    "query_15d2_catalog": self.tool_query_15d2_catalog,
                    "get_live_hud_state": self.tool_get_live_hud_state,
                    "summarize_run_journal": self.tool_summarize_run_journal,
                }
                handler = dispatch.get(tname)
                if handler is None:
                    raise MCPProtocolError(-32602, f"Unknown tool: {tname}")
                payload = handler(targs)
                if tname == "query_15d2_catalog" and not targs.get("sql"):
                    payload = public_fields(localize(payload))
                elif tname not in ("get_live_hud_state", "query_15d2_catalog"):
                    payload = public_fields(payload)
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                    "structuredContent": payload,
                    "isError": False,
                }
            elif method == "resources/list":
                result = {"resources": _static_resources()}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": _resource_templates()}
            elif method == "resources/read":
                uri = params.get("uri")
                if not isinstance(uri, str) or not uri.strip():
                    raise MCPProtocolError(-32602, "resources/read requires non-empty string 'uri'")
                result = self.read_resource(uri)
            else:
                raise MCPProtocolError(-32601, f"Method not found: {method}")

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except MCPProtocolError as exc:
            err: dict[str, Any] = {"code": exc.code, "message": exc.message}
            if exc.data is not None:
                err["data"] = exc.data
            return {"jsonrpc": "2.0", "id": req_id, "error": err}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": f"Internal error: {type(exc).__name__}"},
            }

    def serve_stdio(self, stdin: Any = None, stdout: Any = None) -> int:
        """Serve JSON-RPC 2.0 over stdio supporting both newline-delimited JSON and Content-Length framing."""
        in_stream = stdin if stdin is not None else sys.stdin.buffer
        out_stream = stdout if stdout is not None else sys.stdout.buffer

        while True:
            first_line = in_stream.readline()
            if not first_line:
                break
            stripped = first_line.strip()
            if not stripped:
                continue

            use_lsp_framing = stripped.lower().startswith(b"content-length:")
            if use_lsp_framing:
                headers: dict[str, str] = {}
                hdr_line = first_line
                while hdr_line and hdr_line not in (b"\r\n", b"\n"):
                    parts = hdr_line.decode("ascii", errors="replace").split(":", 1)
                    if len(parts) == 2:
                        headers[parts[0].strip().lower()] = parts[1].strip()
                    hdr_line = in_stream.readline()
                try:
                    length = int(headers.get("content-length", "0"))
                except ValueError:
                    resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid Content-Length"}}
                    self._write_frame(out_stream, resp, use_lsp_framing=True)
                    continue
                if length <= 0 or length > 8_388_608:
                    resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Content-Length out of bounds"}}
                    self._write_frame(out_stream, resp, use_lsp_framing=True)
                    continue
                raw_body = in_stream.read(length)
            else:
                raw_body = stripped

            try:
                msg = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                self._write_frame(out_stream, resp, use_lsp_framing=use_lsp_framing)
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                self._write_frame(out_stream, resp, use_lsp_framing=use_lsp_framing)

        return 0

    @staticmethod
    def _write_frame(out_stream: Any, payload: dict[str, Any], *, use_lsp_framing: bool) -> None:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if use_lsp_framing:
            header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
            out_stream.write(header + encoded)
        else:
            out_stream.write(encoded + b"\n")
        out_stream.flush()


def _main() -> int:
    parser = argparse.ArgumentParser(description="Soulstone Survivors local stdio MCP server (Patch 1.5d2)")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite knowledge database")
    parser.add_argument("--runs-dir", default=str(DEFAULT_RUNS_DIR), help="Path to local JSONL runs directory")
    parser.add_argument(
        "--hud-port",
        type=int,
        default=int(os.getenv("SS_MCP_HUD_PORT") or DEFAULT_HUD_PORT),
        help="Loopback port for read-only live HUD GET /api/state",
    )
    parser.add_argument(
        "--offline-hud",
        action="store_true",
        default=os.getenv("SS_MCP_HUD_OFFLINE", "") == "1",
        help="Skip HTTP HUD requests and return hud_offline immediately",
    )
    parser.add_argument("--language", choices=("en", "de"), default="en", help="Coaching language (default: en)")
    args = parser.parse_args()
    configure(args.language)

    server = SoulstoneMCPServer(
        db_path=args.db,
        runs_dir=args.runs_dir,
        hud_port=args.hud_port,
        offline_hud=args.offline_hud,
    )
    try:
        return server.serve_stdio()
    finally:
        server.close()


if __name__ == "__main__":
    raise SystemExit(_main())
