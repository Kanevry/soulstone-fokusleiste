"""Reviewed offline Siege Recurve heuristics. Never infer a rune or an occupied skill."""
from functools import cache
import json
from pathlib import Path

PRIORITY = {"avoid": -1, "low": 1, "medium": 2, "high": 3}
GOALS = {"high_curse_push": "survival", "farm_prestige_stones": "damage",
         "unlock_modes": "survival_dps", "unlock_meta_runes": "survival_dps"}
LABELS = {"high_curse_push": "Überleben", "farm_prestige_stones": "Prestige",
          "unlock_modes": "Modi", "unlock_meta_runes": "Runen"}


@cache
def load_rules():
    data = json.loads(Path(__file__).with_name("strategy_sources.json").read_text(encoding="utf-8"))
    if (data["schema_version"], data["patch"], data["profile"]) != (1, "1.5d2", "sentinel_siege_recurve"):
        raise ValueError("Unpassende Strategiequelle")
    sources = {s["id"] for s in data["sources"]}
    index = {}
    seen = set()
    for rule in data["rules"]:
        if (rule["id"] in seen or rule["kind"] != "heuristic" or rule["priority"] not in PRIORITY
                or not rule["source_ids"] or not set(rule["source_ids"]) <= sources):
            raise ValueError("Ungültige Strategieregel")
        seen.add(rule["id"])
        for target in rule["targets"]:
            index.setdefault(target, []).append(rule)
    if not index:
        raise ValueError("Leere Strategiequelle")
    return index


def conditions(owned, slots_free, hp_state, cathedral):
    facts = {"open_slot" if slots_free else "full_bar"}
    if hp_state != "healthy":
        facts.add("low_hp")
    if hp_state == "critical":
        facts.add("mobility_needed")
    if cathedral:
        facts.add("cathedral_offer")
    if {"Sniper Shot", "Explosive Arrows", "Cluster Bomb"}.intersection(owned):
        facts.add("crit_source")
    if {"Explosive Arrows", "Cluster Bomb", "Frag Shot"}.intersection(owned):
        facts.add("bleed_source")
    return facts


def match(index, target, phase, goal, facts):
    best = None
    for rule in index.get(target, ()):
        if (phase not in rule["phases"] or GOALS.get(goal) not in rule["goals"]
                or not facts.issuperset(rule["requires"])):
            continue
        def rank(r):
            return (r["priority"] == "avoid", PRIORITY[r["priority"]], r["id"])
        if best is None or rank(rule) > rank(best):
            best = rule
    return best
