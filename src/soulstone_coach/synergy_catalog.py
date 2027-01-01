"""Deterministic 1.5d2 409-card tag, archetype, and status-synergy overlay.

Strictly separated from the 67 verified seed rules in ``data/catalog.csv``:
every card carries ``source`` in ``{"seed", "curated_15d2", "local_only"}``,
leaving ``catalog.source()`` and ``Engine``'s 72 permutation tests untouched.

Runtime lookups use pure in-RAM O(1) tables loaded from ``data/synergy_15d2.json``
with no SQLite or filesystem access on the hot path.
"""
from __future__ import annotations

from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from typing import Any

ROOT = Path(__file__).resolve().parent
SEED_CSV_PATH = ROOT / "data" / "catalog.csv"
META_PROFILES_PATH = ROOT / "meta_profiles.json"
OVERLAY_JSON_PATH = ROOT / "data" / "synergy_15d2.json"
OFFLINE_DB_PATH = ROOT / ".catalog-offline" / "patch-1.5d2.sqlite3"

VALID_SOURCES = frozenset({"seed", "curated_15d2", "local_only"})

CANONICAL_ARCHETYPES: tuple[str, ...] = (
    "projectile",
    "physical",
    "bleed",
    "crit",
    "area",
    "summon",
    "nature",
    "bomb",
    "fire",
    "ice",
    "lightning",
    "shadow",
    "chaos",
    "defensive",
    "utility",
)
CANONICAL_ARCHETYPE_SET = frozenset(CANONICAL_ARCHETYPES)

# Curated resolution of all 19 active-skill tag conflicts audited from
# catalog_import (68 total conflicts = 8 kind + 60 skill_types across 19 skills).
CONFLICT_RESOLUTIONS: dict[str, dict[str, Any]] = {
    "Avalanche": {
        "skill_types": ["Ice", "Area", "Frontal", "Physical", "Seasonal"],
        "rationale": "ssplan+ssurv (2/3) classify seasonal winter event tag as Seasonal instead of Secret; core Ice/Area/Frontal/Physical unanimous.",
    },
    "Chromatic Bolt": {
        "skill_types": [
            "Arcane", "Chaos", "Ice", "Nature", "Fire", "Electric", "Shadow",
            "Holy", "Earth", "Projectile", "Bomb", "Blast", "Missile",
            "Frontal", "Magical", "Physical",
        ],
        "rationale": "guides+ssplan (2/3) retain full multi-type kit including Bomb and Blast; ssurv omitted Bomb/Blast.",
    },
    "Combustion": {
        "skill_types": ["Fire", "Lasting", "Aura", "Magical"],
        "rationale": "Local 1.5d2 tooltip explicitly states 'Emits an aura of fire', matching guides (Aura) over older Area tag.",
    },
    "Dark Swarm": {
        "skill_types": ["Shadow", "Missile", "Frontal", "Magical"],
        "rationale": "Local 1.5d2 tooltip states 'Releases dark projectiles', confirming Missile tag alongside Shadow/Frontal/Magical.",
    },
    "Egg Shooter": {
        "skill_types": ["Projectile", "Missile", "Frontal", "Physical", "Seasonal"],
        "rationale": "guides+ssplan+ssurv (3/4) agree on Projectile/Missile/Frontal/Physical; Seasonal normalizes Secret/Seasonal; megasheet Lasting/Magical outdated.",
    },
    "Frenzied Bunnies": {
        "skill_types": ["Chaos", "Summon", "Magical", "Physical", "Seasonal"],
        "rationale": "Core Chaos/Summon/Magical/Physical unanimous; Seasonal normalizes Secret vs Seasonal.",
    },
    "Heartbreak Orbs": {
        "skill_types": ["Projectile", "Missile", "Frontal", "Physical", "Seasonal"],
        "rationale": "Core Projectile/Missile/Frontal/Physical unanimous across all 4 sources; Seasonal normalizes Secret vs Seasonal.",
    },
    "Heartrending Strike": {
        "skill_types": ["Swing", "Area", "Frontal", "Physical", "Seasonal"],
        "rationale": "Core Swing/Area/Frontal/Physical unanimous; Seasonal normalizes Secret vs Seasonal.",
    },
    "Holy Fire": {
        "skill_types": ["Holy", "Missile", "Frontal", "Burst", "Physical"],
        "rationale": "ssplan+ssurv (2/3) include Physical alongside Holy/Missile/Frontal/Burst.",
    },
    "Intimidating Shout": {
        "skill_types": ["Thrust", "Empowering", "Lasting", "Area", "Physical"],
        "rationale": "ssplan+ssurv (2/3) agree on Thrust/Empowering/Lasting/Area/Physical; guides omitted Empowering/Lasting.",
    },
    "Piercing Shout": {
        "skill_types": ["Thrust", "Empowering", "Lasting", "Area", "Physical"],
        "rationale": "ssplan+ssurv (2/3) agree on Thrust/Empowering/Lasting/Area/Physical; guides omitted Empowering/Lasting.",
    },
    "Rusted Blaster": {
        "skill_types": ["Bomb", "Area", "Burst", "Summon", "Physical"],
        "rationale": "megasheet+ssplan (2/3) include Physical alongside Bomb/Area/Burst/Summon.",
    },
    "Sea Current": {
        "skill_types": ["Ice", "Missile", "Burst", "Magical"],
        "rationale": "ssplan+ssurv (2/3) classify Sea Current as Magical wave damage rather than Physical.",
    },
    "Sugar Rush": {
        "skill_types": ["Thrust", "Empowering", "Lasting", "Physical", "Seasonal"],
        "rationale": "Core Thrust/Empowering/Lasting/Physical unanimous; Seasonal normalizes Secret vs Seasonal.",
    },
    "Summon Helper Elves": {
        "skill_types": ["Ice", "Summon", "Magical", "Physical", "Seasonal"],
        "rationale": "Core Ice/Summon/Magical/Physical unanimous; Seasonal normalizes Secret vs Seasonal.",
    },
    "Surprise Gift": {
        "skill_types": ["Bomb", "Lasting", "Static", "Physical", "Seasonal"],
        "rationale": "Core Bomb/Lasting/Static/Physical unanimous across all 4 sources; Seasonal normalizes Secret vs Seasonal.",
    },
    "Tectonic Impact": {
        "skill_types": ["Earth", "Area", "Frontal", "Physical"],
        "rationale": "Local 1.5d2 tooltip describes slamming targets with a scepter; Earth slams align with Physical (ssplan).",
    },
    "Tornado": {
        "skill_types": ["Electric", "Lasting", "Aura", "Magical"],
        "rationale": "ssplan+ssurv (2/3) classify Tornado with Aura alongside Electric/Lasting/Magical.",
    },
    "Weakening Grenade": {
        "skill_types": ["Bomb", "Area", "Burst", "Physical"],
        "rationale": "guides+ssplan+ssurv (3/4) agree on Physical over megasheet Magical.",
    },
}

# Curated tags/archetypes/status synergies for the 43 local-only 1.5d2 active
# skills that have no public skill_types evidence, grounded in local 1.5d2 tooltips.
LOCAL_ONLY_ACTIVE_CURATION: dict[str, dict[str, Any]] = {
    "Ancestry": {
        "skill_types": ["Earth", "Static", "Summon", "Area", "Physical"],
        "status_synergies": ["bolster", "dazed"],
    },
    "Ancient Curse": {
        "skill_types": ["Shadow", "Frontal", "Area", "Empowering", "Magical"],
        "status_synergies": ["doom", "weakness", "haste"],
    },
    "Arcane Comets": {
        "skill_types": ["Arcane", "Area", "Burst", "Magical"],
        "status_synergies": ["fragility", "dazed"],
    },
    "Arrow Support": {
        "skill_types": ["Projectile", "Lasting", "Area", "Physical"],
        "status_synergies": ["bleed", "aptitude"],
    },
    "Astral Safeguard": {
        "skill_types": ["Arcane", "Area", "Burst", "Empowering", "Magical"],
        "status_synergies": ["shield", "bulwark"],
    },
    "Aura of Chaos": {
        "skill_types": ["Chaos", "Lasting", "Aura", "Magical"],
        "status_synergies": ["random_debuff", "weakness"],
    },
    "Blacksmith’s Surge": {
        "skill_types": ["Fire", "Slam", "Frontal", "Empowering", "Physical"],
        "status_synergies": ["burn", "bolster", "armor"],
    },
    "Catapult Boulder": {
        "skill_types": ["Fire", "Earth", "Bomb", "Area", "Physical"],
        "status_synergies": ["burn", "dazed", "shattered"],
    },
    "Celestial Weakening": {
        "skill_types": ["Arcane", "Lasting", "Aura", "Magical"],
        "status_synergies": ["weakness", "fragility"],
    },
    "Chaotic Blessing": {
        "skill_types": ["Chaos", "Empowering", "Lasting", "Magical"],
        "status_synergies": ["haste", "prowess", "buff"],
    },
    "Chaotic Pillar": {
        "skill_types": ["Chaos", "Lasting", "Area", "Magical"],
        "status_synergies": ["random_debuff", "fragility"],
    },
    "Chaotic Vortex": {
        "skill_types": ["Chaos", "Lasting", "Area", "Magical"],
        "status_synergies": ["random_debuff", "slow"],
    },
    "Chaotic Wall": {
        "skill_types": ["Chaos", "Lasting", "Area", "Magical"],
        "status_synergies": ["random_debuff", "weakness"],
    },
    "Cursed": {
        "skill_types": ["Shadow", "Summon", "Lasting", "Magical"],
        "status_synergies": ["doom", "weakness"],
    },
    "Dash": {
        "skill_types": ["Empowering", "Physical"],
        "status_synergies": ["immunity", "haste", "mobility"],
    },
    "Death Touch": {
        "skill_types": ["Shadow", "Area", "Burst", "Magical"],
        "status_synergies": ["doom", "max_health"],
    },
    "Draconic Flame": {
        "skill_types": ["Fire", "Frontal", "Lasting", "Magical"],
        "status_synergies": ["burn", "melt"],
    },
    "Dual Impact": {
        "skill_types": ["Slam", "Frontal", "Area", "Physical"],
        "status_synergies": ["shattered", "dazed"],
    },
    "Earthen Protection": {
        "skill_types": ["Earth", "Lasting", "Aura", "Empowering", "Physical"],
        "status_synergies": ["armor", "bulwark", "shattered"],
    },
    "Electrical Discharge": {
        "skill_types": ["Electric", "Area", "Burst", "Magical"],
        "status_synergies": ["dazed", "electrified"],
    },
    "Ember Fox": {
        "skill_types": ["Fire", "Summon", "Burst", "Magical"],
        "status_synergies": ["burn", "melt"],
    },
    "Energy Pulse": {
        "skill_types": ["Arcane", "Missile", "Area", "Magical"],
        "status_synergies": ["fragility", "exposed"],
    },
    "Fiery Protection": {
        "skill_types": ["Fire", "Area", "Burst", "Empowering", "Magical"],
        "status_synergies": ["burn", "shield"],
    },
    "Fragments of Chaos": {
        "skill_types": ["Chaos", "Projectile", "Missile", "Magical"],
        "status_synergies": ["random_debuff"],
    },
    "Glacial Rays": {
        "skill_types": ["Ice", "Lasting", "Aura", "Magical"],
        "status_synergies": ["slow", "frost", "hypothermia"],
    },
    "God's Rebuke": {
        "skill_types": ["Holy", "Electric", "Slam", "Frontal", "Physical"],
        "status_synergies": ["dazed", "radiance", "smite"],
    },
    "Holy Sparks": {
        "skill_types": ["Holy", "Projectile", "Missile", "Magical"],
        "status_synergies": ["radiance", "dazed"],
    },
    "Imminent Wisdom": {
        "skill_types": ["Arcane", "Empowering", "Lasting", "Magical"],
        "status_synergies": ["crit", "haste", "prowess"],
    },
    "Impaler": {
        "skill_types": ["Thrust", "Area", "Burst", "Physical"],
        "status_synergies": ["crit", "bleed"],
    },
    "Magical Protection": {
        "skill_types": ["Arcane", "Lasting", "Aura", "Empowering", "Magical"],
        "status_synergies": ["shield", "fragility"],
    },
    "Obscure Rifts": {
        "skill_types": ["Shadow", "Area", "Burst", "Magical"],
        "status_synergies": ["doom", "weakness"],
    },
    "Oceanic Strike": {
        "skill_types": ["Ice", "Frontal", "Area", "Magical"],
        "status_synergies": ["slow", "brittle"],
    },
    "Precise Shot": {
        "skill_types": ["Projectile", "Missile", "Frontal", "Physical"],
        "status_synergies": ["crit", "bleed", "finesse"],
    },
    "Primal Instinct": {
        "skill_types": ["Nature", "Empowering", "Lasting", "Physical"],
        "status_synergies": ["prowess", "buff"],
    },
    "Prismatic Cannon": {
        "skill_types": ["Arcane", "Projectile", "Blast", "Frontal", "Magical"],
        "status_synergies": ["fragility", "dazed"],
    },
    "Retaliatory Arrow": {
        "skill_types": ["Projectile", "Missile", "Chain", "Frontal", "Physical"],
        "status_synergies": ["bleed", "crit", "aptitude"],
    },
    "Rocket Surge": {
        "skill_types": ["Bomb", "Missile", "Burst", "Physical"],
        "status_synergies": ["burn", "dazed", "haste"],
    },
    "Seeking Chaos": {
        "skill_types": ["Chaos", "Missile", "Area", "Magical"],
        "status_synergies": ["random_debuff"],
    },
    "Stomp": {
        "skill_types": ["Earth", "Slam", "Area", "Physical"],
        "status_synergies": ["dazed", "armor", "bulwark"],
    },
    "Summon Fire Elemental": {
        "skill_types": ["Fire", "Summon", "Lasting", "Magical"],
        "status_synergies": ["burn", "melt"],
    },
    "Toxic Spheres": {
        "skill_types": ["Nature", "Missile", "Area", "Magical"],
        "status_synergies": ["poison", "rot"],
    },
    "Unholy Aura": {
        "skill_types": ["Shadow", "Lasting", "Aura", "Magical"],
        "status_synergies": ["doom", "weakness"],
    },
    "Unholy Bolt": {
        "skill_types": ["Shadow", "Projectile", "Missile", "Frontal", "Magical"],
        "status_synergies": ["doom", "heal"],
    },
}

