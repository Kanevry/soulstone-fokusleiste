"""Offline deterministic Patch 1.5d2 Titan Hunt engine for Soulstone Survivors.

Provides:
- ``load_titan_catalog`` / ``validate_titan_catalog`` with strict provenance checks
  (``verified`` vs. ``heuristic``, patch ``1.5d2``).
- ``detect_titan_hunt_screen`` to classify Titan selection, Titanic Power drafts,
  Primordial Portal finale, Titan Hunt HUD (suppressing ``cathedral_cycle`` for
  ``0/4..4/4`` Titan Blood vials!), and genuine Unholy Cathedral screens.
- ``sanitize_cathedral_cycle`` to prevent vial counters from misfiring Cathedral logic.
- ``recommend_titan`` to score the 3 offered Titans deterministically in screen order
  with build synergy, target materials, low-HP adjustment, ``∞`` Reroll R threshold,
  and localized headline + table formatting.
- ``recommend_portal_or_continue`` for ``4/4`` Primordial Portal vs. continue hunting.
- ``recommend_titanic_power`` for post-boss Titanic Power draft scoring.

Strictly offline pure-Python stdlib module: zero X11, zero capture, zero input, zero network.
"""

from __future__ import annotations

if __package__:
    from .coach_language import localize, message
else:
    from coach_language import localize, message

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Iterable, Iterator

PATCH_VERSION = "1.5d2"
CATALOG_PATH = (Path(__file__).resolve().parent / "data" / "titan_hunt_catalog.json") if (Path(__file__).resolve().parent / "data" / "titan_hunt_catalog.json").is_file() else (Path(__file__).resolve().parent / "titan_hunt_catalog.json")
META_PROFILES_PATH = (Path(__file__).resolve().parent / "data" / "meta_profiles.json") if (Path(__file__).resolve().parent / "data" / "meta_profiles.json").is_file() else (Path(__file__).resolve().parent / "meta_profiles.json")

VALID_PROVENANCE = frozenset({"verified", "heuristic"})
REQUIRED_TITAN_IDS = frozenset({"faydum", "fellipox", "underson", "aynixle", "hecthoor", "mhyzahet", "midorahk"})
POSITIONS_DE = ("Links", "Mitte", "Rechts")
POSITION_LABELS = ("Left", "Middle", "Right")

LOW_HP_CAUTIOUS_PCT = 40.0
LOW_HP_CRITICAL_PCT = 30.0
CONTINUE_FARM_MIN_HP_PCT = 75.0
DEFAULT_SYNERGY_REROLL_THRESHOLD = 62.0
TARGET_MATERIAL_BOOST = 12.0
VIALS_FOR_PORTAL = 4

SCREEN_TYPES = (
    "titan_select",
    "titan_power_draft",
    "primordial_portal_choice",
    "titan_hunt_hud",
    "unholy_cathedral",
    "none",
)

_FARMING_GOALS = frozenset({
    "farm_prestige_stones",
    "unlock_meta_runes",
    "farming",
    "farm",
    "materials",
    "material_farm",
    "prestige",
    "prestige_farm",
    "titan_powers",
})

_PROGRESSION_GOALS = frozenset({
    "unlock_modes",
    "high_curse_push",
    "progression",
    "progress",
    "clear",
    "safe_clear",
    "void_king",
    "achievement",
    "achievements",
    "survival",
})

_CHARACTER_DEFAULT_BUILD = {
    "demon_hunter": "bloodbane_crossbow",
    "sentinel": "sentinel_siege_recurve",
    "necromancer": "necromancer_shadow_doom",
    "legionnaire": "legionnaire_spear_bleed",
    "samurai": "samurai_blade_crit",
    "arcane_weaver": "arcane_weaver_multicast",
    "elementalist": "elementalist_tri_element",
}

# Built-in self-contained build definitions so the module stays deterministic even standalone.
_BUILTIN_BUILDS: dict[str, dict[str, Any]] = {
    "bloodbane_crossbow": {
        "build_id": "bloodbane_crossbow",
        "label": "Bloodbane Crossbow",
        "character": "demon_hunter",
        "synergy_types": ("Chaos", "Missile", "Projectile"),
        "synergy_archetypes": ("projectile", "crit", "chaos"),
        "status_synergies": ("disarray", "fragility", "dazed", "aptitude", "crit", "multicast"),
        "titan_bias": {"faydum": 6.0, "fellipox": 3.0, "aynixle": 1.0, "underson": -4.0},
    },
    "sentinel_siege_recurve": {
        "build_id": "sentinel_siege_recurve",
        "label": "Siege Recurve Bow",
        "character": "sentinel",
        "synergy_types": ("Bomb", "Projectile", "Missile"),
        "synergy_archetypes": ("projectile", "bomb", "bleed", "crit", "physical"),
        "status_synergies": ("bleed", "crit", "dazed", "burn"),
        "titan_bias": {"fellipox": 6.0, "faydum": 4.0, "mhyzahet": 2.0, "underson": -5.0},
    },
    "necromancer_shadow_doom": {
        "build_id": "necromancer_shadow_doom",
        "label": "Necromancer Shadow/Doom",
        "character": "necromancer",
        "synergy_types": ("Shadow", "Lasting", "Area", "Summon"),
        "synergy_archetypes": ("shadow", "area", "summon"),
        "status_synergies": ("doom", "weakness", "poison", "summon"),
        "titan_bias": {"underson": 8.0, "spider_queen": 4.0, "faydum": -2.0, "fellipox": -6.0},
    },
    "legionnaire_spear_bleed": {
        "build_id": "legionnaire_spear_bleed",
        "label": "Legionnaire Spear/Bleed",
        "character": "legionnaire",
        "synergy_types": ("Thrust", "Frontal", "Physical"),
        "synergy_archetypes": ("physical", "bleed", "crit", "defensive"),
        "status_synergies": ("bleed", "crit", "radiance", "shield"),
        "titan_bias": {"fellipox": 5.0, "faydum": 4.0, "aynixle": 4.0, "mhyzahet": 4.0, "underson": -6.0},
    },
    "generic": {
        "build_id": "generic",
        "label": "Generisches Profil",
        "character": "unknown",
        "synergy_types": ("Projectile", "Area", "Physical"),
        "synergy_archetypes": ("crit", "projectile", "area"),
        "status_synergies": ("crit", "multicast", "bleed"),
        "titan_bias": {"faydum": 4.0, "fellipox": 2.0, "underson": 0.0},
    },
}

_FRACTION_RE = re.compile(r"\b([0-4])\s*/\s*4\b")
_INF_REROLL_RE = re.compile(r"(∞|\binfinite\s+reroll\b|\binf\.?\s*reroll\b)", re.IGNORECASE)
_CAT_TOUCH_NAMES = ("touch of evil", "touch of decadence", "touch of wrath")
_GENERIC_ALIAS_DENYLIST = frozenset({"the player"})

_CATALOG_CACHE: dict[Path, dict[str, Any]] = {}
_META_BUILDS_CACHE: dict[str, dict[str, Any]] | None = None


def _norm(text: str) -> str:
    cleaned = str(text or "").replace("’", "'").replace("`", "'").replace("“", '"').replace("”", '"')
    return " ".join(cleaned.casefold().split())


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _norm(text)).strip("_")


def _position_label(index: int) -> tuple[int, str]:
    pos = index + 1
    if 0 <= index < len(POSITIONS_DE):
        return pos, message(POSITION_LABELS[index])
    return pos, message("Slot {}", pos)


def _clamp_hp(hp_pct: float | int) -> float:
    try:
        value = float(hp_pct)
    except (TypeError, ValueError):
        return 100.0
    if value != value:  # NaN check
        return 100.0
    if value < 0.0:
        return 0.0
    if value > 100.0:
        return 100.0
    return round(value, 1)


