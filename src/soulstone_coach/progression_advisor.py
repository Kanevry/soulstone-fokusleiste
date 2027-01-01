"""Deterministic 1.5d2 build, rune, meta, and account progression engine for Soulstone Survivors.

Designed for < 0.5 ms per evaluation with direct O(1) RAM integration into the
409-card local catalog and the sentinel.html live HUD.
"""
from __future__ import annotations

from coach_language import localize, message

from contextlib import closing
import csv
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from typing import Any

from run_strategy import (
    LOW_HP_CAUTIOUS_PCT,
    LOW_HP_CRITICAL_PCT,
    OFF_BUILD_MIN_SCORE,
    RunStrategyEngine,
    StrategyDecision,
)
from synergy_catalog import OVERLAY_JSON_PATH, SynergyCatalog, get_synergy_catalog

ROOT = Path(__file__).resolve().parent
PROFILES_PATH = (ROOT / "data" / "meta_profiles.json") if (ROOT / "data" / "meta_profiles.json").is_file() else (ROOT / "meta_profiles.json")
SEED_CATALOG_PATH = ROOT / "data" / "catalog.csv"
OFFLINE_DB_PATH = ROOT / ".catalog-offline" / "patch-1.5d2.sqlite3"
SENTINEL_HTML_PATH = ROOT / "__disabled__.html"

POSITIONS = ("left", "middle", "right")
POSITIONS_DE = ("Links", "Mitte", "Rechts")
POSITION_LABELS = ("Left", "Middle", "Right")
VALID_GOALS = (
    "unlock_modes",
    "unlock_meta_runes",
    "farm_prestige_stones",
    "high_curse_push",
    "titan_hunt_progression",
)
VALID_STAGES = ("early", "advanced")

# 12 manually verified local 1.5d2 passives from catalog_display.py (EN/DE).
LOCAL_DISPLAY_PASSIVES = {
    "PoisonousBlood": ("Poisonous Blood", "Giftiges Blut"),
    "Hypothermia": ("Hypothermia", "Unterkühlung"),
    "ImpendingDoom": ("Impending Doom", "Drohendes Unheil"),
    "Gangrene": ("Gangrene", "Wundbrand"),
    "DebilitatingPlague": ("Debilitating Plague", "Schwächende Seuche"),
    "ThermalShock": ("Thermal Shock", "Thermischer Schock"),
    "Desperation": ("Desperation", "Verzweiflung"),
    "BrutalStrikes": ("Brutal Strikes", "Brutale Angriffe"),
    "ExposeWeaknesses": ("Expose Weaknesses", "Schwächen aufdecken"),
    "ViciousStrikes": ("Vicious Strikes", "Böswillige Angriffe"),
    "Swift": ("Swift", "Flink"),
    "Unbreakable": ("Unbreakable", "Unzerstörbar"),
}

DEFAULT_PASSIVE_WEIGHTS = {
    "Lethality": 80.0,
    "Critical Chance": 80.0,
    "Multi Cast": 79.0,
    "Relentless": 76.0,
    "Cast Frequency": 76.0,
    "Magnetic": 74.0,
    "Attack Speed": 68.0,
    "Critical Damage": 62.0,
    "Merciless": 62.0,
    "Damage Increase": 60.0,
    "Infused Gunpowder": 58.0,
    "Reinforced Projectiles": 54.0,
    "Expansive": 58.0,
    "Area of Effect": 56.0,
    "Skill Chain": 56.0,
    "Powerful Strikes": 50.0,
    "Agile": 48.0,
    "Resilient": 38.0,
    "Behemoth": 34.0,
    "Indomitable": 30.0,
    "Leviathan": 26.0,
    "Bloodshed": 42.0,
    "Nature's Guardian": 15.0,
    "Momentum Boost": 54.0,
    "Guardian's Offering": 18.0,
    "Increased Potency": 52.0,
    "Arcane Knowledge": 50.0,
    "Poisonous Blood": 52.0,
    "Hypothermia": 52.0,
    "Impending Doom": 54.0,
    "Gangrene": 48.0,
    "Debilitating Plague": 54.0,
    "Thermal Shock": 54.0,
    "Desperation": 44.0,
    "Brutal Strikes": 64.0,
    "Expose Weaknesses": 66.0,
    "Vicious Strikes": 64.0,
    "Swift": 64.0,
    "Unbreakable": 46.0,
}

DEFENSIVE_ACTIVES = frozenset({
    "Arcane Shield",
    "Ice Shield",
    "Lightning Shield",
    "Shield Wall",
    "Earthen Protection",
    "Magical Protection",
    "Fiery Protection",
    "Astral Safeguard",
})
SKILL_SCOPED_PASSIVES = frozenset({
    "Attack Speed",
    "Damage Increase",
    "Increased Damage",
    "Frequency",
    "Increased Quantity",
    "Area of Effect",
    "Infused Gunpowder",
    "Reinforced Projectiles",
})
GLOBAL_SURVIVAL_PASSIVES = frozenset({"Agile", "Resilient", "Indomitable", "Behemoth", "Unbreakable", "Swift"})
FORTITUDE_SURVIVAL_PASSIVES = frozenset({
    "Kobold Fortitude",
    "Fortifying Damage",
    "Impenetrable Cuirass",
    "Scorpid Carapace",
    "Fortitude",
})

_RE_DELTA_PAIR = re.compile(r"([+-]?\d+)\s*%?\s*(?:→|->|»|›)\s*([+-]?\d+)\s*%?")
_RE_SINGLE_NUM = re.compile(r"([+-]\d+)\s*%?")
_RE_CHANCE_NUM = re.compile(r"(\d+)\s*%\s*Chance", re.IGNORECASE)
_RE_CHAIN_ARROW = re.compile(
    r"\b([A-Za-z]+)\s*(?:→|->|to)\s*([A-Za-z]+)\b", re.IGNORECASE
)
_RE_CHAIN_REV = re.compile(
    r"\b([A-Za-z]+)\s*(?:←|<-|triggered by)\s*([A-Za-z]+)\b", re.IGNORECASE
)
_KNOWN_SKILL_TYPES = frozenset({
    "arcane", "area", "aura", "blast", "bomb", "burst", "chain", "chaos", "earth",
    "electric", "empowering", "fire", "frontal", "holy", "ice", "lasting",
    "magical", "missile", "nature", "physical", "projectile", "shadow",
    "slam", "static", "summon", "swing", "thrust",
})
_ORDERED_SCOPE_TYPES = tuple(sorted(_KNOWN_SKILL_TYPES))
_SCOPE_WORD_RES = tuple(
    (t, re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE))
    for t in _ORDERED_SCOPE_TYPES
)


def norm(text: str) -> str:
    """Fast canonical normalizer matching catalog_display.key()."""
    if not text:
        return ""
    cleaned = unicodedata.normalize("NFC", text).replace("’", "'").replace("ß", "ss")
    return " ".join(cleaned.casefold().split())


def _default_build_for_character(character: str, stage: str, active_skills: tuple[str, ...]) -> str:
    char_key = norm(character).replace(" ", "_")
    if char_key == "demon_hunter":
        return "bloodbane_crossbow"
    if stage == "early":
        early_id = f"{char_key}_early"
        return early_id
    if char_key == "sentinel":
        active_norm = {norm(s) for s in active_skills}
        if active_norm & {"explosive arrows", "cluster bomb"}:
            return "sentinel_siege_recurve"
        if active_norm & {"noxious shot", "venomous volley", "pestilence"}:
            return "sentinel_noxious_longbow"
        if active_norm & {"frozen salvo", "arctic shot", "blizzard"}:
            return "sentinel_soulfrost"
        if active_norm & {"obscure arrow", "void trap"}:
            return "sentinel_miserys_end"
        if active_norm & {"shoot", "rain of arrows"}:
            return "sentinel_huntress_bow"
        return "sentinel_siege_recurve"
    defaults = {
        "necromancer": "necromancer_shadow_doom",
        "legionnaire": "legionnaire_spear_bleed",
        "samurai": "samurai_blade_crit",
        "arcane_weaver": "arcane_weaver_multicast",
        "elementalist": "elementalist_tri_element",
        "bloodmage": "bloodmage_blood_chaos",
    }
    return defaults.get(char_key, "")


# ---------------------------------------------------------------------------
# Safe Non-Secret Active-Character / Weapon Auto-Sync Helper
# ---------------------------------------------------------------------------

UNITY_CHARACTER_ENUM: dict[int, str] = {
    1: "Barbarian",
    2: "Pyromancer",
    3: "HoundMaster",
    4: "Spellbreaker",
    5: "ArcaneWeaver",
    6: "Sentinel",
    7: "Paladin",
    8: "Bloodmage",
    9: "Beastmaster",
    10: "Rogue",
    11: "Elementalist",
    12: "Legionnaire",
    13: "Necromancer",
    14: "DeathKnight",
    15: "Assassin",
    16: "Engineer",
    17: "Myrmidon",
    18: "DemonHunter",
    19: "CursedCaptain",
    20: "Chaoswalker",
    21: "MonkeyKing",
    22: "Samurai",
    23: "Shaman",
    24: "Machinist",
}

UNITY_CHARACTER_TO_CANONICAL: dict[str, str] = {}
for _unity_name in UNITY_CHARACTER_ENUM.values():
    _snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", _unity_name).casefold()
    for _alias in (
        _unity_name,
        _unity_name.casefold(),
        _snake,
        _snake.replace("_", " "),
        _snake.replace("_", ""),
    ):
        UNITY_CHARACTER_TO_CANONICAL[norm(_alias)] = _snake

CANONICAL_TO_ADVISOR_CHARACTER: dict[str, tuple[str, bool]] = {
    "sentinel": ("sentinel", False),
    "demon_hunter": ("demon_hunter", False),
    "bloodmage": ("bloodmage", False),
    "necromancer": ("necromancer", False),
    "legionnaire": ("legionnaire", False),
    "samurai": ("samurai", False),
    "arcane_weaver": ("arcane_weaver", False),
    "elementalist": ("elementalist", False),
    # Deterministic closest archetype-compatible advisor profiles (is_proxy=True)
    "pyromancer": ("elementalist", True),
    "spellbreaker": ("arcane_weaver", True),
    "chaoswalker": ("bloodmage", True),
    "death_knight": ("necromancer", True),
    "barbarian": ("legionnaire", True),
    "paladin": ("legionnaire", True),
    "myrmidon": ("legionnaire", True),
    "rogue": ("samurai", True),
    "assassin": ("samurai", True),
    "monkey_king": ("samurai", True),
    "hound_master": ("sentinel", True),
    "beastmaster": ("sentinel", True),
    "engineer": ("sentinel", True),
    "machinist": ("sentinel", True),
    "cursed_captain": ("sentinel", True),
    "shaman": ("sentinel", True),
}

UNITY_WEAPON_TO_BUILD: dict[str, str] = {
    "WeaponSentinel-01": "sentinel_huntress_bow",
    "WeaponSentinel-02": "sentinel_siege_recurve",
    "WeaponSentinel-03": "sentinel_miserys_end",
    "WeaponSentinel-04": "sentinel_noxious_longbow",
    "WeaponSentinel-05": "sentinel_soulfrost",
    "WeaponDemonHunter-01": "bloodbane_crossbow",
    "WeaponBloodmage-01": "bloodmage_blood_chaos",
    "WeaponNecromancer-01": "necromancer_shadow_doom",
    "WeaponLegionnaire-01": "legionnaire_spear_bleed",
    "WeaponSamurai-01": "samurai_blade_crit",
    "WeaponArcaneWeaver-01": "arcane_weaver_multicast",
    "WeaponElementalist-01": "elementalist_tri_element",
}

STARTER_SKILL_TO_BUILD: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("Uncontrolled Arrows",), "demon_hunter", "bloodbane_crossbow"),
    (("Explosive Arrows", "Cluster Bomb"), "sentinel", "sentinel_siege_recurve"),
    (("Shoot", "Rain of Arrows"), "sentinel", "sentinel_huntress_bow"),
    (("Obscure Arrow", "Void Trap"), "sentinel", "sentinel_miserys_end"),
    (("Noxious Shot", "Venomous Volley"), "sentinel", "sentinel_noxious_longbow"),
    (("Frozen Salvo", "Arctic Shot"), "sentinel", "sentinel_soulfrost"),
    (("Bloody Saw", "Bloodlust"), "bloodmage", "bloodmage_blood_chaos"),
    (("Bloody Saw",), "bloodmage", "bloodmage_blood_chaos"),
    (("Scent of Blood",), "bloodmage", "bloodmage_blood_chaos"),
    (("Skeletal Archers",), "necromancer", "necromancer_shadow_doom"),
    (("Light Spear",), "legionnaire", "legionnaire_spear_bleed"),
    (("Scorching Katana",), "samurai", "samurai_blade_crit"),
    (("Arcane Beam",), "arcane_weaver", "arcane_weaver_multicast"),
    (("Meteor Shower", "Blizzard"), "elementalist", "elementalist_tri_element"),
    (("Fire Bolt",), "elementalist", "elementalist_early"),
)

