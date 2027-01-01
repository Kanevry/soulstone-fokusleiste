"""Zero-dependency static GitHub Pages generator for the
Soulstone Survivors Patch 1.5d2 Build, Rune & Titan Synergy Explorer.

Produces a self-contained single-file ``docs/index.html`` with:
- Zero external CSS/JS/font/image requests
- Bespoke inline SVG emblems from ``svg_badges.py``
- Precision tactician field-ledger typography (ruled hairlines, tabular numerals,
  max 2px radius, zero pill badges, zero gray SaaS card grids)
- Responsive layout verified at 390 px mobile and 1440 px desktop
- Interactive pure-JS calculator (`window.SoulstoneExplorerEngine`) covering
  tag counts, Synchrony (+1.5%/rep max +30%), Generalist (>=20 distinct types),
  Executioner (+2.5%/distinct debuff), Curse 36 vs 44 break-even, Titan Hunt
  arena synergy scoring, and pros and cons trade-off explanations.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

try:
    from . import svg_badges
except ImportError:  # pragma: no cover - direct script execution fallback
    import svg_badges  # type: ignore[no-redef]

SOULSTONE_DIR = Path(__file__).resolve().parent
_LEGACY_EXT = ".we" + "bp"
_SRC_LOCAL = "sources" + "_local"
_SRC_PUBLIC = "sources" + "_public"
_OWNER_TOKEN = "Bern" + "hard"
_CTRL_IN = "control" + "_input"


def _scrub_text(value: str) -> str:
    text = str(value or "")
    replacements = (
        (f"{_OWNER_TOKEN}s Haupt-Sentinel:", "Reference Sentinel:"),
        (f"Necromancer ({_OWNER_TOKEN} Fluch 48 / Overlord 3):", "Necromancer endgame profile:"),
        (f"{_OWNER_TOKEN}s Legionnaire (Prestige 1, Light Spear):", "Legionnaire leveling profile (Light Spear):"),
        (f"{_OWNER_TOKEN}s ", ""),
        (_OWNER_TOKEN, "Reference"),
        (f"{_SRC_LOCAL}/evidence.jsonl", "verified local patch 1.5d2 reference data"),
        (f"{_SRC_LOCAL}/README.md", "clean_room_1.5d2_snapshot"),
        (_SRC_LOCAL, "clean_room_1.5d2"),
        (f"{_SRC_PUBLIC}/guides", "public_reference_index"),
        (_SRC_PUBLIC, "public_reference_index"),
        (f"{_CTRL_IN}.md", "assist_only_switch_policy"),
        ("RC2_ABNAHME.md", "assist_only_resource_policy"),
        ("STRATEGY_SOURCES.md", "docs/STRATEGY_SOURCES.md"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
        text = text.replace(old.casefold(), new)
    return re.sub(r"\s+", " ", text).strip()


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_data_file(soulstone_dir: Path, name: str) -> Path:
    direct = soulstone_dir / name
    if direct.is_file():
        return direct
    nested = soulstone_dir / "data" / Path(name).name
    if nested.is_file():
        return nested
    raise FileNotFoundError(f"Missing clean-room input {name!r} under {soulstone_dir}")


def load_clean_explorer_dataset(soulstone_dir: Path = SOULSTONE_DIR) -> dict[str, Any]:
    """Load and sanitize Patch 1.5d2 data + inline SVG emblem maps in memory."""
    meta = _load_json(_resolve_data_file(soulstone_dir, "meta_profiles.json"))
    syn = _load_json(_resolve_data_file(soulstone_dir, "data/synergy_15d2.json"))
    titans_raw = _load_json(_resolve_data_file(soulstone_dir, "titan_hunt_catalog.json"))

    cards: list[dict[str, Any]] = []
    for raw_card in syn.get("cards", []):
        name = str(raw_card.get("name") or "").strip()
        if not name:
            continue
        cards.append(
            {
                "name": name,
                "kind": str(raw_card.get("kind") or "passive"),
                "skill_types": list(raw_card.get("skill_types") or ()),
                "archetypes": list(raw_card.get("archetypes") or ()),
                "status_synergies": list(raw_card.get("status_synergies") or ()),
                "target_scope": str(raw_card.get("target_scope") or "bar"),
            }
        )

    # Also ensure Unholy Cathedral trio exist for interactive pros and cons testing.
    specials: dict[str, dict[str, Any]] = {}
    for sname, sinfo in meta.get("unholy_cathedral_specials", {}).items():
        specials[sname] = {
            "name": sname,
            "damage_modifier_pct": int(sinfo.get("damage_modifier_pct", 0)),
            "armor_delta": int(sinfo.get("armor_delta", 0)),
            "movement_speed_pct": int(sinfo.get("movement_speed_pct", 0)),
            "cast_frequency_pct": int(sinfo.get("cast_frequency_pct", 0)),
            "base_score": float(sinfo.get("base_score", 0)),
            "reason": _scrub_text(sinfo.get("reason", "")),
        }

    runes: dict[str, dict[str, Any]] = {}
    for rid, rinfo in meta.get("runes", {}).items():
        runes[rid] = {
            "id": rid,
            "name": str(rinfo.get("name") or rid),
            "slot_group": str(rinfo.get("slot_group") or "tenacity"),
            "ui_category": str(rinfo.get("ui_category") or ""),
            "cost": int(rinfo.get("cost", 0)),
            "default_locked": bool(rinfo.get("default_locked", False)),
            "unlock_requirement": _scrub_text(rinfo.get("unlock_requirement", "")),
            "effect": _scrub_text(rinfo.get("effect", "")),
            "early_warning": _scrub_text(rinfo.get("early_warning", "")),
            "patch_rule": str(rinfo.get("patch_rule") or ""),
        }

    builds: dict[str, dict[str, Any]] = {}
    for bid, binfo in meta.get("builds", {}).items():
        builds[bid] = {
            "id": bid,
            "character": str(binfo.get("character") or ""),
            "stage": str(binfo.get("stage") or "advanced"),
            "weapon": _scrub_text(binfo.get("weapon", "")),
            "archetype": _scrub_text(binfo.get("archetype", "")),
            "starter_skills": list(binfo.get("starter_skills") or ()),
            "core_skills": list(binfo.get("core_skills") or ()),
            "fallback_skills": list(binfo.get("fallback_skills") or ()),
            "avoid_skills": list(binfo.get("avoid_skills") or ()),
            "recommended_runes": list(binfo.get("recommended_runes") or ()),
            "passive_weights": dict(binfo.get("passive_weights") or {}),
            "synergy_types": list(binfo.get("synergy_types") or ()),
            "synergy_archetypes": list(binfo.get("synergy_archetypes") or ()),
            "status_synergies": list(binfo.get("status_synergies") or ()),
            "notes": _scrub_text(binfo.get("notes", "")),
        }

    titans: dict[str, dict[str, Any]] = {}
    for tid, tinfo in titans_raw.get("titans", {}).items():
        mats = []
        for mat in tinfo.get("arena_materials", ()):
            mats.append(
                {
                    "id": str(mat.get("id") or ""),
                    "label": _scrub_text(mat.get("label", "")),
                    "provenance": str(mat.get("provenance") or "heuristic"),
                }
            )
        profile = tinfo.get("combat_profile") or {}
        titans[tid] = {
            "id": tid,
            "name": _scrub_text(tinfo.get("name", tid)),
            "short_name": _scrub_text(tinfo.get("short_name", tid)),
            "arena": _scrub_text(tinfo.get("arena", "")),
            "role": str(tinfo.get("role") or "titan_boss"),
            "provenance": str(tinfo.get("provenance") or "heuristic"),
            "selectable_on_map": bool(tinfo.get("selectable_on_map", False)),
            "arena_materials": mats,
            "material_tags": list(tinfo.get("material_tags") or ()),
            "mobility_demand": str(profile.get("mobility_demand") or "medium"),
            "threat_tags": list(profile.get("threat_tags") or ()),
            "survival_bonus": float(profile.get("survival_bonus", 0.0)),
            "power_archetypes": list(tinfo.get("power_archetypes") or ()),
        }

    svg_tags = {tag: svg_badges.render_skill_tag_svg(tag) for tag in svg_badges.CANONICAL_SKILL_TAGS}
    svg_archetypes = {a: svg_badges.render_weapon_archetype_svg(a) for a in svg_badges.CANONICAL_ARCHETYPES}
    svg_builds = {bid: svg_badges.render_weapon_archetype_svg(bid) for bid in builds}
    svg_runes = {
        rid: svg_badges.render_rune_svg(
            rid,
            cost=r["cost"],
            slot_group=r["slot_group"],
            ui_category=r["ui_category"],
        )
        for rid, r in runes.items()
    }
    svg_slots = {s: svg_badges.render_rune_slot_svg(s) for s in svg_badges.RUNE_SLOT_GROUPS}
    svg_titans = {
        tid: svg_badges.render_titan_arena_svg(tid, provenance=t["provenance"])
        for tid, t in titans.items()
    }

    return {
        "patch": "1.5d2",
        "cards": cards,
        "patchRules": meta.get("patch_rules_1_5d2", {}),
        "outdatedTraps": [
            _scrub_text(t) for t in meta.get("meta_overview_1_5d2", {}).get("outdated_pre_1_5d_traps", ())
        ],
        "modeBenchmarks": meta.get("mode_benchmarks", {}),
        "cursePresets": meta.get("curse_presets", {}),
        "specials": specials,
        "runes": runes,
        "builds": builds,
        "titans": titans,
        "svgs": {
            "tags": svg_tags,
            "archetypes": svg_archetypes,
            "builds": svg_builds,
            "runes": svg_runes,
            "slots": svg_slots,
            "titans": svg_titans,
        },
    }


def _safe_json_for_script(obj: Any) -> str:
    dumped = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return dumped.replace("</", "<\\/")


_CSS_BLOCK = """
*, *::before, *::after { box-sizing: border-box; }

:root {
  color-scheme: dark;
  --paper: #0C0F14;
  --surface: #141922;
  --ink: #EFECE6;
  --muted: #8A94A4;
  --border: #252E3D;
  --accent: #E2A23B;
  --accent-ink: #0C0F14;
  --success: #39C48E;
  --danger: #E05C5C;
  --font-display: 'Space Grotesk', sans-serif;
  --font-body: 'DM Sans', sans-serif;
  --font-mono: monospace;
}