def _classify_hp_state(hp_pct: float) -> str:
    if hp_pct <= LOW_HP_CRITICAL_PCT + 1e-9:
        return "critical"
    if hp_pct <= LOW_HP_CAUTIOUS_PCT + 1e-9:
        return "cautious"
    return "healthy"


class _DictDataclass:
    """Mixin giving frozen dataclasses read-only mapping compatibility."""

    def to_dict(self) -> dict[str, Any]:
        raise NotImplementedError

    def __getitem__(self, key: str) -> Any:
        data = self.to_dict()
        if key in data:
            return data[key]
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_dict().get(key, default)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self.to_dict()

    def keys(self) -> tuple[str, ...]:
        return tuple(self.to_dict().keys())

    def __iter__(self) -> Iterator[str]:
        return iter(self.to_dict())


@dataclass(frozen=True)
class TitanScreenDetection(_DictDataclass):
    screen: str
    is_titan_hunt: bool
    suppress_cathedral_cycle: bool
    cathedral_cycle: str | None
    vials_collected: int | None
    vials_max: int
    has_infinite_reroll: bool
    offered_titans: tuple[str, ...]
    matched_markers: tuple[str, ...]
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "screen": self.screen,
            "is_titan_hunt": self.is_titan_hunt,
            "suppress_cathedral_cycle": self.suppress_cathedral_cycle,
            "cathedral_cycle": self.cathedral_cycle,
            "vials_collected": self.vials_collected,
            "vials_max": self.vials_max,
            "has_infinite_reroll": self.has_infinite_reroll,
            "offered_titans": list(self.offered_titans),
            "matched_markers": list(self.matched_markers),
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class TitanCardEntry(_DictDataclass):
    index: int
    position: int
    position_de: str
    key: str
    titan_id: str | None
    name: str
    arena: str
    score: float
    recommended: bool
    marker: str
    recognized: bool
    provenance: str
    power_archetypes: tuple[str, ...]
    matched_materials: tuple[str, ...]
    effect_de: str
    reason_de: str
    learning_hint_de: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "position": self.position,
            "position_de": self.position_de,
            "key": self.key,
            "titan_id": self.titan_id,
            "name": self.name,
            "arena": self.arena,
            "score": self.score,
            "recommended": self.recommended,
            "marker": self.marker,
            "recognized": self.recognized,
            "provenance": self.provenance,
            "power_archetypes": list(self.power_archetypes),
            "matched_materials": list(self.matched_materials),
            "effect_de": self.effect_de,
            "reason_de": self.reason_de,
            "learning_hint_de": self.learning_hint_de,
        }


@dataclass(frozen=True)
class TitanRecommendation(_DictDataclass):
    action: str
    recommended_index: int
    recommended_position: int | None
    recommended_key: str
    confirm_key: str
    recommended_titan_id: str | None
    recommended_titan_name: str | None
    score: float
    synergy_threshold: float
    has_infinite_reroll: bool
    build_id: str
    vials_collected: int
    target_materials: tuple[str, ...]
    headline_de: str
    table_de: str
    formatted_de: str
    entries: tuple[TitanCardEntry, ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "recommended_index": self.recommended_index,
            "recommended_position": self.recommended_position,
            "recommended_key": self.recommended_key,
            "confirm_key": self.confirm_key,
            "recommended_titan_id": self.recommended_titan_id,
            "recommended_titan_name": self.recommended_titan_name,
            "score": self.score,
            "synergy_threshold": self.synergy_threshold,
            "has_infinite_reroll": self.has_infinite_reroll,
            "build_id": self.build_id,
            "vials_collected": self.vials_collected,
            "target_materials": list(self.target_materials),
            "headline_de": self.headline_de,
            "table_de": self.table_de,
            "formatted_de": self.formatted_de,
            "entries": [entry.to_dict() for entry in self.entries],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class PortalDecision(_DictDataclass):
    action: str
    portal_ready: bool
    vials_collected: int
    vials_required: int
    hp_pct: float
    hp_state: str
    goal: str
    goal_category: str
    headline_de: str
    reason_de: str
    learning_hint_de: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "portal_ready": self.portal_ready,
            "vials_collected": self.vials_collected,
            "vials_required": self.vials_required,
            "hp_pct": self.hp_pct,
            "hp_state": self.hp_state,
            "goal": self.goal,
            "goal_category": self.goal_category,
            "headline_de": self.headline_de,
            "reason_de": self.reason_de,
            "learning_hint_de": self.learning_hint_de,
        }


@dataclass(frozen=True)
class TitanicPowerRecommendation(_DictDataclass):
    action: str
    recommended_index: int
    recommended_position: int | None
    recommended_key: str
    recommended_power: str | None
    score: float
    build_id: str
    headline_de: str
    table_de: str
    formatted_de: str
    entries: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "recommended_index": self.recommended_index,
            "recommended_position": self.recommended_position,
            "recommended_key": self.recommended_key,
            "recommended_power": self.recommended_power,
            "score": self.score,
            "build_id": self.build_id,
            "headline_de": self.headline_de,
            "table_de": self.table_de,
            "formatted_de": self.formatted_de,
            "entries": list(self.entries),
            "warnings": list(self.warnings),
        }