_SAFE_LOG_BAD_SUBSTRINGS: tuple[str, ...] = (
    "steam",
    "ticket",
    "token",
    "auth",
    "account",
    "user",
    "id=",
    "userid",
    "http",
    "https",
    "guid",
    "hash",
    "key",
    "secret",
    "epic",
    "eos",
    "cookie",
    "password",
    "bearer",
    "sessionid",
    "userdata",
)
_RE_SAFE_LOG_HEX_OR_ID = re.compile(r"[0-9a-fA-F]{12,}|\d{8,}")
_RE_UNITY_WEAPON = re.compile(r"\bWeapon([A-Za-z]+)-(\d{2})\b")
_RE_UNITY_ASCENSION = re.compile(r"UI-Prefabs/Ascensions/([A-Za-z0-9_]+)-Panel")
_RE_UNITY_SKILL_PREFAB = re.compile(r"Skill-Prefabs/([A-Za-z0-9_]+)-Skill")
_RE_UNITY_CHAR_CONTEXT = re.compile(
    r"(?:CharactersType|SelectedCharacter|ActiveCharacter|Character(?:Type|Name)?|StartMatch|ApplyPlayerProfileSkillTreeToEntity)[^A-Za-z0-9]{0,20}\b("
    + "|".join(sorted(UNITY_CHARACTER_ENUM.values(), key=len, reverse=True))
    + r")\b",
    re.IGNORECASE,
)
_DEFAULT_UNITY_DIR = Path.home() / ".config/unity3d/Game Smithing/Soulstone Survivors"
_MAX_PLAYER_LOG_TAIL_BYTES = 256 * 1024


def _is_disallowed_unity_path(path: Path | str) -> bool:
    raw = str(path)
    low = raw.casefold()
    if "steam" in low or "userdata" in low:
        return True
    suffix = Path(raw).suffix.casefold()
    return suffix in (".vdf", ".acf")