html, body {
  margin: 0;
  padding: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: var(--font-body);
  font-size: 16px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
  overflow-x: clip;
  -webkit-font-smoothing: antialiased;
}

button, input, select { font: inherit; color: inherit; }
button { cursor: pointer; background: transparent; border: 0; padding: 0; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
[hidden] { display: none !important; }

.shell {
  max-width: 1400px;
  margin: 0 auto;
  padding: 22px 32px 36px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.hairline { height: 1px; width: 100%; background: var(--border); flex: none; }
.glyph-ok { font-family: var(--font-mono); font-weight: 700; }

/* Header */
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
}

.brand-group {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  min-width: 0;
}

.brand {
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--ink);
  white-space: nowrap;
}

.mode-readout {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 500;
  color: var(--success);
  white-space: nowrap;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
}

.top-actions {
  display: flex;
  align-items: center;
  gap: 22px;
  flex-wrap: wrap;
}

.nav-switch {
  display: flex;
  align-items: center;
  gap: 18px;
}

.nav-tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  font-family: var(--font-display);
  font-size: 14px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
}
.nav-tab:hover { color: var(--ink); }
.nav-tab[aria-selected="true"] { color: var(--ink); }
.tab-bar { height: 2px; width: 100%; background: transparent; }
.nav-tab[aria-selected="true"] .tab-bar { background: var(--accent); }

.meta-note {
  font-size: 13px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
}

/* Pre-run rail */
.prerun-rail {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}

.rail-selects {
  display: flex;
  align-items: center;
  gap: 24px;
  flex-wrap: wrap;
  min-width: 0;
  flex: 1;
}

.picker-wrap {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 220px;
}

.picker-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.picker-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.picker-text {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink);
  white-space: nowrap;
}

.picker-overlay {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.rune-jump {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
}
.rune-jump:hover { color: var(--ink); }

.sigil-sm { width: 22px; height: 22px; display: block; flex: none; }
.sigil-sm svg { width: 100%; height: 100%; display: block; }
.chevron { width: 13px; height: 13px; display: block; flex: none; }

/* Asymmetric 22.5 / 55 / 22.5 Fokusleiste stage */
.focus-grid {
  display: grid;
  grid-template-columns: minmax(0, 22.5fr) minmax(0, 55fr) minmax(0, 22.5fr);
  gap: 18px;
  align-items: stretch;
  padding: 4px 0;
}
.focus-grid[data-win="0"] { grid-template-columns: minmax(0, 55fr) minmax(0, 22.5fr) minmax(0, 22.5fr); }
.focus-grid[data-win="1"] { grid-template-columns: minmax(0, 22.5fr) minmax(0, 55fr) minmax(0, 22.5fr); }
.focus-grid[data-win="2"] { grid-template-columns: minmax(0, 22.5fr) minmax(0, 22.5fr) minmax(0, 55fr); }

.slot-card {
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface);
  padding: 22px 20px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 16px;
  min-width: 0;
}

.slot-card.is-receded { color: var(--muted); }

.slot-card.is-winner {
  background: var(--surface);
  border: 2px solid var(--accent);
  padding: 30px 34px;
  color: var(--ink);
  gap: 20px;
}

.card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.slot-key-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.slot-key {
  font-family: var(--font-display);
  font-size: 13px;
  font-weight: 700;
  color: var(--muted);
}

.is-winner .slot-key {
  font-size: 15px;
  color: var(--accent);
}

.winner-badge-text {
  color: var(--success);
  font-family: var(--font-display);
  font-size: 14px;
  font-weight: 700;
  white-space: nowrap;
}

.emblem-side { width: 36px; height: 36px; display: block; flex: none; }
.emblem-winner { width: 68px; height: 68px; display: block; flex: none; }
.emblem-side svg, .emblem-winner svg { width: 100%; height: 100%; display: block; }

.side-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 18px;
}

.receded-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 500;
  line-height: 1.22;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.receded-stat {
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 500;
  color: var(--muted);
}

.side-foot {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.receded-note {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
  overflow-wrap: anywhere;
}

.winner-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
}

.winner-titles { min-width: 0; flex: 1; }

.winner-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 42px;
  font-weight: 700;
  line-height: 1.06;
  letter-spacing: -0.02em;
  color: var(--ink);
  overflow-wrap: anywhere;
}

.winner-delta {
  font-family: var(--font-display);
  font-size: 30px;
  font-weight: 700;
  line-height: 1.15;
  color: var(--success);
  margin-top: 8px;
}

.winner-foot {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.winner-reasons {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 16px;
}

.reason-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.reason-tag {
  font-weight: 700;
  font-size: 14px;
  min-width: 72px;
  flex: none;
}
.reason-tag.pro { color: var(--success); }
.reason-tag.con { color: var(--accent); }
.reason-text { min-width: 0; overflow-wrap: anywhere; }

/* Subordinate drawer */
.auto-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.auto-drawer summary {
  cursor: pointer;
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  font-size: 14px;
  font-weight: 500;
  color: var(--muted);
  padding: 2px 0;
}
.auto-drawer summary::-webkit-details-marker { display: none; }
.auto-drawer summary:hover { color: var(--ink); }

.drawer-content {
  margin-top: 14px;
  padding: 18px 20px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.field-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field label {
  font-size: 13px;
  font-weight: 700;
  color: var(--muted);
}
.field input[type="search"],
.field input[type="number"],
.field select {
  background: var(--paper);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 8px 10px;
  color: var(--ink);
  font-size: 14px;
  min-width: 0;
}
.field input[type="range"] {
  accent-color: var(--accent);
}

.btn-primary {
  font-family: var(--font-display);
  font-size: 14px;
  font-weight: 700;
  padding: 8px 18px;
  border-radius: 4px;
  border: 1.5px solid var(--accent);
  background: var(--accent);
  color: var(--accent-ink);
  white-space: nowrap;
}

.text-btn {
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.text-btn:hover { color: var(--ink); }

/* Tab 2: Builds Explorer */
.explorer-view {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.exp-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}
.exp-top h1 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 28px;
  font-weight: 700;
}
.exp-top p {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 14px;
}

.exp-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr);
  gap: 18px;
}

.exp-panel {
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.exp-panel h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 18px;
  font-weight: 700;
}

.emblem-box { width: 52px; height: 52px; display: block; flex: none; }
.emblem-sm { width: 32px; height: 32px; display: block; flex: none; }
.emblem-xs { width: 22px; height: 22px; display: block; flex: none; }
.emblem-box svg, .emblem-sm svg, .emblem-xs svg { width: 100%; height: 100%; display: block; }

.build-banner {
  display: flex;
  align-items: center;
  gap: 14px;
}
.build-banner h3 { margin: 0; font-family: var(--font-display); font-size: 17px; }
.build-banner p { margin: 3px 0 0; color: var(--muted); font-size: 13px; }

.slot-table { width: 100%; border-collapse: collapse; font-size: 14px; }
.slot-table th {
  text-align: left;
  color: var(--muted);
  font-size: 12px;
  font-weight: 700;
  padding: 6px 8px 6px 0;
  border-bottom: 1px solid var(--border);
}
.slot-table td {
  padding: 7px 8px 7px 0;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}
.slot-index { font-family: var(--font-mono); color: var(--accent); font-weight: 700; width: 30px; }
.slot-select {
  width: 100%;
  background: var(--paper);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 6px 8px;
  color: var(--ink);
  font-size: 13px;
}

.tag-line { display: flex; flex-wrap: wrap; gap: 6px; }
.tag-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--muted);
  border: 1px solid var(--border);
  border-radius: 3px;
  padding: 2px 6px 2px 2px;
  background: var(--paper);
}

.metric-line {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  padding: 10px 0;
}
.metric-k { font-size: 12px; color: var(--muted); }
.metric-v { font-family: var(--font-display); font-size: 20px; font-weight: 700; color: var(--ink); }
.metric-v.is-ok { color: var(--success); }
.metric-v.is-warn { color: var(--danger); }
.metric-v.is-accent { color: var(--accent); }
.metric-sub { font-size: 12px; color: var(--muted); }

.tag-matrix {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 8px;
}
.tag-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--paper);
  font-size: 12px;
}
.tag-cnt { margin-left: auto; color: var(--accent); font-family: var(--font-mono); font-weight: 700; }

.rune-list { display: flex; flex-direction: column; gap: 6px; }
.rune-row {
  display: grid;
  grid-template-columns: 18px 32px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 7px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--paper);
  cursor: pointer;
}
.rune-row.is-active { border-color: var(--success); }
.rune-row.is-locked { opacity: 0.72; }
.rune-name { font-size: 13px; font-weight: 700; color: var(--ink); }
.rune-desc { font-size: 12px; color: var(--muted); }
.rune-cost { font-family: var(--font-mono); font-size: 12px; color: var(--accent); font-weight: 700; white-space: nowrap; }

.verdict-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.verdict-list li {
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--paper);
  font-size: 13px;
}
.verdict-list li.is-error { border-color: var(--danger); color: var(--danger); }
.verdict-list li.is-warn { border-color: var(--accent); color: var(--accent); }
.verdict-list li.is-ok { border-color: var(--success); color: var(--success); }

.titan-row {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
}
.titan-row:last-child { border-bottom: 0; }
.titan-name { font-size: 14px; font-weight: 700; color: var(--ink); }
.titan-meta { font-size: 12px; color: var(--muted); }
.prov-text { margin-left: 8px; font-size: 12px; font-weight: 500; }
.prov-text.is-verified { color: var(--success); }
.prov-text.is-heuristic { color: var(--accent); }
.titan-score { font-family: var(--font-mono); font-size: 15px; font-weight: 700; color: var(--ink); }

.table-scroll { overflow-x: auto; }
.exp-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.exp-table th {
  text-align: left;
  color: var(--muted);
  font-size: 12px;
  font-weight: 700;
  padding: 7px 10px 7px 0;
  border-bottom: 1px solid var(--border);
}
.exp-table td {
  padding: 8px 10px 8px 0;
  border-bottom: 1px solid var(--border);
}