def validate_titan_catalog(data: dict[str, Any]) -> list[str]:
    """Validate catalog schema, patch tags, and strict provenance invariants."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["Catalog root must be a dict"]

    meta = data.get("metadata")
    if not isinstance(meta, dict):
        errors.append("Missing metadata dict")
    else:
        if meta.get("patch") != PATCH_VERSION:
            errors.append(f"metadata.patch must be {PATCH_VERSION!r}")
        if meta.get("provenance") not in VALID_PROVENANCE:
            errors.append("metadata.provenance invalid")

    titans = data.get("titans")
    if not isinstance(titans, dict):
        errors.append("Missing titans dict")
        return errors

    missing = REQUIRED_TITAN_IDS - set(titans.keys())
    if missing:
        errors.append(f"Missing required titans: {sorted(missing)}")

    archetypes = data.get("titanic_power_archetypes")
    if not isinstance(archetypes, dict) or not archetypes:
        errors.append("Missing titanic_power_archetypes dict")
        archetypes = {}

    for tid, entry in titans.items():
        if not isinstance(entry, dict):
            errors.append(f"Titan {tid!r} must be a dict")
            continue
        if entry.get("id") != tid:
            errors.append(f"Titan {tid!r} id mismatch: {entry.get('id')!r}")
        if entry.get("patch") != PATCH_VERSION:
            errors.append(f"Titan {tid!r} patch must be {PATCH_VERSION!r}")
        if entry.get("provenance") not in VALID_PROVENANCE:
            errors.append(f"Titan {tid!r} provenance invalid: {entry.get('provenance')!r}")
        field_prov = entry.get("field_provenance")
        if not isinstance(field_prov, dict):
            errors.append(f"Titan {tid!r} missing field_provenance")
        else:
            for fk, fv in field_prov.items():
                if fv not in VALID_PROVENANCE:
                    errors.append(f"Titan {tid!r} field_provenance.{fk} invalid: {fv!r}")
        for mat in entry.get("arena_materials", ()):
            if not isinstance(mat, dict):
                errors.append(f"Titan {tid!r} material entry must be a dict")
                continue
            if mat.get("patch") != PATCH_VERSION:
                errors.append(f"Titan {tid!r} material {mat.get('id')!r} patch mismatch")
            if mat.get("provenance") not in VALID_PROVENANCE:
                errors.append(f"Titan {tid!r} material {mat.get('id')!r} invalid provenance")
        combat = entry.get("combat_profile")
        if isinstance(combat, dict):
            if combat.get("patch") != PATCH_VERSION:
                errors.append(f"Titan {tid!r} combat_profile patch mismatch")
            if combat.get("provenance") not in VALID_PROVENANCE:
                errors.append(f"Titan {tid!r} combat_profile invalid provenance")
        for arch_id in entry.get("power_archetypes", ()):
            if arch_id not in archetypes:
                errors.append(f"Titan {tid!r} references unknown archetype {arch_id!r}")
        for pwr in entry.get("verified_local_asset_powers", ()):
            if not isinstance(pwr, dict):
                errors.append(f"Titan {tid!r} power entry must be a dict")
                continue
            if pwr.get("patch") != PATCH_VERSION:
                errors.append(f"Titan {tid!r} power {pwr.get('native_id')!r} patch mismatch")
            if pwr.get("provenance") not in VALID_PROVENANCE:
                errors.append(f"Titan {tid!r} power {pwr.get('native_id')!r} invalid provenance")
            if pwr.get("provenance") == "verified" and pwr.get("numeric_values") is not None:
                errors.append(f"Titan {tid!r} power {pwr.get('native_id')!r} must not fabricate verified numeric_values")

    for arch_id, arch in archetypes.items():
        if not isinstance(arch, dict):
            errors.append(f"Archetype {arch_id!r} must be a dict")
            continue
        if arch.get("patch") != PATCH_VERSION:
            errors.append(f"Archetype {arch_id!r} patch mismatch")
        if arch.get("provenance") not in VALID_PROVENANCE:
            errors.append(f"Archetype {arch_id!r} invalid provenance")
        if arch.get("provenance") == "verified" and arch.get("numeric_values") is not None:
            errors.append(f"Archetype {arch_id!r} must not fabricate verified numeric_values")

    pub_powers = data.get("public_titanic_powers", ())
    if not isinstance(pub_powers, list) or not pub_powers:
        errors.append("Missing public_titanic_powers list")
    else:
        for pwr in pub_powers:
            if not isinstance(pwr, dict):
                errors.append("public_titanic_powers entry must be a dict")
                continue
            if pwr.get("patch") != PATCH_VERSION:
                errors.append(f"Public power {pwr.get('native_id')!r} patch mismatch")
            if pwr.get("provenance") not in VALID_PROVENANCE:
                errors.append(f"Public power {pwr.get('native_id')!r} invalid provenance")
            if pwr.get("provenance") == "heuristic" and pwr.get("numeric_values") is not None:
                errors.append(f"Public power {pwr.get('native_id')!r} must keep numeric_values null")
            if pwr.get("provenance") == "verified" and pwr.get("numeric_values") is not None:
                errors.append(f"Public power {pwr.get('native_id')!r} must not fabricate verified numeric_values")
            if pwr.get("archetype_id") not in archetypes:
                errors.append(f"Public power {pwr.get('native_id')!r} references unknown archetype")

    return errors


def load_titan_catalog(path: Path | None = None) -> dict[str, Any]:
    """Load and validate ``titan_hunt_catalog.json`` with O(1) path caching."""
    resolved = Path(path) if path is not None else CATALOG_PATH
    cached = _CATALOG_CACHE.get(resolved)
    if cached is not None:
        return cached
    data = localize(json.loads(resolved.read_text(encoding="utf-8")))
    errors = validate_titan_catalog(data)
    if errors:
        raise ValueError(f"Invalid titan catalog ({resolved}): {'; '.join(errors)}")
    _CATALOG_CACHE[resolved] = data
    return data


def _load_meta_builds() -> dict[str, dict[str, Any]]:
    global _META_BUILDS_CACHE
    if _META_BUILDS_CACHE is not None:
        return _META_BUILDS_CACHE
    loaded: dict[str, dict[str, Any]] = {}
    if META_PROFILES_PATH.is_file():
        try:
            raw = localize(json.loads(META_PROFILES_PATH.read_text(encoding="utf-8")))
            for bid, entry in raw.get("builds", {}).items():
                if not isinstance(entry, dict):
                    continue
                loaded[bid] = {
                    "build_id": bid,
                    "label": str(entry.get("weapon") or bid),
                    "character": str(entry.get("character") or "unknown"),
                    "synergy_types": tuple(entry.get("synergy_types") or ()),
                    "synergy_archetypes": tuple(entry.get("synergy_archetypes") or ()),
                    "status_synergies": tuple(entry.get("status_synergies") or ()),
                    "titan_bias": dict(_BUILTIN_BUILDS.get(bid, {}).get("titan_bias", {})),
                }
        except (OSError, ValueError, TypeError):
            loaded = {}
    _META_BUILDS_CACHE = loaded
    return loaded


def _resolve_build_profile(build_profile: str | dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (resolved_build_dict, caller_overrides_dict) with safe generic fallback."""
    meta_builds = _load_meta_builds()
    overrides: dict[str, Any] = {}
    candidate_id = ""
    char_hint = ""

    if isinstance(build_profile, dict):
        overrides = dict(build_profile)
        candidate_id = str(build_profile.get("build_id") or build_profile.get("weapon_build") or "").strip()
        char_hint = _slug(str(build_profile.get("character") or ""))
    elif isinstance(build_profile, str):
        candidate_id = build_profile.strip()
        char_hint = _slug(candidate_id)

    norm_id = _slug(candidate_id)
    for source in (_BUILTIN_BUILDS, meta_builds):
        if candidate_id in source:
            return dict(source[candidate_id]), overrides
        if norm_id in source:
            return dict(source[norm_id]), overrides

    mapped = _CHARACTER_DEFAULT_BUILD.get(char_hint)
    if mapped:
        if mapped in _BUILTIN_BUILDS:
            return dict(_BUILTIN_BUILDS[mapped]), overrides
        if mapped in meta_builds:
            return dict(meta_builds[mapped]), overrides

    if isinstance(build_profile, dict) and (
        build_profile.get("synergy_types")
        or build_profile.get("synergy_archetypes")
        or build_profile.get("status_synergies")
    ):
        return {
            "build_id": candidate_id or "custom",
            "label": str(build_profile.get("label") or build_profile.get("weapon") or candidate_id or "Custom Build"),
            "character": str(build_profile.get("character") or "custom"),
            "synergy_types": tuple(build_profile.get("synergy_types") or ()),
            "synergy_archetypes": tuple(build_profile.get("synergy_archetypes") or ()),
            "status_synergies": tuple(build_profile.get("status_synergies") or ()),
            "titan_bias": dict(build_profile.get("titan_bias") or {}),
        }, overrides

    return dict(_BUILTIN_BUILDS["generic"]), overrides


def _build_titan_alias_index(catalog: dict[str, Any]) -> list[tuple[str, str]]:
    """Return alias pairs sorted longest-first for deterministic matching."""
    pairs: list[tuple[str, str]] = []
    for tid, entry in catalog["titans"].items():
        raw_aliases = {
            tid,
            tid.replace("_", " "),
            entry.get("name", ""),
            entry.get("short_name", ""),
            entry.get("title", ""),
            entry.get("arena", ""),
            *entry.get("aliases", ()),
        }
        for alias in raw_aliases:
            key = _norm(alias)
            if not key or key in _GENERIC_ALIAS_DENYLIST or "unverified" in key or "unknown arena" in key or "placeholder" in key:
                continue
            if len(key) < 4:
                continue
            pairs.append((key, tid))
    pairs.sort(key=lambda item: (-len(item[0]), item[1], item[0]))
    return pairs