def _read_net_7bit_int(buf: bytes, off: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while True:
        if off >= len(buf) or shift > 35:
            raise ValueError("Invalid 7-bit int")
        b = buf[off]
        off += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, off
        shift += 7


def _read_net_str(buf: bytes, off: int) -> tuple[str, int]:
    ln, off = _read_net_7bit_int(buf, off)
    if ln < 0 or ln > 128 or off + ln > len(buf):
        raise ValueError("Invalid string length")
    return buf[off : off + ln].decode("utf-8", errors="replace"), off + ln


def _latest_savgs_file(unity_dir: Path, category: str) -> Path | None:
    if _is_disallowed_unity_path(unity_dir) or not unity_dir.is_dir():
        return None
    import gzip
    import struct

    prefix = f"playerProfile-0-{category}"
    pattern = re.compile(rf"^{re.escape(prefix)}(-\d+)?\.savgs$")
    best_key: tuple[int, float, str] | None = None
    best_path: Path | None = None
    try:
        entries = list(unity_dir.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not pattern.match(entry.name) or _is_disallowed_unity_path(entry):
            continue
        try:
            st = entry.stat()
            if st.st_size <= 0 or st.st_size > 1024 * 1024:
                continue
            raw = gzip.decompress(entry.read_bytes())
            rev = struct.unpack_from("<I", raw, 1)[0] if len(raw) >= 5 else -1
            key = (rev, st.st_mtime, entry.name)
            if best_key is None or key > best_key:
                best_key = key
                best_path = entry
        except (OSError, EOFError, ValueError, struct.error, gzip.BadGzipFile):
            continue
    return best_path


def _read_savgs_character_hint(unity_dir: Path) -> tuple[str, str]:
    """Read ONLY whitelisted character string and Weapon<Class>-NN from non-secret .savgs."""
    import gzip
    import struct

    char_raw = ""
    weapon_raw = ""
    ch_path = _latest_savgs_file(unity_dir, "character")
    if ch_path is not None:
        try:
            raw = gzip.decompress(ch_path.read_bytes())
            if len(raw) > 6:
                s, _ = _read_net_str(raw, 5)
                if s.strip() in UNITY_CHARACTER_ENUM.values() or norm(s) in UNITY_CHARACTER_TO_CANONICAL:
                    char_raw = s.strip()
        except (OSError, EOFError, ValueError, IndexError, struct.error, gzip.BadGzipFile):
            char_raw = ""
    if char_raw:
        wp_path = _latest_savgs_file(unity_dir, "weaponpercharacters")
        if wp_path is not None:
            canon = UNITY_CHARACTER_TO_CANONICAL.get(norm(char_raw), "")
            try:
                raw = gzip.decompress(wp_path.read_bytes())
                if len(raw) >= 10:
                    cnt = struct.unpack_from("<I", raw, 6)[0]
                    off = 10
                    if 0 <= cnt <= 64:
                        for _ in range(cnt):
                            if off + 6 > len(raw):
                                break
                            _, _, cenum = struct.unpack_from("<BIB", raw, off)
                            off += 6
                            wname, off = _read_net_str(raw, off)
                            cname = UNITY_CHARACTER_ENUM.get(cenum, "")
                            if cname and UNITY_CHARACTER_TO_CANONICAL.get(norm(cname)) == canon:
                                if _RE_UNITY_WEAPON.fullmatch(wname.strip()):
                                    weapon_raw = wname.strip()
                                break
            except (OSError, EOFError, ValueError, IndexError, struct.error, gzip.BadGzipFile):
                weapon_raw = ""
    return char_raw, weapon_raw


def map_unity_character(
    raw_id: str | int,
    *,
    stage: str = "advanced",
    weapon_id: str = "",
) -> dict[str, Any] | None:
    """Map Unity internal class ID (name or enum 1..24) to canonical & advisor character IDs."""
    eff_stage = stage if stage in VALID_STAGES else "advanced"
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        unity_name = UNITY_CHARACTER_ENUM.get(raw_id, "")
    else:
        text = str(raw_id or "").strip()
        if not text:
            return None
        if text.isdigit():
            unity_name = UNITY_CHARACTER_ENUM.get(int(text), "")
        else:
            unity_name = text
    if not unity_name:
        return None
    canonical = UNITY_CHARACTER_TO_CANONICAL.get(norm(unity_name))
    if canonical is None:
        return None
    advisor_char, is_proxy = CANONICAL_TO_ADVISOR_CHARACTER[canonical]
    clean_weapon = str(weapon_id or "").strip()
    build_id = ""
    if clean_weapon:
        if clean_weapon in UNITY_WEAPON_TO_BUILD:
            mapped_bid = UNITY_WEAPON_TO_BUILD[clean_weapon]
            if (
                (advisor_char == "sentinel" and mapped_bid.startswith("sentinel_"))
                or mapped_bid.startswith(advisor_char)
                or (advisor_char == "demon_hunter" and mapped_bid == "bloodbane_crossbow")
            ):
                build_id = mapped_bid
        elif not is_proxy:
            m_w = _RE_UNITY_WEAPON.fullmatch(clean_weapon)
            if m_w:
                build_id = _default_build_for_character(advisor_char, eff_stage, ())
    if not build_id:
        build_id = _default_build_for_character(advisor_char, eff_stage, ())
    pretty_unity = next(
        (v for v in UNITY_CHARACTER_ENUM.values() if UNITY_CHARACTER_TO_CANONICAL.get(norm(v)) == canonical),
        unity_name,
    )
    return {
        "unity_character": pretty_unity,
        "canonical_character": canonical,
        "advisor_character": advisor_char,
        "is_proxy": is_proxy,
        "weapon_id": clean_weapon if _RE_UNITY_WEAPON.fullmatch(clean_weapon) else "",
        "build_id": build_id,
    }


def _parse_safe_player_log_hints(player_log_path: Path) -> dict[str, Any]:
    """Read tail of Player.log strictly filtering out credentials, Steam/account IDs, and URLs."""
    out: dict[str, Any] = {
        "character": "",
        "weapon_id": "",
        "ascension": "",
        "skill_prefabs": [],
    }
    if _is_disallowed_unity_path(player_log_path) or not player_log_path.is_file():
        return out
    try:
        size = player_log_path.stat().st_size
        with player_log_path.open("rb") as fh:
            if size > _MAX_PLAYER_LOG_TAIL_BYTES:
                fh.seek(size - _MAX_PLAYER_LOG_TAIL_BYTES)
            chunk = fh.read(_MAX_PLAYER_LOG_TAIL_BYTES)
    except OSError:
        return out

    lines = chunk.decode("utf-8", errors="replace").splitlines()
    for ln in lines:
        low = ln.casefold()
        if any(bad in low for bad in _SAFE_LOG_BAD_SUBSTRINGS):
            continue
        if _RE_SAFE_LOG_HEX_OR_ID.search(ln):
            continue
        m_w = _RE_UNITY_WEAPON.search(ln)
        if m_w:
            w_cls = m_w.group(1)
            if norm(w_cls) in UNITY_CHARACTER_TO_CANONICAL:
                out["weapon_id"] = f"Weapon{w_cls}-{m_w.group(2)}"
                out["character"] = w_cls
        m_c = _RE_UNITY_CHAR_CONTEXT.search(ln)
        if m_c:
            out["character"] = m_c.group(1)
        m_a = _RE_UNITY_ASCENSION.search(ln)
        if m_a:
            out["ascension"] = m_a.group(1)
        m_s = _RE_UNITY_SKILL_PREFAB.search(ln)
        if m_s:
            slug = m_s.group(1)
            if slug not in out["skill_prefabs"] and len(out["skill_prefabs"]) < 12:
                out["skill_prefabs"].append(slug)
    return out


def detect_active_character_hint(
    *,
    starter_bar: tuple[str, ...] | list[str] = (),
    player_log_path: Path | str | None = None,
    unity_dir: Path | str | None = None,
    allow_savgs: bool = True,
    stage: str = "advanced",
) -> dict[str, Any] | None:
    """Safely detect active character/weapon hint from starter bar, Player.log, and optional .savgs."""
    eff_stage = stage if stage in VALID_STAGES else "advanced"
    clean_bar = [
        str(n).strip()
        for n in starter_bar
        if n and not str(n).strip().startswith("occupied_slot_")
    ]

    # 1) Unambiguous non-placeholder starter bar wins for live build detection
    if clean_bar:
        bar_norm = [norm(s) for s in clean_bar]
        for skills, char_id, bid in STARTER_SKILL_TO_BUILD:
            if len(skills) == 2:
                if norm(skills[0]) in bar_norm[:2] and norm(skills[1]) in bar_norm[:3]:
                    mapped = map_unity_character(char_id, stage=eff_stage)
                    if mapped is not None:
                        mapped["build_id"] = bid
                        mapped["source"] = "starter_bar"
                        mapped["weapon_source"] = "starter_bar"
                        return mapped
            elif skills and norm(skills[0]) == bar_norm[0]:
                mapped = map_unity_character(char_id, stage=eff_stage)
                if mapped is not None:
                    mapped["build_id"] = bid
                    mapped["source"] = "starter_bar"
                    mapped["weapon_source"] = "starter_bar"
                    return mapped

    eff_log: Path | None = None
    eff_dir: Path | None = None
    if player_log_path is not None:
        p = Path(player_log_path)
        if _is_disallowed_unity_path(p):
            return None
        eff_log = p
        if unity_dir is None:
            eff_dir = p.parent
    if unity_dir is not None:
        d = Path(unity_dir)
        if _is_disallowed_unity_path(d):
            return None
        eff_dir = d
        if eff_log is None:
            eff_log = d / "Player.log"

    # 2) Non-secret .savgs selected character + equipped weapon (when allowed & present)
    savgs_char = ""
    savgs_weapon = ""
    if allow_savgs and eff_dir is not None:
        savgs_char, savgs_weapon = _read_savgs_character_hint(eff_dir)

    # 3) Non-secret filtered Player.log character / weapon / ChaosEnergy ascension hints
    log_hints = _parse_safe_player_log_hints(eff_log) if eff_log is not None else {
        "character": "",
        "weapon_id": "",
        "ascension": "",
        "skill_prefabs": [],
    }

    if savgs_char:
        weapon_id = savgs_weapon or (
            log_hints["weapon_id"]
            if log_hints["character"]
            and UNITY_CHARACTER_TO_CANONICAL.get(norm(log_hints["character"]))
            == UNITY_CHARACTER_TO_CANONICAL.get(norm(savgs_char))
            else ""
        )
        mapped = map_unity_character(savgs_char, stage=eff_stage, weapon_id=weapon_id)
        if mapped is not None:
            mapped["source"] = "save_profile"
            mapped["weapon_source"] = "save_profile" if savgs_weapon else ("player_log" if weapon_id else "")
            if log_hints["ascension"]:
                mapped["ascension"] = log_hints["ascension"]
            return mapped

    if log_hints["character"]:
        mapped = map_unity_character(
            log_hints["character"],
            stage=eff_stage,
            weapon_id=log_hints["weapon_id"],
        )
        if mapped is not None:
            mapped["source"] = "player_log"
            mapped["weapon_source"] = "player_log" if log_hints["weapon_id"] else ""
            if log_hints["ascension"]:
                mapped["ascension"] = log_hints["ascension"]
            return mapped

    # 4) Ascension / skill-prefab fallback when Player.log omits explicit class name
    if log_hints["ascension"] == "ChaosEnergy" or any(
        s in ("ChaoticVortex", "ChaoticPillar", "ChaoticWall", "FragmentsOfChaos", "ChaoticBlessing")
        for s in log_hints["skill_prefabs"]
    ):
        mapped = map_unity_character("Bloodmage", stage=eff_stage)
        if mapped is not None:
            mapped["source"] = "player_log_ascension"
            mapped["weapon_source"] = ""
            if log_hints["ascension"]:
                mapped["ascension"] = log_hints["ascension"]
            return mapped

    return None


class LiveCharacterAutoSync:
    """Throttled, mtime-cached passive character detector that never fights manual HUD overrides."""

    def __init__(
        self,
        *,
        player_log_path: Path | str | None = None,
        unity_dir: Path | str | None = None,
        allow_savgs: bool = True,
        min_interval_s: float = 2.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        import time as _time

        self._clock = clock or _time.monotonic
        self._min_interval_s = max(0.0, float(min_interval_s))
        self._allow_savgs = bool(allow_savgs)
        self._last_poll_s: float = -1e9
        self._last_file_sig: tuple[Any, ...] | None = None
        self._last_cached_hint: dict[str, Any] | None = None
        self._last_emitted_sig: tuple[str, str, str] | None = None

        if player_log_path is None and unity_dir is None:
            eff_dir = _DEFAULT_UNITY_DIR
            eff_log = eff_dir / "Player.log"
        elif player_log_path is not None:
            eff_log = Path(player_log_path)
            eff_dir = Path(unity_dir) if unity_dir is not None else eff_log.parent
        else:
            eff_dir = Path(unity_dir)
            eff_log = eff_dir / "Player.log"

        self._player_log_path: Path | None = None if _is_disallowed_unity_path(eff_log) else eff_log
        self._unity_dir: Path | None = None if _is_disallowed_unity_path(eff_dir) else eff_dir

    def _stat_sig(self) -> tuple[Any, ...]:
        parts: list[Any] = []
        if self._player_log_path is not None:
            try:
                st = self._player_log_path.stat()
                parts.append(("log", st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append(("log", None))
        if self._allow_savgs and self._unity_dir is not None and self._unity_dir.is_dir():
            try:
                savgs = sorted(
                    (e.name, e.stat().st_mtime_ns, e.stat().st_size)
                    for e in self._unity_dir.iterdir()
                    if e.name.startswith(("playerProfile-0-character", "playerProfile-0-weaponpercharacters"))
                    and e.name.endswith(".savgs")
                    and not _is_disallowed_unity_path(e)
                )
                parts.append(("savgs", tuple(savgs)))
            except OSError:
                parts.append(("savgs", None))
        return tuple(parts)

    def poll(
        self,
        *,
        starter_bar: tuple[str, ...] | list[str] = (),
        stage: str = "advanced",
        force: bool = False,
    ) -> dict[str, Any] | None:
        clean_bar = tuple(
            str(n).strip()
            for n in starter_bar
            if n and not str(n).strip().startswith("occupied_slot_")
        )
        hint: dict[str, Any] | None = None
        if clean_bar:
            hint = detect_active_character_hint(
                starter_bar=clean_bar,
                player_log_path=None,
                unity_dir=None,
                allow_savgs=False,
                stage=stage,
            )
        if hint is None:
            now = self._clock()
            if force or (now - self._last_poll_s >= self._min_interval_s):
                self._last_poll_s = now
                file_sig = self._stat_sig()
                if force or file_sig != self._last_file_sig:
                    self._last_file_sig = file_sig
                    self._last_cached_hint = detect_active_character_hint(
                        starter_bar=(),
                        player_log_path=self._player_log_path,
                        unity_dir=self._unity_dir,
                        allow_savgs=self._allow_savgs,
                        stage=stage,
                    )
            hint = self._last_cached_hint
        if hint is None:
            return None
        emit_sig = (
            str(hint.get("canonical_character") or ""),
            str(hint.get("advisor_character") or ""),
            str(hint.get("build_id") or ""),
        )
        if not force and emit_sig == self._last_emitted_sig:
            return None
        self._last_emitted_sig = emit_sig
        return dict(hint)


class ProgressionAdvisor:
    """Pre-indexed, read-only, deterministic 1.5d2 progression and in-run decision engine."""

    def __init__(
        self,
        profiles_path: Path = PROFILES_PATH,
        seed_catalog_path: Path = SEED_CATALOG_PATH,
        offline_db_path: Path = OFFLINE_DB_PATH,
        sentinel_html_path: Path = SENTINEL_HTML_PATH,
        synergy_overlay_path: Path = OVERLAY_JSON_PATH,
    ) -> None:
        self.profiles_path = Path(profiles_path)
        self.data: dict[str, Any] = localize(json.loads(self.profiles_path.read_text(encoding="utf-8")))
        self.patch_rules: dict[str, Any] = self.data["patch_rules_1_5d2"]
        self.account_baseline: dict[str, Any] = self.data["account_baseline"]
        self.runes: dict[str, dict[str, Any]] = self.data["runes"]
        self.builds: dict[str, dict[str, Any]] = self.data["builds"]
        self.unholy_specials: dict[str, dict[str, Any]] = self.data["unholy_cathedral_specials"]

        # Pre-indexed O(1) lookup tables
        self.rune_lookup: dict[str, str] = {}
        for rune_id, info in self.runes.items():
            self.rune_lookup[norm(rune_id)] = rune_id
            self.rune_lookup[norm(rune_id.replace("_", " "))] = rune_id
            self.rune_lookup[norm(info["name"])] = rune_id

        self.unholy_lookup: dict[str, str] = {
            norm(name): name for name in self.unholy_specials
        }

        self.synergy_catalog: SynergyCatalog | None = None
        if Path(synergy_overlay_path).is_file():
            self.synergy_catalog = (
                get_synergy_catalog()
                if Path(synergy_overlay_path) == OVERLAY_JSON_PATH
                else SynergyCatalog(synergy_overlay_path)
            )

        self.cards_by_key: dict[str, dict[str, Any]] = {}
        self.cards_by_id: dict[str, dict[str, Any]] = {}
        self.skill_types: dict[str, tuple[str, ...]] = {}
        self._load_catalog(seed_catalog_path, offline_db_path, sentinel_html_path)

        # Pre-index build skill sets for microsecond scoring
        self._build_index: dict[str, dict[str, Any]] = {}
        for bid, b in self.builds.items():
            core_list = tuple(self._canonical_name(s) for s in b["core_skills"])
            starter_list = tuple(self._canonical_name(s) for s in b["starter_skills"])
            fallback_list = tuple(self._canonical_name(s) for s in b["fallback_skills"])
            avoid_set = frozenset(self._canonical_name(s) for s in b["avoid_skills"])
            self._build_index[bid] = {
                "starter": frozenset(starter_list),
                "core_rank": {name: idx for idx, name in enumerate(core_list)},
                "fallback_rank": {name: idx for idx, name in enumerate(fallback_list)},
                "avoid": avoid_set,
                "synergy_types": frozenset(t.casefold() for t in b.get("synergy_types", ())),
                "synergy_archetypes": frozenset(a.casefold() for a in b.get("synergy_archetypes", ())),
                "status_synergies": frozenset(s.casefold() for s in b.get("status_synergies", ())),
                "passive_weights": {
                    norm(k): float(v) for k, v in b.get("passive_weights", {}).items()
                },
            }

        self._default_passive_weights_norm = {
            norm(k): float(v) for k, v in DEFAULT_PASSIVE_WEIGHTS.items()
        }
        self.strategy_engine = RunStrategyEngine(
            advisor=self,
            synergy_catalog=self.synergy_catalog,
        )

    def _register_card(
        self,
        card_id: str,
        name: str,
        kind: str,
        aliases: tuple[str, ...] = (),
        skill_types: tuple[str, ...] = (),
        source: str = "seed",
    ) -> None:
        entry = self.cards_by_id.get(card_id)
        if entry is None:
            entry = {
                "id": card_id,
                "name": name,
                "kind": kind,
                "skill_types": skill_types,
                "source": source,
            }
            self.cards_by_id[card_id] = entry
        elif skill_types and not entry["skill_types"]:
            entry["skill_types"] = skill_types

        for label in (name, card_id, *aliases):
            k = norm(label)
            if k and k not in self.cards_by_key:
                self.cards_by_key[k] = entry

        if skill_types:
            self.skill_types.setdefault(norm(name), skill_types)

    def _load_catalog(
        self,
        seed_catalog_path: Path,
        offline_db_path: Path,
        sentinel_html_path: Path,
    ) -> None:
        # 1. Seed catalog (67 cards)
        if seed_catalog_path.is_file():
            with seed_catalog_path.open(encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    aliases = (row["alias"],) if row.get("alias") and row["alias"] != row["name"] else ()
                    self._register_card(
                        row["id"],
                        row["name"],
                        row["kind"],
                        aliases=aliases,
                        source="seed",
                    )

        # 1b. Curated 409-card 1.5d2 tag/archetype/status overlay (fast O(1) RAM load)
        loaded_extended = False
        if self.synergy_catalog is not None:
            for c in self.synergy_catalog.cards:
                self._register_card(
                    c["id"],
                    c["name"],
                    c["kind"],
                    aliases=tuple(c.get("aliases", ())),
                    skill_types=c["_skill_types_tuple"] if c["kind"] == "active" else (),
                    source=c["source"],
                )
                entry = self.cards_by_id[c["id"]]
                entry["archetypes"] = c["_archetypes_set"]
                entry["status_synergies"] = c["_status_set"]
                entry["high_frequency_nuisance"] = c["high_frequency_nuisance"]
            loaded_extended = True

        # 2. Offline 1.5d2 SQLite 409-card catalog (fallback when overlay absent)
        if not loaded_extended and offline_db_path.is_file():
            try:
                with closing(
                    sqlite3.connect(offline_db_path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
                ) as db:
                    blocked = {
                        norm(name)
                        for (name,) in db.execute(
                            "SELECT identity.name FROM identity JOIN evidence USING(id) "
                            "WHERE evidence.status='conflict'"
                        )
                    }
                    blocked.add("nature's guardian")

                    # Non-conflicting skill types by card id
                    types_by_id: dict[str, tuple[str, ...]] = {}
                    for cid, raw_types in db.execute(
                        "SELECT id, skill_types FROM evidence "
                        "WHERE status != 'conflict' AND skill_types != ''"
                    ):
                        if cid not in types_by_id:
                            parsed = tuple(
                                t.strip() for t in raw_types.split(",") if t.strip()
                            )
                            if parsed:
                                types_by_id[cid] = parsed

                    # Matched local 1.5d2 active cards + verified 12 passives
                    rows = db.execute(
                        "SELECT i.id, i.name, i.kind, e.native_id, e.record, lp.name_origin, lp.proof "
                        "FROM identity i JOIN evidence e USING(id) "
                        "JOIN local_proof lp USING(native_id) "
                        "WHERE 0=1 AND e.status='matched' AND e.version='1.5d2'"
                    ).fetchall()
                    for cid, name, kind, native_id, rec_json, name_origin, proof_json in rows:
                        if norm(name) in blocked:
                            continue
                        rec = json.loads(rec_json)
                        proof = json.loads(proof_json) if proof_json else {}
                        if kind == "active" and name_origin == "normalized" and "name_key" in proof:
                            aliases = tuple(rec.get("aliases") or ())
                            self._register_card(
                                cid,
                                rec["name"],
                                "active",
                                aliases=aliases,
                                skill_types=types_by_id.get(cid, ()),
                                source="catalog_409",
                            )
                        elif kind == "passive" and native_id in LOCAL_DISPLAY_PASSIVES:
                            en_name, de_alias = LOCAL_DISPLAY_PASSIVES[native_id]
                            self._register_card(
                                cid,
                                en_name,
                                "passive",
                                aliases=(de_alias,),
                                source="catalog_409",
                            )
                    loaded_extended = True
            except (sqlite3.Error, OSError, ValueError, KeyError):
                loaded_extended = False

        # 3. Fallback: parse embedded 409-card JSON in sentinel.html if SQLite unavailable
        if not loaded_extended and sentinel_html_path.is_file():
            try:
                text = sentinel_html_path.read_text(encoding="utf-8")
                marker = "const catalog="
                start = text.find(marker)
                if start != -1:
                    end = text.find("\n// End catalog", start)
                    if end != -1:
                        entries = json.loads(text[start + len(marker) : end])
                        for item in entries:
                            name, kind, alias_str = item[0], item[1], item[2]
                            aliases = tuple(
                                a.strip() for a in alias_str.split(" · ") if a.strip()
                            )
                            cid = norm(name).replace(" ", "_").replace("'", "_")
                            self._register_card(cid, name, kind, aliases=aliases, source="html_409")
            except (OSError, ValueError, IndexError):
                pass

        # 4. Authoritative curated skill_types from meta_profiles.json (always available offline)
        for skill_name, types_list in self.data.get("verified_skill_types", {}).items():
            types_tuple = tuple(types_list)
            self.skill_types[norm(skill_name)] = types_tuple
            entry = self.cards_by_key.get(norm(skill_name))
            if entry is not None:
                entry["skill_types"] = types_tuple
            else:
                cid = "skill_" + re.sub(r"[^a-z0-9]+", "_", norm(skill_name)).strip("_")
                self._register_card(
                    cid,
                    skill_name,
                    "active",
                    skill_types=types_tuple,
                    source="meta_profiles",
                )

        # Register Unholy Cathedral specials
        for special_name in self.unholy_specials:
            cid = "special_" + re.sub(r"[^a-z0-9]+", "_", norm(special_name)).strip("_")
            self._register_card(cid, special_name, "special", source="unholy_cathedral")

    @property
    def catalog_size(self) -> int:
        return len(self.cards_by_id)

    def resolve_card(self, name_or_id: str) -> dict[str, Any] | None:
        if not name_or_id:
            return None
        entry = self.cards_by_id.get(name_or_id)
        if entry is not None:
            return entry
        hit = self.cards_by_key.get(norm(name_or_id))
        if hit is not None:
            return hit
        stripped = norm(name_or_id.strip("()[]{}<>|/:;,.~\"'‘’“”+·• "))
        if stripped:
            hit = self.cards_by_key.get(stripped)
            if hit is not None:
                return hit
        if self.synergy_catalog is not None:
            info = self.synergy_catalog.normalize_title(name_or_id)
            if info["matched"] and info["entry"] is not None:
                return info["entry"]
        return None

    def resolve_skill_icon(self, name: str) -> dict[str, Any]:
        """Resolve distinct icon slug and MIT SVG badge fallback for a skill."""
        icon_catalog: dict[str, dict[str, Any]] = self.data.get("skill_icon_catalog", {})
        canonical = self._canonical_name(name) if name else ""
        meta = icon_catalog.get(canonical) or icon_catalog.get(name)
        if meta is None and canonical:
            c_norm = norm(canonical)
            for k, v in icon_catalog.items():
                if norm(k) == c_norm:
                    meta = v
                    break
        if meta is not None:
            slug = str(meta["icon_slug"])
            unity_addr = meta.get("unity_address")
            preferred = str(meta.get("preferred_asset") or f"/assets/badges/skills/{slug}.svg")
            fallback = str(meta.get("fallback_asset") or "/assets/badges/runes/weapon_expert.svg")
        else:
            slug = re.sub(r"[^A-Za-z0-9]+", "", canonical or name) or "weapon-expert"
            unity_addr = None
            preferred = f"/assets/badges/skills/{slug}.svg"
            fallback = "/assets/badges/runes/weapon_expert.svg"
        has_dedicated = (ROOT / "assets" / "badges" / "skills" / f"{slug}.svg").is_file()
        return {
            "name": canonical or name,
            "icon_slug": slug,
            "unity_address": unity_addr,
            "preferred_asset": preferred,
            "fallback_asset": fallback,
            "resolved_asset": preferred if has_dedicated else fallback,
            "has_dedicated_asset": has_dedicated,
        }

    def _canonical_name(self, name_or_id: str) -> str:
        entry = self.resolve_card(name_or_id)
        return entry["name"] if entry is not None else name_or_id.strip()

    def get_skill_types(self, skill_name: str) -> tuple[str, ...]:
        canonical = self._canonical_name(skill_name)
        types = self.skill_types.get(norm(canonical))
        if types:
            return types
        entry = self.resolve_card(canonical)
        if entry and entry.get("skill_types"):
            return tuple(entry["skill_types"])
        return ()

    def get_build_profile(
        self,
        character: str = "sentinel",
        character_stage: str = "advanced",
        build_id: str | None = None,
        active_skills: tuple[str, ...] = (),
    ) -> tuple[str, dict[str, Any]]:
        if character_stage not in VALID_STAGES:
            raise ValueError(message("Unknown character_stage: {}", f'{character_stage!r}'))
        if build_id:
            if build_id not in self.builds:
                raise ValueError(message("Unknown build_id: {}", f'{build_id!r}'))
            if self.builds[build_id]["character"] != norm(character).replace(" ", "_"):
                raise ValueError(message("Character and weapon do not match"))
            return build_id, self.builds[build_id]
        chosen_id = _default_build_for_character(character, character_stage, active_skills)
        if chosen_id not in self.builds:
            raise ValueError(message("No build for {}", f'{character!r}'))
        return chosen_id, self.builds[chosen_id]

    def _merge_account(self, account_state: dict[str, Any] | None) -> dict[str, Any]:
        merged = {
            "rune_points_max": self.account_baseline["rune_points_max"],
            "versatility_slots_max": self.account_baseline["versatility_slots_max"],
            "tenacity_slots_max": self.account_baseline["tenacity_slots_max"],
            "central_skill_tree": dict(self.account_baseline["central_skill_tree"]),
            "achievements": dict(self.account_baseline["achievements"]),
            "locked_runes": set(self.account_baseline["locked_runes"]),
            "unlocked_meta_runes": set(self.account_baseline.get("unlocked_meta_runes", ())),
            "modes_unlocked": dict(self.account_baseline["modes_unlocked"]),
            "curse_tier_7_unlocked": self.account_baseline["curse_tier_7_unlocked"],
            "characters": {
                k: dict(v) for k, v in self.account_baseline["characters"].items()
            },
        }
        if not account_state:
            return merged
        for key in ("rune_points_max", "versatility_slots_max", "tenacity_slots_max", "curse_tier_7_unlocked"):
            if key in account_state:
                merged[key] = account_state[key]
        if "locked_runes" in account_state:
            merged["locked_runes"] = {self._resolve_rune_id(r) or norm(r) for r in account_state["locked_runes"]}
        if "unlocked_meta_runes" in account_state:
            unlocked = {self._resolve_rune_id(r) or norm(r) for r in account_state["unlocked_meta_runes"]}
            merged["unlocked_meta_runes"] = unlocked
            merged["locked_runes"] -= unlocked
        if "modes_unlocked" in account_state:
            merged["modes_unlocked"].update(account_state["modes_unlocked"])
        if account_state.get("titan_hunt_unlocked") is True:
            merged["modes_unlocked"]["titan_hunt"] = True
        elif "titan_hunt_unlocked" in account_state and account_state["titan_hunt_unlocked"] is False:
            merged["modes_unlocked"]["titan_hunt"] = False
        acct_mode = norm(str(account_state.get("mode") or account_state.get("game_mode") or "")).replace("_", " ")
        if acct_mode == "titan hunt":
            merged["modes_unlocked"]["titan_hunt"] = True
        if "characters" in account_state:
            for ck, cv in account_state["characters"].items():
                merged["characters"].setdefault(ck, {}).update(cv)
        if "achievements" in account_state:
            merged["achievements"].update(account_state["achievements"])
        return merged

    def _resolve_rune_id(self, rune_name_or_id: str) -> str | None:
        return self.rune_lookup.get(norm(rune_name_or_id))

    # ------------------------------------------------------------------
    # 1. Account Progression Planner
    # ------------------------------------------------------------------
    def compare_curse_setup(
        self,
        current_bonus_pct: float = 420.0,
        target_bonus_pct: float = 600.0,
        target_minor_stones_pct: float = 365.0,
    ) -> dict[str, Any]:
        current_mult = 1.0 + current_bonus_pct / 100.0
        target_mult = 1.0 + target_bonus_pct / 100.0
        gain_pct = round((target_mult / current_mult - 1.0) * 100.0, 1)
        return {
            "current_prestige_multiplier": round(current_mult, 2),
            "target_prestige_multiplier": round(target_mult, 2),
            "target_minor_soulstones_bonus_pct": target_minor_stones_pct,
            "recommended_tiers_i_to_vii": [4, 4, 5, 5, 6, 6, 6],
            "recommended_curse_sum": 36,
            "max_profitable_time_increase_pct": gain_pct,
            "summary_de": (
                message(
                    "Curse I-VII (4/4/5/5/6/6/6 = 36 total) yields {}x prestige (+{}%, +{}% minor soulstones) vs {}x (+{}% without VII). Runs can take about {}% longer.",
                    f'{target_mult:.1f}',
                    f'{target_bonus_pct:.0f}',
                    f'{target_minor_stones_pct:.0f}',
                    f'{current_mult:.1f}',
                    f'{current_bonus_pct:.0f}',
                    f'{gain_pct:.1f}',
                )
            ),
        }

    def _titan_hunt_meta_steps(
        self,
        acc: dict[str, Any],
        *,
        material_need: bool,
        start_priority: int = 2,
    ) -> list[dict[str, Any]]:
        """Ordered post-Titan-Hunt meta-rune progression steps (skipping already unlocked runes)."""
        unlocked = acc["unlocked_meta_runes"]
        chars = acc["characters"]
        samurai_unlocked = bool(chars.get("samurai", {}).get("unlocked", False))
        candidates = [
            {
                "rune_id": "arduous_training",
                "action": (
                    message("Samurai level 41 (21 tree points) -> Arduous Training (+40% prestige)")
                    if samurai_unlocked
                    else message("Sigil of Wickedness in Unholy Cathedral -> Samurai level 41 (Arduous Training +40% prestige)")
                ),
                "character": "samurai",
                "character_stage": chars.get("samurai", {}).get("stage", "early"),
                "build_id": _default_build_for_character("samurai", chars.get("samurai", {}).get("stage", "early"), ()),
                "unlocks": ["arduous_training"] + ([] if samurai_unlocked else ["samurai"]),
                "why": message("Largest account-wide prestige multiplier (+40% prestige on every Titan Hunt run)."),
            },
            {
                "rune_id": "efficient_extraction",
                "action": message("Arcane Weaver level 41 (21 tree points) -> Efficient Extraction (+50% materials)"),
                "character": "arcane_weaver",
                "character_stage": chars.get("arcane_weaver", {}).get("stage", "early"),
                "build_id": _default_build_for_character("arcane_weaver", chars.get("arcane_weaver", {}).get("stage", "early"), ()),
                "unlocks": ["efficient_extraction"],
                "why": message("First material priority for weapon crafting and forging at just 21 tree points."),
            },
            {
                "rune_id": "material_harvest",
                "action": message(
                    "Legionnaire level 61 (41 tree points) -> Material Harvest (map materials from large soulstones)",
                ),
                "character": "legionnaire",
                "character_stage": chars.get("legionnaire", {}).get("stage", "early"),
                "build_id": _default_build_for_character("legionnaire", chars.get("legionnaire", {}).get("stage", "early"), ()),
                "unlocks": ["material_harvest"],
                "why": message("Unlocks Material Harvest (currently locked) for map materials from large soulstones."),
            },
        ]
        if material_need:
            candidates.sort(
                key=lambda s: 0 if s["rune_id"] == "efficient_extraction" else (1 if s["rune_id"] == "arduous_training" else 2)
            )
        steps: list[dict[str, Any]] = []
        for idx_item in candidates:
            if idx_item["rune_id"] in unlocked:
                continue
            item = dict(idx_item)
            item["priority"] = start_priority + len(steps)
            steps.append(item)
        return steps

    def _attach_next_best_step(self, payload: dict[str, Any], is_titan_hunt: bool) -> dict[str, Any]:
        roadmap = payload.get("roadmap", ())
        payload["titan_hunt_unlocked"] = is_titan_hunt
        payload["next_best_step"] = {
            "title": payload["best_next_step"],
            "summary": payload["summary_de"],
            "steps": [
                s.get("action") or s.get("rune_name") or s.get("title") or ""
                for s in roadmap[:5]
            ],
            "titan_hunt_unlocked": is_titan_hunt,
        }
        return payload

    def plan_next_step(
        self,
        goal: str,
        account_state: dict[str, Any] | None = None,
        *,
        material_need: bool = False,
        titan_hunt_unlocked: bool = False,
        mode: str | None = None,
    ) -> dict[str, Any]:
        if goal not in VALID_GOALS:
            raise ValueError(message("Unknown goal {}. Allowed: {}", f'{goal!r}', VALID_GOALS))
        acc = self._merge_account(account_state)
        modes = acc["modes_unlocked"]
        chars = acc["characters"]
        benchmarks = self.data["mode_benchmarks"]
        is_titan_hunt = bool(
            titan_hunt_unlocked
            or norm(str(mode or "")).replace("_", " ") == "titan hunt"
            or goal == "titan_hunt_progression"
            or modes.get("titan_hunt", False)
        )
        if is_titan_hunt:
            modes = dict(modes)
            modes["titan_hunt"] = True

        if goal == "titan_hunt_progression" or (goal == "unlock_modes" and is_titan_hunt):
            roadmap = [
                {
                    "priority": 1,
                    "action": (
                        message(
                            "Farm Titan Hunt V+0 for prestige (~{}k/min benchmark) and Titan materials",
                            benchmarks['titan_hunt_prestige_per_min'] // 1000,
                        )
                    ),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": [],
                    "why": (
                        message(
                            "Titan Hunt unlocked (~{}k prestige/min benchmark vs ~{}k Overlord and ~{}k Endless).",
                            benchmarks['titan_hunt_prestige_per_min'] // 1000,
                            benchmarks['overlord_prestige_per_min'] // 1000,
                            benchmarks['endless_prestige_per_min'] // 1000,
                        )
                    ),
                }
            ]
            roadmap.extend(self._titan_hunt_meta_steps(acc, material_need=material_need, start_priority=2))
            if not modes.get("last_stand"):
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message("Try Last Stand at prestige 5"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": ["last_stand"],
                    "why": message("New mode and achievement progress from prestige 5."),
                })
            best = roadmap[0]
            return self._attach_next_best_step(
                {
                    "goal": goal,
                    "best_next_step": best["action"],
                    "recommended_character": best["character"],
                    "recommended_stage": best["character_stage"],
                    "recommended_build_id": best["build_id"],
                    "roadmap": roadmap,
                    "benchmarks": benchmarks,
                    "account_snapshot": {
                        "rune_points_max": acc["rune_points_max"],
                        "central_tree": acc["central_skill_tree"],
                        "achievements": acc["achievements"],
                    },
                    "summary_de": (
                        message(
                            "Best next step ({}): {} with {}. {}",
                            goal,
                            best['action'],
                            best['character'].title(),
                            best['why'],
                        )
                    ),
                },
                is_titan_hunt=True,
            )

        if goal == "unlock_modes":
            roadmap = []
            if not modes.get("titan_hunt"):
                roadmap.append({
                    "priority": 1,
                    "action": message("Complete the first Unholy Cathedral ritual"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": ["titan_hunt"],
                    "why": (
                        message(
                            "Unlocks Titan Hunt (~{}k prestige/min benchmark vs ~{}k Overlord and ~{}k Endless).",
                            benchmarks['titan_hunt_prestige_per_min'] // 1000,
                            benchmarks['overlord_prestige_per_min'] // 1000,
                            benchmarks['endless_prestige_per_min'] // 1000,
                        )
                    ),
                })
            if not chars.get("samurai", {}).get("unlocked", False):
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message("Activate the Sigil of Wickedness in Unholy Cathedral (unlock Samurai)"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": ["samurai"],
                    "why": message("Samurai grants Arduous Training (+40% prestige) at level 41 (21 tree points)."),
                })
            if not modes.get("last_stand"):
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message("Try Last Stand at prestige 5"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": ["last_stand"],
                    "why": message("New mode and achievement progress from prestige 5."),
                })
            if not roadmap:
                roadmap.append({
                    "priority": 1,
                    "action": message("Advance Titan Hunt V+0 and achievements (133/483)"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "unlocks": [],
                    "why": message("All core modes are open. Focus next on meta runes and Titan Hunt."),
                })
            best = roadmap[0]
            return self._attach_next_best_step(
                {
                    "goal": goal,
                    "best_next_step": best["action"],
                    "recommended_character": best["character"],
                    "recommended_stage": best["character_stage"],
                    "recommended_build_id": best["build_id"],
                    "roadmap": roadmap,
                    "benchmarks": benchmarks,
                    "account_snapshot": {
                        "rune_points_max": acc["rune_points_max"],
                        "central_tree": acc["central_skill_tree"],
                        "achievements": acc["achievements"],
                    },
                    "summary_de": (
                        message(
                            "Best next step ({}): {} with {}. {}",
                            goal,
                            best['action'],
                            best['character'].title(),
                            best['why'],
                        )
                    ),
                },
                is_titan_hunt=False,
            )

        if goal == "unlock_meta_runes":
            unlocked = acc["unlocked_meta_runes"]
            raw_steps = list(self.data["progression_goals"]["unlock_meta_runes"]["steps"])
            # When materials are urgently needed, Arcane Weaver 41 (21 pts, +50 % Material) moves ahead of Samurai 41.
            if material_need:
                raw_steps.sort(
                    key=lambda s: 0
                    if s["rune_id"] == "efficient_extraction"
                    else (1 if s["rune_id"] == "arduous_training" else (2 if s["rune_id"] == "material_harvest" else 3))
                )
            roadmap = []
            for step in raw_steps:
                if step["rune_id"] in unlocked:
                    continue
                char = step["character"]
                char_info = chars.get(char, {})
                stage = char_info.get("stage", "early")
                prereq = None
                if char == "samurai" and not char_info.get("unlocked", False):
                    prereq = message("If Samurai is still locked, activate the Sigil of Wickedness in Unholy Cathedral first.")
                build_id = _default_build_for_character(char, stage, ())
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "character": char,
                    "characters": step.get("characters", [char]),
                    "target_level": step["target_level"],
                    "tree_points_needed": step["tree_points_needed"],
                    "rune_id": step["rune_id"],
                    "rune_name": step["rune_name"],
                    "benefit": step["benefit"],
                    "character_stage": stage,
                    "build_id": build_id,
                    "prerequisite": prereq,
                    "why": step["why"],
                })
            if not roadmap:
                return self._attach_next_best_step(
                    {
                        "goal": goal,
                        "best_next_step": message("All priority meta runes unlocked"),
                        "recommended_character": "sentinel",
                        "recommended_stage": "advanced",
                        "recommended_build_id": "sentinel_siege_recurve",
                        "roadmap": [],
                        "summary_de": message(
                            "All core meta runes (Arduous Training, Efficient Extraction, Material Harvest, +30% trio) are active.",
                        ),
                    },
                    is_titan_hunt=is_titan_hunt,
                )
            best = roadmap[0]
            action = (
                message(
                    "{} level {} ({} tree points) -> {} ({})",
                    best['character'].replace('_', ' ').title(),
                    best['target_level'],
                    best['tree_points_needed'],
                    best['rune_name'],
                    best['benefit'],
                )
            )
            return self._attach_next_best_step(
                {
                    "goal": goal,
                    "best_next_step": action,
                    "recommended_character": best["character"],
                    "recommended_stage": best["character_stage"],
                    "recommended_build_id": best["build_id"],
                    "roadmap": roadmap,
                    "locked_runes": sorted(acc["locked_runes"]),
                    "summary_de": (
                        message("Best meta rune step: {}. ", action)
                        + (f"{best['prerequisite']} " if best["prerequisite"] else "")
                        + best["why"]
                    ),
                },
                is_titan_hunt=is_titan_hunt,
            )

        if goal == "farm_prestige_stones":
            curse_cmp = self.compare_curse_setup()
            tier7 = acc["curse_tier_7_unlocked"]
            roadmap = []
            if modes.get("titan_hunt"):
                roadmap.append({
                    "priority": 1,
                    "action": message("Farm Titan Hunt V+0 for prestige (~158k/min benchmark) and random materials"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "why": message("Highest prestige/min benchmark. Time three runs including failures."),
                })
            if tier7 is False:
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message("Unlock the Curse tier VII achievement, then set 4/4/5/5/6/6/6 (36 total)"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "why": curse_cmp["summary_de"],
                })
            else:
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message(
                        "Test Curse I-VII at 4/4/5/5/6/6/6 (36 total) for +600% prestige and +365% minor soulstones",
                    ),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "why": curse_cmp["summary_de"] + message(" Get the achievement first if VII is still locked in the menu."),
                })
            roadmap.append({
                "priority": len(roadmap) + 1,
                "action": message("Take the red Overlord portal through round 4 for large soulstones"),
                "character": "sentinel",
                "character_stage": "advanced",
                "build_id": "sentinel_siege_recurve",
                "why": message("Reliable large soulstone yield (Sentinel Overlord 5 / Necromancer Overlord 3)."),
            })
            if is_titan_hunt:
                roadmap.extend(
                    self._titan_hunt_meta_steps(
                        acc, material_need=material_need, start_priority=len(roadmap) + 1
                    )
                )
            else:
                roadmap.append({
                    "priority": len(roadmap) + 1,
                    "action": message("Finish the first Unholy Cathedral ritual to open Titan Hunt V+0"),
                    "character": "sentinel",
                    "character_stage": "advanced",
                    "build_id": "sentinel_siege_recurve",
                    "why": message("Raises the prestige/min benchmark from ~89k (Overlord) to ~158k (Titan Hunt)."),
                })
            best = roadmap[0]
            return self._attach_next_best_step(
                {
                    "goal": goal,
                    "best_next_step": best["action"],
                    "recommended_character": best["character"],
                    "recommended_stage": best["character_stage"],
                    "recommended_build_id": best["build_id"],
                    "curse_comparison": curse_cmp,
                    "benchmarks": benchmarks,
                    "roadmap": roadmap,
                    "summary_de": message("Best farming step: {}. {}", best['action'], best['why']),
                },
                is_titan_hunt=is_titan_hunt,
            )

        # goal == "high_curse_push"
        sentinel = chars.get("sentinel", {})
        necro = chars.get("necromancer", {})
        roadmap = [
            {
                "priority": 1,
                "action": (
                    message(
                        "Push high Curse/Overlord with Sentinel (Curse {} / Overlord {}) or Necromancer (Curse {} / Overlord {})",
                        sentinel.get('best_curse', 44),
                        sentinel.get('best_overlord', 5),
                        necro.get('best_curse', 48),
                        necro.get('best_overlord', 3),
                    )
                ),
                "character": "sentinel",
                "character_stage": "advanced",
                "build_id": "sentinel_siege_recurve",
                "alternative_character": "necromancer",
                "alternative_build_id": "necromancer_shadow_doom",
                "why": (
                    message(
                        "Separate records (Sentinel 8:56 vs Necromancer 7:40) cannot predict prestige per hour. Drop a tier after repeated failures.",
                    )
                ),
            },
            {
                "priority": 2,
                "action": (
                    message("Push Titan Hunt V+0+")
                    if modes.get("titan_hunt")
                    else message("Finish the first ritual in Unholy Cathedral for Titan Hunt V+0")
                ),
                "character": "sentinel",
                "character_stage": "advanced",
                "build_id": "sentinel_siege_recurve",
                "why": message("Endgame scaling with crit above 100% (multiple crits) and reliable defenses."),
            },
            {
                "priority": 3,
                "action": message("Test Last Stand (from prestige 5) with defensive runes"),
                "character": "sentinel",
                "character_stage": "advanced",
                "build_id": "sentinel_siege_recurve",
                "why": message("Tests Dash Mastery, armor/block and sustained DPS."),
            },
        ]
        best = roadmap[0]
        return self._attach_next_best_step(
            {
                "goal": goal,
                "best_next_step": best["action"],
                "recommended_character": best["character"],
                "recommended_stage": best["character_stage"],
                "recommended_build_id": best["build_id"],
                "roadmap": roadmap,
                "summary_de": message("Push plan: {}. {}", best['action'], best['why']),
            },
            is_titan_hunt=is_titan_hunt,
        )

    # ------------------------------------------------------------------
    # 2. Rune Validator & 1.5d2 Patch Guard
    # ------------------------------------------------------------------
    def compute_skill_type_metrics(self, active_skills: tuple[str, ...] | list[str]) -> dict[str, Any]:
        type_counts: dict[str, int] = {}
        unknown_skills: list[str] = []
        total_tags = 0
        for raw in active_skills:
            types = self.get_skill_types(raw)
            if not types:
                unknown_skills.append(raw)
                continue
            for t in types:
                k = t.casefold()
                type_counts[k] = type_counts.get(k, 0) + 1
                total_tags += 1
        distinct = len(type_counts)
        repeated = total_tags - distinct
        sync_rule = self.patch_rules["synchrony"]
        sync_bonus = min(
            float(sync_rule["max_bonus_pct"]),
            round(repeated * float(sync_rule["bonus_per_repeated_type_pct"]), 2),
        )
        return {
            "distinct_skill_types": distinct,
            "repeated_skill_types": repeated,
            "type_counts": type_counts,
            "synchrony_bonus_pct": sync_bonus,
            "generalist_active": distinct >= int(self.patch_rules["generalist"]["min_distinct_skill_types"]),
            "unknown_skills": unknown_skills,
        }

    def validate_runes(
        self,
        runes: list[str] | tuple[str, ...],
        *,
        max_points: int | None = None,
        active_skills: list[str] | tuple[str, ...] = (),
        distinct_debuffs: int | None = None,
        character_stage: str = "advanced",
        account_state: dict[str, Any] | None = None,
        planned_divine_legacy_interval: int | None = None,
    ) -> dict[str, Any]:
        acc = self._merge_account(account_state)
        budget = acc["rune_points_max"] if max_points is None else int(max_points)
        v_max = int(acc["versatility_slots_max"])
        t_max = int(acc["tenacity_slots_max"])
        locked_set = set(acc["locked_runes"])

        errors: list[str] = []
        warnings: list[str] = []
        patch_notes: list[str] = []
        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()
        locked_found: list[str] = []
        blocked_by_patch = False

        points_used = 0
        v_used = 0
        t_used = 0

        for raw in runes:
            rid = self._resolve_rune_id(raw)
            if rid is None:
                errors.append(message("Unknown rune: {}", f'{raw!r}'))
                continue
            if rid in seen:
                errors.append(message("Duplicate rune in set: {}", self.runes[rid]['name']))
                continue
            seen.add(rid)
            info = self.runes[rid]
            cost = int(info["cost"])
            group = info["slot_group"]
            points_used += cost
            if group == "versatility":
                v_used += 1
            else:
                t_used += 1

            is_locked = rid in locked_set
            if is_locked:
                locked_found.append(info["name"])
                errors.append(
                    message("Locked rune: {} ({}). Use a spare test preset to keep your main preset intact.", info['name'], info.get('unlock_requirement', message('unlock required')))
                )

            resolved.append({
                "id": rid,
                "name": info["name"],
                "slot_group": group,
                "ui_category": info["ui_category"],
                "cost": cost,
                "locked": is_locked,
            })

        if points_used > budget:
            errors.append(
                message("Rune point limit exceeded: {}/{} points used.", points_used, budget)
            )
        if v_used > v_max:
            errors.append(
                message("Too many Versatility runes (top gears): {}/{} slots.", v_used, v_max)
            )
        if t_used > t_max:
            errors.append(
                message("Too many Tenacity runes: {}/{} slots.", t_used, t_max)
            )

        metrics = self.compute_skill_type_metrics(active_skills)
        exec_bonus_pct: float | None = None

        # 1.5d2 Patch Guards
        if "generalist" in seen:
            req_types = int(self.patch_rules["generalist"]["min_distinct_skill_types"])
            if active_skills:
                if metrics["distinct_skill_types"] < req_types:
                    blocked_by_patch = True
                    errors.append(
                        message(
                            "Patch 1.5d2 restriction: Generalist requires at least {} distinct skill types (+80%). This set has only {}.",
                            req_types,
                            metrics['distinct_skill_types'],
                        )
                    )
                else:
                    patch_notes.append(
                        message("1.5d2 Generalist active: {} >= {} types (+80%).", metrics['distinct_skill_types'], req_types)
                    )
            else:
                if character_stage == "early":
                    blocked_by_patch = True
                    errors.append(
                        message(
                            "Patch 1.5d2 restriction: Generalist requires {} types and is unsuitable for early characters.",
                            req_types,
                        )
                    )
                else:
                    warnings.append(
                        message("1.5d2 Generalist needs {} distinct skill types to work. Check before starting.", req_types)
                    )

        if "synchrony" in seen:
            if active_skills:
                patch_notes.append(
                    message(
                        "1.5d2 Synchrony: {} repeats -> +{}% damage (cap +30%).",
                        metrics['repeated_skill_types'],
                        f"{metrics['synchrony_bonus_pct']:.1f}",
                    )
                )
                if metrics["repeated_skill_types"] < 4:
                    warnings.append(
                        message(
                            "With {} repeats, Synchrony grants only +{}% for 2 points.",
                            metrics['repeated_skill_types'],
                            f"{metrics['synchrony_bonus_pct']:.1f}",
                        )
                    )
            else:
                patch_notes.append(self.patch_rules["synchrony"]["note"])

        if "executioner" in seen:
            per_debuff = float(self.patch_rules["executioner"]["bonus_per_distinct_debuff_pct"])
            patch_notes.append(self.patch_rules["executioner"]["warning"])
            if distinct_debuffs is not None:
                exec_bonus_pct = round(max(0, distinct_debuffs) * per_debuff, 2)
                if distinct_debuffs < 3:
                    warnings.append(
                        message(
                            "1.5d2 Executioner: Only {} distinct debuff types -> +{}% (counts types regardless of Bleed stacks).",
                            distinct_debuffs,
                            f'{exec_bonus_pct:.1f}',
                        )
                    )

        if "multi_cast_mastery" in seen:
            patch_notes.append(self.patch_rules["multicast_mastery"]["warning"])

        if "divine_legacy" in seen:
            patch_notes.append(self.patch_rules["divine_legacy"]["warning"])
            if planned_divine_legacy_interval is not None and planned_divine_legacy_interval != 30:
                warnings.append(
                    message(
                        "1.5d2 correction: Divine Legacy triggers every 30 levels instead of every {} levels.",
                        planned_divine_legacy_interval,
                    )
                )

        # Stage-specific rune guards
        if character_stage == "early":
            if "weapon_expert" in seen:
                warnings.append(
                    message("Early character: Use Weapon Expert only if weapon 2+ or a useful second weapon skill is unlocked.")
                )
            if "reckless_abandon" in seen:
                warnings.append(
                    message("Early character: Reckless Abandon increases incoming damage and makes leveling riskier.")
                )

        metrics["executioner_bonus_pct"] = exec_bonus_pct
        valid = len(errors) == 0

        return {
            "valid": valid,
            "blocked_by_patch_1_5d2": blocked_by_patch,
            "points_used": points_used,
            "points_max": budget,
            "points_remaining": budget - points_used,
            "versatility_slots_used": v_used,
            "versatility_slots_max": v_max,
            "tenacity_slots_used": t_used,
            "tenacity_slots_max": t_max,
            "resolved_runes": resolved,
            "locked_runes_found": locked_found,
            "errors": errors,
            "warnings": warnings,
            "patch_notes_1_5d2": patch_notes,
            "synergy_metrics": metrics,
            "preset_guidance": (
                message("Test changes in a spare preset to preserve the main preset.")
            ),
        }

    def get_meta_summary(self) -> dict[str, Any]:
        """Compact 1.5d2 meta classification vs outdated pre-1.5d guides."""
        return {
            "patch": self.data["meta_overview_1_5d2"]["patch"],
            "real_1_5d2_meta": list(self.data["meta_overview_1_5d2"]["real_1_5d2_meta"]),
            "outdated_pre_1_5d_traps": list(self.data["meta_overview_1_5d2"]["outdated_pre_1_5d_traps"]),
            "tier_list_context": dict(self.data["meta_overview_1_5d2"].get("tier_list_context", {})),
            "mode_benchmarks": dict(self.data.get("mode_benchmarks", {})),
            "patch_rules_1_5d2": dict(self.patch_rules),
        }

    # ------------------------------------------------------------------
    # 3. In-Run Offer Scoring API (score_offer)
    # ------------------------------------------------------------------
    def _normalize_offer_item(self, item: Any, active_canonical: tuple[str, ...]) -> dict[str, Any]:
        if isinstance(item, str):
            raw_name = item.strip()
            obj: dict[str, Any] = {"name": raw_name}
        elif isinstance(item, dict):
            obj = dict(item)
            raw_name = str(obj.get("name") or obj.get("title") or "").strip()
        else:
            raw_name = str(getattr(item, "name", "")).strip()
            obj = {
                "name": raw_name,
                "kind": getattr(item, "kind", None),
                "delta": getattr(item, "delta", None),
                "targets": getattr(item, "targets", ()),
                "effect": getattr(item, "effect", ""),
                "source_type": getattr(item, "source_type", None) or getattr(item, "trigger", None),
                "target_type": getattr(item, "target_type", None),
                "rarity": getattr(item, "rarity", None),
            }

        # Fast O(1) exact lookup first, then layered SynergyCatalog normalizer on miss
        direct_entry = self.cards_by_id.get(raw_name)
        if direct_entry is None:
            direct_entry = self.cards_by_key.get(norm(raw_name))
        if direct_entry is None:
            stripped_raw = norm(raw_name.strip("()[]{}<>|/:;,.~\"'‘’“”+·• "))
            if stripped_raw:
                direct_entry = self.cards_by_key.get(stripped_raw)

        norm_info: dict[str, Any] | None = None
        if direct_entry is not None:
            resolved = direct_entry
            resolution_tier = (
                "verified_409"
                if (
                    self.synergy_catalog is not None
                    and resolved["id"] in self.synergy_catalog.recognized_409_ids
                )
                else ("unholy_cathedral" if resolved["kind"] == "special" else "curated_extended")
            )
            in_catalog = resolved["kind"] != "special" or resolved["source"] == "unholy_cathedral"
            norm_scope = ""
            norm_src = ""
            norm_dst = ""
            matched_keyword = ""
            canonical_name = resolved["name"]
            card_id = resolved["id"]
        elif self.synergy_catalog is not None:
            norm_info = self.synergy_catalog.normalize_title(raw_name)
            if norm_info["matched"]:
                resolved = norm_info["entry"]
                resolution_tier = norm_info["resolution_tier"]
                in_catalog = bool(norm_info["in_catalog"])
                norm_scope = norm_info["scope_type"]
                norm_src = norm_info["source_type"]
                norm_dst = norm_info["target_type"]
                matched_keyword = norm_info["matched_keyword"]
                canonical_name = norm_info["canonical_base"] or norm_info["name"]
                card_id = norm_info["id"] or norm(canonical_name).replace(" ", "_")
            else:
                resolved = None
                resolution_tier = "unknown"
                in_catalog = False
                norm_scope = ""
                norm_src = ""
                norm_dst = ""
                matched_keyword = ""
                canonical_name = raw_name
                card_id = norm(raw_name).replace(" ", "_")
        else:
            from synergy_catalog import _match_keyword_fallback, _parse_scoped_variant

            scoped = _parse_scoped_variant(raw_name)
            if scoped is not None:
                canonical_name = scoped["canonical_base"]
                resolved = self.cards_by_key.get(norm(canonical_name))
                card_id = resolved["id"] if resolved else norm(canonical_name).replace(" ", "_")
                resolution_tier = "scoped_variant"
                in_catalog = False
                norm_scope = scoped["scope_type"]
                norm_src = scoped["source_type"]
                norm_dst = scoped["target_type"]
                matched_keyword = ""
                norm_info = {"kind": "passive", "source": "scoped_alias"}
            else:
                kw = _match_keyword_fallback(raw_name)
                if kw is not None:
                    canonical_name = kw["name"]
                    resolved = None
                    card_id = f"kw_{kw['keyword']}"
                    resolution_tier = "keyword_fallback"
                    in_catalog = False
                    norm_scope = ""
                    norm_src = ""
                    norm_dst = ""
                    matched_keyword = kw["keyword"]
                    norm_info = {"kind": "passive", "source": "keyword_alias"}
                else:
                    resolved = None
                    resolution_tier = "unknown"
                    in_catalog = False
                    norm_scope = ""
                    norm_src = ""
                    norm_dst = ""
                    matched_keyword = ""
                    canonical_name = raw_name
                    card_id = norm(raw_name).replace(" ", "_")

        # Determine kind
        explicit_kind = obj.get("kind")
        if explicit_kind in ("active", "passive", "special"):
            kind = explicit_kind
        elif norm(canonical_name) in self.unholy_lookup:
            kind = "special"
            canonical_name = self.unholy_lookup[norm(canonical_name)]
        elif resolved is not None:
            kind = resolved["kind"]
        elif norm_info is not None and norm_info.get("kind") == "passive":
            kind = "passive"
        elif norm(canonical_name) in self._default_passive_weights_norm:
            kind = "passive"
        else:
            kind = "unknown"

        effect_text = str(obj.get("effect") or "")
        delta = obj.get("delta")
        if delta is None and effect_text:
            pair = _RE_DELTA_PAIR.search(effect_text)
            if pair:
                delta = int(pair.group(2)) - int(pair.group(1))
            elif "unclear" not in effect_text.casefold() and "?" not in effect_text:
                m = _RE_SINGLE_NUM.search(effect_text)
                if m:
                    delta = int(m.group(1))
                elif canonical_name == "Bloodshed":
                    mc = _RE_CHANCE_NUM.search(effect_text)
                    if mc:
                        delta = int(mc.group(1))

        # Parse targets
        raw_targets = obj.get("targets") or ()
        if isinstance(raw_targets, str):
            raw_targets = (raw_targets,)
        targets = tuple(self._canonical_name(t) for t in raw_targets if t)

        # Parse Skill Chain direction (prefer explicit fields, then title-parsed, then effect text)
        source_type = obj.get("source_type") or obj.get("trigger") or norm_src or ""
        target_type = obj.get("target_type") or norm_dst or ""
        if canonical_name == "Skill Chain" and (not source_type or not target_type) and effect_text:
            rev = _RE_CHAIN_REV.search(effect_text)
            fwd = _RE_CHAIN_ARROW.search(effect_text)
            if rev:
                a, b = rev.group(1).casefold(), rev.group(2).casefold()
                if a in _KNOWN_SKILL_TYPES and b in _KNOWN_SKILL_TYPES:
                    source_type, target_type = b.title(), a.title()
            elif fwd:
                a, b = fwd.group(1).casefold(), fwd.group(2).casefold()
                if a in _KNOWN_SKILL_TYPES and b in _KNOWN_SKILL_TYPES:
                    source_type, target_type = a.title(), b.title()

        # Infer type-scoped passive targets (e.g., "Chaos Damage Increase", "Attack Speed (Missile)")
        scope_type = str(obj.get("scope_type") or norm_scope or "")
        if canonical_name == "Skill Chain":
            scope_type = ""
        if not scope_type and kind == "passive" and not targets and effect_text:
            if canonical_name in SKILL_SCOPED_PASSIVES or canonical_name == "Multi Cast":
                for t, rx in _SCOPE_WORD_RES:
                    if t == "area" and canonical_name == "Area of Effect":
                        if not re.search(r"\barea\s+(?:skill|type|tag)s?\b", effect_text, re.IGNORECASE):
                            continue
                    if rx.search(effect_text):
                        scope_type = t.title()
                        break

        dead_scope = False
        if kind == "passive" and not targets and scope_type and active_canonical:
            s_low = scope_type.casefold()
            targets = tuple(
                s for s in active_canonical
                if any(t.casefold() == s_low for t in self.get_skill_types(s))
            )
            if not targets:
                dead_scope = True

        return {
            "raw_name": raw_name,
            "name": canonical_name,
            "id": card_id,
            "kind": kind,
            "delta": delta,
            "targets": targets,
            "scope_type": scope_type,
            "dead_scope": dead_scope,
            "source_type": str(source_type).strip().title() if source_type else "",
            "target_type": str(target_type).strip().title() if target_type else "",
            "rarity": str(obj.get("rarity") or "").strip().casefold(),
            "effect": effect_text,
            "in_catalog": in_catalog,
            "resolution_tier": resolution_tier,
            "matched_keyword": matched_keyword,
        }

    def _score_single_card(
        self,
        card: dict[str, Any],
        *,
        build_id: str,
        build: dict[str, Any],
        bidx: dict[str, Any],
        character_stage: str,
        goal: str,
        active_canonical: tuple[str, ...],
        active_set: frozenset[str],
        free_slots: int,
        hp_percent: float,
        current_crit_chance: float,
        level: int,
        owned_tags: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        name = card["name"]
        kind = card["kind"]
        warnings: list[str] = []
        affected: list[str] = []
        low_hp = hp_percent <= LOW_HP_CAUTIOUS_PCT
        critical_hp = hp_percent <= LOW_HP_CRITICAL_PCT

        syn_info: dict[str, Any] = (
            self.synergy_catalog.score_card_synergy(
                name,
                build_skill_types=bidx["synergy_types"],
                build_archetypes=bidx["synergy_archetypes"],
                build_statuses=bidx["status_synergies"],
                owned_skills=active_canonical,
                owned_tags=owned_tags,
            )
            if self.synergy_catalog is not None
            else {"resolved": False, "source": "unknown", "tag_overlap": (), "archetype_overlap": (), "status_overlap": (), "bar_tag_overlap": 0, "synergy_score": 0.0}
        )
        syn_source = syn_info["source"] if syn_info["resolved"] else ("unholy_cathedral" if kind == "special" else "unknown")
        syn_score = float(syn_info["synergy_score"])

        # 1. Unholy Cathedral special cards
        if kind == "special" and name in self.unholy_specials:
            spec = self.unholy_specials[name]
            score = float(spec["base_score"])
            reason = spec["reason"]
            if name == "Touch of Wrath":
                if low_hp:
                    score -= 26.0
                    reason = message("Avoid Touch of Wrath (-20 armor) at low HP. Touch of Evil is safer.")
                elif character_stage == "early" or goal == "high_curse_push":
                    score -= 14.0
                    reason = message("Touch of Wrath (-20 armor) is risky early or at high Curse. Prefer Touch of Evil.")
            elif name == "Touch of Decadence" and critical_hp:
                score = 96.0
                reason = message("Critical HP: +40% movement speed from Touch of Decadence helps you dodge.")
            return {
                "name": name,
                "canonical_id": card["id"],
                "kind": kind,
                "score": round(score, 2),
                "affected_skills": list(active_canonical),
                "warnings": warnings,
                "reason": reason,
                "off_build_filler": False,
                "source": syn_source,
                "synergy_score": syn_score,
            }

        # 2. Active skill cards
        if kind == "active":
            if name in active_set:
                return {
                    "name": name,
                    "canonical_id": card["id"],
                    "kind": kind,
                    "score": 0.0,
                    "affected_skills": [name],
                    "warnings": warnings,
                    "reason": message("{} is already on the bar.", name),
                    "off_build_filler": True,
                    "source": syn_source,
                    "synergy_score": syn_score,
                }
            if free_slots <= 0:
                return {
                    "name": name,
                    "canonical_id": card["id"],
                    "kind": kind,
                    "score": 0.0,
                    "affected_skills": [name],
                    "warnings": warnings,
                    "reason": message("All six active slots are full. Check before swapping."),
                    "off_build_filler": True,
                    "source": syn_source,
                    "synergy_score": syn_score,
                }

            # Free slot available: classify against build profile
            if name in bidx["starter"] or name in bidx["core_rank"]:
                rank_idx = bidx["core_rank"].get(name, 0)
                score = 96.0 - rank_idx * 2.0
                skill_types_low = {t.casefold() for t in self.get_skill_types(name)}
                if character_stage == "early" and "area" in skill_types_low:
                    score += 3.0
                reason = message("Core skill for {} ({}) in an open slot.", build['weapon'], build['archetype'])
                off_build = False
            elif low_hp and name in DEFENSIVE_ACTIVES:
                score = 88.0
                reason = message("Low HP ({}%). {} provides immediate defense in an open slot.", f'{hp_percent:.0f}', name)
                off_build = False
            elif name in bidx["fallback_rank"]:
                rank_idx = bidx["fallback_rank"][name]
                score = 78.0 - rank_idx * 2.0
                reason = message("Suitable fallback skill for {} in an open slot.", build['weapon'])
                off_build = False
            elif name in bidx["avoid"]:
                score = 15.0
                reason = message("Off-build filler ({}) for {}. Save the open slot.", name, build['weapon'])
                warnings.append(message("{} does not fit build {}.", name, build_id))
                off_build = True
            else:
                # Full 409-card tag, archetype & status synergy evaluation
                skill_types_low = {t.casefold() for t in self.get_skill_types(name)}
                tag_overlap = syn_info["tag_overlap"] if syn_info["resolved"] else tuple(sorted(skill_types_low & bidx["synergy_types"]))
                arch_overlap = syn_info["archetype_overlap"]
                stat_overlap = syn_info["status_overlap"]
                if len(tag_overlap) >= 2 or (
                    len(tag_overlap) >= 1 and len(arch_overlap) >= 2 and syn_score >= 26.0
                ):
                    score = min(
                        70.0,
                        48.0 + syn_score * 0.55 + (6.0 if character_stage == "early" and "area" in skill_types_low else 0.0),
                    )
                    matched_labels = ", ".join(t.title() for t in (tag_overlap or arch_overlap))
                    reason = message("Matching tags ({}) for {}.", matched_labels, build['weapon'])
                    off_build = False
                elif len(tag_overlap) >= 1 or (len(arch_overlap) >= 2 and syn_score >= 18.0):
                    score = min(44.0, 26.0 + syn_score * 0.50)
                    matched_labels = ", ".join(t.title() for t in (tag_overlap or arch_overlap or stat_overlap))
                    reason = message("Partial synergy ({}), weaker than core skills. Consider a reroll.", matched_labels)
                    warnings.append(message("{} has only weak synergy with {}.", name, build_id))
                    off_build = True
                else:
                    score = 16.0 if (self.synergy_catalog and self.synergy_catalog.is_nuisance(name)) else 24.0
                    reason = message("Weak off-build skill ({}) with little synergy. Consider a reroll or passive.", name)
                    warnings.append(message("{} lacks sufficient synergy with {}.", name, build_id))
                    off_build = True

            # On critical HP, slightly damp offensive active picks so immediate survival passives can win
            if critical_hp and name not in DEFENSIVE_ACTIVES and not off_build:
                score -= 12.0

            return {
                "name": name,
                "canonical_id": card["id"],
                "kind": kind,
                "score": round(score, 2),
                "affected_skills": [name],
                "warnings": warnings,
                "reason": reason,
                "off_build_filler": off_build,
                "source": syn_source,
                "synergy_score": syn_score,
            }

        # 3. Passive cards
        if kind != "passive":
            return {
                "name": name or message("Unknown"),
                "canonical_id": card["id"],
                "kind": "unknown",
                "score": None,
                "affected_skills": [],
                "warnings": [message("Unknown card. Check recognition.")],
                "reason": message("Unknown card. Review manually."),
                "off_build_filler": False,
                "in_catalog": bool(card.get("in_catalog", False)),
                "resolution_tier": card.get("resolution_tier", "unknown"),
            }

        # Dead type-scoped passive (0 matching active skills on bar)
        if card.get("dead_scope") and card.get("scope_type") and name != "Skill Chain":
            sc_label = card["scope_type"]
            return {
                "name": name,
                "canonical_id": card["id"],
                "kind": kind,
                "score": 12.0,
                "affected_skills": [],
                "warnings": [message("No active {} skill on the bar.", sc_label)],
                "reason": message("{} ({}) affects no active skills on your bar.", name, sc_label),
                "off_build_filler": False,
                "source": syn_source,
                "synergy_score": syn_score,
                "in_catalog": bool(card.get("in_catalog", False)),
                "resolution_tier": card.get("resolution_tier", "scoped_variant"),
            }

        # 1.5d2 Skill Chain strict validation
        if name == "Skill Chain":
            src = card["source_type"]
            dst = card["target_type"]
            if not src or not dst:
                warnings.append(
                    message("1.5d2 Skill Chain needs a direction (source -> target) for scoring.")
                )
                return {
                    "name": name,
                    "canonical_id": card["id"],
                    "kind": kind,
                    "score": None,
                    "affected_skills": [],
                    "warnings": warnings,
                    "reason": message("Skill Chain direction missing (source -> target). Abstain."),
                    "off_build_filler": False,
                    "source": syn_source,
                    "synergy_score": syn_score,
                }
            src_skills = [
                s for s in active_canonical
                if any(t.casefold() == src.casefold() for t in self.get_skill_types(s))
            ]
            dst_skills = [
                s for s in active_canonical
                if any(t.casefold() == dst.casefold() for t in self.get_skill_types(s))
            ]
            affected = list(dict.fromkeys(src_skills + dst_skills))
            if active_canonical and (not src_skills or not dst_skills):
                warnings.append(
                    message("Skill Chain {} -> {} lacks the source or target type on the bar.", src, dst)
                )
                return {
                    "name": f"{name} ({src} -> {dst})",
                    "canonical_id": card["id"],
                    "kind": kind,
                    "score": 12.0,
                    "affected_skills": affected,
                    "warnings": warnings,
                    "reason": message("Inactive Skill Chain ({} -> {}). Both types must be active.", src, dst),
                    "off_build_filler": False,
                    "source": syn_source,
                    "synergy_score": syn_score,
                }
            expected_chances = self.patch_rules["skill_chain"]["chances_by_rarity_pct"]
            rarity = card["rarity"]
            delta = card["delta"]
            if rarity in expected_chances and delta is not None and int(delta) != expected_chances[rarity]:
                warnings.append(
                    message("1.5d2 Skill Chain ({}) expects {}%, display shows {}%.", rarity, expected_chances[rarity], delta)
                )
            base = bidx["passive_weights"].get(norm(name), 56.0)
            score = base
            if character_stage == "early":
                score -= 22.0
                warnings.append(
                    message("Early game: Skill Chain needs a developed bar. Prefer frequency or area.")
                )
            else:
                if delta is not None and delta > 0:
                    score += min(12.0, float(delta) * 0.5)
                if len(src_skills) >= 2 and len(dst_skills) >= 2:
                    score += 6.0
                elif len(src_skills) >= 2:
                    score += 3.0
            warnings.append(
                message("Skills triggered by Skill Chain cannot multicast in 1.5d2.")
            )
            return {
                "name": f"{name} ({src} -> {dst})",
                "canonical_id": card["id"],
                "kind": kind,
                "score": round(score, 2),
                "affected_skills": affected,
                "warnings": warnings,
                "reason": (
                    message(
                        "Skill Chain {} ({}) -> {} ({}) grants an extra trigger without Multicast on the target skill.",
                        src,
                        len(src_skills),
                        dst,
                        len(dst_skills),
                    )
                ),
                "off_build_filler": False,
                "source": syn_source,
                "synergy_score": syn_score,
            }

        # Standard passives
        n_key = norm(name)
        explicit_weight = n_key in bidx["passive_weights"]
        base = bidx["passive_weights"].get(
            n_key, self._default_passive_weights_norm.get(n_key, 48.0)
        )
        score = base
        delta = card["delta"]

        # Apply status/archetype synergy bonus for curated 1.5d2 passives without explicit override
        if not explicit_weight and syn_info["resolved"]:
            if syn_info["status_overlap"]:
                score += min(10.0, len(syn_info["status_overlap"]) * 5.0)
            if syn_info["archetype_overlap"]:
                score += min(6.0, len(syn_info["archetype_overlap"]) * 3.0)

        # Resolve affected skills
        if card["targets"]:
            affected = [t for t in card["targets"] if not active_set or t in active_set]
            if active_set and not affected and name in SKILL_SCOPED_PASSIVES:
                # Target skill not in active bar -> useless
                return {
                    "name": name,
                    "canonical_id": card["id"],
                    "kind": kind,
                    "score": 10.0,
                    "affected_skills": [],
                    "warnings": [message("Target skill for {} is missing from the bar.", name)],
                    "reason": message("{} affects no active skill on your bar.", name),
                    "off_build_filler": False,
                    "source": syn_source,
                    "synergy_score": syn_score,
                }
        else:
            affected = list(active_canonical)

        # Delta & breadth scaling
        if isinstance(delta, (int, float)) and delta > 0:
            score += min(16.0, float(delta) * 0.35)
        if card["targets"]:
            if len(affected) >= 4:
                score += 14.0
            elif len(affected) == 3:
                score += 8.0
            elif len(affected) == 2:
                score += 4.0
            elif len(affected) == 1:
                only = affected[0]
                if only in bidx["starter"] or only in bidx["core_rank"]:
                    score += 3.0
                elif only in bidx["avoid"]:
                    score -= 14.0

        # Stage-specific adjustments (early vs advanced)
        if character_stage == "early":
            if name == "Magnetic" and level <= 20:
                score += 10.0
            elif name in ("Relentless", "Cast Frequency", "Expansive", "Area of Effect", "Agile"):
                score += 5.0
            elif name == "Leviathan":
                score -= 20.0
                warnings.append(message("Early game: Leviathan lowers movement speed and makes leveling riskier."))
            elif name == "Bloodshed" and "bleed" not in build["archetype"].casefold():
                score -= 8.0
        else:
            if name in ("Lethality", "Critical Chance", "Multi Cast"):
                score += 4.0
            elif name == "Magnetic" and level >= 35:
                score -= 12.0

        # Goal-specific adjustments
        if goal == "unlock_meta_runes":
            if name == "Magnetic" and level <= 25:
                score += 8.0
            elif name in ("Relentless", "Cast Frequency", "Expansive"):
                score += 3.0
        elif goal == "farm_prestige_stones":
            if name == "Magnetic" and level <= 20:
                score += 5.0
        elif goal in ("high_curse_push", "unlock_modes"):
            if name in GLOBAL_SURVIVAL_PASSIVES:
                score += 6.0
            if name == "Leviathan":
                score -= 12.0

        # 1.5d2 Critical Chance > 100 % multi-crit note
        reason = message("{} boosts {}.", name, ', '.join(affected) if card['targets'] and affected else message('all active attacks'))
        if not card["targets"]:
            reason = {
                "Magnetic": message("More experience and a larger pickup radius."),
                "Agile": message("More movement speed for dodging."),
                "Relentless": message("Higher attack frequency."),
                "Lethality": message("Higher critical hit chance."),
                "Merciless": message("More damage on critical hits."),
                "Multi Cast": message("More frequent multicasts."),
                "Expansive": message("Attacks cover a larger area."),
                "Behemoth": message("More maximum health."),
            }.get(name, message("{} based on build weight.", name))
        if name == "Bloodshed" and not low_hp:
            if "bleed" in (bidx["synergy_archetypes"] | bidx["status_synergies"]):
                score += 6.0
                reason = message("Bleed fits the target profile.")
            elif (bidx["synergy_archetypes"] & {"physical", "projectile"}) and character_stage == "advanced":
                score += 4.0
                reason = message("Bleed complements the projectile profile.")
        if name in ("Lethality", "Critical Chance") and current_crit_chance >= 100.0:
            warnings.append(
                message(
                    "At {}% crit chance, extra chance still helps multiple crits in 1.5d2. Multicast uses separate rules.",
                    f'{current_crit_chance:.0f}',
                )
            )
            reason = message(
                "Crit chance above 100% ({}%) still scales with multiple crits in 1.5d2.",
                f'{current_crit_chance:.0f}',
            )

        # Low HP survival priority (aligned with soulstone-regeln.md)
        if low_hp:
            if name == "Agile":
                score += 48.0 if critical_hp else 38.0
                reason = message("Low HP ({}%). More movement speed helps you dodge.", f'{hp_percent:.0f}')
            elif name in ("Resilient", "Unbreakable"):
                score += 46.0 if critical_hp else 36.0
                reason = message("Low HP ({}%). More armor directly reduces damage taken.", f'{hp_percent:.0f}')
            elif name == "Indomitable":
                score += 40.0 if critical_hp else 30.0
                reason = message("Low HP ({}%). Block power protects against single damage spikes.", f'{hp_percent:.0f}')
            elif name == "Behemoth":
                score += 28.0 if critical_hp else 20.0
                reason = (
                    message("Low HP ({}%). More maximum health. Count as healing only if confirmed.", f'{hp_percent:.0f}')
                )
            elif name in FORTITUDE_SURVIVAL_PASSIVES or card.get("matched_keyword") == "fortitude":
                score += 28.0 if critical_hp else 20.0
                reason = message("Low HP ({}%). Fortitude boosts armor and resilience.", f'{hp_percent:.0f}')
            elif name == "Leviathan":
                score -= 45.0 if critical_hp else 35.0
                reason = message("Low HP ({}%). Avoid the movement penalty from Leviathan.", f'{hp_percent:.0f}')
            elif critical_hp:
                score -= 10.0

        return {
            "name": name,
            "canonical_id": card["id"],
            "kind": kind,
            "score": round(score, 2),
            "affected_skills": affected,
            "warnings": warnings,
            "reason": reason,
            "off_build_filler": False,
            "source": syn_source,
            "synergy_score": syn_score,
            "in_catalog": bool(card.get("in_catalog", False)),
            "resolution_tier": card.get("resolution_tier", "unknown"),
        }

    def score_offer(
        self,
        offers: list[Any] | tuple[Any, ...],
        *,
        character: str = "sentinel",
        character_stage: str = "advanced",
        build_id: str | None = None,
        goal: str = "farm_prestige_stones",
        active_skills: list[str] | tuple[str, ...] = (),
        free_slots: int | None = None,
        hp_percent: float = 100.0,
        rerolls_left: int = 0,
        passive_available: bool = False,
        current_crit_chance: float = 0.0,
        level: int = 1,
    ) -> dict[str, Any]:
        if goal not in VALID_GOALS:
            raise ValueError(message("Unknown goal {}. Allowed: {}", f'{goal!r}', VALID_GOALS))
        if character_stage not in VALID_STAGES:
            raise ValueError(message("Unknown character_stage {}. Allowed: {}", f'{character_stage!r}', VALID_STAGES))

        active_canonical = tuple(self._canonical_name(s) for s in active_skills if s)
        active_set = frozenset(active_canonical)
        if free_slots is None:
            free_slots = max(0, 6 - len(active_canonical))
        else:
            free_slots = max(0, int(free_slots))

        resolved_build_id, build = self.get_build_profile(
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            active_skills=active_canonical,
        )
        bidx = self._build_index[resolved_build_id]

        normalized = [self._normalize_offer_item(o, active_canonical) for o in offers]
        owned_tags = (
            self.synergy_catalog.compute_bar_tags(active_canonical)
            if self.synergy_catalog is not None
            else None
        )
        card_scores: list[dict[str, Any]] = []
        all_warnings: list[str] = []

        for idx, card in enumerate(normalized):
            scored = self._score_single_card(
                card,
                build_id=resolved_build_id,
                build=build,
                bidx=bidx,
                character_stage=character_stage,
                goal=goal,
                active_canonical=active_canonical,
                active_set=active_set,
                free_slots=free_slots,
                hp_percent=float(hp_percent),
                current_crit_chance=float(current_crit_chance),
                level=int(level),
                owned_tags=owned_tags,
            )
            scored["scope_type"] = card["scope_type"]
            scored.setdefault("in_catalog", bool(card.get("in_catalog", False)))
            scored.setdefault("resolution_tier", card.get("resolution_tier", "unknown"))
            scored["position"] = POSITIONS[idx] if idx < 3 else f"slot_{idx}"
            scored["position_de"] = message(POSITION_LABELS[idx]) if idx < 3 else message("Slot {}", idx + 1)
            card_scores.append(scored)
            for w in scored["warnings"]:
                if w not in all_warnings:
                    all_warnings.append(w)

        valid_entries = [
            (i, row) for i, row in enumerate(card_scores) if row["score"] is not None
        ]

        recommendation = "abstain"
        chosen_index = -1
        chosen_card: str | None = None
        score_delta = 0.0
        affected_skills: list[str] = []
        learning_tip_de = message("Unclear offer. Review manually before choosing.")

        if not valid_entries:
            learning_tip_de = (
                all_warnings[0]
                if all_warnings
                else message("No card could be scored reliably. Abstain.")
            )
        else:
            all_active = all(c["kind"] == "active" for c in normalized)
            ranked = sorted(valid_entries, key=lambda pair: pair[1]["score"], reverse=True)
            best_idx, best_row = ranked[0]
            second_score = ranked[1][1]["score"] if len(ranked) >= 2 else 0.0

            # Full bar (6/6) with only active skills offered
            if all_active and free_slots == 0 and best_row["score"] <= 0.0:
                if passive_available:
                    recommendation = "press_t"
                    learning_tip_de = (
                        message("All six slots are full. Press T to switch to passives and save rerolls.")
                    )
                elif rerolls_left > 0:
                    recommendation = "reroll"
                    learning_tip_de = (
                        message("All six slots are full and only active skills are offered. Reroll to avoid an uncertain swap.")
                    )
                else:
                    recommendation = "abstain"
                    learning_tip_de = (
                        message("All six slots are full. Check manually for a worthwhile swap.")
                    )
            # Off-build filler protection when slots are still free!
            elif all_active and best_row["score"] < OFF_BUILD_MIN_SCORE:
                off_names = ", ".join(r["name"] for r in card_scores)
                score_delta = round(best_row["score"] - OFF_BUILD_MIN_SCORE, 2)
                if rerolls_left > 0:
                    recommendation = "reroll"
                    learning_tip_de = (
                        message(
                            "For {}, skip {} and reroll ({} left) to save the open slots.",
                            build['weapon'],
                            off_names,
                            rerolls_left,
                        )
                    )
                elif passive_available:
                    recommendation = "press_t"
                    learning_tip_de = (
                        message(
                            "For {}, no rerolls remain. Press T to switch to passives and skip {}.",
                            build['weapon'],
                            off_names,
                        )
                    )
                else:
                    recommendation = "abstain"
                    learning_tip_de = (
                        message(
                            "For {}, only weak off-build skills ({}) remain. Save space for core skills.",
                            build['weapon'],
                            off_names,
                        )
                    )
            else:
                # Check tie among top valid cards
                top_ties = [
                    i for i, row in valid_entries if abs(row["score"] - best_row["score"]) < 1e-6
                ]
                if len(top_ties) > 1:
                    recommendation = "abstain"
                    score_delta = 0.0
                    learning_tip_de = (
                        message("Several cards tied. Choose based on current enemies.")
                    )
                elif best_idx < 3:
                    recommendation = POSITIONS[best_idx]
                    chosen_index = best_idx
                    chosen_card = best_row["name"]
                    score_delta = round(best_row["score"] - second_score, 2)
                    affected_skills = list(best_row["affected_skills"])
                    learning_tip_de = best_row["reason"]
                    if best_row["warnings"] and best_row["warnings"][0] not in learning_tip_de:
                        learning_tip_de = f"{learning_tip_de} {best_row['warnings'][0]}"

        hud_pick = (
            "T · Passive Upgrades"
            if recommendation == "press_t"
            else (
                "Reroll"
                if recommendation == "reroll"
                else (
                    f"{message(POSITION_LABELS[chosen_index])} · {chosen_card}"
                    if chosen_index >= 0 and chosen_card
                    else message("No recommendation")
                )
            )
        )

        return {
            "recommendation": recommendation,
            "chosen_index": chosen_index,
            "chosen_card": chosen_card,
            "score_delta": score_delta,
            "affected_skills": affected_skills,
            "learning_tip_de": learning_tip_de,
            "build_id": resolved_build_id,
            "character": character,
            "character_stage": character_stage,
            "goal": goal,
            "free_slots": free_slots,
            "card_scores": card_scores,
            "patch_warnings": all_warnings,
            "hud": {
                "pick": hud_pick,
                "index": chosen_index,
                "reason": learning_tip_de,
                "titles": [r["name"] for r in card_scores],
                "names": [r["name"] for r in card_scores],
                "rows": [
                    {
                        "name": r["name"],
                        "target": ", ".join(r["affected_skills"]) if r["kind"] == "passive" else "",
                        "active": r["kind"] == "active",
                        "score": r["score"],
                        "why": r["reason"],
                    }
                    for r in card_scores
                ],
            },
        }

    def recommend_action(
        self,
        offers: list[Any] | tuple[Any, ...],
        *,
        character: str = "sentinel",
        character_stage: str = "advanced",
        build_id: str | None = None,
        goal: str = "farm_prestige_stones",
        owned_skills: list[str] | tuple[str, ...] = (),
        free_slots: int | None = None,
        hp_ratio: float | None = None,
        hp_percent: float | None = None,
        rerolls_left: int = 0,
        banishes_left: int = 0,
        locks_left: int = 0,
        can_switch_passive: bool = False,
        banished_cards: tuple[str, ...] | list[str] | set[str] | frozenset[str] = (),
        locked_slots: tuple[Any, ...] | list[Any] | set[Any] | frozenset[Any] = (),
        cathedral_cycle: int | None = None,
        current_crit_chance: float = 0.0,
        level: int = 1,
        prefer_banish_nuisance: bool = False,
    ) -> StrategyDecision:
        """Delegate full run-phase & Reroll/Banish/Lock decision to ``RunStrategyEngine``."""
        return self.strategy_engine.recommend_action(
            offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            goal=goal,
            owned_skills=owned_skills,
            free_slots=free_slots,
            hp_ratio=hp_ratio,
            hp_percent=hp_percent,
            rerolls_left=rerolls_left,
            banishes_left=banishes_left,
            locks_left=locks_left,
            can_switch_passive=can_switch_passive,
            banished_cards=banished_cards,
            locked_slots=locked_slots,
            cathedral_cycle=cathedral_cycle,
            current_crit_chance=current_crit_chance,
            level=level,
            prefer_banish_nuisance=prefer_banish_nuisance,
        )


_DEFAULT_ADVISOR: ProgressionAdvisor | None = None


def get_advisor() -> ProgressionAdvisor:
    global _DEFAULT_ADVISOR
    if _DEFAULT_ADVISOR is None:
        _DEFAULT_ADVISOR = ProgressionAdvisor()
    return _DEFAULT_ADVISOR


def plan_next_step(
    goal: str,
    account_state: dict[str, Any] | None = None,
    *,
    material_need: bool = False,
    titan_hunt_unlocked: bool = False,
    mode: str | None = None,
) -> dict[str, Any]:
    return get_advisor().plan_next_step(
        goal,
        account_state=account_state,
        material_need=material_need,
        titan_hunt_unlocked=titan_hunt_unlocked,
        mode=mode,
    )


def resolve_skill_icon(name: str) -> dict[str, Any]:
    return get_advisor().resolve_skill_icon(name)


def validate_runes(
    runes: list[str] | tuple[str, ...],
    *,
    max_points: int | None = None,
    active_skills: list[str] | tuple[str, ...] = (),
    distinct_debuffs: int | None = None,
    character_stage: str = "advanced",
    account_state: dict[str, Any] | None = None,
    planned_divine_legacy_interval: int | None = None,
) -> dict[str, Any]:
    return get_advisor().validate_runes(
        runes,
        max_points=max_points,
        active_skills=active_skills,
        distinct_debuffs=distinct_debuffs,
        character_stage=character_stage,
        account_state=account_state,
        planned_divine_legacy_interval=planned_divine_legacy_interval,
    )


def get_meta_summary() -> dict[str, Any]:
    return get_advisor().get_meta_summary()


def compare_curse_setup(
    current_bonus_pct: float = 420.0,
    target_bonus_pct: float = 600.0,
    target_minor_stones_pct: float = 365.0,
) -> dict[str, Any]:
    return get_advisor().compare_curse_setup(
        current_bonus_pct=current_bonus_pct,
        target_bonus_pct=target_bonus_pct,
        target_minor_stones_pct=target_minor_stones_pct,
    )


def score_offer(
    offers: list[Any] | tuple[Any, ...],
    *,
    character: str = "sentinel",
    character_stage: str = "advanced",
    build_id: str | None = None,
    goal: str = "farm_prestige_stones",
    active_skills: list[str] | tuple[str, ...] = (),
    free_slots: int | None = None,
    hp_percent: float = 100.0,
    rerolls_left: int = 0,
    passive_available: bool = False,
    current_crit_chance: float = 0.0,
    level: int = 1,
) -> dict[str, Any]:
    return get_advisor().score_offer(
        offers,
        character=character,
        character_stage=character_stage,
        build_id=build_id,
        goal=goal,
        active_skills=active_skills,
        free_slots=free_slots,
        hp_percent=hp_percent,
        rerolls_left=rerolls_left,
        passive_available=passive_available,
        current_crit_chance=current_crit_chance,
        level=level,
    )


def recommend_action(
    offers: list[Any] | tuple[Any, ...],
    *,
    character: str = "sentinel",
    character_stage: str = "advanced",
    build_id: str | None = None,
    goal: str = "farm_prestige_stones",
    owned_skills: list[str] | tuple[str, ...] = (),
    free_slots: int | None = None,
    hp_ratio: float | None = None,
    hp_percent: float | None = None,
    rerolls_left: int = 0,
    banishes_left: int = 0,
    locks_left: int = 0,
    can_switch_passive: bool = False,
    banished_cards: tuple[str, ...] | list[str] | set[str] | frozenset[str] = (),
    locked_slots: tuple[Any, ...] | list[Any] | set[Any] | frozenset[Any] = (),
    cathedral_cycle: int | None = None,
    current_crit_chance: float = 0.0,
    level: int = 1,
    prefer_banish_nuisance: bool = False,
) -> StrategyDecision:
    return get_advisor().recommend_action(
        offers,
        character=character,
        character_stage=character_stage,
        build_id=build_id,
        goal=goal,
        owned_skills=owned_skills,
        free_slots=free_slots,
        hp_ratio=hp_ratio,
        hp_percent=hp_percent,
        rerolls_left=rerolls_left,
        banishes_left=banishes_left,
        locks_left=locks_left,
        can_switch_passive=can_switch_passive,
        banished_cards=banished_cards,
        locked_slots=locked_slots,
        cathedral_cycle=cathedral_cycle,
        current_crit_chance=current_crit_chance,
        level=level,
        prefer_banish_nuisance=prefer_banish_nuisance,
    )
