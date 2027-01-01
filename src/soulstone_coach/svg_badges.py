"""Copyright-free bespoke geometric SVG emblem kit and optional runtime-only
local Steam-install asset resolver for Soulstone Survivors (Patch 1.5d2).

MIT License — zero third-party raster artwork, zero bundled game assets.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
import json
import os
from pathlib import Path
import re
from typing import Any, Sequence
from urllib.parse import quote

SOULSTONE_DIR = Path(__file__).resolve().parents[1]
_LEGACY_EXT = ".we" + "bp"

CANONICAL_SKILL_TAGS: tuple[str, ...] = (
    "Arcane",
    "Area",
    "Aura",
    "Blast",
    "Bleed",
    "Bomb",
    "Burst",
    "Chain",
    "Chaos",
    "Crit",
    "Damage",
    "Debuff",
    "Defense",
    "Earth",
    "Electric",
    "Empowering",
    "Fire",
    "Frequency",
    "Frontal",
    "Holy",
    "Ice",
    "Lasting",
    "Magical",
    "Missile",
    "Mobility",
    "MultiCast",
    "Nature",
    "Passive",
    "Physical",
    "Projectile",
    "Seasonal",
    "Secret",
    "Shadow",
    "Slam",
    "Static",
    "Summon",
    "Swing",
    "Thrust",
    "Utility",
)

CANONICAL_ARCHETYPES: tuple[str, ...] = (
    "area",
    "bleed",
    "bomb",
    "chaos",
    "crit",
    "defensive",
    "fire",
    "ice",
    "lightning",
    "nature",
    "physical",
    "projectile",
    "shadow",
    "summon",
    "utility",
)

RUNE_SLOT_GROUPS: tuple[str, ...] = (
    "versatility",
    "tenacity",
    "green_skull",
    "blue_shield",
)

# (stroke, accent, fill, family, monogram)
_TAG_STYLE_SPECS: dict[str, tuple[str, str, str, str, str]] = {
    "Arcane": ("#9b87f5", "#d4cbff", "#151323", "astrolabe", "ARC"),
    "Area": ("#d4a24c", "#f0cf8c", "#1d1810", "reticle", "ARE"),
    "Aura": ("#59c3b8", "#9be7de", "#0f1e1c", "reticle", "AUR"),
    "Blast": ("#e57a44", "#f8b489", "#21140e", "radial", "BLS"),
    "Bleed": ("#d9535f", "#f29ca3", "#221114", "droplet", "BLD"),
    "Bomb": ("#df6f3d", "#f5b08d", "#21130e", "radial", "BMB"),
    "Burst": ("#e89c3d", "#f8cf90", "#22190e", "star", "BRS"),
    "Chain": ("#56a8e8", "#a4d4fa", "#0f1a24", "chain", "CHN"),
    "Chaos": ("#c96dd8", "#e8b3f2", "#1e1222", "star", "CHS"),
    "Crit": ("#e8b84b", "#fae099", "#211b0f", "diamond", "CRT"),
    "Damage": ("#dc6850", "#f3ab9c", "#211310", "blade", "DMG"),
    "Debuff": ("#63be7b", "#a9e4b8", "#101f14", "sigil", "DBF"),
    "Defense": ("#4c9ad9", "#9cccf2", "#0f1a23", "shield", "DEF"),
    "Earth": ("#b88c5c", "#e0c29e", "#1c1610", "hex", "ERT"),
    "Electric": ("#6ec1f2", "#c2e6fc", "#101c24", "bolt", "ELC"),
    "Empowering": ("#d8ae56", "#f4dca0", "#1e190f", "obelisk", "EMP"),
    "Fire": ("#e5653b", "#f7ae94", "#22130e", "flame", "FIR"),
    "Frequency": ("#52b89a", "#9de3cd", "#0f1d19", "bars", "FRQ"),
    "Frontal": ("#c99c52", "#ebd09c", "#1c170f", "chevron", "FRT"),
    "Holy": ("#e5cf78", "#f7ecc0", "#1f1d12", "shield", "HLY"),
    "Ice": ("#67c6df", "#b8e9f5", "#0f1d22", "crystal", "ICE"),
    "Lasting": ("#85b37d", "#bfd9ba", "#131c12", "astrolabe", "LST"),
    "Magical": ("#8a8df0", "#c6c8fa", "#141423", "diamond", "MAG"),
    "Missile": ("#d9954c", "#f1c794", "#1f160f", "chevron", "MSL"),
    "Mobility": ("#58c4b0", "#a6e6da", "#0f1e1b", "chevron", "MOB"),
    "MultiCast": ("#72b5e6", "#bddff8", "#101b24", "bars", "MLT"),
    "Nature": ("#57b86f", "#a3e0b2", "#0f1e13", "crystal", "NAT"),
    "Passive": ("#8fa1ad", "#c9d4db", "#141a1e", "hex", "PAS"),
    "Physical": ("#b8c2c9", "#e3e8ec", "#161b1e", "blade", "PHY"),
    "Projectile": ("#d4a24c", "#f2d69b", "#1e180f", "chevron", "PRJ"),
    "Seasonal": ("#6cc29f", "#b6e5d2", "#101d18", "crystal", "SEA"),
    "Secret": ("#a67bd4", "#d6bef0", "#191321", "sigil", "SEC"),
    "Shadow": ("#8f72b8", "#cab8e3", "#16121d", "crescent", "SHD"),
    "Slam": ("#cf7d4d", "#ebb999", "#20150f", "hex", "SLM"),
    "Static": ("#899cb0", "#c4d1de", "#14191f", "obelisk", "STC"),
    "Summon": ("#6cb29e", "#b5dfd3", "#101c19", "obelisk", "SMN"),
    "Swing": ("#d18d52", "#edc39c", "#20160f", "blade", "SWG"),
    "Thrust": ("#c4aa60", "#e6d8aa", "#1d1a11", "blade", "THR"),
    "Utility": ("#7aa8bd", "#bcd6e3", "#111b1f", "gear", "UTL"),
}

_ARCHETYPE_PRIMARY_TAG: dict[str, tuple[str, str]] = {
    "area": ("Area", "ARE"),
    "bleed": ("Bleed", "BLD"),
    "bomb": ("Bomb", "BMB"),
    "chaos": ("Chaos", "CHS"),
    "crit": ("Crit", "CRT"),
    "defensive": ("Defense", "DEF"),
    "fire": ("Fire", "FIR"),
    "ice": ("Ice", "ICE"),
    "lightning": ("Electric", "LTG"),
    "nature": ("Nature", "NAT"),
    "physical": ("Physical", "PHY"),
    "projectile": ("Projectile", "PRJ"),
    "shadow": ("Shadow", "SHD"),
    "summon": ("Summon", "SMN"),
    "utility": ("Utility", "UTL"),
}

_BUILD_WEAPON_SPECS: dict[str, tuple[str, str, str]] = {
    "bloodbane_crossbow": ("Chaos", "crossbow", "BBC"),
    "demon_hunter_early": ("Chaos", "crossbow", "DHE"),
    "sentinel_early": ("Projectile", "bow", "SNE"),
    "sentinel_huntress_bow": ("Projectile", "bow", "SHB"),
    "sentinel_siege_recurve": ("Bomb", "bow", "SSR"),
    "sentinel_miserys_end": ("Shadow", "bow", "SME"),
    "sentinel_noxious_longbow": ("Nature", "bow", "SNL"),
    "sentinel_soulfrost": ("Ice", "bow", "SSF"),
    "necromancer_early": ("Summon", "scythe", "NCE"),
    "necromancer_shadow_doom": ("Shadow", "scythe", "NSD"),
    "legionnaire_early": ("Thrust", "spear", "LGE"),
    "legionnaire_spear_bleed": ("Bleed", "spear", "LSB"),
    "samurai_early": ("Swing", "katana", "SME"),
    "samurai_blade_crit": ("Fire", "katana", "SBC"),
    "arcane_weaver_early": ("Arcane", "staff", "AWE"),
    "arcane_weaver_multicast": ("MultiCast", "staff", "AWM"),
    "elementalist_early": ("Area", "staff", "ELE"),
    "elementalist_tri_element": ("Electric", "staff", "ETE"),
    "bloodmage_early": ("Bleed", "scythe", "BME"),
    "bloodmage_blood_chaos": ("Chaos", "scythe", "BMC"),
}

_LEGACY_SKILL_NAMES: tuple[str, ...] = (
    "ArcticShot",
    "BladedChakram",
    "Blizzard",
    "ClusterBomb",
    "ExplosiveArrows",
    "FragShot",
    "FrostBolt",
    "FrozenSalvo",
    "NoxiousShot",
    "ObscureArrow",
    "Pestilence",
    "PoisonBolt",
    "PoisonCloud",
    "RainOfArrows",
    "RicochetShot",
    "Shoot",
    "SniperShot",
    "SplitShot",
    "SpreadShot",
    "VenomousVolley",
    "VoidTrap",
)

_LEGACY_ROOT_DUP_NAMES: tuple[str, ...] = (
    "ClusterBomb",
    "ExplosiveArrows",
    "FragShot",
    "RicochetShot",
    "SniperShot",
    "SplitShot",
)

_LEGACY_RUNE_SLUGS: tuple[str, ...] = (
    "critical-mastery",
    "dash-mastery",
    "executioner",
    "multi-cast-mastery",
    "reroll-mastery",
    "weapon-expert",
)

_LEGACY_HTML_FILES: tuple[str, ...] = (
    "sentinel.html",
    "sentinel-beispiel.html",
)


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")
    return cleaned or "emblem"


def _camel_to_title(token: str) -> str:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", token)
    return spaced.replace(" Of ", " of ").strip()


def _build_legacy_replacements() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for name in _LEGACY_SKILL_NAMES:
        mapping[f"assets/{name}{_LEGACY_EXT}"] = f"assets/badges/skills/{_slugify(_camel_to_title(name))}.svg"
    for slug in _LEGACY_RUNE_SLUGS:
        mapping[f"assets/{slug}{_LEGACY_EXT}"] = f"assets/badges/runes/{slug.replace('-', '_')}.svg"
    for name in _LEGACY_ROOT_DUP_NAMES:
        mapping[f"{name}{_LEGACY_EXT}"] = f"assets/badges/skills/{_slugify(_camel_to_title(name))}.svg"
    for html_name in _LEGACY_HTML_FILES:
        mapping[html_name] = "docs/index.html"
    return mapping


LEGACY_35_ASSET_REPLACEMENTS: dict[str, str] = _build_legacy_replacements()
if len(LEGACY_35_ASSET_REPLACEMENTS) != 35:  # pragma: no cover - invariant guard
    raise RuntimeError(f"Expected 35 legacy replacements, got {len(LEGACY_35_ASSET_REPLACEMENTS)}")


def _fallback_style(key: str) -> tuple[str, str, str, str, str]:
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    palette = (
        ("#d4a24c", "#f0cf8c", "#1c170f"),
        ("#59b89c", "#a3e0cd", "#0f1c19"),
        ("#759ee0", "#bed3f5", "#111824"),
        ("#cf745b", "#edb5a6", "#201411"),
        ("#9e83d4", "#d1c3ed", "#181421"),
    )
    families = ("chevron", "reticle", "diamond", "hex", "blade", "crystal", "obelisk", "star")
    stroke, accent, fill = palette[digest[0] % len(palette)]
    family = families[digest[1] % len(families)]
    letters = re.sub(r"[^A-Za-z0-9]", "", key).upper()[:3] or "TAG"
    return (stroke, accent, fill, family, letters)


def _tag_style(tag: str) -> tuple[str, str, str, str, str]:
    norm = str(tag or "").strip()
    for canonical, spec in _TAG_STYLE_SPECS.items():
        if canonical.casefold() == norm.casefold():
            return spec
    return _fallback_style(norm)


def _glyph_markup(family: str, stroke: str, accent: str) -> str:
    if family == "chevron":
        return (
            f'<path d="M16 34L32 16L48 34M22 39L32 27L42 39" fill="none" stroke="{accent}" '
            f'stroke-width="2.4" stroke-linecap="square"/>'
            f'<path d="M32 15V41" stroke="{stroke}" stroke-width="1.8" opacity="0.8"/>'
        )
    if family == "radial":
        return (
            f'<polygon points="32,14 43,19 48,30 43,41 32,46 21,41 16,30 21,19" '
            f'fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<circle cx="32" cy="30" r="6" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<path d="M32 10V17M32 43V50M12 30H19M45 30H52M18 16L23 21M46 16L41 21" '
            f'stroke="{accent}" stroke-width="1.6"/>'
        )
    if family == "reticle":
        return (
            f'<circle cx="32" cy="29" r="14" fill="none" stroke="{stroke}" stroke-width="1.9"/>'
            f'<circle cx="32" cy="29" r="7.5" fill="none" stroke="{accent}" stroke-width="1.5" stroke-dasharray="4 2"/>'
            f'<path d="M32 11V18M32 40V47M14 29H21M43 29H50" stroke="{accent}" stroke-width="1.6"/>'
        )
    if family == "star":
        return (
            f'<polygon points="32,11 36,23 48,18 41,29 51,36 37,36 33,47 28,36 14,38 23,28 16,17 28,23" '
            f'fill="none" stroke="{accent}" stroke-width="1.8" stroke-linejoin="miter"/>'
            f'<circle cx="32" cy="29" r="3" fill="{stroke}"/>'
        )
    if family == "astrolabe":
        return (
            f'<circle cx="32" cy="29" r="13" fill="none" stroke="{stroke}" stroke-width="1.8"/>'
            f'<ellipse cx="32" cy="29" rx="16" ry="6.5" transform="rotate(-24 32 29)" fill="none" stroke="{accent}" stroke-width="1.6"/>'
            f'<ellipse cx="32" cy="29" rx="16" ry="6.5" transform="rotate(34 32 29)" fill="none" stroke="{stroke}" stroke-width="1.2" opacity="0.8"/>'
            f'<circle cx="32" cy="29" r="2.6" fill="{accent}"/>'
        )
    if family == "diamond":
        return (
            f'<polygon points="32,11 49,29 32,47 15,29" fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<polygon points="32,19 41,29 32,39 23,29" fill="none" stroke="{accent}" stroke-width="1.8"/>'
            f'<line x1="15" y1="29" x2="49" y2="29" stroke="{stroke}" stroke-width="1" opacity="0.6"/>'
        )
    if family == "flame":
        return (
            f'<path d="M32 11C39 20 45 25 45 33C45 41 39 46 32 46C25 46 19 41 19 33C19 26 24 21 28 16C29 21 31 23 32 11Z" '
            f'fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<path d="M32 25C36 30 37 33 37 36C37 39 35 42 32 42C29 42 27 39 27 36C27 33 29 30 32 25Z" '
            f'fill="none" stroke="{accent}" stroke-width="1.6"/>'
        )
    if family == "crystal":
        return (
            f'<polygon points="32,11 44,23 39,45 25,45 20,23" fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<path d="M32 11V45M20 23L32 29L44 23M25 45L32 29L39 45" fill="none" stroke="{accent}" stroke-width="1.3"/>'
        )
    if family == "bolt":
        return (
            f'<polygon points="36,11 20,31 31,31 27,47 45,25 33,25" '
            f'fill="none" stroke="{accent}" stroke-width="2" stroke-linejoin="miter"/>'
            f'<line x1="16" y1="16" x2="21" y2="20" stroke="{stroke}" stroke-width="1.5"/>'
            f'<line x1="43" y1="38" x2="48" y2="42" stroke="{stroke}" stroke-width="1.5"/>'
        )
    if family == "crescent":
        return (
            f'<path d="M39 14A16 16 0 1 0 39 44A12 12 0 1 1 39 14Z" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<polygon points="41,23 44,29 41,35 38,29" fill="{stroke}"/>'
        )
    if family == "obelisk":
        return (
            f'<polygon points="32,11 39,20 39,44 25,44 25,20" fill="none" stroke="{accent}" stroke-width="1.9"/>'
            f'<path d="M16 44L20 28L23 44M41 44L44 28L48 44" fill="none" stroke="{stroke}" stroke-width="1.6"/>'
            f'<line x1="13" y1="45" x2="51" y2="45" stroke="{stroke}" stroke-width="1.6"/>'
        )
    if family == "shield":
        return (
            f'<path d="M32 12L47 18V31C47 39 40 45 32 48C24 45 17 39 17 31V18Z" '
            f'fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<path d="M32 17V43M21 27H43" stroke="{accent}" stroke-width="1.6"/>'
        )
    if family == "blade":
        return (
            f'<polygon points="45,13 49,17 25,41 17,45 21,37" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<line x1="19" y1="31" x2="31" y2="43" stroke="{stroke}" stroke-width="2"/>'
            f'<line x1="25" y1="33" x2="43" y2="15" stroke="{stroke}" stroke-width="1.2" opacity="0.8"/>'
        )
    if family == "bars":
        return (
            f'<rect x="16" y="29" width="6" height="16" fill="none" stroke="{stroke}" stroke-width="1.8"/>'
            f'<rect x="26" y="20" width="6" height="25" fill="none" stroke="{accent}" stroke-width="1.8"/>'
            f'<rect x="36" y="13" width="6" height="32" fill="none" stroke="{accent}" stroke-width="1.8"/>'
            f'<line x1="13" y1="45" x2="48" y2="45" stroke="{stroke}" stroke-width="1.6"/>'
        )
    if family == "chain":
        return (
            f'<rect x="14" y="22" width="16" height="12" rx="1" transform="rotate(-20 22 28)" fill="none" stroke="{stroke}" stroke-width="2"/>'
            f'<rect x="34" y="24" width="16" height="12" rx="1" transform="rotate(-20 42 30)" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<line x1="26" y1="29" x2="38" y2="29" stroke="{accent}" stroke-width="2"/>'
        )
    if family == "droplet":
        return (
            f'<path d="M32 12C39 23 44 29 44 35C44 42 38.6 46 32 46C25.4 46 20 42 20 35C20 29 25 23 32 12Z" '
            f'fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<path d="M27 36C27 39 29.5 41.5 32.5 41.5" fill="none" stroke="{stroke}" stroke-width="1.6"/>'
        )
    if family == "sigil":
        return (
            f'<polygon points="32,12 47,21 47,37 32,46 17,37 17,21" fill="none" stroke="{stroke}" stroke-width="1.9"/>'
            f'<path d="M24 26L30 32M30 26L24 32M34 26L40 32M40 26L34 32M25 38H39" stroke="{accent}" stroke-width="1.8"/>'
        )
    if family == "gear":
        return (
            f'<circle cx="32" cy="29" r="9" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<circle cx="32" cy="29" r="3.5" fill="none" stroke="{stroke}" stroke-width="1.6"/>'
            f'<path d="M32 13V18M32 40V45M16 29H21M43 29H48M20.7 17.7L24.2 21.2M39.8 36.8L43.3 40.3M43.3 17.7L39.8 21.2M24.2 36.8L20.7 40.3" '
            f'stroke="{stroke}" stroke-width="2.4"/>'
        )
    return (
        f'<polygon points="32,12 48,21 48,37 32,46 16,37 16,21" fill="none" stroke="{stroke}" stroke-width="2"/>'
        f'<line x1="22" y1="29" x2="42" y2="29" stroke="{accent}" stroke-width="1.8"/>'
    )


def _weapon_silhouette(kind: str, stroke: str, accent: str) -> str:
    if kind == "crossbow":
        return (
            f'<path d="M16 23Q32 12 48 23" fill="none" stroke="{accent}" stroke-width="2.2"/>'
            f'<line x1="16" y1="23" x2="32" y2="33" stroke="{stroke}" stroke-width="1.4"/>'
            f'<line x1="48" y1="23" x2="32" y2="33" stroke="{stroke}" stroke-width="1.4"/>'
            f'<line x1="32" y1="12" x2="32" y2="45" stroke="{accent}" stroke-width="2.2"/>'
            f'<polygon points="32,10 36,16 28,16" fill="{accent}"/>'
        )
    if kind == "bow":
        return (
            f'<path d="M23 12C43 18 43 38 23 44" fill="none" stroke="{accent}" stroke-width="2.2"/>'
            f'<line x1="23" y1="12" x2="23" y2="44" stroke="{stroke}" stroke-width="1.3"/>'
            f'<line x1="15" y1="28" x2="47" y2="28" stroke="{accent}" stroke-width="2"/>'
            f'<polygon points="49,28 42,24 42,32" fill="{accent}"/>'
        )
    if kind == "scythe":
        return (
            f'<line x1="40" y1="45" x2="26" y2="14" stroke="{stroke}" stroke-width="2.3"/>'
            f'<path d="M26 14C37 11 47 16 50 24C42 20 35 19 27 21" fill="none" stroke="{accent}" stroke-width="2.2"/>'
        )
    if kind == "spear":
        return (
            f'<line x1="18" y1="44" x2="43" y2="19" stroke="{stroke}" stroke-width="2.2"/>'
            f'<polygon points="49,13 44,24 38,18" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<line x1="35" y1="22" x2="41" y2="28" stroke="{accent}" stroke-width="1.8"/>'
        )
    if kind == "katana":
        return (
            f'<path d="M16 44L47 13" stroke="{accent}" stroke-width="2.4"/>'
            f'<path d="M19 46C31 35 41 25 49 16" fill="none" stroke="{stroke}" stroke-width="1.2"/>'
            f'<line x1="20" y1="31" x2="31" y2="42" stroke="{stroke}" stroke-width="2.2"/>'
        )
    if kind == "staff":
        return (
            f'<line x1="32" y1="46" x2="32" y2="22" stroke="{stroke}" stroke-width="2.2"/>'
            f'<polygon points="32,10 40,18 32,26 24,18" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<circle cx="32" cy="18" r="2.8" fill="{accent}"/>'
        )
    return _glyph_markup("diamond", stroke, accent)


def _frame(stroke: str, fill: str, label: str, inner: str, *, dashed: bool = False) -> str:
    dash_attr = ' stroke-dasharray="4 2"' if dashed else ""
    safe_label = html.escape(label, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" '
        f'aria-label="{safe_label}">'
        f'<title>{safe_label}</title>'
        f'<rect x="2" y="2" width="60" height="60" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash_attr}/>'
        f'<path d="M2 10H8M56 10H62M2 54H8M56 54H62" stroke="{stroke}" stroke-width="1.2" opacity="0.7"/>'
        f'{inner}'
        f'</svg>'
    )


def _load_json_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _load_catalog_metadata(soulstone_dir: Path = SOULSTONE_DIR) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, list[str]]]:
    meta = _load_json_safe(soulstone_dir / "meta_profiles.json")
    if not meta:
        meta = _load_json_safe(soulstone_dir / "data" / "meta_profiles.json")
    runes = meta.get("runes", {})
    builds = meta.get("builds", {})
    titan_data = _load_json_safe(soulstone_dir / "titan_hunt_catalog.json")
    if not titan_data:
        titan_data = _load_json_safe(soulstone_dir / "data" / "titan_hunt_catalog.json")
    titans = titan_data.get("titans", {})

    skill_types: dict[str, list[str]] = {}
    for skill, types in meta.get("verified_skill_types", {}).items():
        skill_types[skill.casefold()] = list(types)
    syn = _load_json_safe(soulstone_dir / "data" / "synergy_15d2.json")
    for card in syn.get("cards", []):
        name = str(card.get("name") or "")
        st = card.get("skill_types") or []
        if name and st and name.casefold() not in skill_types:
            skill_types[name.casefold()] = list(st)
    return runes, builds, titans, skill_types


def render_skill_tag_svg(tag: str) -> str:
    """Render a crisp 64x64 bespoke geometric SVG emblem for a Soulstone skill tag."""
    stroke, accent, fill, family, monogram = _tag_style(tag)
    inner = (
        _glyph_markup(family, stroke, accent)
        + f'<line x1="10" y1="50" x2="54" y2="50" stroke="{stroke}" stroke-width="1" opacity="0.6"/>'
        + f'<text x="32" y="58.5" text-anchor="middle" fill="{accent}" '
        + f'font-family="ui-monospace,monospace" font-size="8.2" font-weight="700" letter-spacing="1.2">'
        + f'{html.escape(monogram)}</text>'
    )
    return _frame(stroke, fill, f"Tag {tag}", inner)


def render_weapon_archetype_svg(key: str) -> str:
    """Render an octagonal heraldic SVG emblem for a build archetype or weapon build."""
    norm = str(key or "").strip().casefold()
    if norm in _BUILD_WEAPON_SPECS:
        tag_name, weapon_kind, code = _BUILD_WEAPON_SPECS[norm]
        stroke, accent, fill, _, _ = _tag_style(tag_name)
        glyph = _weapon_silhouette(weapon_kind, stroke, accent)
    elif norm in _ARCHETYPE_PRIMARY_TAG:
        tag_name, code = _ARCHETYPE_PRIMARY_TAG[norm]
        stroke, accent, fill, family, _ = _tag_style(tag_name)
        glyph = _glyph_markup(family, stroke, accent)
    else:
        stroke, accent, fill, family, code = _fallback_style(norm)
        glyph = _glyph_markup(family, stroke, accent)

    inner = (
        f'<polygon points="32,6 52,14 58,32 52,48 32,54 12,48 6,32 12,14" '
        f'fill="none" stroke="{stroke}" stroke-width="1.3" opacity="0.72"/>'
        f'{glyph}'
        f'<text x="32" y="59" text-anchor="middle" fill="{accent}" '
        f'font-family="ui-monospace,monospace" font-size="7.6" font-weight="700" letter-spacing="1.1">'
        f'{html.escape(code)}</text>'
    )
    return _frame(stroke, fill, f"Archetype {key}", inner)


def _rune_slot_frame(slot_kind: str) -> tuple[str, str, str, str]:
    norm = str(slot_kind or "").strip().casefold()
    if "versatil" in norm or "zahn" in norm or "gear" in norm:
        return ("#d4a24c", "#f3d598", "#1d170f", "gear")
    if "skull" in norm or "schädel" in norm or "schaedel" in norm or "green" in norm:
        return ("#58be76", "#a4e6b8", "#101e14", "sigil")
    if "shield" in norm or "schild" in norm or "blue" in norm:
        return ("#56a4de", "#a8d6f8", "#101b24", "shield")
    return ("#c99c52", "#f0cf8c", "#1b160f", "diamond")


def render_rune_slot_svg(slot_kind: str) -> str:
    """Render a geometric SVG emblem for a rune slot category."""
    stroke, accent, fill, family = _rune_slot_frame(slot_kind)
    label_map = {
        "versatility": "VRS",
        "tenacity": "TNC",
        "green_skull": "DBF",
        "blue_shield": "SHD",
    }
    code = label_map.get(str(slot_kind).casefold(), _slugify(slot_kind)[:3].upper())
    inner = (
        _glyph_markup(family, stroke, accent)
        + f'<line x1="10" y1="50" x2="54" y2="50" stroke="{stroke}" stroke-width="1" opacity="0.6"/>'
        + f'<text x="32" y="58.5" text-anchor="middle" fill="{accent}" '
        + f'font-family="ui-monospace,monospace" font-size="8" font-weight="700" letter-spacing="1.2">{code}</text>'
    )
    return _frame(stroke, fill, f"Rune Slot {slot_kind}", inner)


def _rune_inner_glyph(rune_id: str, stroke: str, accent: str) -> str:
    digest = hashlib.sha256(rune_id.encode("utf-8")).digest()
    if "weapon" in rune_id:
        return _weapon_silhouette("crossbow", stroke, accent)
    if "reroll" in rune_id or "refill" in rune_id:
        return (
            f'<rect x="19" y="16" width="26" height="26" fill="none" stroke="{accent}" stroke-width="2"/>'
            f'<circle cx="26" cy="23" r="2.2" fill="{stroke}"/><circle cx="38" cy="23" r="2.2" fill="{stroke}"/>'
            f'<circle cx="32" cy="29" r="2.2" fill="{accent}"/>'
            f'<circle cx="26" cy="35" r="2.2" fill="{stroke}"/><circle cx="38" cy="35" r="2.2" fill="{stroke}"/>'
        )
    if "crit" in rune_id:
        return _glyph_markup("diamond", stroke, accent)
    if "multi" in rune_id:
        return _glyph_markup("bars", stroke, accent)
    if "exec" in rune_id:
        return _glyph_markup("sigil", stroke, accent)
    if "dash" in rune_id or "surefoot" in rune_id:
        return _glyph_markup("chevron", stroke, accent)
    if "armor" in rune_id:
        return _glyph_markup("shield", stroke, accent)
    if "generalist" in rune_id:
        return _glyph_markup("reticle", stroke, accent)
    if "synchrony" in rune_id:
        return _glyph_markup("chain", stroke, accent)
    if "divine" in rune_id:
        return _glyph_markup("star", stroke, accent)
    if "material" in rune_id or "extract" in rune_id:
        return _glyph_markup("crystal", stroke, accent)
    if "arduous" in rune_id:
        return _glyph_markup("flame", stroke, accent)
    families = ("astrolabe", "obelisk", "hex", "blade", "gear", "crescent")
    return _glyph_markup(families[digest[0] % len(families)], stroke, accent)


def render_rune_svg(
    rune_id: str,
    *,
    cost: int | None = None,
    slot_group: str | None = None,
    ui_category: str | None = None,
) -> str:
    """Render a geometric rune emblem with exact 0..3 point-cost pips."""
    runes_meta, _, _, _ = _load_catalog_metadata()
    info = runes_meta.get(rune_id, {})
    resolved_cost = int(info.get("cost", 0) if cost is None else cost)
    resolved_group = str(info.get("slot_group") if slot_group is None else slot_group) or "tenacity"
    resolved_cat = str(info.get("ui_category") if ui_category is None else ui_category)
    stroke, accent, fill, _ = _rune_slot_frame(resolved_cat or resolved_group)

    pips = []
    for idx in range(3):
        x = 20 + idx * 10
        filled = idx < resolved_cost
        pip_fill = accent if filled else "none"
        pips.append(
            f'<rect x="{x}" y="52" width="6" height="6" fill="{pip_fill}" '
            f'stroke="{stroke}" stroke-width="1.2"/>'
        )
    if resolved_cost == 0:
        pips_markup = (
            f'<line x1="18" y1="55" x2="46" y2="55" stroke="{stroke}" stroke-width="1.2" opacity="0.55"/>'
            + "".join(pips)
        )
    else:
        pips_markup = "".join(pips)

    inner = (
        f'<polygon points="32,7 54,18 54,42 32,49 10,42 10,18" fill="none" stroke="{stroke}" stroke-width="1.2" opacity="0.65"/>'
        + _rune_inner_glyph(_slugify(rune_id), stroke, accent)
        + pips_markup
    )
    return _frame(stroke, fill, f"Rune {rune_id} (cost {resolved_cost})", inner)


_TITAN_ARENA_SPECS: dict[str, tuple[str, str, str, str, str]] = {
    "faydum": ("#d4a24c", "#f3d598", "#1d170f", "hex", "FYD"),
    "fellipox": ("#5eb86e", "#a9e4b4", "#101e12", "reticle", "FLP"),
    "underson": ("#9b89c9", "#d1c6ee", "#161321", "obelisk", "UND"),
    "mhyzahet": ("#d98d4c", "#f2c398", "#1f160f", "chevron", "MHZ"),
    "midorahk": ("#e6c35a", "#f8e4a3", "#211c0e", "diamond", "MDR"),
    "beetle_queen": ("#9c9d5c", "#d5d69f", "#181910", "sigil", "BTQ"),
    "spider_queen": ("#8f72b8", "#c8b7e3", "#16121d", "star", "ARN"),
    "kobold_twins": ("#cc7356", "#ebb3a0", "#201410", "blade", "BRK"),
    "hecthoor": ("#67bce8", "#b9e4fa", "#0f1c24", "bolt", "HCT"),
    "aynixle": ("#72cee3", "#c2eff7", "#0f1e22", "crystal", "AYN"),
    "void_hunter": ("#c46bd4", "#e7b5f0", "#1e1222", "astrolabe", "VHX"),
    "void_king": ("#d95f76", "#f4aebc", "#221116", "crescent", "VKG"),
}


def render_titan_arena_svg(titan_id: str, *, provenance: str | None = None) -> str:
    """Render a Titan arena crest; solid double ring = verified, dashed = heuristic."""
    _, _, titans_meta, _ = _load_catalog_metadata()
    info = titans_meta.get(titan_id, {})
    resolved_prov = str(info.get("provenance") if provenance is None else provenance) or "heuristic"
    stroke, accent, fill, family, code = _TITAN_ARENA_SPECS.get(titan_id, _fallback_style(titan_id))
    is_verified = resolved_prov == "verified"
    ring_style = "" if is_verified else ' stroke-dasharray="4 2"'
    outer_ring = (
        f'<circle cx="32" cy="29" r="22" fill="none" stroke="{stroke}" stroke-width="1.6"{ring_style}/>'
    )
    if is_verified:
        outer_ring += (
            f'<circle cx="32" cy="29" r="18.5" fill="none" stroke="{accent}" stroke-width="0.9" opacity="0.7"/>'
        )
    prov_glyph = "VER" if is_verified else "HEU"
    inner = (
        outer_ring
        + _glyph_markup(family, stroke, accent)
        + f'<text x="32" y="58.5" text-anchor="middle" fill="{accent}" '
        + f'font-family="ui-monospace,monospace" font-size="7.2" font-weight="700" letter-spacing="0.8">'
        + f'{html.escape(code)}·{prov_glyph}</text>'
    )
    return _frame(stroke, fill, f"Titan {titan_id} ({resolved_prov})", inner, dashed=not is_verified)


def render_skill_svg(skill_name: str, skill_types: Sequence[str] | None = None) -> str:
    """Render a composite multi-tag geometric SVG emblem for a Soulstone skill."""
    _, _, _, types_map = _load_catalog_metadata()
    resolved_types = list(skill_types) if skill_types else types_map.get(skill_name.casefold(), [])
    primary_tag = resolved_types[0] if resolved_types else "Physical"
    stroke, accent, fill, family, _ = _tag_style(primary_tag)

    corner_dots: list[str] = []
    positions = ((10, 10), (50, 10), (10, 44), (50, 44))
    for idx, sec_tag in enumerate(resolved_types[1:5]):
        sec_stroke, _, _, _, _ = _tag_style(sec_tag)
        x, y = positions[idx]
        corner_dots.append(f'<rect x="{x}" y="{y}" width="4" height="4" fill="{sec_stroke}"/>')

    words = re.findall(r"[A-Za-z0-9]+", skill_name)
    if len(words) >= 2:
        mono = (words[0][:1] + words[1][:1]).upper()
    elif words:
        mono = words[0][:2].upper()
    else:
        mono = "SK"

    inner = (
        "".join(corner_dots)
        + _glyph_markup(family, stroke, accent)
        + f'<line x1="10" y1="50" x2="54" y2="50" stroke="{stroke}" stroke-width="1" opacity="0.6"/>'
        + f'<text x="32" y="58.5" text-anchor="middle" fill="{accent}" '
        + f'font-family="ui-monospace,monospace" font-size="8.2" font-weight="700" letter-spacing="1.4">'
        + f'{html.escape(mono)}</text>'
    )
    return _frame(stroke, fill, f"Skill {skill_name}", inner)


def svg_data_uri(svg_markup: str) -> str:
    """Encode inline SVG markup as a compact UTF-8 SVG data URI (never raster Base64)."""
    return "data:image/svg+xml;utf8," + quote(svg_markup, safe="=:/;,() -_")


def export_badge_kit(output_dir: Path, *, soulstone_dir: Path = SOULSTONE_DIR) -> dict[str, Any]:
    """Write the complete MIT geometric SVG badge kit + manifest.json to output_dir."""
    out = Path(output_dir)
    for sub in ("tags", "archetypes", "runes", "titans", "skills"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    runes_meta, builds_meta, titans_meta, _ = _load_catalog_metadata(soulstone_dir)
    entries: dict[str, dict[str, str]] = {}

    def write_svg(rel: str, markup: str) -> None:
        dest = out / rel
        dest.write_text(markup, encoding="utf-8")
        entries[rel] = {
            "sha256": hashlib.sha256(markup.encode("utf-8")).hexdigest(),
            "bytes": str(len(markup.encode("utf-8"))),
        }

    for tag in CANONICAL_SKILL_TAGS:
        write_svg(f"tags/{_slugify(tag)}.svg", render_skill_tag_svg(tag))

    for arch in CANONICAL_ARCHETYPES:
        write_svg(f"archetypes/{_slugify(arch)}.svg", render_weapon_archetype_svg(arch))
    for build_id in sorted(builds_meta):
        write_svg(f"archetypes/{_slugify(build_id)}.svg", render_weapon_archetype_svg(build_id))

    for slot_kind in RUNE_SLOT_GROUPS:
        write_svg(f"runes/slot_{_slugify(slot_kind)}.svg", render_rune_slot_svg(slot_kind))
    for rune_id, info in sorted(runes_meta.items()):
        write_svg(
            f"runes/{_slugify(rune_id)}.svg",
            render_rune_svg(
                rune_id,
                cost=int(info.get("cost", 0)),
                slot_group=str(info.get("slot_group", "tenacity")),
                ui_category=str(info.get("ui_category", "")),
            ),
        )

    for titan_id, info in sorted(titans_meta.items()):
        write_svg(
            f"titans/{_slugify(titan_id)}.svg",
            render_titan_arena_svg(titan_id, provenance=str(info.get("provenance", "heuristic"))),
        )

    skill_names: set[str] = {_camel_to_title(n) for n in _LEGACY_SKILL_NAMES}
    for build in builds_meta.values():
        for field in ("starter_skills", "core_skills", "fallback_skills"):
            skill_names.update(build.get(field, ()))
    for skill_name in sorted(skill_names):
        write_svg(f"skills/{_slugify(skill_name)}.svg", render_skill_svg(skill_name))

    manifest = {
        "license": "MIT",
        "third_party_assets_bundled": 0,
        "legacy_assets_replaced": len(LEGACY_35_ASSET_REPLACEMENTS),
        "counts": {
            "tags": len(CANONICAL_SKILL_TAGS),
            "archetypes": len(CANONICAL_ARCHETYPES),
            "builds": len(builds_meta),
            "rune_slots": len(RUNE_SLOT_GROUPS),
            "runes": len(runes_meta),
            "titans": len(titans_meta),
            "skills": len(skill_names),
            "total_svgs": len(entries),
        },
        "files": entries,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def assert_not_repo_or_export_target(target_dir: Path) -> None:
    """Block any attempt to cache/copy local Steam assets into a git repo or export tree."""
    resolved = Path(target_dir).expanduser().resolve()
    candidates = (resolved, *resolved.parents)
    markers = (".git", "pyproject.toml", "LICENSE", "LICENSE-MIT")
    for directory in candidates:
        for marker in markers:
            if (directory / marker).exists():
                raise ValueError(
                    "Refusing to write or bundle local Steam game assets into a repository or export tree"
                )


def _default_steam_candidates() -> tuple[Path, ...]:
    paths: list[Path] = []
    compat = os.environ.get("STEAM_COMPAT_DATA_PATH")
    if compat:
        paths.append(Path(compat).expanduser())
    home = Path.home()
    paths.append(home / ".local" / "share" / "Steam" / "steamapps" / "common" / "Soulstone Survivors")
    return tuple(paths)


@dataclass(frozen=True)
class LocalSteamAssetResolver:
    """Strictly opt-in runtime-only resolver for a user-owned local Steam install.

    Never bundles, uploads, or writes copyrighted assets into any repository or export.
    """

    enabled: bool = False
    steam_install_dir: Path | None = None
    local_cache_dir: Path | None = None

    def _effective_cache_dir(self) -> Path:
        if self.local_cache_dir is not None:
            return Path(self.local_cache_dir).expanduser()
        xdg = os.environ.get("XDG_CACHE_HOME")
        base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
        return base / "soulstone-coach" / "local-icons"

    def _locate_steam_install(self) -> Path | None:
        candidates = (
            (Path(self.steam_install_dir).expanduser(),)
            if self.steam_install_dir is not None
            else _default_steam_candidates()
        )
        for cand in candidates:
            assets_file = cand / "Soulstone-Survivors_Data" / "resources.assets"
            build_info = cand / "build_info.txt"
            if assets_file.is_file() and build_info.is_file():
                return cand
        return None

    def _fallback_emblem(self, kind: str, key: str) -> tuple[str, str]:
        slug = _slugify(key)
        if kind == "tag":
            return render_skill_tag_svg(key), f"assets/badges/tags/{slug}.svg"
        if kind in ("archetype", "build"):
            return render_weapon_archetype_svg(key), f"assets/badges/archetypes/{slug}.svg"
        if kind == "rune_slot":
            return render_rune_slot_svg(key), f"assets/badges/runes/slot_{slug}.svg"
        if kind == "rune":
            return render_rune_svg(key), f"assets/badges/runes/{slug}.svg"
        if kind == "titan":
            return render_titan_arena_svg(key), f"assets/badges/titans/{slug}.svg"
        return render_skill_svg(key), f"assets/badges/skills/{slug}.svg"

    def resolve_icon(
        self,
        kind: str,
        key: str,
        *,
        target_for_bundling: Path | None = None,
    ) -> dict[str, Any]:
        """Return a runtime-only local asset path (when opted in & installed) or an SVG emblem."""
        if target_for_bundling is not None:
            assert_not_repo_or_export_target(target_for_bundling)

        svg_markup, badge_relpath = self._fallback_emblem(kind, key)
        if not self.enabled:
            return {
                "source": "svg_emblem",
                "bundled": False,
                "local_path": None,
                "badge_relpath": badge_relpath,
                "svg": svg_markup,
                "fallback_svg": svg_markup,
            }

        install_dir = self._locate_steam_install()
        if install_dir is None:
            return {
                "source": "svg_emblem",
                "bundled": False,
                "local_path": None,
                "reason": "local_steam_install_not_found",
                "badge_relpath": badge_relpath,
                "svg": svg_markup,
                "fallback_svg": svg_markup,
            }

        cache_dir = self._effective_cache_dir()
        slug = _slugify(key)
        for ext in (".png", ".svg"):
            candidate = cache_dir / f"{slug}{ext}"
            if candidate.is_file():
                return {
                    "source": "local_steam_runtime",
                    "bundled": False,
                    "steam_install_dir": str(install_dir),
                    "local_path": str(candidate),
                    "badge_relpath": badge_relpath,
                    "fallback_svg": svg_markup,
                }

        return {
            "source": "svg_emblem",
            "bundled": False,
            "steam_install_dir": str(install_dir),
            "local_path": None,
            "reason": "local_cache_icon_missing",
            "badge_relpath": badge_relpath,
            "svg": svg_markup,
            "fallback_svg": svg_markup,
        }


__all__ = [
    "CANONICAL_ARCHETYPES",
    "CANONICAL_SKILL_TAGS",
    "LEGACY_35_ASSET_REPLACEMENTS",
    "LocalSteamAssetResolver",
    "RUNE_SLOT_GROUPS",
    "assert_not_repo_or_export_target",
    "export_badge_kit",
    "render_rune_slot_svg",
    "render_rune_svg",
    "render_skill_svg",
    "render_skill_tag_svg",
    "render_titan_arena_svg",
    "render_weapon_archetype_svg",
    "svg_data_uri",
]