def _extract_ocr_items(ocr_texts: Any) -> list[str]:
    """Flatten strings, OCR 4-tuples ``(x, y, conf, word)``, or card dicts cleanly."""
    if ocr_texts is None:
        return []
    if isinstance(ocr_texts, str):
        return [ocr_texts] if ocr_texts.strip() else []
    if not isinstance(ocr_texts, Iterable):
        return [str(ocr_texts)] if str(ocr_texts).strip() else []

    out: list[str] = []
    for item in ocr_texts:
        if item is None:
            continue
        if isinstance(item, str):
            if item.strip():
                out.append(item)
        elif isinstance(item, dict):
            parts = [
                str(item.get(k) or "").strip()
                for k in ("name", "title", "sub", "subtitle", "arena", "biome", "detail", "effect", "text", "label")
                if item.get(k)
            ]
            if parts:
                out.append(" ".join(parts))
        elif isinstance(item, (tuple, list)):
            if len(item) >= 4 and isinstance(item[2], (int, float)) and not isinstance(item[2], bool):
                # Standard Soulstone OCR word tuple: (x, y, conf, word)
                if float(item[2]) >= 80.0 and str(item[3]).strip():
                    out.append(str(item[3]))
            else:
                joined = " ".join(str(x).strip() for x in item if x is not None and str(x).strip())
                if joined:
                    out.append(joined)
        else:
            text = str(item).strip()
            if text:
                out.append(text)
    return out


def _match_titan_id(text: str, catalog: dict[str, Any], alias_index: list[tuple[str, str]]) -> str | None:
    norm_text = _norm(text)
    if not norm_text:
        return None
    slug_text = _slug(text)
    if slug_text in catalog["titans"]:
        return slug_text
    for alias, tid in alias_index:
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm_text):
            return tid
    return None


def _extract_offered_titans(
    items: list[str],
    catalog: dict[str, Any],
    alias_index: list[tuple[str, str]],
) -> tuple[str, ...]:
    """Extract selectable offered Titan IDs in screen order (deduplicating boss+arena pairs)."""
    found: list[str] = []
    for item in items:
        norm_item = _norm(item)
        if not norm_item:
            continue
        # Find all distinct selectable titans referenced inside this OCR segment, left-to-right.
        hits: list[tuple[int, int, str]] = []
        occupied: list[tuple[int, int]] = []
        for alias, tid in alias_index:
            if not catalog["titans"][tid].get("selectable_on_map", True):
                continue
            for match in re.finditer(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm_item):
                span = match.span()
                if any(not (span[1] <= s or span[0] >= e) for s, e in occupied):
                    continue
                occupied.append(span)
                hits.append((span[0], span[1], tid))
        hits.sort(key=lambda h: h[0])
        for _, _, tid in hits:
            if tid not in found:
                found.append(tid)
    return tuple(found)


def _extract_vial_count(vial_text: str, combined_text: str) -> int | None:
    for source in (vial_text, combined_text):
        if not source:
            continue
        match = _FRACTION_RE.search(source)
        if match:
            return int(match.group(1))
    return None


def _parse_vials_collected(value: int | str | None) -> int:
    if isinstance(value, str):
        match = _FRACTION_RE.search(value)
        if match:
            return int(match.group(1))
        digits = re.search(r"-?\d+", value)
        if digits:
            return max(0, min(VIALS_FOR_PORTAL, int(digits.group(0))))
        return 0
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, min(VIALS_FOR_PORTAL, int(value)))
    except (TypeError, ValueError):
        return 0


def detect_titan_hunt_screen(
    ocr_texts: Any,
    header_text: str = "",
    vial_text: str = "",
    has_infinite_reroll: bool = False,
) -> TitanScreenDetection:
    """Classify Titan Hunt vs. Unholy Cathedral vs. unrelated screens deterministically.

    Prevents ``Vial of Titan Blood 0/4`` .. ``4/4`` counters from ever misfiring
    ``cathedral_cycle`` detection.
    """
    catalog = load_titan_catalog()
    alias_index = _build_titan_alias_index(catalog)

    items = _extract_ocr_items(ocr_texts)
    header_clean = str(header_text or "")
    vial_clean = str(vial_text or "")
    combined_raw = " | ".join(part for part in (header_clean, vial_clean, *items) if part)
    combined = _norm(combined_raw)
    vial_norm = _norm(vial_clean)

    vials_collected = _extract_vial_count(vial_clean, combined_raw)
    inf_token_match = _INF_REROLL_RE.search(combined_raw)
    effective_inf_reroll = bool(has_infinite_reroll or inf_token_match)
    offered_titans = _extract_offered_titans(items, catalog, alias_index)

    matched: list[str] = []
    if effective_inf_reroll:
        matched.append("∞ Reroll")

    has_void_hunters_stronghold = "void hunter's stronghold" in combined or "void hunters stronghold" in combined
    has_choose_titan = bool(
        re.search(r"\bchoose\s+a\s+titan\s+to\s+hunt\b|\bchoose\s+a\s+titan\b|\btitan\s+to\s+hunt\b", combined)
    )
    has_select_map = "select map" in combined
    has_vial_label = "vial of titan blood" in combined or "titan blood" in combined
    has_titan_vial_context = (
        has_vial_label
        or ("vial" in vial_norm and vials_collected is not None)
        or (vials_collected == 0 and bool(vial_norm or effective_inf_reroll or has_void_hunters_stronghold or offered_titans))
    )

    if has_void_hunters_stronghold:
        matched.append("Void Hunter's Stronghold")
    if has_choose_titan:
        matched.append("Choose a Titan to hunt")
    if has_select_map:
        matched.append("Select Map")
    if has_vial_label:
        matched.append("Vial of Titan Blood")

    # 1. Primordial Portal choice (ensure "Void Hunter's Stronghold" never triggers "Void King")
    has_primordial_portal = "primordial portal" in combined or "enter primordial portal" in combined
    has_void_king = bool(re.search(r"\b(?:the\s+)?void\s+king\b", combined))
    has_continue_hunting = "continue hunting" in combined or "hunt another titan" in combined

    if has_primordial_portal:
        matched.append("Primordial Portal")
    if has_void_king:
        matched.append("The Void King")
    if has_continue_hunting:
        matched.append("Continue Hunting")

    if has_primordial_portal or has_void_king or (vials_collected == 4 and has_continue_hunting):
        return TitanScreenDetection(
            screen="primordial_portal_choice",
            is_titan_hunt=True,
            suppress_cathedral_cycle=True,
            cathedral_cycle=None,
            vials_collected=vials_collected,
            vials_max=VIALS_FOR_PORTAL,
            has_infinite_reroll=effective_inf_reroll,
            offered_titans=offered_titans,
            matched_markers=tuple(dict.fromkeys(matched)),
            confidence=0.96 if (has_primordial_portal and has_void_king) else 0.90,
        )

    # 2. Titanic Power draft (post-boss reward screen)
    has_titanic_header = (
        "titanic power" in combined
        or "choose a titanic power" in combined
        or "titanenkraft" in combined
    )
    exclusive_pub_hits = [
        p["name"]
        for p in catalog.get("public_titanic_powers", ())
        if p.get("exclusive_titanic") and re.search(rf"(?<![a-z0-9]){re.escape(_norm(p['name']))}(?![a-z0-9])", combined)
    ]
    local_power_id_hits = [
        pwr["native_id"]
        for entry in catalog["titans"].values()
        for pwr in entry.get("verified_local_asset_powers", ())
        if _norm(pwr["native_id"]) in combined
    ]
    if has_titanic_header:
        matched.append("Titanic Power")
    matched.extend(exclusive_pub_hits[:3])
    matched.extend(local_power_id_hits[:3])

    if not has_choose_titan and not has_select_map and (
        has_titanic_header or len(exclusive_pub_hits) >= 1 or len(local_power_id_hits) >= 1
    ):
        return TitanScreenDetection(
            screen="titan_power_draft",
            is_titan_hunt=True,
            suppress_cathedral_cycle=True,
            cathedral_cycle=None,
            vials_collected=vials_collected,
            vials_max=VIALS_FOR_PORTAL,
            has_infinite_reroll=effective_inf_reroll,
            offered_titans=offered_titans,
            matched_markers=tuple(dict.fromkeys(matched)),
            confidence=0.95 if has_titanic_header else 0.85,
        )

    # 3. Titan selection screen (Void Hunter's Stronghold map/boss picker)
    if (
        has_choose_titan
        or has_select_map
        or has_void_hunters_stronghold
        or len(offered_titans) >= 2
        or (effective_inf_reroll and (has_titan_vial_context or bool(offered_titans)))
    ):
        strong = sum((has_choose_titan, has_void_hunters_stronghold, has_select_map, has_vial_label, effective_inf_reroll))
        conf = min(0.99, 0.72 + 0.06 * strong + (0.05 if len(offered_titans) >= 2 else 0.0))
        return TitanScreenDetection(
            screen="titan_select",
            is_titan_hunt=True,
            suppress_cathedral_cycle=True,
            cathedral_cycle=None,
            vials_collected=vials_collected,
            vials_max=VIALS_FOR_PORTAL,
            has_infinite_reroll=effective_inf_reroll,
            offered_titans=offered_titans,
            matched_markers=tuple(dict.fromkeys(matched)),
            confidence=round(conf, 3),
        )

    # 4. In-run Titan Hunt HUD (e.g. normal level-up screen while Vial of Titan Blood X/4 is visible)
    if has_titan_vial_context or (vials_collected == 0 and bool(vial_clean.strip())):
        return TitanScreenDetection(
            screen="titan_hunt_hud",
            is_titan_hunt=True,
            suppress_cathedral_cycle=True,
            cathedral_cycle=None,
            vials_collected=vials_collected,
            vials_max=VIALS_FOR_PORTAL,
            has_infinite_reroll=effective_inf_reroll,
            offered_titans=offered_titans,
            matched_markers=tuple(dict.fromkeys(matched or ["titan_blood_vial"])),
            confidence=0.90 if has_vial_label else 0.80,
        )

    # 5. Unholy Cathedral (strictly requires positive Cathedral markers and never 0/4)
    has_unholy_cathedral = "unholy cathedral" in combined or ("unholy" in combined and "cathedral" in combined)
    has_unholy_power = "unholy power" in combined and "between cycles" in combined
    touch_hits = [name for name in _CAT_TOUCH_NAMES if name in combined]
    is_cathedral = (
        vials_collected != 0
        and (has_unholy_cathedral or has_unholy_power or len(touch_hits) >= 1)
    )
    if is_cathedral:
        cat_markers: list[str] = []
        if has_unholy_cathedral:
            cat_markers.append("Unholy Cathedral")
        if has_unholy_power:
            cat_markers.append("Unholy Power")
        cat_markers.extend(t.title() for t in touch_hits)
        cycle_label = f"{vials_collected}/4" if vials_collected in (1, 2, 3, 4) else None
        return TitanScreenDetection(
            screen="unholy_cathedral",
            is_titan_hunt=False,
            suppress_cathedral_cycle=False,
            cathedral_cycle=cycle_label,
            vials_collected=None,
            vials_max=VIALS_FOR_PORTAL,
            has_infinite_reroll=False,
            offered_titans=(),
            matched_markers=tuple(cat_markers),
            confidence=0.96 if has_unholy_cathedral or len(touch_hits) == 3 else 0.84,
        )

    # 6. Neither Titan Hunt nor Unholy Cathedral
    return TitanScreenDetection(
        screen="none",
        is_titan_hunt=False,
        suppress_cathedral_cycle=False,
        cathedral_cycle=None,
        vials_collected=None,
        vials_max=VIALS_FOR_PORTAL,
        has_infinite_reroll=effective_inf_reroll,
        offered_titans=(),
        matched_markers=tuple(dict.fromkeys(matched)),
        confidence=0.0,
    )