# Curated passive metadata covering all 23 seed passives + 12 local display passives
# + Deep Wounds / Laceration bleed run passives.
PASSIVE_CURATION: dict[str, dict[str, Any]] = {
    "Agile": {
        "skill_types": ["Passive", "Mobility"],
        "archetypes": ["defensive", "utility"],
        "status_synergies": ["mobility", "haste"],
        "target_scope": "global",
        "base_weight": 48.0,
    },
    "Arcane Knowledge": {
        "skill_types": ["Passive", "Utility"],
        "archetypes": ["utility"],
        "status_synergies": ["xp", "buff"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Area of Effect": {
        "skill_types": ["Passive", "Area"],
        "archetypes": ["area", "utility"],
        "status_synergies": ["area_scaling"],
        "target_scope": "skills",
        "base_weight": 56.0,
    },
    "Attack Speed": {
        "skill_types": ["Passive", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["cast_frequency"],
        "target_scope": "skills",
        "base_weight": 68.0,
    },
    "Behemoth": {
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["max_health"],
        "target_scope": "global",
        "base_weight": 34.0,
    },
    "Bloodshed": {
        "skill_types": ["Passive", "Bleed", "Physical"],
        "archetypes": ["bleed", "physical"],
        "status_synergies": ["bleed", "hemorrhage"],
        "target_scope": "global",
        "base_weight": 42.0,
    },
    "Brutal Strikes": {
        "skill_types": ["Passive", "Crit", "Physical"],
        "archetypes": ["crit", "physical"],
        "status_synergies": ["crit", "dazed", "fragility"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Cast Frequency": {
        "skill_types": ["Passive", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["cast_frequency"],
        "target_scope": "global",
        "base_weight": 76.0,
    },
    "Critical Chance": {
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit"],
        "status_synergies": ["crit", "multi_crit"],
        "target_scope": "global",
        "base_weight": 80.0,
    },
    "Critical Damage": {
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit"],
        "status_synergies": ["crit", "multi_crit"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Damage Increase": {
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["utility", "physical"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "skills",
        "base_weight": 60.0,
    },
    "Debilitating Plague": {
        "skill_types": ["Passive", "Nature", "Debuff"],
        "archetypes": ["nature", "utility"],
        "status_synergies": ["poison", "weakness", "rot"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Deep Wounds": {
        "skill_types": ["Passive", "Bleed"],
        "archetypes": ["bleed", "physical"],
        "status_synergies": ["bleed", "hemorrhage"],
        "target_scope": "global",
        "base_weight": 80.0,
    },
    "Desperation": {
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive", "utility"],
        "status_synergies": ["low_hp", "crit"],
        "target_scope": "global",
        "base_weight": 44.0,
    },
    "Expansive": {
        "skill_types": ["Passive", "Area"],
        "archetypes": ["area", "utility"],
        "status_synergies": ["area_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Expose Weaknesses": {
        "skill_types": ["Passive", "Debuff", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["fragility", "exposed", "weakness"],
        "target_scope": "global",
        "base_weight": 66.0,
    },
    "Gangrene": {
        "skill_types": ["Passive", "Nature", "Bleed"],
        "archetypes": ["nature", "bleed"],
        "status_synergies": ["poison", "bleed", "rot"],
        "target_scope": "global",
        "base_weight": 48.0,
    },
    "Guardian's Offering": {
        "skill_types": ["Passive", "Summon", "Nature"],
        "archetypes": ["summon", "nature", "utility"],
        "status_synergies": ["companion"],
        "target_scope": "global",
        "base_weight": 18.0,
        "high_frequency_nuisance": True,
    },
    "Hypothermia": {
        "skill_types": ["Passive", "Ice"],
        "archetypes": ["ice", "crit"],
        "status_synergies": ["slow", "frost", "hypothermia", "brittle"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Impending Doom": {
        "skill_types": ["Passive", "Shadow"],
        "archetypes": ["shadow"],
        "status_synergies": ["doom", "weakness"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Increased Potency": {
        "skill_types": ["Passive", "Utility"],
        "archetypes": ["utility"],
        "status_synergies": ["buff"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Indomitable": {
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["block"],
        "target_scope": "global",
        "base_weight": 30.0,
    },
    "Infused Gunpowder": {
        "skill_types": ["Passive", "Bomb"],
        "archetypes": ["bomb", "area"],
        "status_synergies": ["burn", "damage_scaling"],
        "target_scope": "skills",
        "base_weight": 58.0,
    },
    "Laceration": {
        "skill_types": ["Passive", "Bleed"],
        "archetypes": ["bleed", "physical"],
        "status_synergies": ["bleed", "hemorrhage"],
        "target_scope": "global",
        "base_weight": 68.0,
    },
    "Lethality": {
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit"],
        "status_synergies": ["crit", "multi_crit"],
        "target_scope": "global",
        "base_weight": 80.0,
    },
    "Leviathan": {
        "skill_types": ["Passive", "Mobility", "Damage"],
        "archetypes": ["physical", "defensive"],
        "status_synergies": ["damage_scaling", "slow_self"],
        "target_scope": "global",
        "base_weight": 26.0,
        "high_frequency_nuisance": True,
    },
    "Magnetic": {
        "skill_types": ["Passive", "Utility"],
        "archetypes": ["utility"],
        "status_synergies": ["xp", "pickup_area"],
        "target_scope": "global",
        "base_weight": 74.0,
    },
    "Merciless": {
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit"],
        "status_synergies": ["crit", "multi_crit"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Momentum Boost": {
        "skill_types": ["Passive", "Mobility", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["haste", "mobility", "cast_frequency"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Multi Cast": {
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility", "projectile"],
        "status_synergies": ["multicast"],
        "target_scope": "either",
        "base_weight": 79.0,
    },
    "Nature's Guardian": {
        "skill_types": ["Passive", "Summon", "Nature"],
        "archetypes": ["summon", "nature", "utility"],
        "status_synergies": ["companion"],
        "target_scope": "global",
        "base_weight": 15.0,
        "high_frequency_nuisance": True,
    },
    "Poisonous Blood": {
        "skill_types": ["Passive", "Nature"],
        "archetypes": ["nature", "bleed"],
        "status_synergies": ["poison", "bleed"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Powerful Strikes": {
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Reinforced Projectiles": {
        "skill_types": ["Passive", "Projectile"],
        "archetypes": ["projectile", "physical"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "skills",
        "base_weight": 54.0,
    },
    "Relentless": {
        "skill_types": ["Passive", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["cast_frequency"],
        "target_scope": "global",
        "base_weight": 76.0,
    },
    "Resilient": {
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["armor"],
        "target_scope": "global",
        "base_weight": 38.0,
    },
    "Skill Chain": {
        "skill_types": ["Passive", "Chain"],
        "archetypes": ["utility", "projectile", "bomb"],
        "status_synergies": ["skill_chain"],
        "target_scope": "direction",
        "base_weight": 56.0,
    },
    "Swift": {
        "skill_types": ["Passive", "Mobility"],
        "archetypes": ["defensive", "utility"],
        "status_synergies": ["mobility", "haste"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Thermal Shock": {
        "skill_types": ["Passive", "Fire", "Ice", "Electric"],
        "archetypes": ["fire", "ice", "lightning"],
        "status_synergies": ["burn", "slow", "frost", "dazed", "melt"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Unbreakable": {
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["armor", "block"],
        "target_scope": "global",
        "base_weight": 46.0,
    },
    "Vicious Strikes": {
        "skill_types": ["Passive", "Crit", "Debuff"],
        "archetypes": ["crit", "bleed"],
        "status_synergies": ["crit", "bleed", "fragility"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
}

# Curated status overrides for verified Demon Hunter / projectile skills.
# Shadow Orb and Chaos Golem intentionally remain untouched for replay parity.
ACTIVE_STATUS_OVERRIDES: dict[str, tuple[str, ...]] = {
    "Uncontrolled Arrows": ("disarray", "crit"),
    "Demonic Breath": ("disarray", "burn"),
    "Madness Shot": ("disarray", "crit"),
    "Twin Impact": ("fragility", "finesse"),
    "Weakening Shot": ("weakness", "fragility", "aptitude"),
    "Explosive Shot": ("burn", "dazed", "prowess"),
    "Spread Shot": ("dazed", "aptitude"),
    "Bladed Chakram": ("bleed", "finesse"),
}

# Curated extended 1.5d2 passives sourced from public_reference_index & clean_room_1.5d2
# (explicitly separated from the 409 recognized display union via in_recognized_409=False).
EXTRA_CURATED_PASSIVES: dict[str, dict[str, Any]] = {
    # --- Chaos & Disarray status cards ---
    "Horrific Presence": {
        "aliases": ["Horrific Presence", "Schreckliche Präsenz"],
        "skill_types": ["Passive", "Chaos", "Debuff"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Disorder": {
        "aliases": ["Disorder", "Unordnung"],
        "skill_types": ["Passive", "Chaos", "Debuff"],
        "archetypes": ["chaos", "crit"],
        "status_synergies": ["disarray", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Psychedelic Precision": {
        "aliases": ["Psychedelic Precision"],
        "skill_types": ["Passive", "Chaos", "Crit"],
        "archetypes": ["chaos", "crit"],
        "status_synergies": ["disarray", "crit"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Void Madness": {
        "aliases": ["Void Madness"],
        "skill_types": ["Passive", "Chaos", "Shadow"],
        "archetypes": ["chaos", "shadow"],
        "status_synergies": ["disarray", "doom"],
        "target_scope": "global",
        "base_weight": 66.0,
    },
    "Chaos Stabilizer": {
        "aliases": ["Chaos Stabilizer", "Chaos-Stabilisator"],
        "skill_types": ["Passive", "Chaos", "Damage"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 68.0,
    },
    "Chaotic Boost": {
        "aliases": ["Chaotic Boost"],
        "skill_types": ["Passive", "Chaos", "Damage"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "damage_scaling"],
        "target_scope": "skills",
        "base_weight": 64.0,
    },
    "Altar of Chaos": {
        "aliases": ["Altar of Chaos"],
        "skill_types": ["Passive", "Chaos", "Utility"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "random_debuff"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Web of Confusion": {
        "aliases": ["Web of Confusion"],
        "skill_types": ["Passive", "Chaos", "Crit"],
        "archetypes": ["chaos", "crit"],
        "status_synergies": ["disarray", "disoriented"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Uncontrollable Strength": {
        "aliases": ["Uncontrollable Strength"],
        "skill_types": ["Passive", "Chaos", "Damage"],
        "archetypes": ["chaos", "physical"],
        "status_synergies": ["disarray", "prowess"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Havoc": {
        "aliases": ["Havoc"],
        "skill_types": ["Passive", "Chaos", "Damage"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Calamity": {
        "aliases": ["Calamity"],
        "skill_types": ["Passive", "Chaos", "Debuff"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "random_debuff"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Ruin": {
        "aliases": ["Ruin"],
        "skill_types": ["Passive", "Chaos", "Damage"],
        "archetypes": ["chaos", "shadow"],
        "status_synergies": ["disarray", "doom"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Mind Fracture": {
        "aliases": ["Mind Fracture"],
        "skill_types": ["Passive", "Chaos", "Debuff"],
        "archetypes": ["chaos", "utility"],
        "status_synergies": ["disarray", "fragility"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    # --- Titan Hunt Finesse (Multicast) ---
    "Finesse Multiplier": {
        "aliases": ["Finesse Multiplier"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility", "projectile"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 66.0,
    },
    "Skillful": {
        "aliases": ["Skillful"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Elaborate": {
        "aliases": ["Elaborate"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Intricate": {
        "aliases": ["Intricate"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Dexterity": {
        "aliases": ["Dexterity"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Tactical": {
        "aliases": ["Tactical"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Tactical Advantage": {
        "aliases": ["Tactical Advantage"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Tinker's Elegance": {
        "aliases": ["Tinker's Elegance", "Tinker’s Elegance", "Tinkers Elegance"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Violent Elegance": {
        "aliases": ["Violent Elegance"],
        "skill_types": ["Passive", "MultiCast", "Crit"],
        "archetypes": ["utility", "crit"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Flowing Strikes": {
        "aliases": ["Flowing Strikes"],
        "skill_types": ["Passive", "MultiCast"],
        "archetypes": ["utility"],
        "status_synergies": ["finesse", "multicast"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    # --- Titan Hunt Aptitude (Crit Damage) ---
    "Aptitude Multiplier": {
        "aliases": ["Aptitude Multiplier"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 65.0,
    },
    "Aptitude of Bones": {
        "aliases": ["Aptitude of Bones"],
        "skill_types": ["Passive", "Crit", "Shadow"],
        "archetypes": ["crit", "shadow"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Natural Talent": {
        "aliases": ["Natural Talent"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Competence": {
        "aliases": ["Competence"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Expertise": {
        "aliases": ["Expertise"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Proficiency": {
        "aliases": ["Proficiency"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Combat Expertise": {
        "aliases": ["Combat Expertise"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Meticulous": {
        "aliases": ["Meticulous"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Meticulousness": {
        "aliases": ["Meticulousness"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["aptitude", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    # --- Titan Hunt Form (Crit Chance) ---
    "Form Multiplier": {
        "aliases": ["Form Multiplier"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 65.0,
    },
    "Battle Stance": {
        "aliases": ["Battle Stance"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Bold Posture": {
        "aliases": ["Bold Posture"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Training Exercise": {
        "aliases": ["Training Exercise"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Coordination": {
        "aliases": ["Coordination"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Precise": {
        "aliases": ["Precise"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["form", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    # --- Titan Hunt Prowess (Damage) ---
    "Prowess Multiplier": {
        "aliases": ["Prowess Multiplier"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Forceful": {
        "aliases": ["Forceful"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Forcefulness": {
        "aliases": ["Forcefulness"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Savagery": {
        "aliases": ["Savagery"],
        "skill_types": ["Passive", "Damage", "Crit"],
        "archetypes": ["physical", "crit"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Strength": {
        "aliases": ["Strength"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Putrid Strength": {
        "aliases": ["Putrid Strength"],
        "skill_types": ["Passive", "Damage", "Nature"],
        "archetypes": ["nature", "physical"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Frozen Strength": {
        "aliases": ["Frozen Strength"],
        "skill_types": ["Passive", "Damage", "Ice"],
        "archetypes": ["ice", "physical"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Excavator's Strength": {
        "aliases": ["Excavator's Strength", "Excavator’s Strength", "Excavators Strength"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Brutal": {
        "aliases": ["Brutal"],
        "skill_types": ["Passive", "Damage", "Crit"],
        "archetypes": ["physical", "crit"],
        "status_synergies": ["prowess", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    # --- Titan Hunt Colossal (Area) ---
    "Colossal Chaos": {
        "aliases": ["Colossal Chaos"],
        "skill_types": ["Passive", "Chaos", "Area"],
        "archetypes": ["chaos", "area"],
        "status_synergies": ["colossal", "disarray", "area_scaling"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Colossal Tendency": {
        "aliases": ["Colossal Tendency"],
        "skill_types": ["Passive", "Area"],
        "archetypes": ["area", "utility"],
        "status_synergies": ["colossal", "area_scaling"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Titanic Scale": {
        "aliases": ["Titanic Scale"],
        "skill_types": ["Passive", "Area", "Defense"],
        "archetypes": ["area", "defensive"],
        "status_synergies": ["colossal", "area_scaling"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    # --- Titan Hunt Fortitude & Defense ---
    "Kobold Fortitude": {
        "aliases": ["Kobold Fortitude", "Kobold-Standhaftigkeit"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor", "max_health"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Fortifying Damage": {
        "aliases": ["Fortifying Damage"],
        "skill_types": ["Passive", "Defense", "Damage"],
        "archetypes": ["defensive", "physical"],
        "status_synergies": ["fortitude", "armor", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Perseverance": {
        "aliases": ["Perseverance"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Willpower": {
        "aliases": ["Willpower"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Immovable": {
        "aliases": ["Immovable"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 48.0,
    },
    "Impenetrable Cuirass": {
        "aliases": ["Impenetrable Cuirass"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor", "block"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Scorpid Carapace": {
        "aliases": ["Scorpid Carapace"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Spiked Caparace": {
        "aliases": ["Spiked Caparace", "Spiked Carapace"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Ironshroom": {
        "aliases": ["Ironshroom"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "armor"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
    "Vigor": {
        "aliases": ["Vigor"],
        "skill_types": ["Passive", "Defense"],
        "archetypes": ["defensive"],
        "status_synergies": ["fortitude", "max_health"],
        "target_scope": "global",
        "base_weight": 52.0,
    },
    "Armored Assault": {
        "aliases": ["Armored Assault"],
        "skill_types": ["Passive", "Defense", "Damage"],
        "archetypes": ["defensive", "physical"],
        "status_synergies": ["fortitude", "armor", "damage_scaling"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    # --- Multi-Target & Common Run Passives ---
    "Blast Support": {
        "aliases": ["Blast Support"],
        "skill_types": ["Passive", "Blast", "Bomb"],
        "archetypes": ["bomb", "area"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "skills",
        "base_weight": 58.0,
    },
    "Frailty": {
        "aliases": ["Frailty"],
        "skill_types": ["Passive", "Debuff"],
        "archetypes": ["utility"],
        "status_synergies": ["fragility"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Fateful Strikes": {
        "aliases": ["Fateful Strikes"],
        "skill_types": ["Passive", "Shadow", "Debuff"],
        "archetypes": ["shadow"],
        "status_synergies": ["doom"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Spontaneous Combustion": {
        "aliases": ["Spontaneous Combustion"],
        "skill_types": ["Passive", "Fire", "Debuff"],
        "archetypes": ["fire"],
        "status_synergies": ["burn"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Venomous": {
        "aliases": ["Venomous"],
        "skill_types": ["Passive", "Nature", "Debuff"],
        "archetypes": ["nature"],
        "status_synergies": ["poison"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Touch of Ice": {
        "aliases": ["Touch of Ice"],
        "skill_types": ["Passive", "Ice", "Debuff"],
        "archetypes": ["ice"],
        "status_synergies": ["slow", "frost"],
        "target_scope": "global",
        "base_weight": 54.0,
    },
    "Grim Precision": {
        "aliases": ["Grim Precision"],
        "skill_types": ["Passive", "Shadow", "Crit"],
        "archetypes": ["shadow", "crit"],
        "status_synergies": ["doom", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Icy Precision": {
        "aliases": ["Icy Precision"],
        "skill_types": ["Passive", "Ice", "Crit"],
        "archetypes": ["ice", "crit"],
        "status_synergies": ["frost", "crit"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Adrenaline": {
        "aliases": ["Adrenaline"],
        "skill_types": ["Passive", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["cast_frequency", "haste"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Devastating Strike": {
        "aliases": ["Devastating Strike"],
        "skill_types": ["Passive", "Crit"],
        "archetypes": ["crit"],
        "status_synergies": ["crit"],
        "target_scope": "global",
        "base_weight": 62.0,
    },
    "Lethal Celerity": {
        "aliases": ["Lethal Celerity"],
        "skill_types": ["Passive", "Crit", "Frequency"],
        "archetypes": ["crit", "utility"],
        "status_synergies": ["crit", "cast_frequency"],
        "target_scope": "global",
        "base_weight": 64.0,
    },
    "Shredding Armor": {
        "aliases": ["Shredding Armor"],
        "skill_types": ["Passive", "Debuff"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["fragility"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "War Experience": {
        "aliases": ["War Experience"],
        "skill_types": ["Passive", "Utility"],
        "archetypes": ["utility"],
        "status_synergies": ["xp"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Damage per Target": {
        "aliases": ["Damage per Target"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Armor Penetration": {
        "aliases": ["Armor Penetration"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["physical", "utility"],
        "status_synergies": ["damage_scaling", "fragility"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    # --- Live Skullcrusher's Den Passives (SHADOW_LEARN_REPORT.md) ---
    "Increased Damage": {
        "aliases": ["Increased Damage"],
        "skill_types": ["Passive", "Damage"],
        "archetypes": ["utility", "physical"],
        "status_synergies": ["damage_scaling"],
        "target_scope": "skills",
        "base_weight": 60.0,
    },
    "Doom Incarnate": {
        "aliases": ["Doom Incarnate"],
        "skill_types": ["Passive", "Shadow", "Debuff"],
        "archetypes": ["shadow"],
        "status_synergies": ["doom"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Agony": {
        "aliases": ["Agony"],
        "skill_types": ["Passive", "Debuff", "Bleed"],
        "archetypes": ["bleed", "shadow", "utility"],
        "status_synergies": ["bleed", "poison", "burn", "doom"],
        "target_scope": "global",
        "base_weight": 60.0,
    },
    "Frequency": {
        "aliases": ["Frequency"],
        "skill_types": ["Passive", "Frequency"],
        "archetypes": ["utility"],
        "status_synergies": ["cast_frequency"],
        "target_scope": "skills",
        "base_weight": 68.0,
    },
    "Ignition Point": {
        "aliases": ["Ignition Point"],
        "skill_types": ["Passive", "Fire", "Debuff"],
        "archetypes": ["fire"],
        "status_synergies": ["burn", "melt"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Increased Quantity": {
        "aliases": ["Increased Quantity"],
        "skill_types": ["Passive", "Summon", "MultiCast"],
        "archetypes": ["summon", "projectile", "utility"],
        "status_synergies": ["multicast", "summon"],
        "target_scope": "skills",
        "base_weight": 58.0,
    },
    "Fiery Amplification": {
        "aliases": ["Fiery Amplification"],
        "skill_types": ["Passive", "Fire", "Debuff"],
        "archetypes": ["fire"],
        "status_synergies": ["burn"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    # --- Live Audit Unrecognized Passives (AUDIT_GAMEPLAY_AND_TOOL.md / public_reference_index) ---
    "Corrosive": {
        "aliases": ["Corrosive", "Ätzend"],
        "skill_types": ["Passive", "Debuff"],
        "archetypes": ["physical", "nature", "utility"],
        "status_synergies": ["melt", "fragility"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Infected Wounds": {
        "aliases": ["Infected Wounds", "Infizierte Wunden"],
        "skill_types": ["Passive", "Nature", "Bleed", "Debuff"],
        "archetypes": ["bleed", "nature"],
        "status_synergies": ["bleed", "poison"],
        "target_scope": "global",
        "base_weight": 56.0,
    },
    "Increased Duration": {
        "aliases": ["Increased Duration", "Erhöhte Dauer"],
        "skill_types": ["Passive", "Lasting", "Utility"],
        "archetypes": ["area", "utility"],
        "status_synergies": ["duration"],
        "target_scope": "skills",
        "base_weight": 54.0,
    },
    "Dismemberment": {
        "aliases": ["Dismemberment", "Zerstückelung"],
        "skill_types": ["Passive", "Bleed", "Debuff"],
        "archetypes": ["bleed", "physical"],
        "status_synergies": ["bleed", "hemorrhage"],
        "target_scope": "global",
        "base_weight": 58.0,
    },
    "Immobilize": {
        "aliases": ["Immobilize", "Immobilisieren"],
        "skill_types": ["Passive", "Debuff"],
        "archetypes": ["utility"],
        "status_synergies": ["slow", "dazed"],
        "target_scope": "global",
        "base_weight": 50.0,
    },
}

# EN/DE skill-type qualifier map for scoped multi-target passive & Skill Chain normalization.
_SCOPE_TYPE_ALIASES: dict[str, str] = {
    "chaos": "Chaos",
    "chaotic": "Chaos",
    "chaotisch": "Chaos",
    "missile": "Missile",
    "missiles": "Missile",
    "geschoss": "Missile",
    "geschosse": "Missile",
    "projectile": "Projectile",
    "projectiles": "Projectile",
    "projektil": "Projectile",
    "projektile": "Projectile",
    "blast": "Blast",
    "bomb": "Bomb",
    "bombs": "Bomb",
    "bombe": "Bomb",
    "bomben": "Bomb",
    "frontal": "Frontal",
    "area": "Area",
    "fläche": "Area",
    "flaeche": "Area",
    "shadow": "Shadow",
    "schatten": "Shadow",
    "arcane": "Arcane",
    "arkan": "Arcane",
    "fire": "Fire",
    "feuer": "Fire",
    "ice": "Ice",
    "eis": "Ice",
    "electric": "Electric",
    "elektrisch": "Electric",
    "nature": "Nature",
    "natur": "Nature",
    "thrust": "Thrust",
    "stich": "Thrust",
    "swing": "Swing",
    "schwung": "Swing",
    "slam": "Slam",
    "earth": "Earth",
    "erde": "Earth",
    "holy": "Holy",
    "heilig": "Holy",
    "summon": "Summon",
    "beschwörung": "Summon",
    "beschwoerung": "Summon",
    "lasting": "Lasting",
    "burst": "Burst",
    "chain": "Chain",
    "aura": "Aura",
    "empowering": "Empowering",
    "physical": "Physical",
    "physisch": "Physical",
    "magical": "Magical",
    "magisch": "Magical",
    "static": "Static",
}

_SCOPED_PASSIVE_BASES: tuple[tuple[str, str], ...] = (
    ("damage increase", "Damage Increase"),
    ("increased damage", "Damage Increase"),
    ("schadenserhöhung", "Damage Increase"),
    ("schadenserhoehung", "Damage Increase"),
    ("mehr schaden", "Damage Increase"),
    ("damage", "Damage Increase"),
    ("cast frequency", "Cast Frequency"),
    ("attack speed", "Attack Speed"),
    ("angriffsgeschwindigkeit", "Attack Speed"),
    ("frequency", "Attack Speed"),
    ("multi cast", "Multi Cast"),
    ("multicast", "Multi Cast"),
    ("mehrfachauslösung", "Multi Cast"),
    ("mehrfachausloesung", "Multi Cast"),
    ("area of effect", "Area of Effect"),
    ("expansive", "Area of Effect"),
    ("critical chance", "Critical Chance"),
    ("critical damage", "Critical Damage"),
)

# Titan Hunt buff & Disarray keyword fallbacks (clearly separated from catalog entries).
KEYWORD_FALLBACK_SPECS: dict[str, dict[str, Any]] = {
    "disarray": {
        "name": "Disarray",
        "aliases": ("disarray", "wirrwarr"),
        "skill_types": ("Passive", "Chaos", "Debuff"),
        "archetypes": ("chaos", "utility"),
        "status_synergies": ("disarray",),
        "base_weight": 60.0,
    },
    "finesse": {
        "name": "Finesse",
        "aliases": ("finesse", "geschick"),
        "skill_types": ("Passive", "MultiCast"),
        "archetypes": ("utility",),
        "status_synergies": ("finesse", "multicast"),
        "base_weight": 62.0,
    },
    "aptitude": {
        "name": "Aptitude",
        "aliases": ("aptitude", "begabung"),
        "skill_types": ("Passive", "Crit"),
        "archetypes": ("crit", "utility"),
        "status_synergies": ("aptitude", "crit"),
        "base_weight": 60.0,
    },
    "form": {
        "name": "Form",
        "aliases": ("form", "haltung"),
        "skill_types": ("Passive", "Crit"),
        "archetypes": ("crit", "utility"),
        "status_synergies": ("form", "crit"),
        "base_weight": 62.0,
    },
    "prowess": {
        "name": "Prowess",
        "aliases": ("prowess", "tapferkeit"),
        "skill_types": ("Passive", "Damage"),
        "archetypes": ("physical", "utility"),
        "status_synergies": ("prowess", "damage_scaling"),
        "base_weight": 58.0,
    },
    "colossal": {
        "name": "Colossal",
        "aliases": ("colossal", "kolossal"),
        "skill_types": ("Passive", "Area"),
        "archetypes": ("area", "utility"),
        "status_synergies": ("colossal", "area_scaling"),
        "base_weight": 56.0,
        "exclude_terms": ("tremor", "beben"),
    },
    "fortitude": {
        "name": "Fortitude",
        "aliases": ("fortitude", "standhaftigkeit"),
        "skill_types": ("Passive", "Defense"),
        "archetypes": ("defensive",),
        "status_synergies": ("fortitude", "armor"),
        "base_weight": 52.0,
    },
}

_RE_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_RE_CHAIN_MARKER = re.compile(r"\b(?:skill\s*chain|skillchain|skill[- ]kette)\b", re.IGNORECASE)
_RE_CHAIN_FWD = re.compile(
    r"\b([A-Za-zäöüÄÖÜß]+)\s*(?:→|->|»|›|\bto\b)\s*([A-Za-zäöüÄÖÜß]+)\b", re.IGNORECASE
)
_RE_CHAIN_REV = re.compile(
    r"\b([A-Za-zäöüÄÖÜß]+)\s*(?:←|<-|\btriggered by\b)\s*([A-Za-zäöüÄÖÜß]+)\b", re.IGNORECASE
)
_RE_SCOPED_PAREN = re.compile(
    r"^([A-Za-zäöüÄÖÜß ]+?)\s*[:(\[]\s*([A-Za-zäöüÄÖÜß]+)\s*[)\]]?$"
)
_RE_NON_ALPHA_KEEP_SPACE = re.compile(r"[^a-z0-9äöüß' -]+")
_DIGIT_TO_ALPHA = str.maketrans({"0": "o", "1": "l", "5": "s"})
_RE_WORD_WITH_EMBEDDED_DIGIT = re.compile(r"(?=[a-z0-9]*[a-z])(?=[a-z0-9]*[015])[a-z0-9]+")
_RE_OCR_LEADING_PREFIX = re.compile(r"^(?:[+\-*•·]+|\d{1,2}\s*[.,:;)\]\-]+)\s+")
_FUZZY_STRIP_CHARS = "()[]{}<>|/:;,.~\"'‘’“”„‚`´+·• "


def _damerau_levenshtein(a: str, b: str, max_dist: int = 2) -> int:
    """Fast bounded Levenshtein distance with early exit."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_dist:
        return max_dist + 1
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * lb
        row_min = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            val = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > max_dist:
            return max_dist + 1
        prev = curr
    return prev[lb]


def _normalize_ocr_query(text: str) -> str:
    """Normalize CamelCase, punctuation, OCR digit/glyph confusion, prefixes, and spacing."""
    if not text:
        return ""
    s = unicodedata.normalize("NFC", text).replace("‘", "'").replace("’", "'").replace("¥", "y").replace("ß", "ss")
    s = s.strip()
    m_pref = _RE_OCR_LEADING_PREFIX.match(s)
    if m_pref:
        rem = s[m_pref.end() :].strip()
        if len(rem) >= 5:
            s = rem
    s = s.strip(_FUZZY_STRIP_CHARS)
    # 1. Collapse double-I OCR confusion first (e.g. UncontroIIed -> Uncontrolled)
    s = re.sub(r"(?<=[a-z])II(?=[a-z])", "ll", s)
    # 2. Split CamelCase identifiers (e.g. TwinImpact -> Twin Impact, BladedChakram -> Bladed Chakram)
    s = _RE_CAMEL.sub(r"\1 \2", s)
    # 3. Collapse remaining single-I OCR confusion inside words
    s = re.sub(r"(?<=[a-z])I(?=[a-z])", "l", s)
    s = s.casefold()
    # Replace OCR-confused digits 0/1/5 inside mixed alphanumeric tokens
    s = _RE_WORD_WITH_EMBEDDED_DIGIT.sub(lambda m: m.group(0).translate(_DIGIT_TO_ALPHA), s)
    s = _RE_NON_ALPHA_KEEP_SPACE.sub(" ", s)
    return " ".join(s.split())


def _canonical_scope_type(token: str) -> str:
    return _SCOPE_TYPE_ALIASES.get(token.casefold().strip(), "")


def _parse_scoped_variant(raw_text: str) -> dict[str, str] | None:
    """Recognize EN/DE scoped passive variants and directional/single Skill Chain forms."""
    cleaned = unicodedata.normalize("NFC", raw_text).replace("’", "'").replace("ß", "ss").strip()
    if not cleaned:
        return None
    low = " ".join(cleaned.casefold().split())

    # 1. Skill Chain (directional or single-type)
    if _RE_CHAIN_MARKER.search(cleaned):
        cleaned_no_marker = _RE_CHAIN_MARKER.sub(" ", cleaned)
        rev = _RE_CHAIN_REV.search(cleaned_no_marker)
        if rev:
            dst = _canonical_scope_type(rev.group(1))
            src = _canonical_scope_type(rev.group(2))
            if src and dst:
                return {
                    "canonical_base": "Skill Chain",
                    "name": f"Skill Chain ({src} -> {dst})",
                    "scope_type": "",
                    "source_type": src,
                    "target_type": dst,
                }
        fwd = _RE_CHAIN_FWD.search(cleaned_no_marker)
        if fwd:
            src = _canonical_scope_type(fwd.group(1))
            dst = _canonical_scope_type(fwd.group(2))
            if src and dst:
                return {
                    "canonical_base": "Skill Chain",
                    "name": f"Skill Chain ({src} -> {dst})",
                    "scope_type": "",
                    "source_type": src,
                    "target_type": dst,
                }
        tokens = [t for t in re.split(r"[^a-zäöüß]+", cleaned_no_marker.casefold()) if t]
        for tok in tokens:
            sc = _canonical_scope_type(tok)
            if sc:
                return {
                    "canonical_base": "Skill Chain",
                    "name": "Skill Chain",
                    "scope_type": sc,
                    "source_type": sc,
                    "target_type": "",
                }
        return {
            "canonical_base": "Skill Chain",
            "name": "Skill Chain",
            "scope_type": "",
            "source_type": "",
            "target_type": "",
        }

    # 2. Scoped passive variants: "<Type> <Base>", "<Base> (<Type>)", "<Base>: <Type>", "<Base> - <Type>"
    normalized_delim = re.sub(r"\s*[:(\[\-–—]\s*", " : ", cleaned).rstrip(")]")
    normalized_delim = " ".join(normalized_delim.split())
    low_delim = normalized_delim.casefold()

    for base_alias, canonical_base in _SCOPED_PASSIVE_BASES:
        if low_delim.startswith(base_alias + " : "):
            rest = low_delim[len(base_alias) + 3 :].strip()
            sc = _canonical_scope_type(rest.split()[0]) if rest else ""
            if sc:
                return {
                    "canonical_base": canonical_base,
                    "name": f"{canonical_base} ({sc})",
                    "scope_type": sc,
                    "source_type": "",
                    "target_type": "",
                }
        if low.startswith(base_alias + " "):
            rest = low[len(base_alias) + 1 :].strip("()[] :-–—")
            tokens = rest.split()
            if tokens:
                # e.g. "Damage Increase for Chaos" or "Damage Increase Chaos"
                tok = tokens[-1] if len(tokens) <= 2 and tokens[0] in ("for", "on", "für", "auf") else tokens[0]
                if len(tokens) == 1 or (len(tokens) == 2 and tokens[0] in ("for", "on", "für", "auf")):
                    sc = _canonical_scope_type(tok)
                    if sc:
                        return {
                            "canonical_base": canonical_base,
                            "name": f"{canonical_base} ({sc})",
                            "scope_type": sc,
                            "source_type": "",
                            "target_type": "",
                        }
        if low.endswith(" " + base_alias):
            prefix = low[: -(len(base_alias) + 1)].strip("()[] :-–—")
            tokens = prefix.split()
            if len(tokens) == 1:
                sc = _canonical_scope_type(tokens[0])
                if sc:
                    return {
                        "canonical_base": canonical_base,
                        "name": f"{canonical_base} ({sc})",
                        "scope_type": sc,
                        "source_type": "",
                        "target_type": "",
                    }
        if low_delim.endswith(" : " + base_alias):
            prefix = low_delim[: -(len(base_alias) + 3)].strip()
            if prefix and len(prefix.split()) == 1:
                sc = _canonical_scope_type(prefix)
                if sc:
                    return {
                        "canonical_base": canonical_base,
                        "name": f"{canonical_base} ({sc})",
                        "scope_type": sc,
                        "source_type": "",
                        "target_type": "",
                    }
    return None


def _match_keyword_fallback(raw_text: str) -> dict[str, Any] | None:
    """Whole-word match for Disarray & Titan Hunt buff keywords."""
    cleaned = norm(raw_text)
    if not cleaned:
        return None
    words = set(re.findall(r"[a-zäöüß]+", cleaned))
    if not words:
        return None
    for kw_key, spec in KEYWORD_FALLBACK_SPECS.items():
        if any(ex in words for ex in spec.get("exclude_terms", ())):
            continue
        if any(alias in words for alias in spec["aliases"]):
            return {
                "keyword": kw_key,
                "name": spec["name"],
                "skill_types": spec["skill_types"],
                "archetypes": spec["archetypes"],
                "status_synergies": spec["status_synergies"],
                "base_weight": spec["base_weight"],
            }
    return None


# Curated extra active skills referenced in meta_profiles.json or live logs
# that are outside the 409 display union (e.g. different native_id / public name).
EXTRA_CURATED_ACTIVES: dict[str, dict[str, Any]] = {
    "Build Ballista": {
        "id": "curated_build_ballista",
        "aliases": ["Build Ballista", "Summon Ballista", "Balliste bauen"],
        "skill_types": ["Projectile", "Static", "Summon", "Physical"],
        "status_synergies": ["summon", "bleed"],
        "high_frequency_nuisance": True,
    },
    "Chaos Golem": {
        "id": "curated_chaos_golem",
        "aliases": ["Chaos Golem", "Summon Chaos Golem", "Chaosgolem"],
        "skill_types": ["Chaos", "Summon", "Magical", "Physical"],
        "status_synergies": ["summon", "random_debuff", "disarray", "stun"],
        "high_frequency_nuisance": True,
    },
    "Light Spear": {
        "id": "curated_light_spear",
        "aliases": ["Light Spear", "Lichtspeer"],
        "skill_types": ["Thrust", "Summon", "Physical"],
        "status_synergies": ["radiance", "bleed"],
        "high_frequency_nuisance": False,
    },
}

# High-frequency off-build nuisance cards observed in live runs or meta profiles.
GLOBAL_NUISANCE_CARDS = frozenset({
    "Infected Shot",
    "Build Ballista",
    "Bombardment",
    "Chaos Golem",
    "Chaos Totem",
    "Nature's Guardian",
    "Smoke Bomb",
})

# Explicit bleed / crit / defensive active cues for richer archetype & status tagging.
BLEED_ACTIVE_KEYWORDS = (
    "bleed", "blood", "rupture", "eviscerate", "slash", "blade", "chakram",
    "carnage", "cut", "spear", "thrust", "frag shot", "split shot",
    "explosive arrows", "cluster bomb", "flurry", "rend", "razor", "lacerat",
    "impaler", "claw", "fang", "hemorrhage", "subdue", "whirlwind",
)
CRIT_ACTIVE_KEYWORDS = (
    "sniper", "precise", "impaler", "split shot", "ricochet", "frag shot",
    "subdue", "eviscerate", "sinister", "precision", "smoke bomb", "ambush",
    "assassinate", "wisdom", "blade", "katana", "rapid", "crit", "deadly",
    "heartrend", "execution",
)
DEFENSIVE_ACTIVE_NAMES = frozenset({
    "Arcane Shield", "Ice Shield", "Lightning Shield", "Shield Wall",
    "Earthen Protection", "Magical Protection", "Fiery Protection",
    "Astral Safeguard", "Dash", "Bloodlust", "Might", "Holy Aura",
    "Healing", "Sanctuary", "Sugar Rush",
})

SKILL_TYPE_TO_ARCHETYPES: dict[str, tuple[str, ...]] = {
    "projectile": ("projectile",),
    "missile": ("projectile",),
    "physical": ("physical",),
    "thrust": ("physical",),
    "swing": ("physical",),
    "slam": ("physical", "area"),
    "earth": ("physical", "area"),
    "area": ("area",),
    "aura": ("area",),
    "burst": ("area",),
    "blast": ("bomb", "area"),
    "bomb": ("bomb", "area"),
    "summon": ("summon",),
    "static": ("summon",),
    "nature": ("nature",),
    "fire": ("fire",),
    "ice": ("ice",),
    "electric": ("lightning",),
    "shadow": ("shadow",),
    "chaos": ("shadow", "utility"),
    "arcane": ("area", "utility"),
    "holy": ("utility", "defensive"),
    "empowering": ("utility", "defensive"),
    "lasting": ("area",),
    "chain": ("area", "utility"),
    "frontal": (),
    "magical": (),
    "seasonal": ("utility",),
    "secret": ("utility",),
}

SKILL_TYPE_TO_STATUS: dict[str, tuple[str, ...]] = {
    "fire": ("burn",),
    "ice": ("slow", "frost"),
    "electric": ("dazed", "electrified"),
    "nature": ("poison",),
    "shadow": ("doom", "weakness"),
    "chaos": ("random_debuff",),
    "holy": ("radiance",),
    "arcane": ("fragility",),
    "earth": ("shattered",),
    "bomb": ("burn", "dazed"),
    "summon": ("summon",),
    "empowering": ("buff",),
    "thrust": ("bleed",),
    "swing": ("bleed",),
}


def norm(text: str) -> str:
    """Fast canonical normalizer compatible with catalog_display and progression_advisor."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", text).replace("’", "'").replace("ß", "ss")
    return " ".join(cleaned.casefold().split())


def derive_archetypes(
    name: str,
    kind: str,
    skill_types: list[str] | tuple[str, ...],
    effect_text: str = "",
    status_synergies: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """Deterministically derive canonical archetypes from skill_types, name, and effect."""
    found: list[str] = []
    seen: set[str] = set()

    def add(arch: str) -> None:
        if arch in CANONICAL_ARCHETYPE_SET and arch not in seen:
            seen.add(arch)
            found.append(arch)

    for st in skill_types:
        for arch in SKILL_TYPE_TO_ARCHETYPES.get(st.casefold(), ()):
            add(arch)

    low_name = norm(name)
    low_eff = (effect_text or "").casefold()
    combined = f"{low_name} {low_eff}"

    if any(k in combined for k in BLEED_ACTIVE_KEYWORDS):
        add("bleed")
    if any(k in combined for k in CRIT_ACTIVE_KEYWORDS):
        add("crit")
    if name in DEFENSIVE_ACTIVE_NAMES or any(
        w in combined for w in ("shield", "armor", "block", "heal", "immune", "safeguard", "protection")
    ):
        add("defensive")
    if any(w in combined for w in ("poison", "toxic", "venom", "pestilence", "plague", "acid", "rot")):
        add("nature")
    if any(w in combined for w in ("burn", "flame", "fire", "ember", "inferno", "meteor", "scorch")):
        add("fire")
    if any(w in combined for w in ("frost", "ice", "blizzard", "glacial", "arctic", "frozen", "snow")):
        add("ice")
    if any(w in combined for w in ("lightning", "electric", "thunder", "storm", "shock", "voltage")):
        add("lightning")
    if any(w in combined for w in ("shadow", "void", "doom", "curse", "unholy", "death", "dark", "obscure")):
        add("shadow")
    if any(w in combined for w in ("summon", "totem", "turret", "ballista", "golem", "skeleton", "hound")):
        add("summon")
    if any(w in combined for w in ("bomb", "grenade", "explos", "rocket", "mine", "mortar")):
        add("bomb")
    if any(w in combined for w in ("movement speed", "cast frequency", "temporarily increases", "aura", "buff")):
        add("utility")

    status_set = {s.casefold() for s in status_synergies}
    if status_set & {"bleed", "hemorrhage"}:
        add("bleed")
    if status_set & {"crit", "multi_crit", "finesse"}:
        add("crit")
    if status_set & {"shield", "armor", "block", "bulwark", "max_health", "immunity"}:
        add("defensive")

    if not found:
        add("utility" if kind == "passive" else "physical")

    return found


def derive_status_synergies(
    name: str,
    skill_types: list[str] | tuple[str, ...],
    effect_text: str = "",
    extra: list[str] | tuple[str, ...] = (),
) -> list[str]:
    """Deterministically derive status/debuff/buff synergies for a card."""
    found: list[str] = []
    seen: set[str] = set()

    def add(s: str) -> None:
        key = s.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            found.append(key)

    for s in extra:
        add(s)
    for st in skill_types:
        for syn in SKILL_TYPE_TO_STATUS.get(st.casefold(), ()):
            add(syn)

    low_name = norm(name)
    low_eff = (effect_text or "").casefold()
    combined = f"{low_name} {low_eff}"

    keyword_map = (
        (("bleed", "blood", "rupture", "eviscerate", "hemorrhage", "lacerat", "frag shot", "bladed chakram"), "bleed"),
        (("poison", "venom", "toxic", "noxious", "pestilence", "plague", "acid", "contagion", "putrefy"), "poison"),
        (("burn", "scorch", "flame", "fire", "ember", "combust", "meteor", "explosive"), "burn"),
        (("frost", "glacial", "blizzard", "arctic", "frozen", "hypothermia", "ice"), "frost"),
        (("slow", "chill", "frost", "ice", "vortex"), "slow"),
        (("daze", "lightning", "thunder", "shock", "stomp", "grenade", "cluster bomb"), "dazed"),
        (("doom", "void", "death", "unholy", "obscure", "shadow", "curse"), "doom"),
        (("weak", "void trap", "curse", "intimidat", "plague"), "weakness"),
        (("fragil", "arcane", "expose", "shatter"), "fragility"),
        (("crit", "sniper", "split shot", "ricochet", "subdue", "impaler", "smoke bomb"), "crit"),
        (("disorient", "smoke bomb", "ambush"), "disoriented"),
        (("shield", "safeguard", "protection"), "shield"),
        (("armor", "bulwark", "unbreakable", "resilient"), "armor"),
        (("block", "indomitable"), "block"),
        (("heal", "regenerat"), "heal"),
        (("movement speed", "dash", "swift", "agile", "sugar rush"), "mobility"),
        (("cast frequency", "relentless", "haste"), "cast_frequency"),
        (("multi cast", "multicast"), "multicast"),
    )
    for triggers, tag in keyword_map:
        if any(t in combined for t in triggers):
            add(tag)

    return found


def build_overlay(
    *,
    root: Path = ROOT,
    offline_db_path: Path | None = None,
) -> dict[str, Any]:
    """Deterministically build the 409-card + curated conflict overlay from offline sources."""
    import catalog
    import catalog_display
    import catalog_import

    seed_run, seed_cards = catalog.source()
    seed_by_id = {c["id"]: c for c in seed_cards}

    meta_data = json.loads((root / "meta_profiles.json").read_text(encoding="utf-8"))
    verified_meta_types: dict[str, list[str]] = meta_data.get("verified_skill_types", {})
    meta_avoid: set[str] = set()
    for b in meta_data.get("builds", {}).values():
        meta_avoid.update(b.get("avoid_skills", ()))

    # Build/verify the deterministic in-memory 1.5d2 evidence DB directly from checked-in sources
    # (or read offline_db_path when explicitly provided and present).
    close_db = True
    if offline_db_path is not None and Path(offline_db_path).is_file():
        db = sqlite3.connect(Path(offline_db_path).as_uri() + "?mode=ro", uri=True, timeout=0.5)
        catalog_import.verify(db)
    else:
        db = sqlite3.connect(":memory:")
        catalog_import.build(db, catalog_import.discover(root))

    try:
        cov = catalog_import.coverage(db)
        display = catalog_display.Display(db, catalog_display.DB)
        digest = db.execute("SELECT digest FROM manifest").fetchone()[0]

        disp_by_id: dict[str, dict[str, Any]] = {}
        disp_aliases_by_id: dict[str, set[str]] = {}
        for label, card in display.lookup.items():
            cid = card["id"]
            disp_by_id[cid] = card
            disp_aliases_by_id.setdefault(cid, set()).add(label)

        # Collect display-case aliases & effects from clean_room_1.5d2 and identity/evidence
        local_info_by_id: dict[str, dict[str, Any]] = {}
        for cid, native_id, raw_rec in db.execute(
            "SELECT id, native_id, record FROM evidence WHERE origin='clean_room_1.5d2' AND status='matched'"
        ):
            rec = json.loads(raw_rec)
            local_info_by_id.setdefault(cid, {
                "native_id": native_id,
                "name": rec.get("name", ""),
                "aliases": list(rec.get("aliases") or ()),
                "effect": rec.get("effect") or "",
            })

        public_types_by_id: dict[str, list[str]] = {}
        for cid, raw_st in db.execute(
            "SELECT id, skill_types FROM evidence WHERE status != 'conflict' AND skill_types IS NOT NULL ORDER BY origin"
        ):
            if cid not in public_types_by_id:
                parsed = json.loads(raw_st)
                if parsed:
                    public_types_by_id[cid] = list(parsed)

        # Lookup identity ids for the 19 conflict-resolved skills
        conflict_ids_by_name: dict[str, str] = {}
        for cid, name, kind in db.execute("SELECT id, name, kind FROM identity WHERE kind='active'"):
            if name in CONFLICT_RESOLUTIONS:
                conflict_ids_by_name[name] = cid

        entries: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_names_norm: set[str] = set()

        def make_aliases(name: str, extra_aliases: list[str] | set[str]) -> list[str]:
            out: list[str] = []
            seen_a: set[str] = set()
            for raw in [name, *sorted(extra_aliases, key=lambda s: (s.casefold(), s))]:
                cleaned = raw.strip()
                k = norm(cleaned)
                if cleaned and k not in seen_a:
                    seen_a.add(k)
                    out.append(cleaned)
            return out

        # 1. All 409 recognized cards = union(seed 67, display 383)
        recognized_ids = sorted(set(seed_by_id) | set(disp_by_id))
        for cid in recognized_ids:
            is_seed = cid in seed_by_id
            seed_row = seed_by_id.get(cid)
            disp_row = disp_by_id.get(cid)
            local_row = local_info_by_id.get(cid, {})

            if is_seed:
                name = seed_row["name"]
                kind = seed_row["kind"]
                source = "seed"
            else:
                name = disp_row["name"]
                kind = disp_row["kind"]
                source = "curated_15d2"

            extra_aliases: set[str] = set()
            if is_seed and seed_row.get("alias"):
                extra_aliases.add(seed_row["alias"])
            if local_row.get("aliases"):
                extra_aliases.update(local_row["aliases"])
            if kind == "passive" and disp_row and disp_row.get("native_id") in catalog_display.PASSIVE:
                _, en_p, de_p = catalog_display.PASSIVE[disp_row["native_id"]]
                extra_aliases.update((en_p, de_p))
            if name == "Nature's Guardian":
                extra_aliases.update(("Natures Guardian", "Nature s Guardian"))
            if name == "Bloodshed":
                extra_aliases.add("Blood Shed")
            for lbl in disp_aliases_by_id.get(cid, ()):
                if norm(lbl) not in {norm(a) for a in extra_aliases} and norm(lbl) != norm(name):
                    extra_aliases.add(lbl)

            effect_text = (seed_row["effect"] if is_seed else "") or local_row.get("effect", "")
            conflict_resolved = name in CONFLICT_RESOLUTIONS

            if kind == "passive":
                pcur = PASSIVE_CURATION[name]
                skill_types = list(pcur["skill_types"])
                archetypes = list(pcur["archetypes"])
                status_synergies = list(pcur["status_synergies"])
                target_scope = seed_row["target"] if is_seed else pcur["target_scope"]
                base_weight = float(seed_row["weight"]) if is_seed else float(pcur["base_weight"])
                nuisance = bool(pcur.get("high_frequency_nuisance", False) or name in GLOBAL_NUISANCE_CARDS)
            else:
                target_scope = "bar"
                base_weight = 0.0
                extra_status: list[str] = []
                if name in CONFLICT_RESOLUTIONS:
                    skill_types = list(CONFLICT_RESOLUTIONS[name]["skill_types"])
                elif name in verified_meta_types:
                    skill_types = list(verified_meta_types[name])
                elif cid in public_types_by_id:
                    skill_types = list(public_types_by_id[cid])
                elif name in LOCAL_ONLY_ACTIVE_CURATION:
                    cur = LOCAL_ONLY_ACTIVE_CURATION[name]
                    skill_types = list(cur["skill_types"])
                    extra_status = list(cur.get("status_synergies", ()))
                    if not is_seed:
                        source = "local_only"
                else:
                    # Fallback deterministic derivation (should never be hit for audited 409)
                    skill_types = ["Physical"]
                    if not is_seed:
                        source = "local_only"

                if name in ACTIVE_STATUS_OVERRIDES:
                    extra_status = [*extra_status, *ACTIVE_STATUS_OVERRIDES[name]]

                # Ensure non-seed cards without public skill_types are explicitly marked local_only
                if (not is_seed) and (cid not in public_types_by_id) and (name not in CONFLICT_RESOLUTIONS):
                    source = "local_only"

                status_synergies = derive_status_synergies(name, skill_types, effect_text, extra_status)
                archetypes = derive_archetypes(name, kind, skill_types, effect_text, status_synergies)
                nuisance = name in GLOBAL_NUISANCE_CARDS or (
                    name in meta_avoid
                    and name not in (
                        "Shoot", "Storm of Arrows", "Frost Bolt", "Blizzard",
                        "Poison Bolt", "Poison Cloud", "Thrust", "Putrid Hounds",
                        "Explosive Trap", "Shadow Spikes",
                    )
                )

            entry = {
                "id": cid,
                "name": name,
                "aliases": make_aliases(name, extra_aliases),
                "kind": kind,
                "source": source,
                "in_recognized_409": True,
                "target_scope": target_scope,
                "skill_types": skill_types,
                "archetypes": archetypes,
                "status_synergies": status_synergies,
                "base_weight": base_weight,
                "high_frequency_nuisance": nuisance,
                "conflict_resolved": conflict_resolved,
            }
            if local_row.get("native_id"):
                entry["native_id"] = local_row["native_id"]
            entries.append(entry)
            seen_ids.add(cid)
            seen_names_norm.add(norm(name))

        # 2. Remaining 18 tag-conflict active skills (outside display due to conflict block)
        for name in sorted(CONFLICT_RESOLUTIONS):
            if norm(name) in seen_names_norm:
                continue
            cid = conflict_ids_by_name.get(name) or (
                "conflict_" + re.sub(r"[^a-z0-9]+", "_", norm(name)).strip("_")
            )
            local_row = local_info_by_id.get(cid, {})
            effect_text = local_row.get("effect", "")
            skill_types = list(CONFLICT_RESOLUTIONS[name]["skill_types"])
            status_synergies = derive_status_synergies(name, skill_types, effect_text)
            archetypes = derive_archetypes(name, "active", skill_types, effect_text, status_synergies)
            entry = {
                "id": cid,
                "name": name,
                "aliases": make_aliases(name, set(local_row.get("aliases") or ())),
                "kind": "active",
                "source": "curated_15d2",
                "in_recognized_409": False,
                "target_scope": "bar",
                "skill_types": skill_types,
                "archetypes": archetypes,
                "status_synergies": status_synergies,
                "base_weight": 0.0,
                "high_frequency_nuisance": name in GLOBAL_NUISANCE_CARDS,
                "conflict_resolved": True,
            }
            if local_row.get("native_id"):
                entry["native_id"] = local_row["native_id"]
            entries.append(entry)
            seen_ids.add(cid)
            seen_names_norm.add(norm(name))

        # 3. Extra curated meta-profile active skills (Build Ballista, Chaos Golem, Light Spear)
        #    and bleed-run passives (Deep Wounds, Laceration).
        for name, cfg in sorted(EXTRA_CURATED_ACTIVES.items()):
            if norm(name) in seen_names_norm:
                continue
            skill_types = list(cfg["skill_types"])
            status_synergies = derive_status_synergies(name, skill_types, "", cfg.get("status_synergies", ()))
            archetypes = derive_archetypes(name, "active", skill_types, "", status_synergies)
            entries.append({
                "id": cfg["id"],
                "name": name,
                "aliases": make_aliases(name, set(cfg.get("aliases", ()))),
                "kind": "active",
                "source": "curated_15d2",
                "in_recognized_409": False,
                "target_scope": "bar",
                "skill_types": skill_types,
                "archetypes": archetypes,
                "status_synergies": status_synergies,
                "base_weight": 0.0,
                "high_frequency_nuisance": bool(cfg.get("high_frequency_nuisance", False)),
                "conflict_resolved": False,
            })
            seen_names_norm.add(norm(name))

        extra_passive_aliases = {
            "Guardian's Offering": ["Guardian's Offering", "Guardians Offering"],
        }
        for pname in (
            "Arcane Knowledge",
            "Deep Wounds",
            "Guardian's Offering",
            "Increased Potency",
            "Laceration",
            "Momentum Boost",
        ):
            if norm(pname) in seen_names_norm:
                continue
            pcur = PASSIVE_CURATION[pname]
            pid = re.sub(r"[^a-z0-9]+", "_", norm(pname)).strip("_")
            entries.append({
                "id": pid,
                "name": pname,
                "aliases": make_aliases(pname, set(extra_passive_aliases.get(pname, ()))),
                "kind": "passive",
                "source": "curated_15d2",
                "in_recognized_409": False,
                "target_scope": pcur["target_scope"],
                "skill_types": list(pcur["skill_types"]),
                "archetypes": list(pcur["archetypes"]),
                "status_synergies": list(pcur["status_synergies"]),
                "base_weight": float(pcur["base_weight"]),
                "high_frequency_nuisance": bool(pcur.get("high_frequency_nuisance", False)),
                "conflict_resolved": False,
            })
            seen_names_norm.add(norm(pname))

        # 4. Curated extended 1.5d2 passives (Chaos/Disarray, Titan Hunt buffs, multi-target support).
        for pname, pcfg in sorted(EXTRA_CURATED_PASSIVES.items()):
            if norm(pname) in seen_names_norm:
                continue
            pid = "ext_passive_" + re.sub(r"[^a-z0-9]+", "_", norm(pname)).strip("_")
            entries.append({
                "id": pid,
                "name": pname,
                "aliases": make_aliases(pname, set(pcfg.get("aliases", ()))),
                "kind": "passive",
                "source": "curated_15d2",
                "in_recognized_409": False,
                "target_scope": pcfg["target_scope"],
                "skill_types": list(pcfg["skill_types"]),
                "archetypes": list(pcfg["archetypes"]),
                "status_synergies": list(pcfg["status_synergies"]),
                "base_weight": float(pcfg["base_weight"]),
                "high_frequency_nuisance": bool(pcfg.get("high_frequency_nuisance", False)),
                "conflict_resolved": False,
            })
            seen_names_norm.add(norm(pname))

        entries.sort(key=lambda e: (not e["in_recognized_409"], e["kind"], e["name"].casefold(), e["id"]))

        # Compute summary stats
        rec_409 = [e for e in entries if e["in_recognized_409"]]
        by_source = {
            s: sum(1 for e in entries if e["source"] == s)
            for s in ("seed", "curated_15d2", "local_only")
        }
        rec_by_source = {
            s: sum(1 for e in rec_409 if e["source"] == s)
            for s in ("seed", "curated_15d2", "local_only")
        }

        conflict_doc = {
            name: {
                "resolved_skill_types": list(CONFLICT_RESOLUTIONS[name]["skill_types"]),
                "rationale": CONFLICT_RESOLUTIONS[name]["rationale"],
            }
            for name in sorted(CONFLICT_RESOLUTIONS)
        }

        payload = {
            "metadata": {
                "game": "Soulstone Survivors",
                "patch": seed_run["patch"],
                "schema_version": 1,
                "evidence_digest": digest,
                "canonical_archetypes": list(CANONICAL_ARCHETYPES),
                "notes": (
                    "Deterministic 1.5d2 409-card tag/archetype/status overlay. "
                    "Strictly separated from the 67 verified seed rules in data/catalog.csv."
                ),
            },
            "audit_summary": {
                "local_15d2_records": cov["proof"]["local"],
                "total_conflicts_audited": sum(cov["issues"].values()),
                "kind_conflicts_audited": cov["issues"].get("kind", 0),
                "skill_type_conflicts_audited": cov["issues"].get("skill_types", 0),
                "resolved_active_type_conflicts": len(conflict_doc),
                "seed_rules_count": sum(cov["seed"].values()),
                "recognized_409_count": len(rec_409),
                "recognized_409_by_source": rec_by_source,
                "total_cards_count": len(entries),
                "total_cards_by_source": by_source,
            },
            "conflict_resolutions": conflict_doc,
            "cards": entries,
        }
        # Deterministic content checksum for reproducibility verification
        body_hash = hashlib.sha256(
            json.dumps(payload["cards"], ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        payload["metadata"]["cards_sha256"] = body_hash
        return payload
    finally:
        if close_db:
            db.close()


def write_overlay(output_path: Path = OVERLAY_JSON_PATH, *, root: Path = ROOT) -> dict[str, Any]:
    """Generate and persist ``data/synergy_15d2.json`` deterministically."""
    payload = build_overlay(root=root)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


class SynergyCatalog:
    """Pure in-RAM O(1) lookup & tag/archetype/status synergy scorer for all 409+ cards."""

    def __init__(self, overlay_path: Path = OVERLAY_JSON_PATH) -> None:
        self.overlay_path = Path(overlay_path)
        data = json.loads(self.overlay_path.read_text(encoding="utf-8"))
        self.metadata: dict[str, Any] = data["metadata"]
        self.audit_summary: dict[str, Any] = data["audit_summary"]
        self.conflict_resolutions: dict[str, dict[str, Any]] = data["conflict_resolutions"]

        self.cards: tuple[dict[str, Any], ...] = tuple(data["cards"])
        self.by_id: dict[str, dict[str, Any]] = {}
        self.by_key: dict[str, dict[str, Any]] = {}
        self.skill_types_by_key: dict[str, tuple[str, ...]] = {}
        self.skill_types_lower_by_key: dict[str, frozenset[str]] = {}
        self.archetypes_by_key: dict[str, frozenset[str]] = {}
        self.status_by_key: dict[str, frozenset[str]] = {}
        self.recognized_409_ids: frozenset[str] = frozenset(
            c["id"] for c in self.cards if c.get("in_recognized_409")
        )
        self.seed_ids: frozenset[str] = frozenset(
            c["id"] for c in self.cards if c.get("source") == "seed"
        )

        for card in self.cards:
            # Pre-convert hot-path sets for microsecond lookups
            st_tuple = tuple(card["skill_types"])
            st_lower = frozenset(t.casefold() for t in st_tuple)
            arch_set = frozenset(card["archetypes"])
            stat_set = frozenset(card["status_synergies"])

            card["_skill_types_tuple"] = st_tuple
            card["_skill_types_lower"] = st_lower
            card["_archetypes_set"] = arch_set
            card["_status_set"] = stat_set

            cid = card["id"]
            self.by_id[cid] = card
            for label in (card["name"], cid, *card.get("aliases", ())):
                k = norm(label)
                if k and k not in self.by_key:
                    self.by_key[k] = card
            name_k = norm(card["name"])
            self.skill_types_by_key[name_k] = st_tuple
            self.skill_types_lower_by_key[name_k] = st_lower
            self.archetypes_by_key[name_k] = arch_set
            self.status_by_key[name_k] = stat_set

        # Pre-index tokenized keys by word count for bounded fuzzy OCR matching
        self._fuzzy_by_wc: dict[int, list[tuple[str, tuple[str, ...], dict[str, Any]]]] = {}
        for k, card in self.by_key.items():
            if len(k) < 6 or "_" in k or k.startswith("ext "):
                continue
            tokens = tuple(k.split())
            self._fuzzy_by_wc.setdefault(len(tokens), []).append((k, tokens, card))
        self._resolve_cache: dict[str, dict[str, Any]] = {}

    @property
    def recognized_409_count(self) -> int:
        return len(self.recognized_409_ids)

    @property
    def total_count(self) -> int:
        return len(self.cards)

    def _entry_result(
        self,
        entry: dict[str, Any],
        *,
        resolution_tier: str,
        in_catalog: bool = True,
        name_override: str = "",
        scope_type: str = "",
        source_type: str = "",
        target_type: str = "",
        matched_keyword: str = "",
    ) -> dict[str, Any]:
        return {
            "matched": True,
            "name": name_override or entry["name"],
            "canonical_base": entry["name"],
            "id": entry["id"],
            "kind": entry["kind"],
            "source": entry["source"],
            "resolution_tier": resolution_tier,
            "in_catalog": in_catalog,
            "in_recognized_409": bool(entry.get("in_recognized_409")),
            "scope_type": scope_type,
            "source_type": source_type,
            "target_type": target_type,
            "matched_keyword": matched_keyword,
            "entry": entry,
        }

    def _fuzzy_lookup(self, raw_text: str) -> dict[str, Any] | None:
        q = _normalize_ocr_query(raw_text)
        if len(q) < 4:
            return None
        # Direct hit after CamelCase / prefix / OCR glyph normalization
        direct = self.by_key.get(q)
        if direct is not None:
            return direct
        # Tesseract "tn" -> "m" ligature confusion (e.g. "Dootn Incarnate'" -> "doom incarnate")
        if "tn" in q:
            hit_tn = self.by_key.get(q.replace("tn", "m"))
            if hit_tn is not None:
                return hit_tn
        q_tokens = tuple(q.split())
        # Leading/trailing 1-char OCR card-border noise tokens (e.g. "lFateful Strikes", "iF Agony", "lAgile | |", "Multi Cast a")
        if len(q_tokens) >= 2:
            lo = 0
            hi = len(q_tokens)
            while lo < hi and len(q_tokens[lo]) == 1:
                lo += 1
            while hi > lo and len(q_tokens[hi - 1]) == 1:
                hi -= 1
            if (lo > 0 or hi < len(q_tokens)) and lo < hi:
                trimmed = " ".join(q_tokens[lo:hi])
                if len(trimmed) >= 5:
                    hit_trim = self.by_key.get(trimmed)
                    if hit_trim is not None:
                        return hit_trim
        # Spurious OCR intra-word space splits (e.g. "Ago ny" -> "agony") — exact match only
        if len(q_tokens) >= 2:
            joined_all = "".join(q_tokens)
            hit_all = self.by_key.get(joined_all)
            if hit_all is not None:
                return hit_all
            for i in range(len(q_tokens) - 1):
                merged = " ".join(
                    (*q_tokens[:i], q_tokens[i] + q_tokens[i + 1], *q_tokens[i + 2 :])
                )
                hit_pair = self.by_key.get(merged)
                if hit_pair is not None:
                    return hit_pair
            if len(q_tokens) == 4:
                dual_merged = " ".join((q_tokens[0] + q_tokens[1], q_tokens[2] + q_tokens[3]))
                hit_dual = self.by_key.get(dual_merged)
                if hit_dual is not None:
                    return hit_dual
        if len(q) < 6:
            return None
        candidates = self._fuzzy_by_wc.get(len(q_tokens))
        if not candidates:
            return None
        max_total = 1 if len(q) <= 10 else 2
        best_dist = max_total + 1
        best_ids: set[str] = set()
        best_card: dict[str, Any] | None = None
        for ck, c_tokens, card in candidates:
            if abs(len(ck) - len(q)) > max_total:
                continue
            total_dist = 0
            ok = True
            for qt, ct in zip(q_tokens, c_tokens):
                tok_limit = 1 if (len(qt) >= 4 or len(ct) >= 4 or len(q_tokens) >= 3) else 0
                d = _damerau_levenshtein(qt, ct, max_dist=tok_limit)
                if d > tok_limit:
                    ok = False
                    break
                total_dist += d
                if total_dist > best_dist:
                    ok = False
                    break
            if not ok or total_dist > max_total:
                continue
            if total_dist < best_dist:
                best_dist = total_dist
                best_ids = {card["id"]}
                best_card = card
            elif total_dist == best_dist:
                best_ids.add(card["id"])
        if best_card is not None and len(best_ids) == 1:
            return best_card
        return None

    def normalize_title(self, raw_text: str) -> dict[str, Any]:
        """Layered title normalizer separating verified 409 cards from aliases & keywords."""
        if not raw_text:
            return {
                "matched": False,
                "name": "",
                "canonical_base": "",
                "id": "",
                "kind": "unknown",
                "source": "unknown",
                "resolution_tier": "unknown",
                "in_catalog": False,
                "in_recognized_409": False,
                "scope_type": "",
                "source_type": "",
                "target_type": "",
                "matched_keyword": "",
                "entry": None,
            }

        # Tier 1/2: Fast O(1) exact ID, normalized key, or punctuation-stripped lookup
        entry = self.by_id.get(raw_text)
        if entry is None:
            k = norm(raw_text)
            entry = self.by_key.get(k)
            if entry is None:
                stripped = norm(raw_text.strip(_FUZZY_STRIP_CHARS))
                if stripped:
                    entry = self.by_key.get(stripped)
        if entry is not None:
            tier = "verified_409" if entry.get("in_recognized_409") else "curated_extended"
            return self._entry_result(entry, resolution_tier=tier, in_catalog=True)

        cached = self._resolve_cache.get(raw_text)
        if cached is not None:
            return cached

        # Tier 3: Scoped multi-target variants & directional/single Skill Chain
        scoped = _parse_scoped_variant(raw_text)
        if scoped is not None:
            base_entry = self.by_key.get(norm(scoped["canonical_base"]))
            cid = base_entry["id"] if base_entry is not None else norm(scoped["canonical_base"]).replace(" ", "_")
            res = {
                "matched": True,
                "name": scoped["name"],
                "canonical_base": scoped["canonical_base"],
                "id": cid,
                "kind": "passive",
                "source": "scoped_alias",
                "resolution_tier": "scoped_variant",
                "in_catalog": False,
                "in_recognized_409": False,
                "scope_type": scoped["scope_type"],
                "source_type": scoped["source_type"],
                "target_type": scoped["target_type"],
                "matched_keyword": "",
                "entry": base_entry,
            }
        else:
            # Tier 4: Bounded CamelCase / OCR-typo fuzzy match (unique best ID only)
            fuzzy_entry = self._fuzzy_lookup(raw_text)
            if fuzzy_entry is not None:
                res = self._entry_result(fuzzy_entry, resolution_tier="fuzzy_ocr", in_catalog=True)
            else:
                # Tier 5: Disarray & Titan Hunt buff keyword fallback
                kw = _match_keyword_fallback(raw_text)
                if kw is not None:
                    kw_id = f"kw_{kw['keyword']}"
                    synth = {
                        "id": kw_id,
                        "name": kw["name"],
                        "aliases": [kw["name"]],
                        "kind": "passive",
                        "source": "keyword_alias",
                        "in_recognized_409": False,
                        "target_scope": "global",
                        "skill_types": list(kw["skill_types"]),
                        "archetypes": list(kw["archetypes"]),
                        "status_synergies": list(kw["status_synergies"]),
                        "base_weight": float(kw["base_weight"]),
                        "high_frequency_nuisance": False,
                        "conflict_resolved": False,
                        "_skill_types_tuple": tuple(kw["skill_types"]),
                        "_skill_types_lower": frozenset(t.casefold() for t in kw["skill_types"]),
                        "_archetypes_set": frozenset(kw["archetypes"]),
                        "_status_set": frozenset(kw["status_synergies"]),
                    }
                    res = {
                        "matched": True,
                        "name": raw_text.strip(),
                        "canonical_base": kw["name"],
                        "id": kw_id,
                        "kind": "passive",
                        "source": "keyword_alias",
                        "resolution_tier": "keyword_fallback",
                        "in_catalog": False,
                        "in_recognized_409": False,
                        "scope_type": "",
                        "source_type": "",
                        "target_type": "",
                        "matched_keyword": kw["keyword"],
                        "entry": synth,
                    }
                else:
                    res = {
                        "matched": False,
                        "name": raw_text.strip(),
                        "canonical_base": "",
                        "id": "",
                        "kind": "unknown",
                        "source": "unknown",
                        "resolution_tier": "unknown",
                        "in_catalog": False,
                        "in_recognized_409": False,
                        "scope_type": "",
                        "source_type": "",
                        "target_type": "",
                        "matched_keyword": "",
                        "entry": None,
                    }

        if len(self._resolve_cache) < 512:
            self._resolve_cache[raw_text] = res
        return res

    def resolve(self, name_or_id: str) -> dict[str, Any] | None:
        if not name_or_id:
            return None
        entry = self.by_id.get(name_or_id)
        if entry is not None:
            return entry
        hit = self.by_key.get(norm(name_or_id))
        if hit is not None:
            return hit
        stripped = norm(name_or_id.strip(_FUZZY_STRIP_CHARS))
        if stripped:
            hit = self.by_key.get(stripped)
            if hit is not None:
                return hit
        info = self.normalize_title(name_or_id)
        return info["entry"] if info["matched"] and info["entry"] is not None else None

    def get_skill_types(self, name_or_id: str) -> tuple[str, ...]:
        entry = self.resolve(name_or_id)
        return entry["_skill_types_tuple"] if entry is not None else ()

    def get_archetypes(self, name_or_id: str) -> frozenset[str]:
        entry = self.resolve(name_or_id)
        return entry["_archetypes_set"] if entry is not None else frozenset()

    def get_status_synergies(self, name_or_id: str) -> frozenset[str]:
        entry = self.resolve(name_or_id)
        return entry["_status_set"] if entry is not None else frozenset()

    def is_nuisance(self, name_or_id: str) -> bool:
        entry = self.resolve(name_or_id)
        return bool(entry["high_frequency_nuisance"]) if entry is not None else False

    def compute_bar_tags(self, owned_skills: tuple[str, ...] | list[str]) -> frozenset[str]:
        if not owned_skills:
            return frozenset()
        bar_tags: set[str] = set()
        for owned in owned_skills:
            oe = self.resolve(owned)
            if oe is not None:
                bar_tags.update(oe["_skill_types_lower"])
        bar_tags.difference_update(("physical", "magical", "frontal"))
        return frozenset(bar_tags)

    def score_card_synergy(
        self,
        name_or_id: str,
        *,
        build_skill_types: frozenset[str],
        build_archetypes: frozenset[str] = frozenset(),
        build_statuses: frozenset[str] = frozenset(),
        owned_skills: tuple[str, ...] | list[str] = (),
        owned_tags: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Fast O(1) synergy metrics between a candidate card and the active build."""
        entry = self.resolve(name_or_id)
        if entry is None:
            return {
                "resolved": False,
                "source": "unknown",
                "tag_overlap": (),
                "archetype_overlap": (),
                "status_overlap": (),
                "bar_tag_overlap": 0,
                "synergy_score": 0.0,
            }

        c_types = entry["_skill_types_lower"]
        c_arch = entry["_archetypes_set"]
        c_stat = entry["_status_set"]

        raw_tag = c_types & build_skill_types
        tag_overlap = tuple(sorted(raw_tag)) if raw_tag else ()
        raw_arch = (c_arch & build_archetypes) if build_archetypes else ()
        arch_overlap = tuple(sorted(raw_arch)) if raw_arch else ()
        raw_stat = (c_stat & build_statuses) if build_statuses else ()
        stat_overlap = tuple(sorted(raw_stat)) if raw_stat else ()

        if owned_tags is not None:
            bar_overlap = len(c_types & owned_tags) if owned_tags else 0
        elif owned_skills:
            bar_overlap = len(c_types & self.compute_bar_tags(owned_skills))
        else:
            bar_overlap = 0

        # Deterministic bounded synergy score [0..40]
        score = (
            len(tag_overlap) * 11.0
            + len(arch_overlap) * 7.5
            + len(stat_overlap) * 4.5
            + min(3, bar_overlap) * 3.5
        )
        if entry["high_frequency_nuisance"] and not tag_overlap:
            score = max(0.0, score - 8.0)

        return {
            "resolved": True,
            "id": entry["id"],
            "name": entry["name"],
            "kind": entry["kind"],
            "source": entry["source"],
            "tag_overlap": tag_overlap,
            "archetype_overlap": arch_overlap,
            "status_overlap": stat_overlap,
            "bar_tag_overlap": bar_overlap,
            "synergy_score": round(min(40.0, score), 2),
        }


_DEFAULT_CATALOG: SynergyCatalog | None = None


def get_synergy_catalog() -> SynergyCatalog:
    global _DEFAULT_CATALOG
    if _DEFAULT_CATALOG is None:
        _DEFAULT_CATALOG = SynergyCatalog()
    return _DEFAULT_CATALOG


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate or inspect data/synergy_15d2.json")
    parser.add_argument("command", choices=("generate", "check"), default="generate", nargs="?")
    parser.add_argument("--output", type=Path, default=OVERLAY_JSON_PATH)
    args = parser.parse_args()

    if args.command == "generate":
        payload = write_overlay(args.output)
        print(json.dumps(payload["audit_summary"], ensure_ascii=False, indent=2))
    else:
        cat = SynergyCatalog(args.output)
        print(json.dumps(cat.audit_summary, ensure_ascii=False, indent=2))
