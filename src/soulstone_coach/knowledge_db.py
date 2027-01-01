"""Pure stdlib SQLite STRICT + Dual-FTS5 knowledge database for Soulstone Survivors (Patch 1.5d2).

Features:
- Every regular table uses SQLite STRICT typing with CHECK constraints and foreign keys.
- Atomic pre-migration backups via sqlite3.Connection.backup() (0600 permissions).
- Dual FTS5 virtual tables:
  * catalog_unicode_fts (unicode61 remove_diacritics 2) for exact/prefix/tag search.
  * catalog_trigram_fts (trigram) synced via triggers on catalog_aliases for < 1 ms OCR typo rescue.
- Automatic Steam appmanifest_2066020.acf buildid verification against pinned buildid 23712095,
  marking heuristic and patch-sensitive entries stale when the build changes.
- Clean-room ingestion of 524 cards (synergy_15d2.json), 20 builds & 20 runes (meta_profiles.json),
  12 Titan Hunt pools (titan_hunt_catalog.json), Patch 1.5d2 rules, and aggregated privacy-safe
  statistics from local JSONL run journals (zero raw images, zero PIDs, zero paths, zero secrets).
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import statistics
import time
from typing import Any, Callable
import urllib.parse

STEAM_APPID = 2066020
PINNED_BUILDID = "23712095"
BALANCE_BUILDID = "23706374"
PINNED_PATCH = "1.5d2"
SCHEMA_VERSION = 1

SOULSTONE_ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = Path(
    os.getenv("SS_KNOWLEDGE_DB") or (Path.home() / ".local/share/soulstone-sentinel/knowledge.sqlite3")
)
DEFAULT_RUNS_DIR = Path(
    os.getenv("SS_RUNS_DIR") or (Path.home() / ".local/share/soulstone-sentinel/runs")
)
DEFAULT_MANIFEST_CANDIDATES: tuple[Path, ...] = (
    Path.home() / ".local/share/Steam/steamapps/appmanifest_2066020.acf",
    Path.home() / ".steam/steam/steamapps/appmanifest_2066020.acf",
    Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/appmanifest_2066020.acf",
)

READONLY_ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "game_builds",
        "cards",
        "builds",
        "runes",
        "titan_pools",
        "patch_rules",
        "catalog_aliases",
        "run_journal_summaries",
        "catalog_unicode_fts",
        "catalog_unicode_fts_data",
        "catalog_unicode_fts_idx",
        "catalog_unicode_fts_content",
        "catalog_unicode_fts_docsize",
        "catalog_unicode_fts_config",
        "catalog_trigram_fts",
        "catalog_trigram_fts_data",
        "catalog_trigram_fts_idx",
        "catalog_trigram_fts_content",
        "catalog_trigram_fts_docsize",
        "catalog_trigram_fts_config",
    }
)

_MANIFEST_KV_RE = re.compile(r'"(appid|buildid|name)"\s+"([^"]*)"')
_LAST_OWNER_LINE_RE = re.compile(r'(?im)^\s*"LastOwner"\s+"[^"]*"\s*$')
_HEX_ID_RE = re.compile(r"0x[0-9a-fA-F]{6,}")
_SECRET_SUBSTR_RE = re.compile(
    r"(?i)(/Users/|/home/|session_token_|auth_cookie_|data:image/|\.png|\.jpg|"
    r"lastowner|76561198|tok_prefix_|glpat-|akia[0-9a-z]{8,}|begin private key|"
    r"\bsk-[a-z0-9_-]{8,}|api_key|secret_key|password|\bbearer\s+\S+)"
)
_LOCAL_REF_RE = re.compile(
    r"(?i)(raw_scrape_|internal_notes_|abnahme_report|cathedral\.py|"
    r"run_strategy\.py|meta_profiles\.json|test_strategy_replay\.py)"
)

_STRICT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    meta_key TEXT PRIMARY KEY,
    int_value INTEGER,
    text_value TEXT,
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS game_builds (
    steam_buildid TEXT PRIMARY KEY,
    steam_appid INTEGER NOT NULL,
    patch_label TEXT NOT NULL,
    balance_buildid TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('verified', 'unverified_update', 'superseded'))
) STRICT;

CREATE TABLE IF NOT EXISTS cards (
    card_id TEXT PRIMARY KEY,
    native_id TEXT,
    canonical_name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('active', 'passive', 'special', 'titanic_power')),
    target_scope TEXT NOT NULL CHECK (target_scope IN ('bar', 'global', 'skills', 'either', 'direction', 'arena')),
    in_recognized_409 INTEGER NOT NULL CHECK (in_recognized_409 IN (0, 1)),
    skill_types_json TEXT NOT NULL,
    archetypes_json TEXT NOT NULL,
    status_synergies_json TEXT NOT NULL,
    base_weight REAL NOT NULL,
    is_nuisance INTEGER NOT NULL CHECK (is_nuisance IN (0, 1)),
    provenance TEXT NOT NULL CHECK (provenance IN ('seed', 'verified_local', 'curated_15d2', 'curated_public', 'llm_staged', 'heuristic')),
    patch_sensitive INTEGER NOT NULL DEFAULT 0 CHECK (patch_sensitive IN (0, 1)),
    valid_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    stale_since_buildid TEXT REFERENCES game_builds(steam_buildid),
    is_stale INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS builds (
    build_id TEXT PRIMARY KEY,
    character TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('early', 'advanced')),
    weapon TEXT NOT NULL,
    archetype TEXT NOT NULL,
    starter_skills_json TEXT NOT NULL,
    core_skills_json TEXT NOT NULL,
    fallback_skills_json TEXT NOT NULL,
    avoid_skills_json TEXT NOT NULL,
    recommended_runes_json TEXT NOT NULL,
    provenance TEXT NOT NULL CHECK (provenance IN ('seed', 'verified_local', 'curated_15d2', 'heuristic')),
    patch_sensitive INTEGER NOT NULL DEFAULT 1 CHECK (patch_sensitive IN (0, 1)),
    valid_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    stale_since_buildid TEXT REFERENCES game_builds(steam_buildid),
    is_stale INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS runes (
    rune_id TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    slot_group TEXT NOT NULL CHECK (slot_group IN ('versatility', 'tenacity')),
    cost INTEGER NOT NULL CHECK (cost >= 0 AND cost <= 9),
    default_locked INTEGER NOT NULL CHECK (default_locked IN (0, 1)),
    effect_summary_de TEXT NOT NULL,
    warning_de TEXT NOT NULL,
    provenance TEXT NOT NULL CHECK (provenance IN ('seed', 'verified_local', 'curated_15d2', 'heuristic')),
    patch_sensitive INTEGER NOT NULL DEFAULT 1 CHECK (patch_sensitive IN (0, 1)),
    valid_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    stale_since_buildid TEXT REFERENCES game_builds(steam_buildid),
    is_stale INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS titan_pools (
    titan_id TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    title TEXT NOT NULL,
    arena TEXT NOT NULL,
    role TEXT NOT NULL,
    selectable_on_map INTEGER NOT NULL CHECK (selectable_on_map IN (0, 1)),
    aliases_json TEXT NOT NULL,
    arena_materials_json TEXT NOT NULL,
    material_tags_json TEXT NOT NULL,
    power_archetypes_json TEXT NOT NULL,
    synergy_weights_json TEXT NOT NULL,
    verified_powers_json TEXT NOT NULL,
    field_provenance_json TEXT NOT NULL,
    provenance TEXT NOT NULL CHECK (provenance IN ('verified', 'heuristic')),
    has_heuristic_fields INTEGER NOT NULL CHECK (has_heuristic_fields IN (0, 1)),
    patch_sensitive INTEGER NOT NULL DEFAULT 1 CHECK (patch_sensitive IN (0, 1)),
    valid_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    stale_since_buildid TEXT REFERENCES game_builds(steam_buildid),
    is_stale INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS patch_rules (
    rule_id TEXT PRIMARY KEY,
    entity_kind TEXT NOT NULL CHECK (entity_kind IN ('rune', 'mechanic', 'curse', 'cathedral', 'titan', 'trap', 'strategy')),
    entity_id TEXT NOT NULL,
    constraint_json TEXT NOT NULL,
    warning_de TEXT NOT NULL,
    provenance TEXT NOT NULL CHECK (provenance IN ('seed', 'verified_local', 'curated_15d2', 'heuristic', 'llm_staged')),
    patch_sensitive INTEGER NOT NULL DEFAULT 1 CHECK (patch_sensitive IN (0, 1)),
    valid_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    stale_since_buildid TEXT REFERENCES game_builds(steam_buildid),
    is_stale INTEGER NOT NULL DEFAULT 0 CHECK (is_stale IN (0, 1)),
    updated_at TEXT NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS catalog_aliases (
    alias_id INTEGER PRIMARY KEY,
    alias_norm TEXT NOT NULL,
    raw_label TEXT NOT NULL,
    entity_kind TEXT NOT NULL CHECK (entity_kind IN ('card', 'titan', 'build', 'rune', 'rule')),
    entity_id TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    lang TEXT NOT NULL CHECK (lang IN ('en', 'de', 'alias', 'arena', 'compact')),
    provenance TEXT NOT NULL CHECK (provenance IN ('seed', 'verified_local', 'curated_15d2', 'heuristic', 'journal_confirmed')),
    card_id TEXT REFERENCES cards(card_id) ON DELETE CASCADE,
    titan_id TEXT REFERENCES titan_pools(titan_id) ON DELETE CASCADE,
    build_id TEXT REFERENCES builds(build_id) ON DELETE CASCADE,
    rune_id TEXT REFERENCES runes(rune_id) ON DELETE CASCADE,
    rule_id TEXT REFERENCES patch_rules(rule_id) ON DELETE CASCADE,
    UNIQUE(alias_norm, entity_kind, entity_id)
) STRICT;

CREATE TABLE IF NOT EXISTS run_journal_summaries (
    run_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('run_journal', 'shadow_learn')),
    steam_buildid TEXT NOT NULL REFERENCES game_builds(steam_buildid),
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    goal TEXT NOT NULL,
    max_level INTEGER NOT NULL,
    offers_seen INTEGER NOT NULL,
    total_cards INTEGER NOT NULL,
    recognized_cards INTEGER NOT NULL,
    recognized_ratio REAL NOT NULL,
    picks_count INTEGER NOT NULL,
    t_switches_count INTEGER NOT NULL,
    rerolls_count INTEGER NOT NULL,
    banishes_count INTEGER NOT NULL,
    abstentions_count INTEGER NOT NULL,
    confirmed_outcomes INTEGER NOT NULL,
    human_vetoes INTEGER NOT NULL,
    min_hp_ratio REAL NOT NULL,
    low_hp_offers INTEGER NOT NULL,
    tiebreak_offers INTEGER NOT NULL,
    ocr_p50_ms REAL NOT NULL,
    ocr_p95_ms REAL NOT NULL,
    strategy_p50_ms REAL NOT NULL,
    strategy_p95_ms REAL NOT NULL,
    phase_counts_json TEXT NOT NULL,
    unknown_titles_json TEXT NOT NULL,
    ingested_at TEXT NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS idx_cards_kind_stale ON cards(kind, is_stale);
CREATE INDEX IF NOT EXISTS idx_builds_char_stale ON builds(character, is_stale);
CREATE INDEX IF NOT EXISTS idx_titans_stale ON titan_pools(is_stale, has_heuristic_fields);
CREATE INDEX IF NOT EXISTS idx_rules_kind_stale ON patch_rules(entity_kind, is_stale);
CREATE INDEX IF NOT EXISTS idx_aliases_entity ON catalog_aliases(entity_kind, entity_id);
CREATE INDEX IF NOT EXISTS idx_aliases_norm ON catalog_aliases(alias_norm);

CREATE VIRTUAL TABLE IF NOT EXISTS catalog_unicode_fts USING fts5(
    entity_kind UNINDEXED,
    entity_id UNINDEXED,
    canonical_name,
    aliases_text,
    tags_text,
    summary_text,
    tokenize='unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE IF NOT EXISTS catalog_trigram_fts USING fts5(
    alias_norm,
    entity_kind UNINDEXED,
    entity_id UNINDEXED,
    canonical_name UNINDEXED,
    raw_label UNINDEXED,
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS catalog_aliases_ai AFTER INSERT ON catalog_aliases BEGIN
    INSERT INTO catalog_trigram_fts(rowid, alias_norm, entity_kind, entity_id, canonical_name, raw_label)
    VALUES (new.alias_id, new.alias_norm, new.entity_kind, new.entity_id, new.canonical_name, new.raw_label);
END;

CREATE TRIGGER IF NOT EXISTS catalog_aliases_au AFTER UPDATE ON catalog_aliases BEGIN
    DELETE FROM catalog_trigram_fts WHERE rowid = old.alias_id;
    INSERT INTO catalog_trigram_fts(rowid, alias_norm, entity_kind, entity_id, canonical_name, raw_label)
    VALUES (new.alias_id, new.alias_norm, new.entity_kind, new.entity_id, new.canonical_name, new.raw_label);
END;

CREATE TRIGGER IF NOT EXISTS catalog_aliases_ad AFTER DELETE ON catalog_aliases BEGIN
    DELETE FROM catalog_trigram_fts WHERE rowid = old.alias_id;
END;
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_lookup_text(raw: str) -> str:
    """Casefold, replace punctuation/symbols with spaces, and collapse whitespace."""
    if not raw:
        return ""
    cleaned = "".join(ch if (ch.isalnum() or ch == " ") else " " for ch in str(raw).casefold())
    return " ".join(cleaned.split())


def _safe_short_label(value: Any, *, max_len: int = 64) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(ch for ch in value.split() if ch)
    text = "".join(ch for ch in text if ch.isprintable()).strip()
    if not text or len(text) > max_len:
        return ""
    if "/" in text or "\\" in text:
        return ""
    if _HEX_ID_RE.search(text) or _SECRET_SUBSTR_RE.search(text):
        return ""
    return text


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(float(ordered[0]), 4)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return round(float(ordered[lo] + (ordered[hi] - ordered[lo]) * frac), 4)


def _char_ngrams(padded: str, n: int) -> set[str]:
    if len(padded) < n:
        return set()
    return {padded[i : i + n] for i in range(len(padded) - n + 1)}


def _set_private_mode(path: Path, mode: int = 0o600) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def parse_steam_appmanifest(manifest_path: Path | str | None = None) -> dict[str, Any]:
    """Read Steam appmanifest_2066020.acf safely without exposing LastOwner account IDs."""
    candidates: tuple[Path, ...]
    if manifest_path is not None:
        candidates = (Path(manifest_path),)
    else:
        candidates = DEFAULT_MANIFEST_CANDIDATES

    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            raw_text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        sanitized = _LAST_OWNER_LINE_RE.sub("", raw_text)
        sha256 = hashlib.sha256(sanitized.encode("utf-8")).hexdigest()
        parsed = {k: v for k, v in _MANIFEST_KV_RE.findall(sanitized)}
        try:
            appid = int(parsed.get("appid", STEAM_APPID))
        except ValueError:
            appid = STEAM_APPID
        buildid = str(parsed.get("buildid", "")).strip() or PINNED_BUILDID
        return {
            "found": True,
            "manifest_path_found": True,
            "steam_appid": appid,
            "steam_buildid": buildid,
            "manifest_sha256": sha256,
            "matches_pinned": buildid == PINNED_BUILDID,
        }

    fallback_hash = hashlib.sha256(f"pinned:{STEAM_APPID}:{PINNED_BUILDID}:{PINNED_PATCH}".encode("utf-8")).hexdigest()
    return {
        "found": False,
        "manifest_path_found": False,
        "steam_appid": STEAM_APPID,
        "steam_buildid": PINNED_BUILDID,
        "manifest_sha256": fallback_hash,
        "matches_pinned": True,
    }


def _map_card_provenance(raw_source: Any) -> str:
    src = str(raw_source or "").strip().casefold()
    if src == "seed":
        return "seed"
    if src == "local_only":
        return "verified_local"
    if src == "curated_15d2":
        return "curated_15d2"
    if src == "curated_public":
        return "curated_public"
    if src == "llm_staged":
        return "llm_staged"
    return "heuristic"


def _sanitize_rule_text(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = " ".join(text.split())
    if _LOCAL_REF_RE.search(cleaned):
        return ""
    return cleaned[:400]


def _extract_run_summary(path: Path) -> dict[str, Any] | None:
    """Aggregate one privacy-safe JSONL run file with zero images, PIDs, paths, or secrets."""
    name = path.name
    if name.startswith("shadow_learn_"):
        source_kind = "shadow_learn"
    elif name.startswith("run_"):
        source_kind = "run_journal"
    else:
        return None
    run_id = path.stem
    if not re.fullmatch(r"(run|shadow_learn)_[0-9_]+", run_id):
        return None

    started_at = ""
    ended_at = ""
    profile_id = ""
    goal = ""
    max_level = 0
    offers_seen = 0
    total_cards = 0
    recognized_cards = 0
    picks_count = 0
    t_switches_count = 0
    rerolls_count = 0
    banishes_count = 0
    abstentions_count = 0
    confirmed_outcomes = 0
    human_vetoes = 0
    min_hp_ratio = 1.0
    low_hp_offers = 0
    tiebreak_offers = 0
    ocr_samples: list[float] = []
    strategy_samples: list[float] = []
    phase_counts: Counter[str] = Counter()
    unknown_titles: list[str] = []
    unknown_seen: set[str] = set()
    rows_seen = 0

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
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
                rows_seen += 1

                ts = str(row.get("ts") or "")
                if ts:
                    if not started_at:
                        started_at = ts
                    ended_at = ts

                if source_kind == "run_journal":
                    offers_seen += 1
                    pid_prof = _safe_short_label(row.get("profile_id"), max_len=64)
                    if pid_prof:
                        profile_id = pid_prof
                    row_goal = _safe_short_label(row.get("goal"), max_len=48)
                    if row_goal:
                        goal = row_goal

                    lvl = row.get("level")
                    if isinstance(lvl, int) and not isinstance(lvl, bool):
                        max_level = max(max_level, lvl)

                    hp = row.get("hp_ratio")
                    if isinstance(hp, (int, float)) and not isinstance(hp, bool):
                        hp_f = max(0.0, min(1.0, float(hp)))
                        min_hp_ratio = min(min_hp_ratio, hp_f)
                        if hp_f <= 0.40:
                            low_hp_offers += 1

                    cards = row.get("cards")
                    if isinstance(cards, list):
                        for card in cards[:6]:
                            if not isinstance(card, dict):
                                continue
                            total_cards += 1
                            if bool(card.get("recognized")):
                                recognized_cards += 1
                            else:
                                safe_title = _safe_short_label(card.get("title") or card.get("name"), max_len=64)
                                if safe_title:
                                    key = safe_title.casefold()
                                    if key not in unknown_seen and len(unknown_titles) < 40:
                                        unknown_seen.add(key)
                                        unknown_titles.append(safe_title)

                    dec = row.get("decision")
                    if isinstance(dec, dict):
                        action = str(dec.get("action") or "").casefold()
                        if action == "pick":
                            picks_count += 1
                        elif action in ("switch_passive", "switch", "t_switch"):
                            t_switches_count += 1
                        elif action == "reroll":
                            rerolls_count += 1
                        elif action == "banish":
                            banishes_count += 1
                        elif action in ("abstain", "none", "uncertain"):
                            abstentions_count += 1
                        phase = _safe_short_label(dec.get("phase"), max_len=32) or "UNKNOWN"
                        phase_counts[phase] += 1
                        margin = dec.get("margin")
                        if isinstance(margin, (int, float)) and not isinstance(margin, bool):
                            if 0.0 <= float(margin) <= 6.0:
                                tiebreak_offers += 1

                    outcome = str(row.get("outcome") or "").casefold()
                    if outcome in ("confirmed", "gold_e_recovered", "t_switched", "rerolled", "banished"):
                        confirmed_outcomes += 1
                    elif outcome == "human_veto":
                        human_vetoes += 1

                    lat = row.get("latencies_ms")
                    if isinstance(lat, dict):
                        ocr_v = lat.get("ocr")
                        if isinstance(ocr_v, (int, float)) and not isinstance(ocr_v, bool) and float(ocr_v) > 0:
                            ocr_samples.append(float(ocr_v))
                        strat_v = lat.get("strategy")
                        if isinstance(strat_v, (int, float)) and not isinstance(strat_v, bool) and float(strat_v) > 0:
                            strategy_samples.append(float(strat_v))
                else:
                    lvl = row.get("level")
                    if isinstance(lvl, int) and not isinstance(lvl, bool):
                        max_level = max(max_level, lvl)
                    hp_pct = row.get("hp_percent")
                    if isinstance(hp_pct, (int, float)) and not isinstance(hp_pct, bool):
                        hp_f = max(0.0, min(1.0, float(hp_pct) / 100.0))
                        min_hp_ratio = min(min_hp_ratio, hp_f)
                        if hp_f <= 0.40:
                            low_hp_offers += 1
                    ev = str(row.get("event") or "")
                    if ev == "session_end":
                        os_val = row.get("offers_seen")
                        if isinstance(os_val, int) and not isinstance(os_val, bool):
                            offers_seen = max(offers_seen, os_val)
                        avg_ocr = row.get("avg_ocr_ms")
                        if isinstance(avg_ocr, (int, float)) and not isinstance(avg_ocr, bool) and float(avg_ocr) > 0:
                            ocr_samples.append(float(avg_ocr))
                        gaps = row.get("ocr_gap_titles")
                        if isinstance(gaps, list):
                            for item in gaps[:40]:
                                safe_title = _safe_short_label(item, max_len=64)
                                if safe_title:
                                    key = safe_title.casefold()
                                    if key not in unknown_seen and len(unknown_titles) < 40:
                                        unknown_seen.add(key)
                                        unknown_titles.append(safe_title)
                    if ev:
                        phase_counts[_safe_short_label(ev, max_len=32) or "shadow"] += 1
    except OSError:
        return None

    if rows_seen == 0:
        return None

    rec_ratio = round(recognized_cards / total_cards, 4) if total_cards > 0 else 0.0
    now = _utc_now_iso()
    return {
        "run_id": run_id,
        "source_kind": source_kind,
        "started_at": started_at or now,
        "ended_at": ended_at or started_at or now,
        "profile_id": profile_id,
        "goal": goal,
        "max_level": int(max_level),
        "offers_seen": int(offers_seen),
        "total_cards": int(total_cards),
        "recognized_cards": int(recognized_cards),
        "recognized_ratio": float(rec_ratio),
        "picks_count": int(picks_count),
        "t_switches_count": int(t_switches_count),
        "rerolls_count": int(rerolls_count),
        "banishes_count": int(banishes_count),
        "abstentions_count": int(abstentions_count),
        "confirmed_outcomes": int(confirmed_outcomes),
        "human_vetoes": int(human_vetoes),
        "min_hp_ratio": round(float(min_hp_ratio), 4),
        "low_hp_offers": int(low_hp_offers),
        "tiebreak_offers": int(tiebreak_offers),
        "ocr_p50_ms": _percentile(ocr_samples, 50.0),
        "ocr_p95_ms": _percentile(ocr_samples, 95.0),
        "strategy_p50_ms": _percentile(strategy_samples, 50.0),
        "strategy_p95_ms": _percentile(strategy_samples, 95.0),
        "phase_counts_json": json.dumps(dict(sorted(phase_counts.items())), ensure_ascii=False),
        "unknown_titles_json": json.dumps(unknown_titles, ensure_ascii=False),
        "ingested_at": now,
    }


class KnowledgeDB:
    """SQLite STRICT + Dual-FTS5 knowledge database for Soulstone Survivors Patch 1.5d2."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH, *, read_only: bool = False) -> None:
        self._is_memory = str(db_path) == ":memory:"
        self.db_path: Path | str = ":memory:" if self._is_memory else Path(db_path)
        self.read_only = bool(read_only)

        if self.read_only:
            if self._is_memory:
                raise ValueError("Cannot open :memory: database in read_only URI mode")
            quoted = urllib.parse.quote(str(Path(self.db_path).resolve()), safe="/")
            self.conn = sqlite3.connect(f"file:{quoted}?mode=ro", uri=True, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA query_only = ON;")
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self.conn.execute("PRAGMA busy_timeout = 2000;")
        else:
            if not self._is_memory:
                p = Path(self.db_path)
                if not p.parent.exists():
                    p.parent.mkdir(parents=True, exist_ok=True)
                    _set_private_mode(p.parent, 0o700)
                existed = p.exists()
                self.conn = sqlite3.connect(str(p), check_same_thread=False)
                if not existed:
                    _set_private_mode(p, 0o600)
                else:
                    _set_private_mode(p, 0o600)
            else:
                self.conn = sqlite3.connect(":memory:", check_same_thread=False)

            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self.conn.execute("PRAGMA busy_timeout = 2000;")
            if not self._is_memory:
                self.conn.execute("PRAGMA journal_mode = WAL;")
                self.conn.execute("PRAGMA synchronous = NORMAL;")
            self.init_schema()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "KnowledgeDB":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def init_schema(self) -> None:
        """Create STRICT tables, indexes, Dual-FTS5 virtual tables, and sync triggers."""
        if self.read_only:
            raise PermissionError("Cannot initialize schema on read-only connection")
        self.conn.executescript(_STRICT_SCHEMA_SQL)
        user_ver = int(self.conn.execute("PRAGMA user_version;").fetchone()[0])
        if user_ver == 0:
            now = _utc_now_iso()
            with self.conn:
                self.conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)};")
                self._set_meta("schema_version", int_value=SCHEMA_VERSION, text_value=str(SCHEMA_VERSION), now=now)
                self._set_meta("pinned_buildid", text_value=PINNED_BUILDID, now=now)
                self._set_meta("pinned_patch", text_value=PINNED_PATCH, now=now)
        self.conn.execute("PRAGMA foreign_keys = ON;")

    def _set_meta(
        self,
        key: str,
        *,
        int_value: int | None = None,
        text_value: str | None = None,
        now: str | None = None,
    ) -> None:
        ts = now or _utc_now_iso()
        self.conn.execute(
            """
            INSERT INTO schema_meta(meta_key, int_value, text_value, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(meta_key) DO UPDATE SET
                int_value = excluded.int_value,
                text_value = excluded.text_value,
                updated_at = excluded.updated_at
            """,
            (key, int_value, text_value, ts),
        )

    def get_meta(self, key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT meta_key, int_value, text_value, updated_at FROM schema_meta WHERE meta_key = ?",
            (key,),
        ).fetchone()
        return dict(row) if row is not None else None

    def verify_integrity(self) -> dict[str, Any]:
        """Run PRAGMA foreign_key_check and PRAGMA integrity_check."""
        fk_enabled = int(self.conn.execute("PRAGMA foreign_keys;").fetchone()[0])
        fk_errors = [list(r) for r in self.conn.execute("PRAGMA foreign_key_check;").fetchall()]
        integrity_rows = [str(r[0]) for r in self.conn.execute("PRAGMA integrity_check;").fetchall()]
        ok = (fk_enabled == 1) and (len(fk_errors) == 0) and (integrity_rows == ["ok"])
        return {
            "ok": ok,
            "foreign_keys_enabled": fk_enabled == 1,
            "foreign_key_errors": fk_errors,
            "integrity_check": integrity_rows,
        }

    def list_strict_tables(self) -> dict[str, bool]:
        """Return mapping of regular base tables to their SQLite STRICT flag."""
        rows = self.conn.execute("PRAGMA table_list;").fetchall()
        out: dict[str, bool] = {}
        for row in rows:
            name = str(row["name"])
            ttype = str(row["type"])
            if ttype != "table" or name.startswith("sqlite_"):
                continue
            if name.startswith("catalog_unicode_fts") or name.startswith("catalog_trigram_fts"):
                continue
            out[name] = bool(row["strict"])
        return out

    def create_atomic_backup(self, backup_path: Path | str | None = None) -> Path:
        """Atomically back up the database using sqlite3.Connection.backup()."""
        if self._is_memory and backup_path is None:
            raise ValueError("backup_path is required when backing up an :memory: database")
        if backup_path is None:
            src = Path(self.db_path)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            dst = src.with_name(f"{src.stem}.backup-{stamp}.sqlite3")
        else:
            dst = Path(backup_path)
        if not dst.parent.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            _set_private_mode(dst.parent, 0o700)

        dst_conn = sqlite3.connect(str(dst))
        try:
            self.conn.backup(dst_conn)
            dst_conn.execute("PRAGMA foreign_keys = ON;")
            fk_err = dst_conn.execute("PRAGMA foreign_key_check;").fetchall()
            ic = [r[0] for r in dst_conn.execute("PRAGMA integrity_check;").fetchall()]
            if fk_err or ic != ["ok"]:
                raise RuntimeError(f"Backup verification failed: fk={fk_err!r}, integrity={ic!r}")
        finally:
            dst_conn.close()
        _set_private_mode(dst, 0o600)

        if not self.read_only:
            with self.conn:
                self._set_meta("last_backup_ts", text_value=_utc_now_iso())
        return dst

    def migrate_schema(
        self,
        target_version: int = SCHEMA_VERSION,
        migrations: dict[int, Callable[[sqlite3.Connection], None]] | None = None,
        *,
        backup_dir: Path | None = None,
    ) -> Path | None:
        """Run transactional schema migrations, taking an atomic .backup() beforehand on disk."""
        if self.read_only:
            raise PermissionError("Cannot migrate a read-only database")
        current_version = int(self.conn.execute("PRAGMA user_version;").fetchone()[0])
        if current_version >= target_version:
            return None

        backup_path: Path | None = None
        if current_version > 0 and not self._is_memory:
            src = Path(self.db_path)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            target_dir = Path(backup_dir) if backup_dir is not None else src.parent
            backup_path = self.create_atomic_backup(
                target_dir / f"{src.stem}.pre-v{target_version}-{stamp}.sqlite3"
            )

        mig_map = migrations or {}
        try:
            self.conn.execute("BEGIN;")
            for ver in range(current_version, target_version):
                fn = mig_map.get(ver)
                if fn is not None:
                    fn(self.conn)
                next_ver = ver + 1
                self.conn.execute(f"PRAGMA user_version = {int(next_ver)};")
                self._set_meta("schema_version", int_value=next_ver, text_value=str(next_ver))
            integrity = self.verify_integrity()
            if not integrity["ok"]:
                raise RuntimeError(f"Post-migration integrity failure: {integrity!r}")
            self.conn.execute("COMMIT;")
        except Exception:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK;")
            raise
        return backup_path

    def _ensure_build_row(
        self,
        buildid: str,
        *,
        appid: int = STEAM_APPID,
        patch_label: str = PINNED_PATCH,
        manifest_sha256: str = "",
        status: str = "verified",
        now: str | None = None,
    ) -> None:
        ts = now or _utc_now_iso()
        digest = manifest_sha256 or hashlib.sha256(f"{appid}:{buildid}:{patch_label}".encode("utf-8")).hexdigest()
        self.conn.execute(
            """
            INSERT INTO game_builds(steam_buildid, steam_appid, patch_label, balance_buildid, manifest_sha256, detected_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(steam_buildid) DO UPDATE SET
                manifest_sha256 = excluded.manifest_sha256,
                detected_at = excluded.detected_at,
                status = excluded.status
            """,
            (str(buildid), int(appid), str(patch_label), BALANCE_BUILDID, digest, ts, status),
        )

    def check_and_apply_buildid(
        self,
        manifest_path: Path | str | None = None,
        *,
        override_buildid: str | None = None,
    ) -> dict[str, Any]:
        """Verify Steam appmanifest buildid against PINNED_BUILDID and mark stale entries."""
        if self.read_only:
            raise PermissionError("Cannot update buildid status on read-only database")
        manifest = parse_steam_appmanifest(manifest_path)
        detected = str(override_buildid).strip() if override_buildid else str(manifest["steam_buildid"])
        digest = (
            hashlib.sha256(f"override:{STEAM_APPID}:{detected}".encode("utf-8")).hexdigest()
            if override_buildid
            else str(manifest["manifest_sha256"])
        )
        now = _utc_now_iso()
        build_changed = detected != PINNED_BUILDID

        with self.conn:
            if build_changed:
                self._ensure_build_row(PINNED_BUILDID, status="superseded", now=now)
                self._ensure_build_row(
                    detected,
                    appid=int(manifest["steam_appid"]),
                    patch_label=f"unknown_post_{PINNED_PATCH}",
                    manifest_sha256=digest,
                    status="unverified_update",
                    now=now,
                )
                self._set_meta("active_buildid", text_value=detected, now=now)
                self._set_meta("build_changed", int_value=1, text_value="true", now=now)

                self.conn.execute(
                    """
                    UPDATE cards
                    SET is_stale = 1, stale_since_buildid = ?, updated_at = ?
                    WHERE provenance IN ('heuristic', 'curated_public', 'llm_staged') OR patch_sensitive = 1
                    """,
                    (detected, now),
                )
                self.conn.execute(
                    """
                    UPDATE titan_pools
                    SET is_stale = 1, stale_since_buildid = ?, updated_at = ?
                    WHERE provenance = 'heuristic' OR has_heuristic_fields = 1 OR patch_sensitive = 1
                    """,
                    (detected, now),
                )
                self.conn.execute(
                    """
                    UPDATE patch_rules
                    SET is_stale = 1, stale_since_buildid = ?, updated_at = ?
                    WHERE provenance IN ('heuristic', 'llm_staged', 'curated_15d2') OR patch_sensitive = 1
                    """,
                    (detected, now),
                )
                self.conn.execute(
                    """
                    UPDATE builds
                    SET is_stale = 1, stale_since_buildid = ?, updated_at = ?
                    WHERE provenance = 'heuristic' OR patch_sensitive = 1
                    """,
                    (detected, now),
                )
                self.conn.execute(
                    """
                    UPDATE runes
                    SET is_stale = 1, stale_since_buildid = ?, updated_at = ?
                    WHERE provenance = 'heuristic' OR patch_sensitive = 1
                    """,
                    (detected, now),
                )
            else:
                self._ensure_build_row(
                    PINNED_BUILDID,
                    appid=int(manifest["steam_appid"]),
                    patch_label=PINNED_PATCH,
                    manifest_sha256=digest,
                    status="verified",
                    now=now,
                )
                self._set_meta("active_buildid", text_value=PINNED_BUILDID, now=now)
                self._set_meta("build_changed", int_value=0, text_value="false", now=now)
                for tbl in ("cards", "titan_pools", "patch_rules", "builds", "runes"):
                    self.conn.execute(
                        f"UPDATE {tbl} SET is_stale = 0, stale_since_buildid = NULL, updated_at = ? WHERE valid_buildid = ?",
                        (now, PINNED_BUILDID),
                    )

        stale_counts = self.get_stale_counts()
        integrity = self.verify_integrity()
        if not integrity["ok"]:
            raise RuntimeError(f"Integrity check failed after buildid update: {integrity!r}")
        return {
            "pinned_buildid": PINNED_BUILDID,
            "detected_buildid": detected,
            "manifest_found": bool(manifest["manifest_path_found"]),
            "build_changed": build_changed,
            "stale_counts": stale_counts,
            "integrity_ok": integrity["ok"],
        }

    def get_buildid_status(self) -> dict[str, Any]:
        active = self.get_meta("active_buildid")
        changed = self.get_meta("build_changed")
        active_id = str(active["text_value"]) if active and active.get("text_value") else PINNED_BUILDID
        is_changed = bool(changed and int(changed.get("int_value") or 0) == 1) or (active_id != PINNED_BUILDID)
        return {
            "pinned_buildid": PINNED_BUILDID,
            "active_buildid": active_id,
            "build_changed": is_changed,
            "patch": PINNED_PATCH if not is_changed else f"unverified ({active_id})",
            "stale_counts": self.get_stale_counts(),
        }

    def get_stale_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for tbl in ("cards", "builds", "runes", "titan_pools", "patch_rules"):
            counts[tbl] = int(self.conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE is_stale = 1;").fetchone()[0])
        counts["total"] = sum(counts.values())
        return counts

    def _insert_alias(
        self,
        *,
        raw_label: str,
        entity_kind: str,
        entity_id: str,
        canonical_name: str,
        lang: str,
        provenance: str,
        card_id: str | None = None,
        titan_id: str | None = None,
        build_id: str | None = None,
        rune_id: str | None = None,
        rule_id: str | None = None,
    ) -> None:
        normed = normalize_lookup_text(raw_label)
        if not normed:
            return
        padded = f" {normed} "
        self.conn.execute(
            """
            INSERT OR IGNORE INTO catalog_aliases(
                alias_norm, raw_label, entity_kind, entity_id, canonical_name, lang, provenance,
                card_id, titan_id, build_id, rune_id, rule_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                padded,
                str(raw_label).strip()[:120],
                entity_kind,
                entity_id,
                canonical_name,
                lang,
                provenance,
                card_id,
                titan_id,
                build_id,
                rune_id,
                rule_id,
            ),
        )
        compact = normed.replace(" ", "")
        if compact != normed and len(compact) >= 3:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO catalog_aliases(
                    alias_norm, raw_label, entity_kind, entity_id, canonical_name, lang, provenance,
                    card_id, titan_id, build_id, rune_id, rule_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f" {compact} ",
                    str(raw_label).strip()[:120],
                    entity_kind,
                    entity_id,
                    canonical_name,
                    "compact",
                    provenance,
                    card_id,
                    titan_id,
                    build_id,
                    rune_id,
                    rule_id,
                ),
            )

    def ingest_all(
        self,
        *,
        root: Path | str = SOULSTONE_ROOT,
        runs_dir: Path | str | None = DEFAULT_RUNS_DIR,
        manifest_path: Path | str | None = None,
        override_buildid: str | None = None,
    ) -> dict[str, Any]:
        """Ingest cards (524), builds (20), runes (20), titans (12), 1.5d2 rules, and run stats."""
        if self.read_only:
            raise PermissionError("Cannot ingest into a read-only database")
        t0 = time.perf_counter()
        base = Path(root)
        now = _utc_now_iso()

        synergy_data = json.loads((base / "data/synergy_15d2.json").read_text(encoding="utf-8"))
        meta_path = (base / "data/meta_profiles.json") if (base / "data/meta_profiles.json").is_file() else (base / "meta_profiles.json")
        meta_data = json.loads(meta_path.read_text(encoding="utf-8"))
        titan_path = (base / "data/titan_hunt_catalog.json") if (base / "data/titan_hunt_catalog.json").is_file() else (base / "titan_hunt_catalog.json")
        titan_data = json.loads(titan_path.read_text(encoding="utf-8"))
        strategy_src_path = base / "strategy_sources.json"
        strategy_data = (
            json.loads(strategy_src_path.read_text(encoding="utf-8")) if strategy_src_path.is_file() else {"rules": []}
        )

        with self.conn:
            self._ensure_build_row(PINNED_BUILDID, status="verified", now=now)

            # Reset catalog rows cleanly inside one transaction for idempotent re-ingestion.
            self.conn.execute("DELETE FROM catalog_aliases;")
            self.conn.execute("DELETE FROM catalog_unicode_fts;")
            self.conn.execute("DELETE FROM cards;")
            self.conn.execute("DELETE FROM builds;")
            self.conn.execute("DELETE FROM runes;")
            self.conn.execute("DELETE FROM titan_pools;")
            self.conn.execute("DELETE FROM patch_rules;")

            # 1) 524 cards (zero tooltip prose stored)
            cards_list = list(synergy_data.get("cards", []))
            fts_rows: list[tuple[str, str, str, str, str, str]] = []
            for item in cards_list:
                cid = str(item["id"])
                cname = str(item["name"])
                native_id = str(item.get("native_id") or "") or None
                kind = str(item.get("kind") or "passive")
                if kind not in ("active", "passive", "special", "titanic_power"):
                    kind = "passive"
                scope = str(item.get("target_scope") or "global")
                if scope not in ("bar", "global", "skills", "either", "direction", "arena"):
                    scope = "global"
                in_409 = 1 if bool(item.get("in_recognized_409")) else 0
                skill_types = [str(x) for x in item.get("skill_types", []) if x]
                archetypes = [str(x) for x in item.get("archetypes", []) if x]
                statuses = [str(x) for x in item.get("status_synergies", []) if x]
                base_weight = float(item.get("base_weight") or 0.0)
                nuisance = 1 if bool(item.get("high_frequency_nuisance")) else 0
                prov = _map_card_provenance(item.get("source"))
                patch_sensitive = 1 if (bool(item.get("conflict_resolved")) or not in_409 or abs(base_weight) > 0.0) else 0

                self.conn.execute(
                    """
                    INSERT INTO cards(
                        card_id, native_id, canonical_name, kind, target_scope, in_recognized_409,
                        skill_types_json, archetypes_json, status_synergies_json, base_weight, is_nuisance,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, ?)
                    """,
                    (
                        cid,
                        native_id,
                        cname,
                        kind,
                        scope,
                        in_409,
                        json.dumps(skill_types, ensure_ascii=False),
                        json.dumps(archetypes, ensure_ascii=False),
                        json.dumps(statuses, ensure_ascii=False),
                        base_weight,
                        nuisance,
                        prov,
                        patch_sensitive,
                        PINNED_BUILDID,
                        now,
                    ),
                )

                raw_aliases = list(dict.fromkeys([cname] + [str(a) for a in item.get("aliases", []) if a]))
                for idx, alias in enumerate(raw_aliases):
                    self._insert_alias(
                        raw_label=alias,
                        entity_kind="card",
                        entity_id=cid,
                        canonical_name=cname,
                        lang="en" if idx == 0 else "alias",
                        provenance=prov if prov in ("seed", "verified_local", "curated_15d2", "heuristic") else "curated_15d2",
                        card_id=cid,
                    )
                fts_rows.append(
                    (
                        "card",
                        cid,
                        cname,
                        " ".join(raw_aliases),
                        " ".join(skill_types + archetypes + statuses),
                        f"{kind} {scope} {'nuisance' if nuisance else ''}".strip(),
                    )
                )

            # 2) 20 builds (strictly excluding personal account_baseline and tier_list_context)
            builds_dict = dict(meta_data.get("builds", {}))
            for bid, bval in builds_dict.items():
                character = str(bval.get("character") or "unknown")
                stage = str(bval.get("stage") or "early")
                if stage not in ("early", "advanced"):
                    stage = "early"
                weapon = str(bval.get("weapon") or "")
                archetype = str(bval.get("archetype") or "")
                starters = [str(x) for x in bval.get("starter_skills", [])]
                cores = [str(x) for x in bval.get("core_skills", [])]
                fallbacks = [str(x) for x in bval.get("fallback_skills", [])]
                avoids = [str(x) for x in bval.get("avoid_skills", [])]
                rec_runes = [str(x) for x in bval.get("recommended_runes", [])]

                self.conn.execute(
                    """
                    INSERT INTO builds(
                        build_id, character, stage, weapon, archetype,
                        starter_skills_json, core_skills_json, fallback_skills_json, avoid_skills_json,
                        recommended_runes_json, provenance, patch_sensitive, valid_buildid, stale_since_buildid,
                        is_stale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'curated_15d2', 1, ?, NULL, 0, ?)
                    """,
                    (
                        bid,
                        character,
                        stage,
                        weapon,
                        archetype,
                        json.dumps(starters, ensure_ascii=False),
                        json.dumps(cores, ensure_ascii=False),
                        json.dumps(fallbacks, ensure_ascii=False),
                        json.dumps(avoids, ensure_ascii=False),
                        json.dumps(rec_runes, ensure_ascii=False),
                        PINNED_BUILDID,
                        now,
                    ),
                )
                b_label = f"{character.replace('_', ' ').title()} - {weapon or bid}"
                for alias in list(dict.fromkeys([bid.replace("_", " "), weapon, b_label])):
                    if alias:
                        self._insert_alias(
                            raw_label=alias,
                            entity_kind="build",
                            entity_id=bid,
                            canonical_name=b_label,
                            lang="alias",
                            provenance="curated_15d2",
                            build_id=bid,
                        )
                fts_rows.append(
                    (
                        "build",
                        bid,
                        b_label,
                        f"{bid} {bid.replace('_', ' ')} {weapon} {character}",
                        " ".join(starters + cores + [str(x) for x in bval.get("synergy_types", [])]),
                        archetype,
                    )
                )

            # 3) 20 runes
            runes_dict = dict(meta_data.get("runes", {}))
            for rid, rval in runes_dict.items():
                rname = str(rval.get("name") or rid)
                slot_group = str(rval.get("slot_group") or "tenacity")
                if slot_group not in ("versatility", "tenacity"):
                    slot_group = "tenacity"
                cost = max(0, min(9, int(rval.get("cost") or 0)))
                default_locked = 1 if bool(rval.get("default_locked")) else 0
                effect_de = _sanitize_rule_text(rval.get("effect") or "")
                warning_de = _sanitize_rule_text(rval.get("warning") or rval.get("early_warning") or "")

                self.conn.execute(
                    """
                    INSERT INTO runes(
                        rune_id, canonical_name, slot_group, cost, default_locked,
                        effect_summary_de, warning_de, provenance, patch_sensitive,
                        valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'curated_15d2', 1, ?, NULL, 0, ?)
                    """,
                    (rid, rname, slot_group, cost, default_locked, effect_de, warning_de, PINNED_BUILDID, now),
                )
                for alias in list(dict.fromkeys([rname, rid.replace("_", " ")])):
                    self._insert_alias(
                        raw_label=alias,
                        entity_kind="rune",
                        entity_id=rid,
                        canonical_name=rname,
                        lang="en",
                        provenance="curated_15d2",
                        rune_id=rid,
                    )
                fts_rows.append(("rune", rid, rname, f"{rid} {rid.replace('_', ' ')}", slot_group, f"{effect_de} {warning_de}".strip()))

            # 4) 12 Titan Hunt pools
            titans_dict = dict(titan_data.get("titans", {}))
            for tid, tval in titans_dict.items():
                tname = str(tval.get("name") or tid)
                short_name = str(tval.get("short_name") or tname)
                title = str(tval.get("title") or "")
                arena = str(tval.get("arena") or "")
                role = str(tval.get("role") or "titan_boss")
                selectable = 1 if bool(tval.get("selectable_on_map")) else 0
                aliases = [str(a) for a in tval.get("aliases", []) if a]
                arena_materials = list(tval.get("arena_materials", []))
                material_tags = [str(m) for m in tval.get("material_tags", []) if m]
                power_archetypes = list(tval.get("power_archetypes", []))
                synergy_weights = dict(tval.get("synergy_weights", {}))
                verified_powers = list(tval.get("verified_local_asset_powers", []))
                field_prov = dict(tval.get("field_provenance", {}))
                prov = "verified" if str(tval.get("provenance")) == "verified" else "heuristic"
                has_heur = 1 if (
                    prov == "heuristic"
                    or any(str(v) == "heuristic" for v in field_prov.values())
                    or any(isinstance(m, dict) and str(m.get("provenance")) == "heuristic" for m in arena_materials)
                ) else 0

                self.conn.execute(
                    """
                    INSERT INTO titan_pools(
                        titan_id, canonical_name, short_name, title, arena, role, selectable_on_map,
                        aliases_json, arena_materials_json, material_tags_json, power_archetypes_json,
                        synergy_weights_json, verified_powers_json, field_provenance_json,
                        provenance, has_heuristic_fields, patch_sensitive, valid_buildid,
                        stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, NULL, 0, ?)
                    """,
                    (
                        tid,
                        tname,
                        short_name,
                        title,
                        arena,
                        role,
                        selectable,
                        json.dumps(aliases, ensure_ascii=False),
                        json.dumps(arena_materials, ensure_ascii=False),
                        json.dumps(material_tags, ensure_ascii=False),
                        json.dumps(power_archetypes, ensure_ascii=False),
                        json.dumps(synergy_weights, ensure_ascii=False),
                        json.dumps(verified_powers, ensure_ascii=False),
                        json.dumps(field_prov, ensure_ascii=False),
                        prov,
                        has_heur,
                        PINNED_BUILDID,
                        now,
                    ),
                )
                alias_prov = "verified_local" if prov == "verified" else "heuristic"
                all_t_aliases = list(dict.fromkeys([tname, short_name, title, arena] + aliases))
                for alias in all_t_aliases:
                    if alias:
                        self._insert_alias(
                            raw_label=alias,
                            entity_kind="titan",
                            entity_id=tid,
                            canonical_name=tname,
                            lang="arena" if alias == arena else "alias",
                            provenance=alias_prov,
                            titan_id=tid,
                        )
                fts_rows.append(
                    (
                        "titan",
                        tid,
                        tname,
                        " ".join(all_t_aliases),
                        " ".join(material_tags + [str(x) for x in power_archetypes if isinstance(x, str)]),
                        f"{arena} {role} {prov}".strip(),
                    )
                )

            # 5) Patch 1.5d2 rules (mechanics, traps, curse presets, cathedral specials, strategy rules)
            rules_inserted = 0
            patch_rules = dict(meta_data.get("patch_rules_1_5d2", {}))
            for rkey, rval in patch_rules.items():
                if not isinstance(rval, dict):
                    continue
                rule_id = f"patch_15d2:{rkey}"
                warning_de = _sanitize_rule_text(rval.get("warning") or rval.get("note") or "")
                ekind = "rune" if rkey in ("generalist", "synchrony", "executioner", "multicast_mastery", "divine_legacy") else "mechanic"
                self.conn.execute(
                    """
                    INSERT INTO patch_rules(
                        rule_id, entity_kind, entity_id, constraint_json, warning_de,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'verified_local', 1, ?, NULL, 0, ?)
                    """,
                    (rule_id, ekind, rkey, json.dumps(rval, ensure_ascii=False), warning_de, PINNED_BUILDID, now),
                )
                self._insert_alias(
                    raw_label=rkey.replace("_", " "),
                    entity_kind="rule",
                    entity_id=rule_id,
                    canonical_name=f"Patch 1.5d2: {rkey}",
                    lang="en",
                    provenance="verified_local",
                    rule_id=rule_id,
                )
                fts_rows.append(("rule", rule_id, f"Patch 1.5d2: {rkey}", rkey.replace("_", " "), ekind, warning_de))
                rules_inserted += 1

            for idx, trap in enumerate(meta_data.get("meta_overview_1_5d2", {}).get("outdated_pre_1_5d_traps", [])):
                rule_id = f"trap_15d2:{idx}"
                warning_de = _sanitize_rule_text(trap)
                self.conn.execute(
                    """
                    INSERT INTO patch_rules(
                        rule_id, entity_kind, entity_id, constraint_json, warning_de,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, 'trap', ?, ?, ?, 'curated_15d2', 1, ?, NULL, 0, ?)
                    """,
                    (rule_id, f"pre_15d_trap_{idx}", json.dumps({"index": idx}, ensure_ascii=False), warning_de, PINNED_BUILDID, now),
                )
                fts_rows.append(("rule", rule_id, f"Pre-1.5d Trap {idx}", "trap pre 1.5d", "trap", warning_de))
                rules_inserted += 1

            for ckey, cval in dict(meta_data.get("curse_presets", {})).items():
                rule_id = f"curse_preset:{ckey}"
                warning_de = _sanitize_rule_text(cval.get("name") or ckey)
                self.conn.execute(
                    """
                    INSERT INTO patch_rules(
                        rule_id, entity_kind, entity_id, constraint_json, warning_de,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, 'curse', ?, ?, ?, 'verified_local', 1, ?, NULL, 0, ?)
                    """,
                    (rule_id, ckey, json.dumps(cval, ensure_ascii=False), warning_de, PINNED_BUILDID, now),
                )
                fts_rows.append(("rule", rule_id, warning_de, ckey.replace("_", " "), "curse", warning_de))
                rules_inserted += 1

            for sname, sval in dict(meta_data.get("unholy_cathedral_specials", {})).items():
                slug = normalize_lookup_text(sname).replace(" ", "_")
                rule_id = f"cathedral:{slug}"
                warning_de = _sanitize_rule_text(sval.get("reason") or sname)
                self.conn.execute(
                    """
                    INSERT INTO patch_rules(
                        rule_id, entity_kind, entity_id, constraint_json, warning_de,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, 'cathedral', ?, ?, ?, 'verified_local', 1, ?, NULL, 0, ?)
                    """,
                    (rule_id, sname, json.dumps(sval, ensure_ascii=False), warning_de, PINNED_BUILDID, now),
                )
                self._insert_alias(
                    raw_label=sname,
                    entity_kind="rule",
                    entity_id=rule_id,
                    canonical_name=sname,
                    lang="en",
                    provenance="verified_local",
                    rule_id=rule_id,
                )
                fts_rows.append(("rule", rule_id, sname, sname, "cathedral", warning_de))
                rules_inserted += 1

            for srule in strategy_data.get("rules", []):
                if not isinstance(srule, dict) or not srule.get("id"):
                    continue
                rid_raw = str(srule["id"])
                rule_id = f"strategy:{rid_raw}"
                clean_constraint = {
                    "phases": [str(x) for x in srule.get("phases", [])],
                    "goals": [str(x) for x in srule.get("goals", [])],
                    "targets": [str(x) for x in srule.get("targets", [])],
                    "requires": [str(x) for x in srule.get("requires", [])],
                    "priority": str(srule.get("priority") or "medium"),
                    "rationale": _sanitize_rule_text(srule.get("rationale") or ""),
                    "counterexample": _sanitize_rule_text(srule.get("counterexample") or ""),
                    "uncertainty": _sanitize_rule_text(srule.get("uncertainty") or ""),
                }
                warning_de = clean_constraint["rationale"] or rid_raw
                prov = "heuristic" if str(srule.get("kind")) == "heuristic" else "curated_15d2"
                self.conn.execute(
                    """
                    INSERT INTO patch_rules(
                        rule_id, entity_kind, entity_id, constraint_json, warning_de,
                        provenance, patch_sensitive, valid_buildid, stale_since_buildid, is_stale, updated_at
                    ) VALUES (?, 'strategy', ?, ?, ?, ?, 1, ?, NULL, 0, ?)
                    """,
                    (rule_id, rid_raw, json.dumps(clean_constraint, ensure_ascii=False), warning_de, prov, PINNED_BUILDID, now),
                )
                fts_rows.append(
                    (
                        "rule",
                        rule_id,
                        f"Strategy: {rid_raw}",
                        " ".join(clean_constraint["targets"]),
                        " ".join(clean_constraint["phases"]),
                        warning_de,
                    )
                )
                rules_inserted += 1

            # Populate unicode61 FTS5 index
            self.conn.executemany(
                """
                INSERT INTO catalog_unicode_fts(entity_kind, entity_id, canonical_name, aliases_text, tags_text, summary_text)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                fts_rows,
            )

            # 6) Aggregated JSONL run journal stats (privacy-safe)
            runs_ingested = 0
            self.conn.execute("DELETE FROM run_journal_summaries;")
            if runs_dir is not None:
                rdir = Path(runs_dir)
                if rdir.is_dir():
                    for jpath in sorted(rdir.glob("*.jsonl")):
                        summary = _extract_run_summary(jpath)
                        if summary is None:
                            continue
                        self.conn.execute(
                            """
                            INSERT INTO run_journal_summaries(
                                run_id, source_kind, steam_buildid, started_at, ended_at,
                                profile_id, goal, max_level, offers_seen, total_cards, recognized_cards,
                                recognized_ratio, picks_count, t_switches_count, rerolls_count,
                                banishes_count, abstentions_count, confirmed_outcomes, human_vetoes,
                                min_hp_ratio, low_hp_offers, tiebreak_offers, ocr_p50_ms, ocr_p95_ms,
                                strategy_p50_ms, strategy_p95_ms, phase_counts_json, unknown_titles_json, ingested_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                summary["run_id"],
                                summary["source_kind"],
                                PINNED_BUILDID,
                                summary["started_at"],
                                summary["ended_at"],
                                summary["profile_id"],
                                summary["goal"],
                                summary["max_level"],
                                summary["offers_seen"],
                                summary["total_cards"],
                                summary["recognized_cards"],
                                summary["recognized_ratio"],
                                summary["picks_count"],
                                summary["t_switches_count"],
                                summary["rerolls_count"],
                                summary["banishes_count"],
                                summary["abstentions_count"],
                                summary["confirmed_outcomes"],
                                summary["human_vetoes"],
                                summary["min_hp_ratio"],
                                summary["low_hp_offers"],
                                summary["tiebreak_offers"],
                                summary["ocr_p50_ms"],
                                summary["ocr_p95_ms"],
                                summary["strategy_p50_ms"],
                                summary["strategy_p95_ms"],
                                summary["phase_counts_json"],
                                summary["unknown_titles_json"],
                                summary["ingested_at"],
                            ),
                        )
                        runs_ingested += 1

            self._set_meta("last_ingest_ts", text_value=now, now=now)

        build_status = self.check_and_apply_buildid(manifest_path, override_buildid=override_buildid)
        ingest_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "cards": len(cards_list),
            "builds": len(builds_dict),
            "runes": len(runes_dict),
            "titan_pools": len(titans_dict),
            "patch_rules": rules_inserted,
            "aliases": int(self.conn.execute("SELECT COUNT(*) FROM catalog_aliases;").fetchone()[0]),
            "run_summaries": runs_ingested,
            "build_status": build_status,
            "ingest_ms": ingest_ms,
        }

    def get_counts(self) -> dict[str, int]:
        tables = (
            "game_builds",
            "cards",
            "builds",
            "runes",
            "titan_pools",
            "patch_rules",
            "catalog_aliases",
            "run_journal_summaries",
            "catalog_unicode_fts",
            "catalog_trigram_fts",
        )
        return {tbl: int(self.conn.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0]) for tbl in tables}

    def _hydrate_entity(self, entity_kind: str, entity_id: str) -> dict[str, Any] | None:
        if entity_kind == "card":
            row = self.conn.execute("SELECT * FROM cards WHERE card_id = ?", (entity_id,)).fetchone()
            if row is None:
                return None
            return {
                "entity_kind": "card",
                "entity_id": row["card_id"],
                "native_id": row["native_id"],
                "canonical_name": row["canonical_name"],
                "kind": row["kind"],
                "target_scope": row["target_scope"],
                "skill_types": json.loads(row["skill_types_json"]),
                "archetypes": json.loads(row["archetypes_json"]),
                "status_synergies": json.loads(row["status_synergies_json"]),
                "base_weight": row["base_weight"],
                "is_nuisance": bool(row["is_nuisance"]),
                "in_recognized_409": bool(row["in_recognized_409"]),
                "provenance": row["provenance"],
                "is_stale": bool(row["is_stale"]),
                "stale_since_buildid": row["stale_since_buildid"],
            }
        if entity_kind == "titan":
            row = self.conn.execute("SELECT * FROM titan_pools WHERE titan_id = ?", (entity_id,)).fetchone()
            if row is None:
                return None
            return {
                "entity_kind": "titan",
                "entity_id": row["titan_id"],
                "canonical_name": row["canonical_name"],
                "short_name": row["short_name"],
                "title": row["title"],
                "arena": row["arena"],
                "role": row["role"],
                "selectable_on_map": bool(row["selectable_on_map"]),
                "material_tags": json.loads(row["material_tags_json"]),
                "power_archetypes": json.loads(row["power_archetypes_json"]),
                "provenance": row["provenance"],
                "has_heuristic_fields": bool(row["has_heuristic_fields"]),
                "is_stale": bool(row["is_stale"]),
                "stale_since_buildid": row["stale_since_buildid"],
            }
        if entity_kind == "build":
            row = self.conn.execute("SELECT * FROM builds WHERE build_id = ?", (entity_id,)).fetchone()
            if row is None:
                return None
            return {
                "entity_kind": "build",
                "entity_id": row["build_id"],
                "canonical_name": f"{row['character'].replace('_', ' ').title()} - {row['weapon'] or row['build_id']}",
                "character": row["character"],
                "stage": row["stage"],
                "weapon": row["weapon"],
                "archetype": row["archetype"],
                "starter_skills": json.loads(row["starter_skills_json"]),
                "core_skills": json.loads(row["core_skills_json"]),
                "fallback_skills": json.loads(row["fallback_skills_json"]),
                "avoid_skills": json.loads(row["avoid_skills_json"]),
                "recommended_runes": json.loads(row["recommended_runes_json"]),
                "provenance": row["provenance"],
                "is_stale": bool(row["is_stale"]),
                "stale_since_buildid": row["stale_since_buildid"],
            }
        if entity_kind == "rune":
            row = self.conn.execute("SELECT * FROM runes WHERE rune_id = ?", (entity_id,)).fetchone()
            if row is None:
                return None
            return {
                "entity_kind": "rune",
                "entity_id": row["rune_id"],
                "canonical_name": row["canonical_name"],
                "slot_group": row["slot_group"],
                "cost": row["cost"],
                "default_locked": bool(row["default_locked"]),
                "effect_summary_de": row["effect_summary_de"],
                "warning_de": row["warning_de"],
                "provenance": row["provenance"],
                "is_stale": bool(row["is_stale"]),
                "stale_since_buildid": row["stale_since_buildid"],
            }
        if entity_kind == "rule":
            row = self.conn.execute("SELECT * FROM patch_rules WHERE rule_id = ?", (entity_id,)).fetchone()
            if row is None:
                return None
            return {
                "entity_kind": "rule",
                "entity_id": row["rule_id"],
                "canonical_name": row["entity_id"],
                "rule_kind": row["entity_kind"],
                "constraint": json.loads(row["constraint_json"]),
                "warning_de": row["warning_de"],
                "provenance": row["provenance"],
                "is_stale": bool(row["is_stale"]),
                "stale_since_buildid": row["stale_since_buildid"],
            }
        return None

    def rescue_ocr_query(
        self,
        raw_query: str,
        *,
        entity_kind: str | None = None,
        limit: int = 8,
        include_stale: bool = True,
        hydrate: bool = False,
    ) -> dict[str, Any]:
        """Sub-millisecond fuzzy OCR typo rescue using catalog_trigram_fts disjunctive 3-grams."""
        t0 = time.perf_counter()
        qn = normalize_lookup_text(raw_query)
        safe_limit = max(1, min(100, int(limit)))
        if not qn:
            return {"query": raw_query, "normalized": "", "results": [], "query_time_ms": 0.0}

        padded = f" {qn} "
        grams_list: list[str] = []
        seen_g: set[str] = set()
        for i in range(max(0, len(padded) - 2)):
            g = padded[i : i + 3]
            if g not in seen_g:
                seen_g.add(g)
                grams_list.append(g)

        compact = qn.replace(" ", "")
        if compact != qn and len(compact) >= 3:
            cp = f" {compact} "
            for i in range(len(cp) - 2):
                g = cp[i : i + 3]
                if g not in seen_g:
                    seen_g.add(g)
                    grams_list.append(g)

        if not grams_list:
            return {"query": raw_query, "normalized": qn, "results": [], "query_time_ms": round((time.perf_counter() - t0) * 1000.0, 4)}

        or_expr = " OR ".join(f'"{g}"' for g in grams_list)
        if entity_kind and entity_kind != "all":
            rows = self.conn.execute(
                """
                SELECT entity_kind, entity_id, canonical_name, alias_norm, raw_label, bm25(catalog_trigram_fts) AS rank
                FROM catalog_trigram_fts
                WHERE catalog_trigram_fts MATCH ? AND entity_kind = ?
                ORDER BY rank
                LIMIT 28
                """,
                (or_expr, entity_kind),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT entity_kind, entity_id, canonical_name, alias_norm, raw_label, bm25(catalog_trigram_fts) AS rank
                FROM catalog_trigram_fts
                WHERE catalog_trigram_fts MATCH ?
                ORDER BY rank
                LIMIT 28
                """,
                (or_expr,),
            ).fetchall()

        q_g3 = _char_ngrams(padded, 3)
        q_g2 = _char_ngrams(padded, 2)
        q_len = max(1, len(qn))
        q_first = qn[0]
        # Pure trigram Dice3 + Dice2 + first-char/length agreement (avoids slow SequenceMatcher)
        best: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            ekind = str(row["entity_kind"])
            eid = str(row["entity_id"])
            anorm = str(row["alias_norm"])
            astrip = anorm.strip()
            a_g3 = _char_ngrams(anorm, 3)
            a_g2 = _char_ngrams(anorm, 2)
            d3 = (2.0 * len(q_g3 & a_g3) / (len(q_g3) + len(a_g3))) if (q_g3 and a_g3) else 0.0
            d2 = (2.0 * len(q_g2 & a_g2) / (len(q_g2) + len(a_g2))) if (q_g2 and a_g2) else 0.0
            first_bonus = 1.0 if (astrip and astrip[0] == q_first) else 0.0
            len_pen = abs(len(astrip) - q_len) / max(len(astrip), q_len, 1)
            sim = round(max(0.0, min(1.0, 0.60 * d3 + 0.35 * d2 + 0.05 * first_bonus - 0.12 * len_pen)), 4)

            key = (ekind, eid)
            prev = best.get(key)
            if prev is None or sim > prev["similarity"]:
                best[key] = {
                    "entity_kind": ekind,
                    "entity_id": eid,
                    "canonical_name": str(row["canonical_name"]),
                    "matched_alias": str(row["raw_label"]),
                    "similarity": sim,
                    "match_type": "trigram",
                }

        ranked = sorted(best.values(), key=lambda x: (-x["similarity"], x["canonical_name"]))
        results: list[dict[str, Any]] = []
        for item in ranked:
            if hydrate or not include_stale:
                detail = self._hydrate_entity(item["entity_kind"], item["entity_id"])
                if detail is None:
                    continue
                if not include_stale and detail.get("is_stale"):
                    continue
                if hydrate:
                    merged = dict(detail)
                    merged["matched_alias"] = item["matched_alias"]
                    merged["similarity"] = item["similarity"]
                    merged["match_type"] = "trigram"
                    results.append(merged)
                else:
                    results.append(item)
            else:
                results.append(item)
            if len(results) >= safe_limit:
                break

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {"query": raw_query, "normalized": qn, "results": results, "query_time_ms": dt_ms}

    def search_unicode(
        self,
        raw_query: str,
        *,
        entity_kind: str | None = None,
        limit: int = 15,
        include_stale: bool = True,
    ) -> dict[str, Any]:
        """Exact / prefix BM25 search via catalog_unicode_fts."""
        t0 = time.perf_counter()
        qn = normalize_lookup_text(raw_query)
        safe_limit = max(1, min(100, int(limit)))
        tokens = [t for t in qn.split() if t]
        if not tokens:
            return {"query": raw_query, "normalized": qn, "results": [], "query_time_ms": 0.0}
        fts_expr = " ".join(f'"{tok}"*' for tok in tokens[:8])

        if entity_kind and entity_kind != "all":
            rows = self.conn.execute(
                """
                SELECT entity_kind, entity_id, canonical_name, bm25(catalog_unicode_fts) AS rank
                FROM catalog_unicode_fts
                WHERE catalog_unicode_fts MATCH ? AND entity_kind = ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_expr, entity_kind, safe_limit * 2),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT entity_kind, entity_id, canonical_name, bm25(catalog_unicode_fts) AS rank
                FROM catalog_unicode_fts
                WHERE catalog_unicode_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (fts_expr, safe_limit * 2),
            ).fetchall()

        results: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for row in rows:
            ekind = str(row["entity_kind"])
            eid = str(row["entity_id"])
            if (ekind, eid) in seen:
                continue
            seen.add((ekind, eid))
            detail = self._hydrate_entity(ekind, eid)
            if detail is None:
                continue
            if not include_stale and detail.get("is_stale"):
                continue
            detail["similarity"] = 1.0 if normalize_lookup_text(detail["canonical_name"]) == qn else 0.95
            detail["bm25"] = round(float(row["rank"]), 4)
            detail["match_type"] = "unicode61"
            results.append(detail)
            if len(results) >= safe_limit:
                break

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {"query": raw_query, "normalized": qn, "results": results, "query_time_ms": dt_ms}

    def search_catalog(
        self,
        raw_query: str = "",
        *,
        mode: str = "dual",
        entity_kind: str | None = None,
        kind: str | None = None,
        skill_types: list[str] | tuple[str, ...] | None = None,
        archetype: str | None = None,
        include_stale: bool = True,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Dual-FTS5 search combining unicode61 exact/BM25 and trigram OCR typo rescue."""
        t0 = time.perf_counter()
        safe_limit = max(1, min(100, int(limit)))
        ek = None if (not entity_kind or entity_kind == "all") else entity_kind

        items: list[dict[str, Any]] = []
        match_mode = mode
        if not raw_query.strip():
            # Structured filter listing without search query
            target_ek = ek or "card"
            if target_ek == "card":
                q = "SELECT card_id FROM cards WHERE 1=1"
                params: list[Any] = []
                if kind:
                    q += " AND kind = ?"
                    params.append(kind)
                if not include_stale:
                    q += " AND is_stale = 0"
                q += " ORDER BY canonical_name LIMIT ?"
                params.append(safe_limit * 3)
                for row in self.conn.execute(q, params).fetchall():
                    detail = self._hydrate_entity("card", row["card_id"])
                    if detail:
                        items.append(detail)
            elif target_ek == "titan":
                for row in self.conn.execute("SELECT titan_id FROM titan_pools ORDER BY canonical_name").fetchall():
                    detail = self._hydrate_entity("titan", row["titan_id"])
                    if detail and (include_stale or not detail.get("is_stale")):
                        items.append(detail)
            elif target_ek == "build":
                for row in self.conn.execute("SELECT build_id FROM builds ORDER BY build_id").fetchall():
                    detail = self._hydrate_entity("build", row["build_id"])
                    if detail and (include_stale or not detail.get("is_stale")):
                        items.append(detail)
            elif target_ek == "rune":
                for row in self.conn.execute("SELECT rune_id FROM runes ORDER BY canonical_name").fetchall():
                    detail = self._hydrate_entity("rune", row["rune_id"])
                    if detail and (include_stale or not detail.get("is_stale")):
                        items.append(detail)
            elif target_ek == "rule":
                for row in self.conn.execute("SELECT rule_id FROM patch_rules ORDER BY rule_id").fetchall():
                    detail = self._hydrate_entity("rule", row["rule_id"])
                    if detail and (include_stale or not detail.get("is_stale")):
                        items.append(detail)
            match_mode = "filter"
        elif mode == "unicode61":
            items = self.search_unicode(raw_query, entity_kind=ek, limit=safe_limit * 2, include_stale=include_stale)["results"]
        elif mode == "trigram":
            items = self.rescue_ocr_query(
                raw_query, entity_kind=ek, limit=safe_limit * 2, include_stale=include_stale, hydrate=True
            )["results"]
        else:
            uni = self.search_unicode(raw_query, entity_kind=ek, limit=safe_limit, include_stale=include_stale)["results"]
            seen = {(r["entity_kind"], r["entity_id"]) for r in uni}
            items.extend(uni)
            if len(items) < safe_limit:
                tri = self.rescue_ocr_query(
                    raw_query, entity_kind=ek, limit=safe_limit, include_stale=include_stale, hydrate=True
                )["results"]
                for r in tri:
                    key = (r["entity_kind"], r["entity_id"])
                    if key not in seen:
                        seen.add(key)
                        items.append(r)
                match_mode = "dual_unicode_and_trigram" if uni and tri else ("unicode61" if uni else "trigram_rescue")
            else:
                match_mode = "unicode61"

        # Apply optional card attribute filters
        req_types = {str(t).casefold() for t in (skill_types or ()) if t}
        req_arch = str(archetype).casefold() if archetype else ""
        filtered: list[dict[str, Any]] = []
        for item in items:
            if kind and item.get("entity_kind") == "card" and item.get("kind") != kind:
                continue
            if req_types and item.get("entity_kind") == "card":
                c_types = {str(t).casefold() for t in item.get("skill_types", ())}
                if not req_types.issubset(c_types):
                    continue
            if req_arch and item.get("entity_kind") == "card":
                c_arch = {str(a).casefold() for a in item.get("archetypes", ())}
                if req_arch not in c_arch:
                    continue
            filtered.append(item)
            if len(filtered) >= safe_limit:
                break

        bstatus = self.get_buildid_status()
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "query": raw_query,
            "match_mode": match_mode,
            "count": len(filtered),
            "results": filtered,
            "active_buildid": bstatus["active_buildid"],
            "build_stale": bstatus["build_changed"],
            "query_time_ms": dt_ms,
        }

    def execute_readonly_sql(
        self,
        sql: str,
        params: list[Any] | tuple[Any, ...] = (),
        *,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Execute a single strictly authorized read-only SELECT statement."""
        t0 = time.perf_counter()
        stmt = str(sql or "").strip()
        if not stmt:
            raise ValueError("SQL query must not be empty")
        stripped = stmt[:-1].strip() if stmt.endswith(";") else stmt
        if ";" in stripped:
            raise ValueError("Only a single SELECT statement is allowed")
        first_word = stripped.split(None, 1)[0].casefold()
        if first_word not in ("select", "with"):
            raise ValueError("Only SELECT queries are permitted")
        safe_limit = max(1, min(100, int(limit)))

        def _authorizer(action: int, arg1: str | None, arg2: str | None, dbname: str | None, source: str | None) -> int:
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                tbl = str(arg1 or "")
                if tbl in READONLY_ALLOWED_TABLES:
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_DENY

        if self._is_memory:
            ro_conn = self.conn
            ro_conn.set_authorizer(_authorizer)
            try:
                cur = ro_conn.execute(stripped, tuple(params))
                cols = [d[0] for d in (cur.description or ())]
                raw_rows = cur.fetchmany(safe_limit + 1)
            finally:
                ro_conn.set_authorizer(None)
        else:
            quoted = urllib.parse.quote(str(Path(self.db_path).resolve()), safe="/")
            ro_conn = sqlite3.connect(f"file:{quoted}?mode=ro", uri=True)
            try:
                ro_conn.execute("PRAGMA query_only = ON;")
                ro_conn.execute("PRAGMA busy_timeout = 50;")
                ro_conn.set_authorizer(_authorizer)
                cur = ro_conn.execute(stripped, tuple(params))
                cols = [d[0] for d in (cur.description or ())]
                raw_rows = cur.fetchmany(safe_limit + 1)
            finally:
                ro_conn.close()

        truncated = len(raw_rows) > safe_limit
        rows = [list(r) for r in raw_rows[:safe_limit]]
        bstatus = self.get_buildid_status()
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "patch": PINNED_PATCH,
            "active_buildid": bstatus["active_buildid"],
            "query_time_ms": dt_ms,
        }

    def get_run_aggregates(self) -> dict[str, Any]:
        """Return aggregated privacy-safe metrics across ingested run journals."""
        rows = self.conn.execute(
            "SELECT * FROM run_journal_summaries WHERE source_kind = 'run_journal' ORDER BY run_id"
        ).fetchall()
        shadow_count = int(
            self.conn.execute(
                "SELECT COUNT(*) FROM run_journal_summaries WHERE source_kind = 'shadow_learn'"
            ).fetchone()[0]
        )
        if not rows:
            return {
                "run_journals": 0,
                "shadow_logs": shadow_count,
                "offers_seen": 0,
                "confirmed_outcomes": 0,
                "tiebreak_offers": 0,
                "low_hp_offers": 0,
                "recognized_ratio_median": 0.0,
                "ocr_p50_ms_median": 0.0,
                "strategy_p50_ms_median": 0.0,
            }
        rec_ratios = [float(r["recognized_ratio"]) for r in rows if int(r["total_cards"]) > 0]
        ocr_p50s = [float(r["ocr_p50_ms"]) for r in rows if float(r["ocr_p50_ms"]) > 0]
        strat_p50s = [float(r["strategy_p50_ms"]) for r in rows if float(r["strategy_p50_ms"]) > 0]
        return {
            "run_journals": len(rows),
            "shadow_logs": shadow_count,
            "offers_seen": sum(int(r["offers_seen"]) for r in rows),
            "confirmed_outcomes": sum(int(r["confirmed_outcomes"]) for r in rows),
            "tiebreak_offers": sum(int(r["tiebreak_offers"]) for r in rows),
            "low_hp_offers": sum(int(r["low_hp_offers"]) for r in rows),
            "recognized_ratio_median": round(statistics.median(rec_ratios), 4) if rec_ratios else 0.0,
            "ocr_p50_ms_median": round(statistics.median(ocr_p50s), 3) if ocr_p50s else 0.0,
            "strategy_p50_ms_median": round(statistics.median(strat_p50s), 3) if strat_p50s else 0.0,
        }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Soulstone Survivors STRICT + Dual-FTS5 Knowledge DB")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite knowledge database")
    parser.add_argument("--runs-dir", default=str(DEFAULT_RUNS_DIR), help="Path to JSONL runs directory")
    parser.add_argument("--manifest", default=None, help="Optional Steam appmanifest_2066020.acf path")
    parser.add_argument("--ingest", action="store_true", help="Ingest all catalogs and run summaries")
    parser.add_argument("--backup", default=None, help="Write atomic .backup() copy to path")
    parser.add_argument("--search", default=None, help="Run Dual-FTS5 catalog search")
    parser.add_argument("--check-build", action="store_true", help="Check Steam buildid and staleness")
    args = parser.parse_args()

    with KnowledgeDB(args.db) as db:
        if args.ingest:
            out = db.ingest_all(runs_dir=args.runs_dir, manifest_path=args.manifest)
            print(json.dumps(out, ensure_ascii=False, indent=2))
        if args.check_build:
            print(json.dumps(db.check_and_apply_buildid(args.manifest), ensure_ascii=False, indent=2))
        if args.backup:
            bp = db.create_atomic_backup(args.backup)
            print(json.dumps({"backup_path": str(bp)}, ensure_ascii=False))
        if args.search is not None:
            print(json.dumps(db.search_catalog(args.search), ensure_ascii=False, indent=2))
        if not (args.ingest or args.check_build or args.backup or args.search is not None):
            print(json.dumps({"counts": db.get_counts(), "build": db.get_buildid_status(), "integrity": db.verify_integrity()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