def sanitize_cathedral_cycle(
    raw_cycle: str | int | None,
    detection: TitanScreenDetection | dict[str, Any],
) -> str | None:
    """Return ``raw_cycle`` only on verified Unholy Cathedral screens; otherwise ``None``."""
    suppress = bool(detection.get("suppress_cathedral_cycle", False))
    screen = str(detection.get("screen", "none"))
    if suppress or screen != "unholy_cathedral":
        return None
    if raw_cycle is None:
        return detection.get("cathedral_cycle")
    match = _FRACTION_RE.search(str(raw_cycle))
    if match:
        digit = int(match.group(1))
        return f"{digit}/4" if 1 <= digit <= 4 else None
    if str(raw_cycle).strip() in ("1", "2", "3", "4"):
        return f"{str(raw_cycle).strip()}/4"
    return None


def _normalize_target_materials(target_materials: Iterable[str] | str | None) -> tuple[str, ...]:
    if target_materials is None:
        return ()
    if isinstance(target_materials, str):
        return (target_materials.strip(),) if target_materials.strip() else ()
    return tuple(str(m).strip() for m in target_materials if m is not None and str(m).strip())


def _extract_offered_label(item: Any) -> tuple[str, str]:
    if isinstance(item, dict):
        name = str(item.get("titan_id") or item.get("id") or item.get("name") or item.get("title") or "").strip()
        arena = str(item.get("arena") or item.get("biome") or "").strip()
        sub = str(item.get("sub") or item.get("subtitle") or "").strip()
        combined_name = f"{name} {sub}".strip() if sub and sub.casefold() not in name.casefold() else name
        return combined_name, arena
    return str(item or "").strip(), ""