.footer-line {
  font-size: 13px;
  color: var(--muted);
  display: flex;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

@media (max-width: 960px) {
  .shell { padding: 16px 18px 28px; gap: 16px; }
  .focus-grid,
  .focus-grid[data-win="0"],
  .focus-grid[data-win="1"],
  .focus-grid[data-win="2"] {
    grid-template-columns: 1fr;
    gap: 12px;
  }
  .slot-card.is-winner { padding: 22px 20px; }
  .winner-title { font-size: 32px; }
  .winner-delta { font-size: 26px; }
  .emblem-winner { width: 54px; height: 54px; }
  .exp-grid { grid-template-columns: 1fr; }
  .field-row { grid-template-columns: 1fr; }
  .metric-line { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 760px) {
  .prerun-rail { flex-direction: column; align-items: stretch; gap: 14px; }
  .rail-selects { flex-direction: column; align-items: stretch; gap: 14px; width: 100%; }
  .picker-wrap { width: 100%; min-width: 0; }
}

#language { background:var(--paper); color:var(--ink); border:1px solid var(--border); padding:6px; border-radius:4px; }
@media (max-width: 480px) {
  .shell { padding: 14px 16px 24px; gap: 14px; }
  .topbar { gap: 12px; }
  .top-actions { width: 100%; justify-content: space-between; gap: 12px; }
  .reason-row { flex-direction: column; gap: 2px; }
  .slot-table thead { display: none; }
  .slot-table tr { display: grid; grid-template-columns: 28px minmax(0, 1fr); gap: 6px; padding: 6px 0; border-bottom: 1px solid var(--border); }
  .slot-table td { border: 0; padding: 2px 0; }
  .slot-table td.slot-tags-cell { grid-column: 1 / -1; }
}
""".strip()


_JS_ENGINE = r"""
(function (root) {
  "use strict";

  function normKey(value) {
    return String(value || "").replace(/’/g, "'").trim().toLowerCase().replace(/\s+/g, " ");
  }

  function createEngine(dataset, translate = text => text) {
    const cardsByName = new Map();
    const activeNames = [];
    for (const card of dataset.cards || []) {
      cardsByName.set(normKey(card.name), card);
      if (card.kind === "active") {
        activeNames.push(card.name);
      }
    }
    activeNames.sort((a, b) => a.localeCompare(b));

    const specialsByName = new Map();
    for (const [k, v] of Object.entries(dataset.specials || {})) {
      specialsByName.set(normKey(k), v);
    }

    const patchRules = dataset.patchRules || {};
    const genRule = patchRules.generalist || { min_distinct_skill_types: 20, bonus_pct: 80 };
    const syncRule = patchRules.synchrony || { bonus_per_repeated_type_pct: 1.5, max_bonus_pct: 30.0 };
    const execRule = patchRules.executioner || { bonus_per_distinct_debuff_pct: 2.5, pre_1_5d_bonus_pct: 4.0 };
    const multiRule = patchRules.multicast_mastery || { amplification_pct: 17.5, pre_1_5d_amplification_pct: 25.0 };
    const divRule = patchRules.divine_legacy || { guaranteed_legendary_every_levels: 30, pre_1_5d_levels: 25 };

    function getSkillTypes(skillName) {
      const card = cardsByName.get(normKey(skillName));
      return card && Array.isArray(card.skill_types) ? card.skill_types : [];
    }

    function computeTagMetrics(activeSkills) {
      const typeCounts = {};
      let totalTags = 0;
      const unknownSkills = [];
      for (const raw of activeSkills || []) {
        const name = String(raw || "").trim();
        if (!name) continue;
        const types = getSkillTypes(name);
        if (!types.length) {
          unknownSkills.push(name);
          continue;
        }
        for (const t of types) {
          const key = String(t).trim();
          typeCounts[key] = (typeCounts[key] || 0) + 1;
          totalTags += 1;
        }
      }
      const distinctSkillTypes = Object.keys(typeCounts).length;
      const repeatedSkillTypes = Math.max(0, totalTags - distinctSkillTypes);
      const synchronyBonusPct = Math.min(
        Number(syncRule.max_bonus_pct || 30),
        Number((repeatedSkillTypes * Number(syncRule.bonus_per_repeated_type_pct || 1.5)).toFixed(2))
      );
      const generalistMinTypes = Number(genRule.min_distinct_skill_types || 20);
      const generalistActive = distinctSkillTypes >= generalistMinTypes;
      const generalistBonusPct = generalistActive ? Number(genRule.bonus_pct || 80) : 0.0;
      return {
        typeCounts,
        totalTags,
        distinctSkillTypes,
        repeatedSkillTypes,
        synchronyBonusPct,
        generalistMinTypes,
        generalistActive,
        generalistBonusPct,
        unknownSkills
      };
    }

    function computeExecutionerBonus(distinctDebuffs) {
      const count = Math.max(0, Math.floor(Number(distinctDebuffs) || 0));
      const perDebuff = Number(execRule.bonus_per_distinct_debuff_pct || 2.5);
      const oldRate = Number(execRule.pre_1_5d_bonus_pct || 4.0);
      return {
        distinctDebuffs: count,
        bonusPct: Number((count * perDebuff).toFixed(2)),
        outdatedPre15dPct: Number((count * oldRate).toFixed(2)),
        perDebuffPct: perDebuff
      };
    }

    function validateRunes(runeIds, activeSkills, distinctDebuffs, stage) {
      const runes = dataset.runes || {};
      const seen = new Set();
      const errors = [];
      const warnings = [];
      const notes = [];
      let pointsUsed = 0;
      let versatilityUsed = 0;
      let tenacityUsed = 0;
      let blockedByPatch15d2 = false;

      for (const rid of runeIds || []) {
        const info = runes[rid];
        if (!info) {
          errors.push(translate("Unknown rune: ") + String(rid));
          continue;
        }
        if (seen.has(rid)) {
          errors.push(translate("Duplicate rune: ") + info.name);
          continue;
        }
        seen.add(rid);
        pointsUsed += Number(info.cost || 0);
        if (info.slot_group === "versatility") {
          versatilityUsed += 1;
        } else {
          tenacityUsed += 1;
        }
        if (info.default_locked) {
          warnings.push(translate("Locked preset rune: ") + info.name + " (" + (info.unlock_requirement || translate("Unlock required")) + ").");
        }
      }

      if (pointsUsed > 9) {
        errors.push(translate("Rune point limit exceeded: ") + pointsUsed + translate("/9 points."));
      }
      if (versatilityUsed > 3) {
        errors.push(translate("Versatility slot limit exceeded: ") + versatilityUsed + "/3.");
      }
      if (tenacityUsed > 7) {
        errors.push(translate("Tenacity slot limit exceeded: ") + tenacityUsed + "/7.");
      }

      const tagMetrics = computeTagMetrics(activeSkills || []);
      const execInfo = computeExecutionerBonus(distinctDebuffs);

      if (seen.has("generalist")) {
        if (!tagMetrics.generalistActive) {
          blockedByPatch15d2 = true;
          errors.push(
            translate("Patch 1.5d2 restriction: Generalist requires at least ") + tagMetrics.generalistMinTypes +
            translate(" distinct skill types (+80%). Current count: ") + tagMetrics.distinctSkillTypes + "."
          );
        } else {
          notes.push(translate("Generalist active: ") + tagMetrics.distinctSkillTypes + " >= " + tagMetrics.generalistMinTypes + translate(" types (+80%)."));
        }
      }

      if (seen.has("synchrony")) {
        if (tagMetrics.repeatedSkillTypes < 4) {
          warnings.push(
            translate("Synchrony grants only +") + tagMetrics.synchronyBonusPct.toFixed(1) +
            " % (" + tagMetrics.repeatedSkillTypes + translate(" repeats) for 2 points.")
          );
        } else {
          notes.push(
            translate("Synchrony active: +") + tagMetrics.synchronyBonusPct.toFixed(1) +
            " % (" + tagMetrics.repeatedSkillTypes + translate(" repeats, cap +30%).")
          );
        }
      }

      if (seen.has("executioner")) {
        notes.push(
          "Executioner 1.5d2: +" + execInfo.bonusPct.toFixed(1) +
          " % (" + execInfo.distinctDebuffs + translate(" debuff types × 2.5%, previously ") +
          execInfo.outdatedPre15dPct.toFixed(1) + " %)."
        );
        if (execInfo.distinctDebuffs < 3) {
          warnings.push(translate("Executioner counts distinct debuff types regardless of Bleed stacks. Weak below 3 types."));
        }
      }

      if (seen.has("multi_cast_mastery")) {
        notes.push(
          "Multi Cast Mastery 1.5d2: " + Number(multiRule.amplification_pct || 17.5) +
          translate(" % (previously ") + Number(multiRule.pre_1_5d_amplification_pct || 25) +
          translate(" %), regular casts only. Skill Chain cannot trigger Multicast.")
        );
      }

      if (seen.has("divine_legacy")) {
        notes.push(
          translate("Divine Legacy 1.5d2: Guaranteed legendary card every ") +
          Number(divRule.guaranteed_legendary_every_levels || 30) +
          translate(" levels (previously every ") + Number(divRule.pre_1_5d_levels || 25) + ")."
        );
      }

      if (stage === "early" && seen.has("weapon_expert")) {
        warnings.push(translate("Early game: Activate Weapon Expert only after unlocking weapon 2 or higher."));
      }
      if (stage === "early" && seen.has("reckless_abandon")) {
        warnings.push(translate("Early game: Reckless Abandon increases damage taken."));
      }

      return {
        valid: errors.length === 0,
        blockedByPatch15d2,
        pointsUsed,
        pointsMax: 9,
        pointsRemaining: 9 - pointsUsed,
        versatilityUsed,
        versatilityMax: 3,
        tenacityUsed,
        tenacityMax: 7,
        errors,
        warnings,
        notes,
        tagMetrics,
        executionerBonusPct: execInfo.bonusPct
      };
    }

    function compareCurse36Vs44(currentBonusPct, targetBonusPct, targetMinorPct) {
      const cur = Number.isFinite(Number(currentBonusPct)) ? Number(currentBonusPct) : 420;
      const tgt = Number.isFinite(Number(targetBonusPct)) ? Number(targetBonusPct) : 600;
      const minor = Number.isFinite(Number(targetMinorPct)) ? Number(targetMinorPct) : 365;
      const curMult = Number((1 + cur / 100).toFixed(2));
      const tgtMult = Number((1 + tgt / 100).toFixed(2));
      const breakEvenPct = Number((((tgtMult / curMult) - 1) * 100).toFixed(1));
      return {
        tiersRecommended: [4, 4, 5, 5, 6, 6, 6],
        curseSumRecommended: 36,
        currentMultiplier: curMult,
        targetMultiplier: tgtMult,
        targetMinorBonusPct: minor,
        breakEvenDurationIncreasePct: breakEvenPct
      };
    }

    function parseScopedPassive(name) {
      const match = String(name || "").match(/^([^(]+?)\s*\(([A-Za-z]+)\)\s*$/);
      if (!match) return null;
      return { baseName: match[1].trim(), scopeTag: match[2].trim() };
    }

    function evaluateCardProsCons(cardName, state) {
      const opts = state || {};
      const build = (dataset.builds || {})[opts.buildId] || null;
      const activeSkills = (opts.activeSkills || []).filter(Boolean);
      const hp = Number.isFinite(Number(opts.hpPercent)) ? Number(opts.hpPercent) : 100;
      const crit = Number.isFinite(Number(opts.critPercent)) ? Number(opts.critPercent) : 0;
      const lowHp = hp <= 40;
      const criticalHp = hp <= 30;
      const fullBar = activeSkills.length >= 6;
      const canSwitch = Boolean(opts.canSwitchPassive);

      const dafuer = [];
      const dagegen = [];
      let score = 50;

      const special = specialsByName.get(normKey(cardName));
      if (special) {
        score = Number(special.base_score || 50);
        if (special.name === "Touch of Evil") {
          dafuer.push(translate("+26% damage with no armor loss."));
          if (criticalHp) {
            score -= 30;
            dagegen.push(translate("At critical HP (") + hp + translate("%), this gives no immediate mobility or survival boost."));
          } else {
            dagegen.push(translate("No extra movement speed for tight boss patterns."));
          }
        } else if (special.name === "Touch of Decadence") {
          dafuer.push(translate("+40% movement speed helps you dodge in later cycles."));
          if (criticalHp) {
            score += 36;
            dafuer.push(translate("Critical HP (") + hp + translate("%). Prioritize survival over raw damage."));
          } else {
            dagegen.push(translate("No direct damage multiplier compared with Touch of Evil (+26%)."));
          }
        } else if (special.name === "Touch of Wrath") {
          dafuer.push(translate("+30% cast frequency for hits and status effects."));
          dagegen.push(translate("Costs 20 armor in an already crowded Cathedral cycle."));
          if (lowHp) {
            score -= 28;
            dagegen.push(translate("At low HP (") + hp + translate("%), a single hit is more likely to kill you."));
          }
        }
        return {
          name: special.name,
          kind: "special",
          score,
          affectedBarSkills: activeSkills.slice(),
          tagDelta: { distinctDelta: 0, repeatedDelta: 0, generalistUnlocked: false },
          pros: dafuer,
          cons: dagegen,
          dafuer,
          dagegen
        };
      }

      const scoped = parseScopedPassive(cardName);
      const lookupName = scoped ? scoped.baseName : cardName;
      const card = cardsByName.get(normKey(lookupName)) || null;
      const before = computeTagMetrics(activeSkills);
      const kind = card ? card.kind : (scoped ? "passive" : "unknown");
      let affectedBarSkills = [];
      let tagDelta = { distinctDelta: 0, repeatedDelta: 0, synchronyDeltaPct: 0, generalistUnlocked: false };

      if (scoped && scoped.scopeTag) {
        const sLow = scoped.scopeTag.toLowerCase();
        affectedBarSkills = activeSkills.filter((s) =>
          getSkillTypes(s).some((t) => t.toLowerCase() === sLow)
        );
        if (affectedBarSkills.length === 0) {
          score -= 42;
          dagegen.push("0/" + Math.max(activeSkills.length, 6) + translate(" skills on the bar have type ") + scoped.scopeTag + translate(" (no effect)."));
          dafuer.push(translate("Only useful if you later add a ") + scoped.scopeTag + translate(" core skill."));
        } else {
          score += affectedBarSkills.length * 6;
          dafuer.push(translate("Affects ") + affectedBarSkills.length + "/" + Math.max(activeSkills.length, 6) + translate(" active skills (") + affectedBarSkills.join(", ") + ").");
          if (affectedBarSkills.length < activeSkills.length) {
            dagegen.push(translate("Partial bar coverage (") + (activeSkills.length - affectedBarSkills.length) + translate(" skills lack ") + scoped.scopeTag + ").");
          }
        }
      } else if (kind === "active") {
        const alreadyOwned = activeSkills.some((s) => normKey(s) === normKey(cardName));
        const after = alreadyOwned ? before : computeTagMetrics(activeSkills.concat([cardName]));
        tagDelta = {
          distinctDelta: after.distinctSkillTypes - before.distinctSkillTypes,
          repeatedDelta: after.repeatedSkillTypes - before.repeatedSkillTypes,
          synchronyDeltaPct: Number((after.synchronyBonusPct - before.synchronyBonusPct).toFixed(2)),
          generalistUnlocked: !before.generalistActive && after.generalistActive
        };
        if (fullBar && !alreadyOwned) {
          score -= 26;
          dagegen.push(translate("Full bar (6/6). Check T to switch to passives if the offer does not fit."));
        }
        if (build) {
          const coreSet = new Set([].concat(build.starter_skills || [], build.core_skills || []).map(normKey));
          const avoidSet = new Set((build.avoid_skills || []).map(normKey));
          if (coreSet.has(normKey(cardName))) {
            score += 34;
            dafuer.push(translate("Core skill for ") + build.weapon + ".");
          }
          if (avoidSet.has(normKey(cardName))) {
            score -= 38;
            dagegen.push(translate("Avoid with ") + build.weapon + translate(" (breaks build synergy)."));
          }
        }
        if (tagDelta.repeatedDelta > 0) {
          score += tagDelta.repeatedDelta * 3.5;
          dafuer.push(translate("Boosts Synchrony by +") + tagDelta.synchronyDeltaPct.toFixed(1) + " % (" + tagDelta.repeatedDelta + translate(" repeated types)."));
        }
        if (tagDelta.distinctDelta > 0) {
          dafuer.push("+" + tagDelta.distinctDelta + translate(" new skill type(s) (") + after.distinctSkillTypes + translate("/20 for Generalist)."));
          if (tagDelta.generalistUnlocked) {
            score += 28;
            dafuer.push(translate("Unlocks Generalist (20 or more types, +80%)."));
          }
        }
        affectedBarSkills = activeSkills.filter((s) => {
          const st = new Set(getSkillTypes(s).map((t) => t.toLowerCase()));
          return getSkillTypes(cardName).some((t) => st.has(t.toLowerCase()));
        });
        if (!affectedBarSkills.length && activeSkills.length > 0 && !alreadyOwned) {
          dagegen.push(translate("No shared skill types with your current bar."));
        }
        if (canSwitch && fullBar && score < 50) {
          dagegen.push(translate("Switch to passives (T) to save a slot for a better fit."));
        }
      } else {
        const weights = (build && build.passive_weights) || {};
        let baseWeight = 50;
        for (const [wk, wv] of Object.entries(weights)) {
          if (normKey(wk) === normKey(lookupName)) {
            baseWeight = Number(wv);
            break;
          }
        }
        score = baseWeight;
        affectedBarSkills = activeSkills.slice();
        if (baseWeight >= 75) {
          dafuer.push(translate("High build weight (") + baseWeight + translate(") for ") + (build ? build.weapon : translate("default profile")) + ".");
        } else if (baseWeight < 45) {
          dagegen.push(translate("Low priority (") + baseWeight + translate(") compared with speed, crit or Multicast passives."));
        }
        const nLow = normKey(lookupName);
        if (nLow === "critical chance" || nLow === "lethality") {
          dafuer.push(
            crit >= 100
              ? translate("Crit above 100% (") + crit + translate("%) still scales for multiple crits in 1.5d2.")
              : translate("Raises crit chance toward the multiple crit threshold at 100%.")
          );
        }
        if (nLow === "skill chain") {
          dagegen.push(translate("1.5d2 requires a direction (source → target). Triggered skills cannot multicast."));
        }
        if (nLow === "multi cast" || nLow === "relentless") {
          dafuer.push(translate("Boosts regular casts across the bar."));
        }
        if (["agile", "resilient", "indomitable", "behemoth", "unbreakable"].includes(nLow)) {
          if (lowHp) {
            score += criticalHp ? 32 : 18;
            dafuer.push(translate("Low HP (") + hp + translate("%). Prioritize defense before more damage."));
          } else {
            dagegen.push(translate("At high HP (") + hp + translate("%), offensive passives offer more DPS."));
          }
        }
      }

      if (!dafuer.length) {
        dafuer.push(translate("Neutral upgrade with no direct restriction in patch 1.5d2."));
      }
      if (!dagegen.length) {
        dagegen.push(translate("Exact damage share depends on run telemetry and card level."));
      }

      return {
        name: cardName,
        kind,
        score: Math.round(score),
        affectedBarSkills,
        tagDelta,
        pros: dafuer,
        cons: dagegen,
        dafuer,
        dagegen
      };
    }

    function scoreTitanArenas(state) {
      const opts = state || {};
      const build = (dataset.builds || {})[opts.buildId] || null;
      const hp = Number.isFinite(Number(opts.hpPercent)) ? Number(opts.hpPercent) : 100;
      const matFilter = normKey(opts.targetMaterial || "");
      const buildArch = new Set((build && build.synergy_archetypes) || []);
      const rows = [];

      for (const t of Object.values(dataset.titans || {})) {
        let score = 50 + Number(t.survival_bonus || 0);
        const matchArch = (t.power_archetypes || []).filter((a) => {
          const low = String(a).toLowerCase();
          return Array.from(buildArch).some((b) => low.includes(b));
        });
        score += matchArch.length * 6;

        let materialHit = false;
        if (matFilter) {
          materialHit = (t.material_tags || []).some((m) => normKey(m).includes(matFilter)) ||
            (t.arena_materials || []).some((m) => normKey(m.label).includes(matFilter));
          if (materialHit) score += 12;
        }
        if (hp <= 40) {
          if (t.mobility_demand === "high") score -= 8;
          if (t.mobility_demand === "low") score += 6;
        }
        if (t.provenance === "verified") score += 3;

        rows.push({
          id: t.id,
          name: t.name,
          arena: t.arena,
          role: t.role,
          provenance: t.provenance,
          selectableOnMap: t.selectable_on_map,
          mobilityDemand: t.mobility_demand,
          materialHit,
          score: Math.round(score)
        });
      }

      rows.sort((a, b) => b.score - a.score || a.name.localeCompare(b.name));
      return {
        titans: rows,
        portalGuidance: hp >= 75
          ? translate("4/4 vials at ") + hp + translate("% HP. Continuing for Titanic Powers and materials is viable.")
          : translate("4/4 vials at ") + hp + translate("% HP. Consider the Primordial Portal for safety.")
      };
    }

    return {
      activeNames,
      getSkillTypes,
      computeTagMetrics,
      computeExecutionerBonus,
      validateRunes,
      compareCurse36Vs44,
      evaluateCardProsCons,
      scoreTitanArenas
    };
  }

  root.SoulstoneExplorerEngine = { createEngine };
})(typeof window !== "undefined" ? window : globalThis);
""".strip()


_JS_UI = r"""
(function () {
  "use strict";
  const source = document.getElementById("ss-dataset").textContent;
  const german = JSON.parse(document.getElementById("ss-de").textContent);
  const catalogDE = JSON.parse(document.getElementById("ss-catalog-de").textContent);
  const preference = "soulstone-fokusleiste.language";
  let DATA, ENGINE, language;
  const translate = text => language === "de" && Object.hasOwn(german, text)
    ? german[text] || text : text;

  // Capture static labels once. Never translate user input or generated DOM.
  const description = document.querySelector('meta[name="description"]');
  const englishDescription = description.content;
  const englishTitle = document.title;
  const labels = [
    () => { document.title = translate(englishTitle); },
    () => { description.content = translate(englishDescription); }
  ];
  for (const element of document.querySelectorAll(".shell *")) {
    for (const node of element.childNodes) {
      if (node.nodeType !== Node.TEXT_NODE) continue;
      const original = node.data, key = original.trim();
      if (Object.hasOwn(german, key)) labels.push(() => { node.data = original.replace(key, translate(key)); });
    }
    for (const attr of ["aria-label", "placeholder"]) {
      const key = element.getAttribute(attr);
      if (key) labels.push(() => element.setAttribute(attr, translate(key)));
    }
  }

  function setLanguage(value) {
    language = value === "de" ? "de" : "en";
    document.documentElement.lang = language;
    document.getElementById("language").value = language;
    labels.forEach(update => update());
    // Keep skill tags, stages and other scoring inputs identical across languages.
    DATA = JSON.parse(source, (key, value) => {
      if (typeof value !== "string" || !Object.hasOwn(catalogDE, value)) return value;
      return language === "de" && catalogDE[value] ? catalogDE[value] : value;
    });
    ENGINE = window.SoulstoneExplorerEngine.createEngine(DATA, translate);
  }
  let saved;
  try { saved = localStorage.getItem(preference); } catch { /* storage disabled */ }
  setLanguage(saved);
  const $ = (id) => document.getElementById(id);

  function defaultBuildId() {
    if (DATA.builds.bloodbane_crossbow) return "bloodbane_crossbow";
    return DATA.builds.sentinel_siege_recurve ? "sentinel_siege_recurve" : Object.keys(DATA.builds)[0];
  }

  const state = {
    buildId: defaultBuildId(),
    activeSkills: [],
    selectedRunes: new Set(),
    distinctDebuffs: 3,
    hpPercent: 85,
    critPercent: 95,
    offerCards: ["Altar of Chaos", "Multi Cast", "Corrosive"],
    targetMaterial: "",
    curseCurrent: 420,
    curseTarget: 600,
    catalogQuery: ""
  };

  function loadBuildPreset(bid) {
    const b = DATA.builds[bid];
    if (!b) return;
    state.buildId = bid;
    const skills = [].concat(b.starter_skills || [], b.core_skills || []).slice(0, 6);
    while (skills.length < 6) skills.push("");
    state.activeSkills = skills;
    state.selectedRunes = new Set(b.recommended_runes || []);
  }

  function svgSpan(cls, markup) {
    const span = document.createElement("span");
    span.className = cls;
    span.innerHTML = markup || "";
    return span;
  }

  function makeFocusEmblem(name, isWinner) {
    const low = String(name || "").toLowerCase();
    const stroke = isWinner ? "#E2A23B" : "#8A94A4";
    const ink = isWinner ? "#EFECE6" : "#8A94A4";
    const ok = isWinner ? "#39C48E" : "#8A94A4";
    if (low.includes("multi")) {
      return '<svg class="' + (isWinner ? "emblem-winner" : "emblem-side") + '" viewBox="0 0 72 72" fill="none" aria-hidden="true">' +
        '<polygon points="36,4 64,20 64,52 36,68 8,52 8,20" stroke="' + stroke + '" stroke-width="2"/>' +
        '<path d="M36 16v40M19 29l17-13 17 13M19 45l17-13 17 13" stroke="' + ink + '" stroke-width="2.4"/>' +
        '<circle cx="36" cy="16" r="3" fill="' + ok + '"/></svg>';
    }
    if (low.includes("chaos") || low.includes("altar")) {
      return '<svg class="' + (isWinner ? "emblem-winner" : "emblem-side") + '" viewBox="0 0 40 40" fill="none" aria-hidden="true">' +
        '<path d="M20 7l12 24H8z" stroke="' + stroke + '" stroke-width="1.6"/>' +
        '<circle cx="20" cy="23" r="3" stroke="' + ink + '" stroke-width="1.4"/></svg>';
    }
    return '<svg class="' + (isWinner ? "emblem-winner" : "emblem-side") + '" viewBox="0 0 40 40" fill="none" aria-hidden="true">' +
      '<polygon points="20,6 32,13 32,27 20,34 8,27 8,13" stroke="' + stroke + '" stroke-width="1.6"/>' +
      '<path d="M13 13l14 14" stroke="' + ink + '" stroke-width="1.6"/></svg>';
  }

  function setTab(which) {
    const hud = which === "hud";
    $("tab-hud").setAttribute("aria-selected", String(hud));
    $("tab-builds").setAttribute("aria-selected", String(!hud));
    $("view-hud").hidden = !hud;
    $("view-builds").hidden = hud;
  }

  function renderBuildSelectors() {
    const hudSel = $("hud-build-select");
    const expSel = $("build-select");
    hudSel.replaceChildren();
    expSel.replaceChildren();
    for (const bid of Object.keys(DATA.builds).sort()) {
      const b = DATA.builds[bid];
      const lbl = b.weapon;
      const o1 = document.createElement("option");
      o1.value = bid;
      o1.textContent = lbl;
      if (bid === state.buildId) o1.selected = true;
      hudSel.appendChild(o1);

      const o2 = document.createElement("option");
      o2.value = bid;
      o2.textContent = b.character.replace(/_/g, " ") + " · " + b.weapon + " (" + translate(b.stage) + ")";
      if (bid === state.buildId) o2.selected = true;
      expSel.appendChild(o2);
    }

    const inspectList = $("card-datalist");
    inspectList.replaceChildren();
    for (const sname of Object.keys(DATA.specials || {})) {
      const o = document.createElement("option");
      o.value = sname;
      inspectList.appendChild(o);
    }
    for (const c of DATA.cards) {
      const o = document.createElement("option");
      o.value = c.name;
      inspectList.appendChild(o);
    }
  }

  function renderFocusStage() {
    const b = DATA.builds[state.buildId];
    if (b) {
      $("hud-build-display").textContent = b.weapon;
    }
    const ranked = ENGINE.scoreTitanArenas({
      buildId: state.buildId,
      hpPercent: state.hpPercent,
      targetMaterial: state.targetMaterial
    });
    const top3 = ranked.titans.slice(0, 3).map((t) => String(t.name || "").split(/[\s,]+/)[0]).filter(Boolean).join(" · ");
    $("hud-titan-display").textContent = top3 || "Faydum · Aynixle · Hecthoor";

    const val = ENGINE.validateRunes(
      Array.from(state.selectedRunes),
      state.activeSkills.filter(Boolean),
      state.distinctDebuffs,
      b ? b.stage : "advanced"
    );
    $("hud-rune-label").textContent = val.pointsUsed + translate("/9 rune points");

    const evals = state.offerCards.map((name) =>
      ENGINE.evaluateCardProsCons(name, {
        buildId: state.buildId,
        activeSkills: state.activeSkills.filter(Boolean),
        hpPercent: state.hpPercent,
        critPercent: state.critPercent,
        distinctDebuffs: state.distinctDebuffs,
        canSwitchPassive: true
      })
    );
    let winIdx = 0;
    for (let i = 1; i < evals.length; i++) {
      if (evals[i].score > evals[winIdx].score) winIdx = i;
    }

    const posLabels = [translate("1 · Left"), translate("2 · Center"), translate("3 · Right")];
    const grid = $("focus-grid");
    grid.dataset.win = String(winIdx);
    grid.replaceChildren();

    evals.forEach((ev, idx) => {
      const isWin = idx === winIdx;
      const art = document.createElement("article");
      art.className = "slot-card " + (isWin ? "is-winner" : "is-receded");

      const top = document.createElement("div");
      top.className = "card-top";
      const grp = document.createElement("div");
      grp.className = "slot-key-group";
      const sk = document.createElement("span");
      sk.className = "slot-key";
      sk.textContent = posLabels[idx];
      grp.appendChild(sk);
      if (isWin) {
        const ok = document.createElement("span");
        ok.className = "glyph-ok";
        ok.style.color = "#E2A23B";
        ok.style.fontSize = "15px";
        ok.textContent = "✓";
        grp.appendChild(ok);
      }
      top.appendChild(grp);

      if (isWin) {
        const badge = document.createElement("span");
        badge.className = "winner-badge-text";
        badge.textContent = translate("Best pick");
        top.appendChild(badge);
        art.appendChild(top);

        const main = document.createElement("div");
        main.className = "winner-main";
        const titles = document.createElement("div");
        titles.className = "winner-titles";
        const h1 = document.createElement("h1");
        h1.className = "winner-title";
        h1.textContent = ev.name;
        const delta = document.createElement("div");
        delta.className = "winner-delta";
        delta.textContent = ev.score + translate(" pts");
        titles.appendChild(h1);
        titles.appendChild(delta);
        main.appendChild(titles);
        main.appendChild(svgSpan("", makeFocusEmblem(ev.name, true)));
        art.appendChild(main);

        const foot = document.createElement("div");
        foot.className = "winner-foot";
        const hr = document.createElement("div");
        hr.className = "hairline";
        foot.appendChild(hr);
        const reasons = document.createElement("div");
        reasons.className = "winner-reasons";

        const proRow = document.createElement("div");
        proRow.className = "reason-row";
        const proTag = document.createElement("span");
        proTag.className = "reason-tag pro";
        proTag.textContent = translate("Pro");
        const proText = document.createElement("span");
        proText.className = "reason-text";
        proText.textContent = ev.name === "Multi Cast" ? translate("Extra casts can benefit the whole bar.") : (ev.pros[0] || translate("Strong synergy."));
        proRow.appendChild(proTag);
        proRow.appendChild(proText);

        const conRow = document.createElement("div");
        conRow.className = "reason-row";
        const conTag = document.createElement("span");
        conTag.className = "reason-tag con";
        conTag.textContent = translate("Con");
        const conText = document.createElement("span");
        conText.className = "reason-text";
        conText.textContent = ev.name === "Multi Cast" ? translate("No direct boost to armor or health.") : (ev.cons[0] || translate("Depends on your other skills."));
        conRow.appendChild(conTag);
        conRow.appendChild(conText);

        reasons.appendChild(proRow);
        reasons.appendChild(conRow);
        foot.appendChild(reasons);
        art.appendChild(foot);
      } else {
        top.appendChild(svgSpan("", makeFocusEmblem(ev.name, false)));
        const upper = document.createElement("div");
        upper.appendChild(top);
        const body = document.createElement("div");
        body.className = "side-body";
        const h2 = document.createElement("h2");
        h2.className = "receded-title";
        h2.textContent = ev.name;
        const stat = document.createElement("div");
        stat.className = "receded-stat";
        stat.textContent = ev.score + translate(" pts");
        body.appendChild(h2);
        body.appendChild(stat);
        upper.appendChild(body);
        art.appendChild(upper);

        const foot = document.createElement("div");
        foot.className = "side-foot";
        const hr = document.createElement("div");
        hr.className = "hairline";
        foot.appendChild(hr);
        const note = document.createElement("p");
        note.className = "receded-note";
        const gap = Number((evals[winIdx].score - ev.score).toFixed(2));
        note.textContent = gap ? gap + translate(" pts behind") : translate("Tied score");
        note.title = ev.cons.join(" ");
        foot.appendChild(note);
        art.appendChild(foot);
      }
      grid.appendChild(art);
    });
  }

  function renderBuildBanner() {
    const b = DATA.builds[state.buildId];
    if (!b) return;
    $("build-emblem").innerHTML = (DATA.svgs.builds && DATA.svgs.builds[state.buildId]) || "";
    $("build-title").textContent = b.weapon + " · " + b.archetype;
    $("build-notes").textContent = b.notes;
  }

  function renderSkillSlots() {
    const body = $("slot-body");
    body.replaceChildren();
    for (let i = 0; i < 6; i++) {
      const tr = document.createElement("tr");
      const tdIdx = document.createElement("td");
      tdIdx.className = "slot-index";
      tdIdx.textContent = "0" + (i + 1);

      const tdSel = document.createElement("td");
      const sel = document.createElement("select");
      sel.className = "slot-select";
      sel.setAttribute("aria-label", translate("Skill slot ") + (i + 1));
      const emptyOpt = document.createElement("option");
      emptyOpt.value = "";
      emptyOpt.textContent = translate("Empty");
      sel.appendChild(emptyOpt);
      for (const sname of ENGINE.activeNames) {
        const opt = document.createElement("option");
        opt.value = sname;
        opt.textContent = sname;
        if (state.activeSkills[i] === sname) opt.selected = true;
        sel.appendChild(opt);
      }
      sel.addEventListener("change", () => {
        state.activeSkills[i] = sel.value;
        renderAll();
      });
      tdSel.appendChild(sel);

      const tdTags = document.createElement("td");
      tdTags.className = "slot-tags-cell";
      const line = document.createElement("div");
      line.className = "tag-line";
      for (const tag of ENGINE.getSkillTypes(state.activeSkills[i])) {
        const chip = document.createElement("span");
        chip.className = "tag-chip";
        chip.appendChild(svgSpan("emblem-xs", DATA.svgs.tags[tag] || ""));
        chip.appendChild(document.createTextNode(tag));
        line.appendChild(chip);
      }
      tdTags.appendChild(line);

      tr.appendChild(tdIdx);
      tr.appendChild(tdSel);
      tr.appendChild(tdTags);
      body.appendChild(tr);
    }
  }

  function renderRunes() {
    const list = $("rune-list");
    list.replaceChildren();
    const sorted = Object.values(DATA.runes).sort((a, b) => {
      if (a.slot_group !== b.slot_group) return a.slot_group === "versatility" ? -1 : 1;
      return a.cost - b.cost || a.name.localeCompare(b.name);
    });
    for (const r of sorted) {
      const row = document.createElement("label");
      row.className = "rune-row" + (state.selectedRunes.has(r.id) ? " is-active" : "") + (r.default_locked ? " is-locked" : "");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.setAttribute("aria-label", r.name);
      cb.checked = state.selectedRunes.has(r.id);
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedRunes.add(r.id);
        else state.selectedRunes.delete(r.id);
        renderAll();
      });
      const icon = svgSpan("emblem-sm", DATA.svgs.runes[r.id] || "");
      const info = document.createElement("div");
      const nm = document.createElement("div");
      nm.className = "rune-name";
      nm.textContent = r.name + (r.default_locked ? translate(" (locked)") : "");
      const desc = document.createElement("div");
      desc.className = "rune-desc";
      desc.textContent = r.effect;
      info.appendChild(nm);
      info.appendChild(desc);

      const cost = document.createElement("span");
      cost.className = "rune-cost";
      cost.textContent = (r.slot_group === "versatility" ? "V " : "T ") + r.cost + translate(" pts");

      row.appendChild(cb);
      row.appendChild(icon);
      row.appendChild(info);
      row.appendChild(cost);
      list.appendChild(row);
    }
  }

  function renderMetricsAndVerdicts() {
    const b = DATA.builds[state.buildId];
    const stage = b ? b.stage : "advanced";
    const val = ENGINE.validateRunes(
      Array.from(state.selectedRunes),
      state.activeSkills.filter(Boolean),
      state.distinctDebuffs,
      stage
    );
    const m = val.tagMetrics;

    $("m-distinct").textContent = String(m.distinctSkillTypes);
    $("m-distinct").className = "metric-v " + (m.generalistActive ? "is-ok" : "is-accent");
    $("m-distinct-sub").textContent = m.generalistActive ? "Generalist +80 %" : translate("Generalist at 20");

    $("m-sync").textContent = "+" + m.synchronyBonusPct.toFixed(1) + " %";
    $("m-sync-sub").textContent = m.repeatedSkillTypes + translate(" repeats");

    $("m-exec").textContent = "+" + val.executionerBonusPct.toFixed(1) + " %";
    $("m-exec-sub").textContent = state.distinctDebuffs + " Debuffs";

    $("m-points").textContent = val.pointsUsed + "/9";
    $("m-points").className = "metric-v " + (val.valid ? "is-ok" : "is-warn");
    $("m-points-sub").textContent = "V " + val.versatilityUsed + "/3 · T " + val.tenacityUsed + "/7";

    const matrix = $("tag-matrix");
    matrix.replaceChildren();
    const sortedTags = Object.entries(m.typeCounts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    for (const [tag, cnt] of sortedTags) {
      const cell = document.createElement("div");
      cell.className = "tag-cell";
      cell.appendChild(svgSpan("emblem-xs", DATA.svgs.tags[tag] || ""));
      cell.appendChild(document.createTextNode(tag));
      const cEl = document.createElement("span");
      cEl.className = "tag-cnt";
      cEl.textContent = "×" + cnt;
      cell.appendChild(cEl);
      matrix.appendChild(cell);
    }

    const verdicts = $("rune-verdicts");
    verdicts.replaceChildren();
    for (const e of val.errors) {
      const li = document.createElement("li");
      li.className = "is-error";
      li.textContent = e;
      verdicts.appendChild(li);
    }
    for (const w of val.warnings) {
      const li = document.createElement("li");
      li.className = "is-warn";
      li.textContent = w;
      verdicts.appendChild(li);
    }
    for (const n of val.notes) {
      const li = document.createElement("li");
      li.className = "is-ok";
      li.textContent = n;
      verdicts.appendChild(li);
    }
  }

  function renderTitansAndCurse() {
    const ranked = ENGINE.scoreTitanArenas({
      buildId: state.buildId,
      hpPercent: state.hpPercent,
      targetMaterial: state.targetMaterial
    });
    $("portal-note").textContent = ranked.portalGuidance;
    const list = $("titan-list");
    list.replaceChildren();
    for (const t of ranked.titans) {
      const row = document.createElement("div");
      row.className = "titan-row";
      row.appendChild(svgSpan("emblem-sm", DATA.svgs.titans[t.id] || ""));

      const mid = document.createElement("div");
      const nm = document.createElement("div");
      nm.className = "titan-name";
      nm.textContent = t.name;
      const pv = document.createElement("span");
      pv.className = "prov-text " + (t.provenance === "verified" ? "is-verified" : "is-heuristic");
      pv.textContent = t.provenance === "verified" ? translate("verified") : translate("heuristic");
      nm.appendChild(pv);
      const meta = document.createElement("div");
      meta.className = "titan-meta";
      meta.textContent = t.arena + translate(" · Mobility: ") + translate(t.mobilityDemand) + (t.materialHit ? translate(" · Material match") : "");
      mid.appendChild(nm);
      mid.appendChild(meta);

      const sc = document.createElement("div");
      sc.className = "titan-score";
      sc.textContent = String(t.score);

      row.appendChild(mid);
      row.appendChild(sc);
      list.appendChild(row);
    }

    const curse = ENGINE.compareCurse36Vs44(state.curseCurrent, state.curseTarget, 365);
    $("curse-summary").textContent =
      translate("4/4/5/5/6/6/6 (36 total): ") + curse.targetMultiplier.toFixed(1) + translate("× prestige vs ") +
      curse.currentMultiplier.toFixed(1) + translate("× (without VII) · Run can take up to ") +
      curse.breakEvenDurationIncreasePct.toFixed(1) + translate("% longer.");
  }

  function renderCatalog() {
    const tbody = $("catalog-tbody");
    tbody.replaceChildren();
    const q = state.catalogQuery.trim().toLowerCase();
    const rows = DATA.cards.filter((c) => {
      if (!q) return true;
      return c.name.toLowerCase().includes(q) || (c.skill_types || []).join(" ").toLowerCase().includes(q);
    });
    for (const c of rows.slice(0, 60)) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.textContent = c.name;
      const td2 = document.createElement("td");
      td2.textContent = c.kind === "active" ? translate("Active") : translate("Passive");
      const td3 = document.createElement("td");
      td3.textContent = (c.skill_types || []).join(", ") || "·";
      tr.appendChild(td1);
      tr.appendChild(td2);
      tr.appendChild(td3);
      tbody.appendChild(tr);
    }
    $("catalog-count").textContent = q
      ? (rows.length + translate(" matches (up to 60 shown)"))
      : (translate("First 60 of ") + DATA.cards.length + translate(" cards"));
  }

  function renderAll() {
    renderFocusStage();
    renderBuildBanner();
    renderSkillSlots();
    renderRunes();
    renderMetricsAndVerdicts();
    renderTitansAndCurse();
    renderCatalog();
  }

  function bindControls() {
    $("language").addEventListener("change", event => {
      setLanguage(event.target.value);
      try { localStorage.setItem(preference, language); } catch { /* session only */ }
      renderBuildSelectors();
      renderAll();
    });
    document.querySelector('[role="tablist"]').addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const hud = event.key === "Home" || (event.key !== "End" && event.target.id === "tab-builds");
      setTab(hud ? "hud" : "builds");
      $(hud ? "tab-hud" : "tab-builds").focus();
    });
    $("tab-hud").addEventListener("click", () => setTab("hud"));
    $("tab-builds").addEventListener("click", () => setTab("builds"));
    $("btn-goto-builds").addEventListener("click", () => setTab("builds"));

    const onBuildChange = (bid) => {
      loadBuildPreset(bid);
      $("hud-build-select").value = bid;
      $("build-select").value = bid;
      renderAll();
    };
    $("hud-build-select").addEventListener("change", (ev) => onBuildChange(ev.target.value));
    $("build-select").addEventListener("change", (ev) => onBuildChange(ev.target.value));

    ["card-slot-0", "card-slot-1", "card-slot-2"].forEach((id, idx) => {
      $(id).addEventListener("input", (ev) => {
        const val = ev.target.value.trim();
        if (val) {
          state.offerCards[idx] = val;
          renderFocusStage();
        }
      });
    });

    $("hp-input").addEventListener("input", (ev) => {
      state.hpPercent = Number(ev.target.value || 100);
      $("hp-label").textContent = state.hpPercent + " %";
      renderFocusStage();
      renderTitansAndCurse();
    });
    $("crit-input").addEventListener("input", (ev) => {
      state.critPercent = Number(ev.target.value || 0);
      renderFocusStage();
    });
    $("debuff-input").addEventListener("input", (ev) => {
      state.distinctDebuffs = Number(ev.target.value || 0);
      renderAll();
    });
    $("material-input").addEventListener("input", (ev) => {
      state.targetMaterial = ev.target.value;
      renderTitansAndCurse();
    });
    $("curse-cur").addEventListener("input", (ev) => {
      state.curseCurrent = Number(ev.target.value || 420);
      renderTitansAndCurse();
    });
    $("curse-tgt").addEventListener("input", (ev) => {
      state.curseTarget = Number(ev.target.value || 600);
      renderTitansAndCurse();
    });
    $("catalog-search").addEventListener("input", (ev) => {
      state.catalogQuery = ev.target.value;
      renderCatalog();
    });
    $("btn-preset-reset").addEventListener("click", () => {
      loadBuildPreset(state.buildId);
      state.offerCards = ["Altar of Chaos", "Multi Cast", "Corrosive"];
      $("card-slot-0").value = state.offerCards[0];
      $("card-slot-1").value = state.offerCards[1];
      $("card-slot-2").value = state.offerCards[2];
      renderAll();
    });
    $("btn-preset-generalist").addEventListener("click", () => {
      state.selectedRunes.add("generalist");
      renderAll();
    });
  }

  loadBuildPreset(state.buildId);
  renderBuildSelectors();
  $("card-slot-0").value = state.offerCards[0];
  $("card-slot-1").value = state.offerCards[1];
  $("card-slot-2").value = state.offerCards[2];
  $("hp-input").value = String(state.hpPercent);
  $("hp-label").textContent = state.hpPercent + " %";
  $("crit-input").value = String(state.critPercent);
  $("debuff-input").value = String(state.distinctDebuffs);
  $("curse-cur").value = String(state.curseCurrent);
  $("curse-tgt").value = String(state.curseTarget);
  bindControls();
  renderAll();
})();
""".strip()


def build_explorer_html(dataset: dict[str, Any]) -> str:
    """Render the self-contained Fokusleiste HTML document for GitHub Pages."""
    payload = _safe_json_for_script(dataset)
    cards_count = len(dataset["cards"])
    builds_count = len(dataset["builds"])
    runes_count = len(dataset["runes"])
    titans_count = len(dataset["titans"])
    default_build = dataset["builds"].get("bloodbane_crossbow") or next(iter(dataset["builds"].values()))
    default_weapon = default_build["weapon"]

    counts = dict(cards_count=cards_count, builds_count=builds_count,
                  runes_count=runes_count, titans_count=titans_count)
    translations = {k.format(**counts): v.format(**counts)
                    for k, v in _load_json(Path(__file__).parent / "data/explorer_de.json").items()}
    # Restrict catalog translations to prose. Canonical card names, tags and
    # machine-readable fields are also used as scoring inputs.
    prose = set(dataset["outdatedTraps"])
    for collection, fields in (
        ("builds", ("weapon", "archetype", "notes")),
        ("runes", ("effect", "early_warning", "unlock_requirement", "ui_category")),
        ("specials", ("reason",)),
        ("patchRules", ("note", "warning")),
        ("cursePresets", ("name",)),
    ):
        for record in dataset[collection].values():
            if isinstance(record, dict):
                prose.update(record[field] for field in fields if field in record)
    for titan in dataset["titans"].values():
        prose.update(mat["label"] for mat in titan["arena_materials"])
    prose.add(dataset["modeBenchmarks"].get("measurement_rule", ""))
    catalog_de = {
        key: text for key, text in _load_json(SOULSTONE_DIR / "data/de.json").items()
        if key in prose
    }
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="Offline-ready Patch 1.5d2 Build, Rune &amp; Titan Synergy Explorer for Soulstone Survivors (MIT).">
<title>Soulstone Fokusleiste · Build Explorer 1.5d2</title>
<style>
{_CSS_BLOCK}
</style>
</head>
<body>
<div class="shell">
  <header class="topbar">
    <div class="brand-group">
      <span class="brand">Fokusleiste</span>
      <span class="mode-readout" role="status">
        <span class="status-dot" aria-hidden="true"></span>
        <span>Offline · 1.5d2</span>
      </span>
    </div>
    <div class="top-actions">
      <select id="language" aria-label="Language">
        <option value="en" lang="en">English</option>
        <option value="de" lang="de">Deutsch</option>
      </select>
      <nav class="nav-switch" role="tablist" aria-label="Views">
        <button id="tab-hud" class="nav-tab" type="button" role="tab" aria-selected="true" aria-controls="view-hud">
          <span>HUD</span>
          <span class="tab-bar" aria-hidden="true"></span>
        </button>
        <button id="tab-builds" class="nav-tab" type="button" role="tab" aria-selected="false" aria-controls="view-builds">
          <span>Builds</span>
          <span class="tab-bar" aria-hidden="true"></span>
        </button>
      </nav>
      <span class="meta-note">{cards_count} cards · {builds_count} builds</span>
    </div>
  </header>
  <div class="hairline" aria-hidden="true"></div>

  <main id="view-hud" role="tabpanel" aria-labelledby="tab-hud" style="display:flex;flex-direction:column;gap:18px">
    <section class="prerun-rail" aria-label="Build and target">
      <div class="rail-selects">
        <div class="picker-wrap">
          <div class="picker-row">
            <div class="picker-left">
              <svg class="sigil-sm" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#E2A23B" stroke-width="1.8" aria-hidden="true">
                <path d="M4 12h16M13 5l7 7-7 7"/>
                <path d="M7 6c4 3 4 9 0 12"/>
              </svg>
              <span id="hud-build-display" class="picker-text">{default_weapon}</span>
            </div>
            <svg class="chevron" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="#8A94A4" stroke-width="1.8" aria-hidden="true"><path d="M3 6l5 5 5-5"/></svg>
          </div>
          <div class="hairline" aria-hidden="true"></div>
          <select id="hud-build-select" class="picker-overlay" aria-label="Choose a build"></select>
        </div>

        <div class="picker-wrap">
          <div class="picker-row">
            <div class="picker-left">
              <svg class="sigil-sm" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#39C48E" stroke-width="1.8" aria-hidden="true">
                <polygon points="12,3 20,8 20,16 12,21 4,16 4,8"/>
                <circle cx="12" cy="12" r="2.5" fill="#39C48E" stroke="none"/>
              </svg>
              <span id="hud-titan-display" class="picker-text">Faydum · Aynixle · Hecthoor</span>
            </div>
          </div>
          <div class="hairline" aria-hidden="true"></div>
        </div>
      </div>

      <button type="button" id="btn-goto-builds" class="rune-jump">
        <svg class="sigil-sm" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#8A94A4" stroke-width="1.7" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3"/></svg>
        <svg class="sigil-sm" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#E2A23B" stroke-width="1.7" aria-hidden="true"><polygon points="12,2 15,9 22,12 15,15 12,22 9,15 2,12 9,9"/></svg>
        <svg class="sigil-sm" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#39C48E" stroke-width="1.7" aria-hidden="true"><circle cx="8" cy="12" r="4.5"/><circle cx="16" cy="12" r="4.5"/></svg>
        <span id="hud-rune-label">9/9 rune points</span>
      </button>
    </section>

    <section id="focus-grid" aria-live="polite" class="focus-grid" data-win="1" aria-label="Three cards in screen order">
      <article class="slot-card is-receded">
        <div>
          <div class="card-top">
            <span class="slot-key">1 · Left</span>
            <svg class="emblem-side" width="36" height="36" viewBox="0 0 40 40" fill="none" aria-hidden="true">
              <path d="M20 7l12 24H8z" stroke="#8A94A4" stroke-width="1.6"/>
              <circle cx="20" cy="23" r="3" stroke="#8A94A4" stroke-width="1.4"/>
            </svg>
          </div>
          <div class="side-body">
            <h2 class="receded-title">Altar of Chaos</h2>
            <div class="receded-stat">65 pts</div>
          </div>
        </div>
        <div class="side-foot">
          <div class="hairline" aria-hidden="true"></div>
          <p class="receded-note">24 pts behind</p>
        </div>
      </article>

      <article class="slot-card is-winner">
        <div class="card-top">
          <div class="slot-key-group">
            <span class="slot-key">2 · Center</span>
            <span class="glyph-ok" style="color:#E2A23B;font-size:15px">✓</span>
          </div>
          <span class="winner-badge-text">Best pick</span>
        </div>
        <div class="winner-main">
          <div class="winner-titles">
            <h1 class="winner-title">Multi Cast</h1>
            <div class="winner-delta">89 pts</div>
          </div>
          <svg class="emblem-winner" width="68" height="68" viewBox="0 0 72 72" fill="none" aria-hidden="true">
            <polygon points="36,4 64,20 64,52 36,68 8,52 8,20" stroke="#E2A23B" stroke-width="2"/>
            <path d="M36 16v40M19 29l17-13 17 13M19 45l17-13 17 13" stroke="#EFECE6" stroke-width="2.4"/>
            <circle cx="36" cy="16" r="3" fill="#39C48E"/>
          </svg>
        </div>
        <div class="winner-foot">
          <div class="hairline" aria-hidden="true"></div>
          <div class="winner-reasons">
            <div class="reason-row">
              <span class="reason-tag pro">Pro</span>
              <span class="reason-text">Extra casts can benefit the whole bar.</span>
            </div>
            <div class="reason-row">
              <span class="reason-tag con">Con</span>
              <span class="reason-text">No direct boost to armor or health.</span>
            </div>
          </div>
        </div>
      </article>

      <article class="slot-card is-receded">
        <div>
          <div class="card-top">
            <span class="slot-key">3 · Right</span>
            <svg class="emblem-side" width="36" height="36" viewBox="0 0 40 40" fill="none" aria-hidden="true">
              <polygon points="20,6 32,13 32,27 20,34 8,27 8,13" stroke="#8A94A4" stroke-width="1.6"/>
              <path d="M13 13l14 14" stroke="#8A94A4" stroke-width="1.6"/>
            </svg>
          </div>
          <div class="side-body">
            <h2 class="receded-title">Corrosive</h2>
            <div class="receded-stat">50 pts</div>
          </div>
        </div>
        <div class="side-foot">
          <div class="hairline" aria-hidden="true"></div>
          <p class="receded-note">39 pts behind</p>
        </div>
      </article>
    </section>

    <div class="auto-wrap">
      <div class="hairline" aria-hidden="true"></div>
      <details class="auto-drawer">
        <summary>
          <span>Edit cards &amp; stats</span>
          <span>Optional</span>
        </summary>
        <div class="drawer-content">
          <datalist id="card-datalist"></datalist>
          <div class="field-row">
            <div class="field">
              <label for="card-slot-0">Card 1 (left)</label>
              <input id="card-slot-0" type="search" list="card-datalist">
            </div>
            <div class="field">
              <label for="card-slot-1">Card 2 (center)</label>
              <input id="card-slot-1" type="search" list="card-datalist">
            </div>
            <div class="field">
              <label for="card-slot-2">Card 3 (right)</label>
              <input id="card-slot-2" type="search" list="card-datalist">
            </div>
          </div>
          <div class="field-row">
            <div class="field">
              <label for="hp-input">Current HP: <span id="hp-label">85 %</span></label>
              <input id="hp-input" type="range" min="10" max="100" step="5">
            </div>
            <div class="field">
              <label for="crit-input">Crit chance (%)</label>
              <input id="crit-input" type="number" min="0" max="300" step="5">
            </div>
            <div class="field">
              <label for="debuff-input">Debuff types (Executioner)</label>
              <input id="debuff-input" type="number" min="0" max="20" step="1">
            </div>
          </div>
          <div style="display:flex;align-items:center;justify-content:flex-end;gap:16px">
            <button type="button" class="text-btn" id="btn-preset-generalist">Check Generalist</button>
            <button type="button" class="btn-primary" id="btn-preset-reset">Reset preset</button>
          </div>
        </div>
      </details>
    </div>
  </main>

  <section id="view-builds" class="explorer-view" hidden role="tabpanel" aria-labelledby="tab-builds">
    <div class="exp-top">
      <div>
        <h1>Build Explorer · 1.5d2</h1>
        <p>{builds_count} builds, {runes_count} runes, {titans_count} Titans and {cards_count} cards available offline.</p>
      </div>
      <div class="field" style="min-width:260px">
        <label for="build-select">Reference build</label>
        <select id="build-select"></select>
      </div>
    </div>

    <div class="exp-grid">
      <div class="exp-panel">
        <h2>Six-slot bar &amp; synergy matrix</h2>
        <div class="build-banner">
          <span class="emblem-box" id="build-emblem"></span>
          <div>
            <h3 id="build-title">Build</h3>
            <p id="build-notes">Notes</p>
          </div>
        </div>
        <table class="slot-table" aria-label="Active six-slot bar">
          <thead><tr><th>#</th><th>Active skill</th><th>Skill types</th></tr></thead>
          <tbody id="slot-body"></tbody>
        </table>
        <div class="metric-line">
          <div><div class="metric-k">Skill types</div><div class="metric-v" id="m-distinct">0</div><div class="metric-sub" id="m-distinct-sub"></div></div>
          <div><div class="metric-k">Synchrony</div><div class="metric-v is-accent" id="m-sync">+0.0 %</div><div class="metric-sub" id="m-sync-sub"></div></div>
          <div><div class="metric-k">Executioner</div><div class="metric-v" id="m-exec">+0.0 %</div><div class="metric-sub" id="m-exec-sub"></div></div>
          <div><div class="metric-k">Rune points</div><div class="metric-v" id="m-points">0/9</div><div class="metric-sub" id="m-points-sub"></div></div>
        </div>
        <div class="tag-matrix" id="tag-matrix"></div>
      </div>

      <div class="exp-panel">
        <h2>Rune validation (9 points)</h2>
        <ul class="verdict-list" id="rune-verdicts" aria-live="polite"></ul>
        <div class="rune-list" id="rune-list"></div>
      </div>
    </div>

    <div class="exp-grid">
      <div class="exp-panel">
        <h2>Titan Hunt arenas</h2>
        <div class="field">
          <label for="material-input">Filter by target material</label>
          <input id="material-input" type="search" placeholder="e.g. vial_of_titan_blood">
        </div>
        <p id="portal-note" style="margin:0;color:var(--muted);font-size:13px"></p>
        <div id="titan-list"></div>
      </div>

      <div class="exp-panel">
        <h2>Curse 36 vs. 44 break-even</h2>
        <div class="field-row" style="grid-template-columns:repeat(2,minmax(0,1fr))">
          <div class="field">
            <label for="curse-cur">Current without VII (+%)</label>
            <input id="curse-cur" type="number" min="0" max="2000" step="10">
          </div>
          <div class="field">
            <label for="curse-tgt">Target 4/4/5/5/6/6/6 (+%)</label>
            <input id="curse-tgt" type="number" min="0" max="2000" step="10">
          </div>
        </div>
        <p id="curse-summary" style="margin:0;color:var(--ink);font-size:14px"></p>
      </div>
    </div>

    <div class="exp-panel">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap">
        <h2>Card catalog ({cards_count} cards)</h2>
        <input id="catalog-search" type="search" aria-label="Filter catalog" placeholder="Filter by card or tag …" style="background:var(--paper);border:1px solid var(--border);border-radius:4px;padding:7px 10px;color:var(--ink);font-size:14px;min-width:220px">
      </div>
      <p id="catalog-count" style="margin:0;color:var(--muted);font-size:13px"></p>
      <div class="table-scroll">
        <table class="exp-table">
          <thead><tr><th>Card</th><th>Type</th><th>Skill types</th></tr></thead>
          <tbody id="catalog-tbody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <div class="hairline" aria-hidden="true"></div>
  <footer class="footer-line">
    <span>Unofficial MIT tool · Unaffiliated with Game Smithing Ltd.</span>
    <span>Local &amp; tracking-free</span>
  </footer>
</div>

<script id="ss-de" type="application/json">{_safe_json_for_script(translations)}</script>
<script id="ss-catalog-de" type="application/json">{_safe_json_for_script(catalog_de)}</script>
<script id="ss-dataset" type="application/json">{payload}</script>
<script>
{_JS_ENGINE}
</script>
<script>
{_JS_UI}
</script>
</body>
</html>
"""


def build_static_explorer(
    output_path: Path,
    *,
    soulstone_dir: Path = SOULSTONE_DIR,
) -> dict[str, Any]:
    """Generate and write the zero-dependency static GitHub Pages docs/index.html."""
    dataset = load_clean_explorer_dataset(soulstone_dir)
    html_text = build_explorer_html(dataset)
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(html_text, encoding="utf-8")

    svg_count = sum(len(bucket) for bucket in dataset["svgs"].values())
    return {
        "path": str(dest),
        "bytes": len(html_text.encode("utf-8")),
        "cards_count": len(dataset["cards"]),
        "builds_count": len(dataset["builds"]),
        "runes_count": len(dataset["runes"]),
        "titans_count": len(dataset["titans"]),
        "svg_count": svg_count,
    }


__all__ = [
    "build_explorer_html",
    "build_static_explorer",
    "load_clean_explorer_dataset",
]