def _score_titan_for_build(
    titan: dict[str, Any] | None,
    build: dict[str, Any],
    archetypes_catalog: dict[str, dict[str, Any]],
    vials_collected: int,
    target_materials: tuple[str, ...],
    hp_pct: float,
) -> tuple[float, tuple[str, ...], tuple[str, ...], str, str, str]:
    """Return (score, top_archetype_names, matched_materials, effect_de, reason_de, hint_de)."""
    if titan is None:
        return (
            35.0,
            (),
            (),
            message("Unknown Titan / no catalog data"),
            message("Missing from the 1.5d2 catalog"),
            message("Check the tooltip. Consider rerolling if unlimited."),
        )

    bid = build["build_id"]
    b_types = {t.casefold() for t in build.get("synergy_types", ())}
    b_archs = {a.casefold() for a in build.get("synergy_archetypes", ())}
    b_statuses = {s.casefold() for s in build.get("status_synergies", ())}

    arch_scores: list[tuple[float, dict[str, Any]]] = []
    for aid in titan.get("power_archetypes", ()):
        arch = archetypes_catalog.get(aid)
        if not arch:
            continue
        aff = arch.get("build_affinities", {})
        base = float(aff.get(bid, aff.get("generic", 60.0)))
        if bid not in aff and (b_types or b_archs or b_statuses):
            t_overlap = len(b_types & {x.casefold() for x in arch.get("synergy_types", ())})
            a_overlap = len(b_archs & {x.casefold() for x in arch.get("synergy_archetypes", ())})
            s_overlap = len(b_statuses & {x.casefold() for x in arch.get("status_synergies", ())})
            base = 52.0 + min(38.0, t_overlap * 6.0 + a_overlap * 7.0 + s_overlap * 5.0)
        arch_scores.append((base, arch))

    arch_scores.sort(key=lambda item: (-item[0], item[1]["id"]))
    if arch_scores:
        top_slice = arch_scores[:3]
        arch_avg = sum(s for s, _ in top_slice) / len(top_slice)
        top_arch_names = tuple(a["name"] for _, a in top_slice[:2])
    else:
        arch_avg = 55.0
        top_arch_names = ()

    syn_w = titan.get("synergy_weights", {})
    t_overlap = len(b_types & {x.casefold() for x in syn_w.get("synergy_types", ())})
    a_overlap = len(b_archs & {x.casefold() for x in syn_w.get("synergy_archetypes", ())})
    s_overlap = len(b_statuses & {x.casefold() for x in syn_w.get("status_synergies", ())})
    tag_bonus = min(10.0, t_overlap * 1.4 + a_overlap * 1.8 + s_overlap * 1.5)

    bias = float(build.get("titan_bias", {}).get(titan["id"], 0.0))

    # Material targeting
    matched_mats: list[str] = []
    heuristic_mat_hit = False
    if target_materials:
        mat_lookup: dict[str, str] = {}
        mat_prov: dict[str, str] = {}
        for m in titan.get("arena_materials", ()):
            for key in (m.get("id", ""), m.get("tag", ""), m.get("label", "")):
                slug = _slug(key)
                if slug:
                    mat_lookup[slug] = m.get("tag") or m.get("id") or key
                    mat_prov[slug] = str(m.get("provenance") or "heuristic")
        for tag in titan.get("material_tags", ()):
            slug = _slug(tag)
            if slug and slug not in mat_lookup:
                mat_lookup[slug] = tag
                mat_prov[slug] = "heuristic"
        arena_slug = _slug(titan.get("arena", ""))
        if arena_slug:
            mat_lookup.setdefault(arena_slug, titan["arena"])
            mat_prov.setdefault(arena_slug, titan.get("field_provenance", {}).get("arena", "heuristic"))

        for req in target_materials:
            req_slug = _slug(req)
            if not req_slug:
                continue
            if req_slug in mat_lookup:
                label = mat_lookup[req_slug]
                if label not in matched_mats:
                    matched_mats.append(label)
                    if mat_prov.get(req_slug) == "heuristic":
                        heuristic_mat_hit = True
            else:
                for key_slug, label in mat_lookup.items():
                    if req_slug in key_slug or key_slug in req_slug:
                        if label not in matched_mats:
                            matched_mats.append(label)
                            if mat_prov.get(key_slug) == "heuristic":
                                heuristic_mat_hit = True
                        break

    material_bonus = min(18.0, TARGET_MATERIAL_BOOST * len(matched_mats))

    # Low-HP / deep-vial survival adjustment
    hp_state = _classify_hp_state(hp_pct)
    combat = titan.get("combat_profile", {})
    survival_adj = 0.0
    if hp_state in ("cautious", "critical") or vials_collected >= 3:
        survival_adj += float(combat.get("survival_bonus", 0.0))
        if hp_state == "critical" and combat.get("mobility_demand") == "high":
            survival_adj -= 2.0

    # Blend archetype synergy cleanly into [0, 100]
    raw_score = arch_avg * 0.90 + tag_bonus + bias + material_bonus + survival_adj
    final_score = round(max(0.0, min(100.0, raw_score)), 1)

    arch_text = ", ".join(top_arch_names) if top_arch_names else "Standard-Powerpool"
    effect_de = f"{titan['arena']} · {arch_text}"
    if matched_mats:
        mat_note = ", ".join(matched_mats)
        if heuristic_mat_hit:
            effect_de += message(" · Material: {} (heuristic)", mat_note)
        else:
            effect_de += f" · Material: {mat_note}"

    if matched_mats:
        reason_de = (
            message("Target material {}", matched_mats[0])
            + (message(" (estimated material mapping)") if heuristic_mat_hit else "")
            + message(" + {} for {}", arch_text, build['label'])
        )
    elif final_score >= 82.0:
        reason_de = message("{} works well with {}", arch_text, build['label'])
    elif final_score >= 65.0:
        reason_de = message("Solid option ({}) for {}", arch_text, build['label'])
    else:
        reason_de = message("Weak synergy ({}) for {}", arch_text, build['label'])

    if hp_state == "critical" and combat.get("mobility_demand") == "high":
        hint_de = message("High dodge pressure at critical HP. Position safely.")
    elif matched_mats and heuristic_mat_hit:
        hint_de = message("Estimated material tag (1.5d2). Check the in-game drop preview.")
    elif any(aid in ("underson_skill_chain", "ice_area_skill_chain") for aid in titan.get("power_archetypes", ())):
        hint_de = message("Skill Chain hits cannot trigger Multicast in 1.5d2.")
    elif titan.get("provenance") == "heuristic":
        hint_de = message("Estimated Titan entry. Check arena and powers in the game.")
    elif final_score >= 82.0:
        hint_de = message("Core synergy: {}.", arch_text)
    elif final_score >= 65.0:
        hint_de = message("Useful fallback at {}/4 vials.", vials_collected)
    else:
        hint_de = message("Below ideal synergy. Use R if rerolls are unlimited.")

    return final_score, top_arch_names, tuple(matched_mats), effect_de, reason_de, hint_de


def _format_soul_table(entries: Iterable[TitanCardEntry]) -> str:
    lines = [
        message("| Slot | Titan | Arena and effect / synergy | Points | Tip | Pick |"),
        "| --- | --- | --- | ---: | --- | :---: |",
    ]
    for e in entries:
        lines.append(
            f"| {e.position} · {e.position_de} | {e.name} | {e.effect_de} | "
            f"{e.score:.1f} | {e.learning_hint_de} | {e.marker} |"
        )
    return "\n".join(lines)


def recommend_titan(
    offered_titans: Iterable[Any],
    build_profile: str | dict[str, Any] | None,
    vials_collected: int | str = 0,
    target_materials: Iterable[str] | str | None = None,
    *,
    has_infinite_reroll: bool = False,
    hp_pct: float = 100.0,
    synergy_threshold: float | None = None,
) -> TitanRecommendation:
    """Score the offered Titans (screen order 1/2/3) deterministically for the active build.

    Recommends ``reroll_free_r`` ONLY when ``has_infinite_reroll`` is True and the
    highest-scoring Titan falls below ``synergy_threshold``.
    """
    catalog = load_titan_catalog()
    alias_index = _build_titan_alias_index(catalog)
    archetypes_catalog = catalog["titanic_power_archetypes"]

    build, overrides = _resolve_build_profile(build_profile)
    vials = _parse_vials_collected(vials_collected)
    materials = _normalize_target_materials(target_materials)
    hp_value = _clamp_hp(overrides.get("hp_pct", hp_pct))
    inf_reroll = bool(has_infinite_reroll or overrides.get("has_infinite_reroll", False))
    threshold = float(
        DEFAULT_SYNERGY_REROLL_THRESHOLD
        if synergy_threshold is None
        else synergy_threshold
    )

    offered_list = list(offered_titans or ())[:3]
    if not offered_list:
        headline = message("**No recommendation** — No Titans recognized.")
        table = _format_soul_table(())
        return TitanRecommendation(
            action="abstain",
            recommended_index=-1,
            recommended_position=None,
            recommended_key="",
            confirm_key="",
            recommended_titan_id=None,
            recommended_titan_name=None,
            score=0.0,
            synergy_threshold=threshold,
            has_infinite_reroll=inf_reroll,
            build_id=build["build_id"],
            vials_collected=vials,
            target_materials=materials,
            headline_de=headline,
            table_de=table,
            formatted_de=f"{headline}\n\n{table}",
            entries=(),
            warnings=(message("No Titan offer supplied."),),
        )

    scored_rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, raw in enumerate(offered_list):
        raw_name, raw_arena = _extract_offered_label(raw)
        tid = _match_titan_id(f"{raw_name} {raw_arena}", catalog, alias_index)
        titan = catalog["titans"].get(tid) if tid else None
        score, top_archs, matched_mats, effect_de, reason_de, hint_de = _score_titan_for_build(
            titan=titan,
            build=build,
            archetypes_catalog=archetypes_catalog,
            vials_collected=vials,
            target_materials=materials,
            hp_pct=hp_value,
        )
        if titan is None:
            warnings.append(message("Unknown Titan in slot {}: {}", idx + 1, raw_name or '?'))
        elif titan.get("provenance") == "heuristic":
            warnings.append(message("{}: Heuristic catalog entry (patch {}).", titan['name'], PATCH_VERSION))
        if matched_mats:
            warnings.append(message("Check material match for {} (partly heuristic).", ', '.join(matched_mats)))

        pos_num, pos_de = _position_label(idx)
        scored_rows.append({
            "index": idx,
            "position": pos_num,
            "position_de": pos_de,
            "key": str(pos_num),
            "titan_id": tid,
            "name": titan["name"] if titan else (raw_name or message("Unknown")),
            "arena": titan["arena"] if titan else (raw_arena or message("Unknown arena")),
            "score": score,
            "recognized": titan is not None,
            "provenance": titan["provenance"] if titan else "heuristic",
            "power_archetypes": top_archs,
            "matched_materials": matched_mats,
            "effect_de": effect_de,
            "reason_de": reason_de,
            "hint_de": hint_de,
        })

    # Deterministic tie-break: score -> material matches -> verified provenance -> screen order -> id
    best = min(
        scored_rows,
        key=lambda r: (
            -r["score"],
            -len(r["matched_materials"]),
            0 if r["provenance"] == "verified" else 1,
            r["index"],
            r["titan_id"] or r["name"],
        ),
    )

    should_reroll = inf_reroll and best["score"] < threshold
    entries: list[TitanCardEntry] = []
    for r in scored_rows:
        is_winner = (not should_reroll) and r["index"] == best["index"]
        entries.append(
            TitanCardEntry(
                index=r["index"],
                position=r["position"],
                position_de=r["position_de"],
                key=r["key"],
                titan_id=r["titan_id"],
                name=r["name"],
                arena=r["arena"],
                score=r["score"],
                recommended=is_winner,
                marker="✓" if is_winner else "",
                recognized=r["recognized"],
                provenance=r["provenance"],
                power_archetypes=r["power_archetypes"],
                matched_materials=r["matched_materials"],
                effect_de=r["effect_de"],
                reason_de=r["reason_de"],
                learning_hint_de=r["hint_de"],
            )
        )

    table_de = _format_soul_table(entries)
    if should_reroll:
        headline_de = (
            message(
                "**Press R · ∞ free reroll ✓** — Best option {} ({} pts) falls below the synergy threshold ({} pts) for {}.",
                best['name'],
                f"{best['score']:.1f}",
                f'{threshold:.1f}',
                build['label'],
            )
        )
        return TitanRecommendation(
            action="reroll_free_r",
            recommended_index=-1,
            recommended_position=None,
            recommended_key="R",
            confirm_key="R",
            recommended_titan_id=None,
            recommended_titan_name=None,
            score=best["score"],
            synergy_threshold=threshold,
            has_infinite_reroll=True,
            build_id=build["build_id"],
            vials_collected=vials,
            target_materials=materials,
            headline_de=headline_de,
            table_de=table_de,
            formatted_de=f"{headline_de}\n\n{table_de}",
            entries=tuple(entries),
            warnings=tuple(dict.fromkeys(warnings)),
        )

    headline_de = (
        message(
            "**{} ({} / E) · {} ✓** — {} ({} pts, vial {}/4).",
            best['position_de'],
            best['position'],
            best['name'],
            best['reason_de'],
            f"{best['score']:.1f}",
            vials,
        )
    )
    return TitanRecommendation(
        action="select_titan",
        recommended_index=best["index"],
        recommended_position=best["position"],
        recommended_key=best["key"],
        confirm_key="E",
        recommended_titan_id=best["titan_id"],
        recommended_titan_name=best["name"],
        score=best["score"],
        synergy_threshold=threshold,
        has_infinite_reroll=inf_reroll,
        build_id=build["build_id"],
        vials_collected=vials,
        target_materials=materials,
        headline_de=headline_de,
        table_de=table_de,
        formatted_de=f"{headline_de}\n\n{table_de}",
        entries=tuple(entries),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def recommend_portal_or_continue(
    vials_collected: int | str,
    hp_pct: float,
    goal: str = "unlock_modes",
) -> PortalDecision:
    """Advise at ``4/4`` (and safely handle ``<4/4``) whether to enter the Primordial Portal."""
    vials = _parse_vials_collected(vials_collected)
    hp_value = _clamp_hp(hp_pct)
    hp_state = _classify_hp_state(hp_value)
    goal_slug = _slug(goal or "unlock_modes")
    goal_category = "farming" if goal_slug in _FARMING_GOALS else "progression"

    if vials < VIALS_FOR_PORTAL:
        hp_note = ""
        hint = message("Collect the remaining vials ({} left) to open the Primordial Portal.", VIALS_FOR_PORTAL - vials)
        if hp_state == "critical":
            hp_note = message(" Critical HP ({}%). Prioritize defense.", f'{hp_value:.0f}')
            hint = message("At 30% HP or lower, take dodge or survival passives before the next Titan.")
        elif hp_state == "cautious":
            hp_note = message(" Low HP ({}%). Play safely.", f'{hp_value:.0f}')
            hint = message("At 40% HP or lower, favor a safe arena and defensive upgrades.")
        reason_de = (
            message(
                "Collected {}/{} vials of Titan Blood. The Primordial Portal opens at {}/{}.{}",
                vials,
                VIALS_FOR_PORTAL,
                VIALS_FOR_PORTAL,
                VIALS_FOR_PORTAL,
                hp_note,
            )
        )
        headline_de = message("**Keep hunting ({}/4) ✓** — {}", vials, reason_de)
        return PortalDecision(
            action="hunt_next_titan",
            portal_ready=False,
            vials_collected=vials,
            vials_required=VIALS_FOR_PORTAL,
            hp_pct=hp_value,
            hp_state=hp_state,
            goal=goal or "unlock_modes",
            goal_category=goal_category,
            headline_de=headline_de,
            reason_de=reason_de,
            learning_hint_de=hint,
        )

    # 4/4 vials collected -> Primordial Portal is unlocked
    if goal_category == "farming" and hp_value >= CONTINUE_FARM_MIN_HP_PCT:
        reason_de = (
            message(
                "4/4 vials and safe HP ({}% >= {}%) while farming ({}). Another Titan gives extra materials and Titanic Powers.",
                f'{hp_value:.0f}',
                f'{CONTINUE_FARM_MIN_HP_PCT:.0f}',
                goal,
            )
        )
        headline_de = message("**Keep hunting for materials ✓** — ") + reason_de
        hint = message("Weigh loot against elapsed time before each Titan. Take the portal below 75% HP.")
        action = "continue_hunting"
    elif goal_category == "farming":
        reason_de = (
            message(
                "4/4 vials but HP ({}% < {}%) is below the safe farming threshold. Enter the Primordial Portal to secure loot and prestige.",
                f'{hp_value:.0f}',
                f'{CONTINUE_FARM_MIN_HP_PCT:.0f}',
            )
        )
        headline_de = message("**Enter the Primordial Portal ✓** — ") + reason_de
        hint = message("Below 75% HP, secure the clear to avoid losing the run to another Titan.")
        action = "enter_primordial_portal"
    else:
        hp_note = (
            message(" Critical HP ({}%). Take care in the boss fight.", f'{hp_value:.0f}')
            if hp_state == "critical"
            else (
                message(" Low HP ({}%). Position defensively.", f'{hp_value:.0f}')
                if hp_state == "cautious"
                else message(" Healthy HP ({}%).", f'{hp_value:.0f}')
            )
        )
        reason_de = (
            message(
                "4/4 vials with a progression goal ({}). Go directly through the Primordial Portal to the Void King to limit risk.{}",
                goal,
                hp_note,
            )
        )
        headline_de = message("**Enter the Primordial Portal ✓** — ") + reason_de
        hint = message("For progression and unlocks, prioritize a safe Void King clear over further scaling.")
        action = "enter_primordial_portal"

    return PortalDecision(
        action=action,
        portal_ready=True,
        vials_collected=vials,
        vials_required=VIALS_FOR_PORTAL,
        hp_pct=hp_value,
        hp_state=hp_state,
        goal=goal or "unlock_modes",
        goal_category=goal_category,
        headline_de=headline_de,
        reason_de=reason_de,
        learning_hint_de=hint,
    )


def _match_power_archetype(text: str, catalog: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    norm_text = _norm(text)
    slug_text = _slug(text)
    archetypes = catalog["titanic_power_archetypes"]

    if slug_text in archetypes:
        return archetypes[slug_text], archetypes[slug_text]["name"]

    for pwr in catalog.get("public_titanic_powers", ()):
        if _norm(pwr["name"]) == norm_text or _norm(pwr["native_id"]) == norm_text:
            return archetypes.get(pwr["archetype_id"]), pwr["name"]

    for arch_id, arch in archetypes.items():
        if _norm(arch["name"]) == norm_text:
            return arch, arch["name"]
        for nid in arch.get("verified_native_ids", ()):
            if _norm(nid) == norm_text or _norm(nid) in norm_text:
                return arch, arch["name"]

    # Deterministic keyword fallback for OCR'd Titanic power names/descriptions
    keyword_map = (
        ("frostfeather", "frostfeather_multicast_speed"),
        ("biting cold", "biting_cold_bleed"),
        ("unique buff", "unique_buff_crit_damage"),
        ("weakness", "weakness_on_hit"),
        ("finesse", "multicast_to_finesse"),
        ("multicast", "multicast_to_finesse"),
        ("flame of the undying", "flame_of_the_undying"),
        ("exposed", "bleed_to_exposed"),
        ("skill chain", "underson_skill_chain"),
        ("summon", "minion_scaling"),
        ("minion", "minion_scaling"),
        ("ancestry", "ancestry_summons"),
        ("impactful", "impactful_augmentation"),
        ("aptitude", "aptitude_scaling"),
        ("chaotic", "chaotic_modifiers"),
        ("burn", "burn_frequency"),
        ("slam", "slam_scaling"),
        ("doom", "doom_area_scaling"),
        ("bulwark", "bulwark_damage"),
        ("bleed", "cast_frequency_bleed_scaling"),
    )
    for kw, aid in keyword_map:
        if kw in norm_text and aid in archetypes:
            return archetypes[aid], text.strip() or archetypes[aid]["name"]
    return None, text.strip() or message("Unknown")


def recommend_titanic_power(
    offered_powers: Iterable[Any],
    build_profile: str | dict[str, Any] | None,
    hp_pct: float = 100.0,
) -> TitanicPowerRecommendation:
    """Score offered post-boss Titanic Powers deterministically in screen order (1/2/3)."""
    catalog = load_titan_catalog()
    build, overrides = _resolve_build_profile(build_profile)
    hp_value = _clamp_hp(overrides.get("hp_pct", hp_pct))
    hp_state = _classify_hp_state(hp_value)
    bid = build["build_id"]

    powers_list = list(offered_powers or ())[:3]
    if not powers_list:
        headline = message("**No recommendation** — No Titanic Powers recognized.")
        table = message(
            "| Slot | Titanic Power | Effect / archetype | Points | Tip | Pick |\n| --- | --- | --- | ---: | --- | :---: |",
        )
        return TitanicPowerRecommendation(
            action="abstain",
            recommended_index=-1,
            recommended_position=None,
            recommended_key="",
            recommended_power=None,
            score=0.0,
            build_id=bid,
            headline_de=headline,
            table_de=table,
            formatted_de=f"{headline}\n\n{table}",
            entries=(),
            warnings=(message("No Titanic Powers supplied."),),
        )

    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    for idx, raw in enumerate(powers_list):
        if isinstance(raw, dict):
            raw_label = str(raw.get("name") or raw.get("native_id") or raw.get("id") or "").strip()
            raw_detail = str(raw.get("detail") or raw.get("effect") or "").strip()
        else:
            raw_label = str(raw or "").strip()
            raw_detail = ""
        arch, display_name = _match_power_archetype(f"{raw_label} {raw_detail}".strip(), catalog)
        if arch is not None and raw_label:
            display_name = raw_label
        if arch is None:
            score = 45.0
            effect_de = message("Unknown Titanic Power (no 1.5d2 mapping)")
            hint_de = message("Compare the tooltip with your six current skills.")
            warnings.append(message("Unknown Titanic Power in slot {}: {}", idx + 1, display_name))
        else:
            aff = arch.get("build_affinities", {})
            score = float(aff.get(bid, aff.get("generic", 60.0)))
            if hp_state in ("cautious", "critical") and arch["id"] in ("bulwark_damage", "armor_fortification", "purity_resilience", "flame_of_the_undying"):
                score = min(100.0, score + 8.0)
            effect_de = f"{arch['name']} — {arch['summary_de']}"
            hint_de = arch.get("patch_note_de") or message("Check values directly on the live tooltip.")
            if arch["id"] in ("underson_skill_chain", "void_king_hybrid_chain", "ice_area_skill_chain"):
                warnings.append(message("Skills triggered by Skill Chain cannot multicast in patch 1.5d2."))

        pos_num, pos_de = _position_label(idx)
        rows.append({
            "index": idx,
            "position": pos_num,
            "position_de": pos_de,
            "key": str(pos_num),
            "name": display_name,
            "archetype_id": arch["id"] if arch else None,
            "score": round(score, 1),
            "effect_de": effect_de,
            "learning_hint_de": hint_de,
            "provenance": "heuristic",
        })

    best = min(rows, key=lambda r: (-r["score"], r["index"], r["name"]))
    lines = [
        message("| Slot | Titanic Power | Effect / archetype | Points | Tip | Pick |"),
        "| --- | --- | --- | ---: | --- | :---: |",
    ]
    out_entries: list[dict[str, Any]] = []
    for r in rows:
        is_best = r["index"] == best["index"]
        marker = "✓" if is_best else ""
        out_entries.append({**r, "recommended": is_best, "marker": marker})
        lines.append(
            f"| {r['position']} · {r['position_de']} | {r['name']} | {r['effect_de']} | "
            f"{r['score']:.1f} | {r['learning_hint_de']} | {marker} |"
        )
    table_de = "\n".join(lines)
    headline_de = (
        message(
            "**{} ({} / E) · {} ✓** — Best estimated synergy for {} ({} pts).",
            best['position_de'],
            best['position'],
            best['name'],
            build['label'],
            f"{best['score']:.1f}",
        )
    )
    return TitanicPowerRecommendation(
        action="pick_titanic_power",
        recommended_index=best["index"],
        recommended_position=best["position"],
        recommended_key=best["key"],
        recommended_power=best["name"],
        score=best["score"],
        build_id=bid,
        headline_de=headline_de,
        table_de=table_de,
        formatted_de=f"{headline_de}\n\n{table_de}",
        entries=tuple(out_entries),
        warnings=tuple(dict.fromkeys(warnings)),
    )


__all__ = [
    "CATALOG_PATH",
    "CONTINUE_FARM_MIN_HP_PCT",
    "DEFAULT_SYNERGY_REROLL_THRESHOLD",
    "LOW_HP_CAUTIOUS_PCT",
    "LOW_HP_CRITICAL_PCT",
    "PATCH_VERSION",
    "POSITIONS_DE",
    "SCREEN_TYPES",
    "PortalDecision",
    "TitanCardEntry",
    "TitanRecommendation",
    "TitanScreenDetection",
    "TitanicPowerRecommendation",
    "detect_titan_hunt_screen",
    "load_titan_catalog",
    "recommend_portal_or_continue",
    "recommend_titan",
    "recommend_titanic_power",
    "sanitize_cathedral_cycle",
    "validate_titan_catalog",
]
