"""Deterministic 1.5d2 run-phase state machine & Reroll/Banish/Lock strategy engine.

Phases:
- ``EARLY_FILL``: 0..5 active slots (build core > 409-card tag/archetype synergy > anti-off-build).
- ``FULL_SCALE``: 6/6 active slots (multi-target multipliers, directional Skill Chains, status synergies).
- ``CATHEDRAL_CYCLE``: Unholy Cathedral cycles 1..4 including Touch of Evil / Decadence / Wrath.
- ``LOW_HP_SURVIVAL``: Unified HP thresholds (<= 40 % cautious, <= 30 % critical).

Designed for microsecond latency (< 100 us p50) with zero disk/SQLite I/O on the hot path.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterator

import strategy_rules
from synergy_catalog import SynergyCatalog, get_synergy_catalog, norm

# Unified survival thresholds (shared with progression_advisor.py and HUD).
LOW_HP_CAUTIOUS_RATIO = 0.40
LOW_HP_CRITICAL_RATIO = 0.30
LOW_HP_CAUTIOUS_PCT = 40.0
LOW_HP_CRITICAL_PCT = 30.0

# Local heuristics, not measured win rates. Partial matches cap at 44, strong ones start at 48.
# The passive cutoff (38) applies in every phase and has no empirical calibration.
OFF_BUILD_MIN_SCORE = 45.0
SYNERGY_FALLBACK_MIN_SCORE = 30.0
FULL_SCALE_LOW_VALUE_SCORE = 38.0
LOCK_DUAL_HIGH_MIN_SCORE = 82.0
LOCK_FULL_SCALE_MIN_SCORE = 86.0
LOCK_DUAL_MAX_GAP = 12.0

VALID_ACTIONS = frozenset({"pick", "switch_passive", "reroll", "banish", "lock", "abstain"})
CATHEDRAL_SPECIALS = frozenset({"Touch of Evil", "Touch of Decadence", "Touch of Wrath"})
FULL_SCALE_MULTIPLIERS = frozenset({
    "Multi Cast",
    "Expansive",
    "Relentless",
    "Cast Frequency",
    "Lethality",
    "Critical Chance",
    "Merciless",
    "Critical Damage",
    "Brutal Strikes",
    "Expose Weaknesses",
    "Vicious Strikes",
})
SURVIVAL_PASSIVES = frozenset({
    "Agile",
    "Resilient",
    "Unbreakable",
    "Indomitable",
    "Behemoth",
    "Swift",
})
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


class RunPhase(str, Enum):
    EARLY_FILL = "EARLY_FILL"
    FULL_SCALE = "FULL_SCALE"
    CATHEDRAL_CYCLE = "CATHEDRAL_CYCLE"
    LOW_HP_SURVIVAL = "LOW_HP_SURVIVAL"


@dataclass(frozen=True)
class StrategyDecision:
    """Structured deterministic recommendation returned by ``recommend_action``."""

    action: str
    card_index: int
    confidence: float
    score: float
    alternatives: tuple[dict[str, Any], ...]
    reason_de: str
    card_tips_de: tuple[str, ...] = ()
    card_name: str | None = None
    phase: str = RunPhase.EARLY_FILL.value
    hp_state: str = "healthy"
    build_id: str = ""
    warnings: tuple[str, ...] = ()
    budgets: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "card_index": self.card_index,
            "card_name": self.card_name,
            "phase": self.phase,
            "hp_state": self.hp_state,
            "confidence": self.confidence,
            "score": self.score,
            "alternatives": list(self.alternatives),
            "reason_de": self.reason_de,
            "card_tips_de": list(self.card_tips_de),
            "build_id": self.build_id,
            "warnings": list(self.warnings),
            "budgets": dict(self.budgets),
        }

    # Mapping convenience so callers can read decision["action"] or decision.action
    def __getitem__(self, key: str) -> Any:
        if hasattr(self, key):
            return getattr(self, key)
        raise KeyError(key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and hasattr(self, key) and not key.startswith("_")

    def keys(self) -> tuple[str, ...]:
        return (
            "action", "card_index", "card_name", "phase", "hp_state",
            "confidence", "score", "alternatives", "reason_de",
            "card_tips_de", "build_id", "warnings", "budgets",
        )

    def __iter__(self) -> Iterator[str]:
        return iter(self.keys())


def classify_hp_state(hp_ratio: float) -> str:
    """Classify HP ratio in [0.0, 1.0] using unified 40 % / 30 % thresholds."""
    if hp_ratio <= LOW_HP_CRITICAL_RATIO + 1e-9:
        return "critical"
    if hp_ratio <= LOW_HP_CAUTIOUS_RATIO + 1e-9:
        return "cautious"
    return "healthy"


def normalize_hp_ratio(hp_ratio: float | None = None, hp_percent: float | None = None) -> float:
    """Normalize either ``hp_ratio`` (0..1) or ``hp_percent`` (0..100) into [0.0, 1.0]."""
    if hp_ratio is not None:
        val = float(hp_ratio)
        if val > 1.0:
            val = val / 100.0
    elif hp_percent is not None:
        val = float(hp_percent) / 100.0
    else:
        val = 1.0
    if val < 0.0:
        return 0.0
    if val > 1.0:
        return 1.0
    return val


def determine_phase(
    *,
    owned_count: int,
    free_slots: int,
    hp_ratio: float,
    cathedral_cycle: int | None = None,
    has_cathedral_special: bool = False,
) -> tuple[RunPhase, str]:
    """Deterministic run-phase state machine."""
    hp_state = classify_hp_state(hp_ratio)
    if has_cathedral_special:
        return RunPhase.CATHEDRAL_CYCLE, hp_state
    if hp_state in ("cautious", "critical"):
        return RunPhase.LOW_HP_SURVIVAL, hp_state
    if cathedral_cycle is not None and 1 <= int(cathedral_cycle) <= 4:
        return RunPhase.CATHEDRAL_CYCLE, hp_state
    if free_slots > 0 and owned_count < 6:
        return RunPhase.EARLY_FILL, hp_state
    return RunPhase.FULL_SCALE, hp_state


def _clamp_confidence(value: float) -> float:
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return round(value, 3)


def _compute_pick_confidence(best_score: float, second_score: float, resolved: bool) -> float:
    margin = max(0.0, best_score - second_score)
    base = 0.58 if resolved else 0.42
    conf = base + min(0.32, margin * 0.014) + (0.08 if best_score >= 80.0 else 0.0)
    return _clamp_confidence(conf)


class RunStrategyEngine:
    """Fast, pure-RAM decision engine for run phases and Reroll/Banish/Lock actions."""

    def __init__(
        self,
        advisor: Any | None = None,
        synergy_catalog: SynergyCatalog | None = None,
    ) -> None:
        self._advisor = advisor
        self._rules = strategy_rules.load_rules()
        self.synergy = synergy_catalog or (
            getattr(advisor, "synergy_catalog", None) if advisor is not None else None
        ) or get_synergy_catalog()

    def _get_advisor(self) -> Any:
        if self._advisor is None:
            from progression_advisor import get_advisor
            self._advisor = get_advisor()
        return self._advisor

    def _normalize_locked(
        self,
        locked_slots: tuple[Any, ...] | list[Any] | set[Any] | frozenset[Any] | None,
        card_names: list[str],
    ) -> set[int]:
        if not locked_slots:
            return set()
        locked_indices: set[int] = set()
        locked_names: set[str] = set()
        for item in locked_slots:
            if isinstance(item, int) and not isinstance(item, bool):
                if 0 <= item < len(card_names):
                    locked_indices.add(item)
            elif isinstance(item, str) and item.strip():
                locked_names.add(norm(item))
        if locked_names:
            for idx, cname in enumerate(card_names):
                if norm(cname) in locked_names:
                    locked_indices.add(idx)
        return locked_indices

    def _normalize_banished(
        self,
        banished_cards: tuple[str, ...] | list[str] | set[str] | frozenset[str] | None,
    ) -> set[str]:
        if not banished_cards:
            return set()
        out: set[str] = set()
        for item in banished_cards:
            if not item:
                continue
            out.add(norm(item))
            resolved = self.synergy.resolve(item)
            if resolved is not None:
                out.add(norm(resolved["name"]))
                out.add(resolved["id"])
        return out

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
        """Evaluate current card offer and return a deterministic ``StrategyDecision``."""
        advisor = self._get_advisor()
        ratio = normalize_hp_ratio(hp_ratio=hp_ratio, hp_percent=hp_percent)
        hp_pct = ratio * 100.0

        owned_canonical = tuple(advisor._canonical_name(s) for s in owned_skills if s)
        slots_free = (
            max(0, 6 - len(owned_canonical))
            if free_slots is None
            else max(0, int(free_slots))
        )

        # Base deterministic offer scoring (uses 409-card SynergyCatalog under the hood)
        base_eval = advisor.score_offer(
            offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            goal=goal,
            active_skills=owned_canonical,
            free_slots=slots_free,
            hp_percent=hp_pct,
            rerolls_left=rerolls_left,
            passive_available=can_switch_passive,
            current_crit_chance=current_crit_chance,
            level=level,
        )

        resolved_build_id = base_eval["build_id"]
        build = advisor.builds[resolved_build_id]
        bidx = advisor._build_index[resolved_build_id]
        card_scores = base_eval["card_scores"]
        warnings = list(base_eval["patch_warnings"])

        has_cathedral_special = any(
            cs["kind"] == "special" or cs["name"] in CATHEDRAL_SPECIALS
            for cs in card_scores
        )
        phase, hp_state = determine_phase(
            owned_count=len(owned_canonical),
            free_slots=slots_free,
            hp_ratio=ratio,
            cathedral_cycle=cathedral_cycle,
            has_cathedral_special=has_cathedral_special,
        )

        cycle_num = int(cathedral_cycle) if cathedral_cycle is not None else 0
        banished_set = self._normalize_banished(banished_cards)
        locked_indices = self._normalize_locked(locked_slots, [cs["name"] for cs in card_scores])

        budgets = {
            "rerolls_left": int(rerolls_left),
            "banishes_left": int(banishes_left),
            "locks_left": int(locks_left),
            "can_switch_passive": bool(can_switch_passive),
            "free_slots": slots_free,
            "locked_slots": sorted(locked_indices),
        }

        rules = self._rules if resolved_build_id == "sentinel_siege_recurve" else {}
        facts = strategy_rules.conditions(owned_canonical, slots_free, hp_state,
                                          len(card_scores) == 3 and {c["name"] for c in card_scores} == CATHEDRAL_SPECIALS)

        # Enrich each card with phase adjustments, 409-card tags/archetypes, and learning tips
        alternatives: list[dict[str, Any]] = []
        card_tips: list[str] = []

        for idx, cs in enumerate(card_scores):
            cname = cs["name"]
            base_name = cname.split(" (", 1)[0] if cname.startswith("Skill Chain (") else cname
            syn_entry = self.synergy.resolve(base_name)
            score = cs["score"]
            reason = cs["reason"]
            kind = cs["kind"]
            off_build = bool(cs.get("off_build_filler", False))
            is_banished = (
                norm(base_name) in banished_set
                or cs["canonical_id"] in banished_set
            )
            is_locked = idx in locked_indices

            if score is not None:
                score = float(score)

                # Phase-specific refinements
                if phase == RunPhase.CATHEDRAL_CYCLE:
                    if cname == "Touch of Wrath" and cycle_num >= 2:
                        penalty = 6.0 * min(3, cycle_num - 1)
                        score -= penalty
                        reason = (
                            f"Kathedrale Zyklus {cycle_num}: Touch of Wrath (-20 Rüstung) "
                            "skaliert gegen hohen Zyklusschaden sehr riskant."
                        )
                    elif cname == "Touch of Evil" and cycle_num >= 2 and hp_state == "healthy":
                        score += 2.0
                    elif cname == "Touch of Decadence":
                        if hp_state == "critical":
                            score = max(score, 96.0)
                        elif hp_state == "cautious":
                            score = max(score, 78.0)
                        elif cycle_num >= 3:
                            score += 4.0
                    elif kind == "passive" and cycle_num >= 3:
                        if base_name in SURVIVAL_PASSIVES:
                            score += 4.0 * (cycle_num - 2)
                        elif base_name == "Leviathan":
                            score -= 8.0

                elif phase == RunPhase.FULL_SCALE and kind == "passive":
                    # Emphasize multi-target & build multipliers once all 6 slots are filled
                    if base_name in FULL_SCALE_MULTIPLIERS:
                        score += 4.0
                        if len(cs.get("affected_skills", ())) >= 4:
                            score += 3.0

                if is_banished:
                    score = -100.0
                    reason = f"{cname} ist bereits gebannt und wird übersprungen."

                score = round(score, 2)

            tags = tuple(syn_entry["skill_types"]) if syn_entry else ()
            archetypes = tuple(syn_entry["archetypes"]) if syn_entry else ()
            statuses = tuple(syn_entry["status_synergies"]) if syn_entry else ()
            source = syn_entry["source"] if syn_entry else ("unholy_cathedral" if kind == "special" else "unknown")
            is_nuisance = bool(
                (syn_entry and syn_entry["high_frequency_nuisance"])
                or base_name in bidx["avoid"]
            )

            # Build concise German learning hint for every offered card
            if is_banished:
                tip = f"{cname}: Bereits gebannt – ignorieren."
            elif kind == "unknown" or score is None:
                tip = f"{cname}: Erkennung oder Richtung unklar – nicht blind wählen."
            elif kind == "special":
                tip = f"{cname}: {reason}"
            elif kind == "active":
                if base_name in bidx["starter"] or base_name in bidx["core_rank"]:
                    tip = f"{cname} ({', '.join(archetypes[:2])}): Kern-Skill für {build['weapon']}."
                elif off_build:
                    tip = f"{cname} ({', '.join(archetypes[:2])}): Off-Build-Füllskill für {build['weapon']} – meiden/bannen."
                else:
                    tip = f"{cname} ({', '.join(archetypes[:2])}): {reason}"
            else:
                tip = f"{cname} ({', '.join(archetypes[:2]) or 'Passiv'}): {reason}"

            scope = cs.get("scope_type", "").title()
            hit_count = len(set(cs.get("affected_skills", ())).intersection(owned_canonical))
            evidence = facts | {"multi_target"} if scope and hit_count >= 2 else facts
            rule = strategy_rules.match(rules, scope or cname, phase.value, goal, evidence)
            if (score is None or (score <= 0 and rule and rule["priority"] != "avoid")
                    or is_banished or (kind == "active" and off_build)):
                rule = None
            if rule and rule["id"] == "touch_evil" and hp_state != "healthy":
                rule = None
            if scope and hit_count:
                reason = f"{scope} erreicht {hit_count} bekannte Skills." if hit_count != 1 else f"{scope} erreicht einen bekannten Skill."
            card_tips.append(tip)
            alternatives.append({
                "index": idx,
                "name": cname,
                "canonical_id": cs["canonical_id"],
                "kind": kind,
                "score": score,
                "base_score": cs["score"],
                "scope_type": scope,
                "hit_count": hit_count,
                "rule_id": rule["id"] if rule else "",
                "source_ids": rule["source_ids"] if rule else (),
                "priority": rule["priority"] if rule else "",
                "source": source,
                "skill_types": tags,
                "archetypes": archetypes,
                "status_synergies": statuses,
                "affected_skills": list(cs.get("affected_skills", ())),
                "off_build_filler": off_build,
                "is_avoid": base_name in bidx["avoid"],
                "is_core": base_name in bidx["starter"] or base_name in bidx["core_rank"],
                "is_nuisance": is_nuisance,
                "is_banished": is_banished,
                "is_locked": is_locked,
                "synergy_score": float(cs.get("synergy_score", 0.0)),
                "reason_de": reason,
                "learning_tip_de": tip,
            })

        def make_decision(
            action: str,
            card_index: int,
            confidence: float,
            score_val: float,
            reason_de: str,
        ) -> StrategyDecision:
            if action == "banish" and len(nuisance_candidates) > 1:
                first, other = nuisance_candidates[:2]
                if first["is_avoid"] == other["is_avoid"] and first["score"] == other["score"]:
                    action, card_index, confidence = "abstain", -1, 0.0
                    reason_de = "Mehrere gleich bewertete Störkarten – kein eindeutiges F-Ziel."
            checks = set(facts)
            if action == "reroll" and rerolls_left > 0 and all(
                    a["score"] is not None and a["score"] < (OFF_BUILD_MIN_SCORE
                    if a["kind"] == "active" else FULL_SCALE_LOW_VALUE_SCORE) for a in alternatives):
                checks.update(("weak_offer", "reroll_available"))
            elif action == "switch_passive" and can_switch_passive and all(
                    a["kind"] == "active" and a["off_build_filler"] for a in alternatives):
                checks.update(("t_visible", "all_off_build"))
            elif action == "banish" and banishes_left and alternatives[card_index]["is_avoid"]:
                checks.update(("banish_available", "persistent_mismatch"))
            elif action == "lock" and locks_left and sum(
                    (a["score"] or 0) >= LOCK_DUAL_HIGH_MIN_SCORE for a in alternatives) >= 2:
                checks.update(("lock_available", "two_valuable"))
            applied = strategy_rules.match(rules, action, phase.value, goal, checks)
            if action == "pick" and alternatives[card_index]["priority"] == "avoid":
                action, card_index, confidence = "abstain", -1, 0.0
                reason_de = "Wenig Leben · Rüstungsverlust vermeiden."
            if action == "pick":
                budgets["rule_id"] = alternatives[card_index]["rule_id"]
            elif applied:
                budgets["rule_id"] = applied["id"]
            cname = alternatives[card_index]["name"] if 0 <= card_index < len(alternatives) else None
            return StrategyDecision(
                action=action,
                card_index=card_index,
                card_name=cname,
                phase=phase.value,
                hp_state=hp_state,
                confidence=_clamp_confidence(confidence),
                score=round(score_val, 2),
                alternatives=tuple(alternatives),
                reason_de=reason_de,
                card_tips_de=tuple(card_tips),
                build_id=resolved_build_id,
                warnings=tuple(warnings),
                budgets=budgets,
            )

        valid_alts = [a for a in alternatives if a["score"] is not None and not a["is_banished"]]
        if not valid_alts:
            return make_decision(
                "abstain",
                -1,
                0.20,
                0.0,
                warnings[0] if warnings else "Keine sicher bewertbare Karte erkannt – manuell prüfen.",
            )

        ranked = sorted(valid_alts, key=lambda a: (-a["score"],
                       -strategy_rules.PRIORITY.get(a["priority"], 0),
                       str(a["canonical_id"]), a["name"]))
        best = ranked[0]
        second = ranked[1] if len(ranked) >= 2 else None
        all_active = all(a["kind"] == "active" for a in valid_alts)
        all_passive = all(a["kind"] == "passive" for a in valid_alts)

        # Unbanished nuisance candidates (worst score first, avoid skills prioritized)
        nuisance_candidates = sorted(
            (
                a for a in valid_alts
                if a["is_nuisance"] and not a["is_banished"] and not a["is_locked"]
            ),
            key=lambda a: (not a["is_avoid"], a["score"]),
        )

        # ------------------------------------------------------------------
        # Rule 1: Full bar (6/6) with only active skills offered
        # ------------------------------------------------------------------
        if all_active and slots_free == 0 and best["score"] <= 0.0:
            if can_switch_passive:
                return make_decision(
                    "switch_passive",
                    -1,
                    0.96,
                    0.0,
                    "Alle 6 Skillplätze belegt – mit T direkt zu Passiven wechseln und Würfe sparen.",
                )
            if rerolls_left > 0:
                return make_decision(
                    "reroll",
                    -1,
                    0.88,
                    0.0,
                    f"Leiste 6/6 voll und nur aktive Skills angeboten – Reroll ({rerolls_left} frei) statt blindem Tausch.",
                )
            if banishes_left > 0 and nuisance_candidates:
                target = nuisance_candidates[0]
                return make_decision(
                    "banish",
                    target["index"],
                    0.84,
                    target["score"],
                    f"Leiste 6/6 voll ohne Reroll: Störkarte {target['name']} bannen ({banishes_left} frei).",
                )
            return make_decision(
                "abstain",
                -1,
                0.55,
                0.0,
                "Alle 6 Skillplätze belegt und kein Wechsel/Reroll frei – keinen Skill blind tauschen.",
            )

        # ------------------------------------------------------------------
        # Rule 2: Anti-Off-Build in EARLY_FILL / LOW_HP_SURVIVAL (only weak actives)
        # ------------------------------------------------------------------
        if all_active and slots_free > 0 and best["score"] < OFF_BUILD_MIN_SCORE:
            off_names = ", ".join(a["name"] for a in ranked)
            hard_nuisance_count = sum(1 for a in nuisance_candidates if a["is_avoid"])

            # Banish high-frequency nuisance when banishes exist and either:
            # - no rerolls left, OR
            # - explicitly preferred, OR
            # - >=2 hard-avoid nuisances cluttering the pool while rerolls are tight (<=1)
            should_banish = bool(
                banishes_left > 0
                and nuisance_candidates
                and (
                    rerolls_left == 0
                    or prefer_banish_nuisance
                    or (hard_nuisance_count >= 2 and rerolls_left <= 1)
                )
            )
            if should_banish:
                target = nuisance_candidates[0]
                return make_decision(
                    "banish",
                    target["index"],
                    0.90,
                    target["score"],
                    (
                        f"Off-Build-Schutz ({build['weapon']}): Hochfrequente Störkarte {target['name']} "
                        f"bannen ({banishes_left} frei) statt {off_names} blind zu wählen."
                    ),
                )
            if rerolls_left > 0:
                return make_decision(
                    "reroll",
                    -1,
                    0.92,
                    best["score"],
                    (
                        f"Off-Build-Schutz ({build['weapon']}): Nur Füllskills ({off_names}) im EARLY_FILL – "
                        f"Reroll nutzen ({rerolls_left} frei) statt freien Platz zu verschenken."
                    ),
                )
            if can_switch_passive:
                return make_decision(
                    "switch_passive",
                    -1,
                    0.85,
                    best["score"],
                    (
                        f"Off-Build-Schutz ({build['weapon']}): Kein Reroll frei – mit T auf Passive wechseln "
                        f"statt {off_names} zu nehmen."
                    ),
                )
            if second and best["score"] == second["score"]:
                return make_decision("abstain", -1, 0.0, best["score"],
                                     "Gleichstand – kein eindeutiger Ersatzskill.")
            # No reroll, no banish, no passive switch: pick ONLY a genuine on-synergy non-avoid fallback
            if (
                not best["is_avoid"]
                and not best["off_build_filler"]
                and best["score"] >= SYNERGY_FALLBACK_MIN_SCORE
            ):
                return make_decision(
                    "pick",
                    best["index"],
                    0.66,
                    best["score"],
                    (
                        f"Kein Reroll/Banish frei: Beste verbleibende Synergie-Option {best['name']} "
                        f"(Score {best['score']:.0f}) statt Off-Build-Füllskill."
                    ),
                )
            # Also allow genuine positive synergy non-avoid card even if slightly below 45
            if (
                not best["is_avoid"]
                and best["synergy_score"] >= 15.0
                and best["score"] >= SYNERGY_FALLBACK_MIN_SCORE
            ):
                return make_decision(
                    "pick",
                    best["index"],
                    0.62,
                    best["score"],
                    (
                        f"Kein Reroll/Banish frei: {best['name']} bringt zumindest Tag-/Archetyp-Synergie "
                        f"(Synergie {best['synergy_score']:.0f}) statt blinder Notfall-Liste."
                    ),
                )
            return make_decision(
                "abstain",
                -1,
                0.70,
                best["score"],
                (
                    f"Off-Build-Schutz ({build['weapon']}): Nur schwache Füllskills ({off_names}) ohne "
                    "Reroll/Banish/T – freien Platz nicht blind belegen."
                ),
            )

        # ------------------------------------------------------------------
        # Rule 3: Low-value trap passives (Nature's Guardian / Leviathan trap)
        # ------------------------------------------------------------------
        if all_passive and best["score"] < FULL_SCALE_LOW_VALUE_SCORE:
            if banishes_left > 0 and nuisance_candidates:
                target = nuisance_candidates[0]
                return make_decision(
                    "banish",
                    target["index"],
                    0.86,
                    target["score"],
                    (
                        f"Schwaches Passiv-Angebot: Störkarte {target['name']} aus dem Pool bannen "
                        f"({banishes_left} frei)."
                    ),
                )
            if rerolls_left > 0:
                return make_decision(
                    "reroll",
                    -1,
                    0.84,
                    best["score"],
                    f"Nur schwache Passive angeboten (max. {best['score']:.0f}) – Reroll ({rerolls_left} frei) für Multiplikatoren.",
                )
            if best["score"] <= 0.0:
                return make_decision(
                    "abstain",
                    -1,
                    0.72,
                    best["score"],
                    f"Alle angebotenen Passive sind riskant (beste Karte {best['name']} = {best['score']:.0f}) – Enthaltung.",
                )

        # ------------------------------------------------------------------
        # Rule 4: Lock opportunity when two top-tier cards collide (locks_left > 0)
        # ------------------------------------------------------------------
        if locks_left > 0 and second is not None and not second["is_locked"]:
            # L1: LOW_HP_SURVIVAL — must pick survival card now, lock the S-tier core/multiplier for next level-up
            best_is_survival = (
                best["name"] in SURVIVAL_PASSIVES
                or best["name"] in DEFENSIVE_ACTIVES
                or best["name"] == "Touch of Decadence"
            )
            second_is_premium = (
                second["is_core"]
                or (second["name"].split(" (", 1)[0] in FULL_SCALE_MULTIPLIERS and second["score"] >= LOCK_DUAL_HIGH_MIN_SCORE)
            )
            if phase == RunPhase.LOW_HP_SURVIVAL and best_is_survival and second_is_premium and second["score"] >= 76.0:
                return make_decision(
                    "lock",
                    second["index"],
                    0.89,
                    second["score"],
                    (
                        f"LOW_HP_SURVIVAL ({hp_pct:.0f} % HP): Erst {second['name']} sperren (Lock, {locks_left} frei), "
                        f"dann sofort {best['name']} zur Rettung wählen."
                    ),
                )

            # L2: EARLY_FILL — two core skills offered simultaneously with >=2 free slots
            if (
                phase == RunPhase.EARLY_FILL
                and slots_free >= 2
                and best["is_core"]
                and second["is_core"]
                and second["score"] >= LOCK_DUAL_HIGH_MIN_SCORE
            ):
                return make_decision(
                    "lock",
                    second["index"],
                    0.91,
                    second["score"],
                    (
                        f"Doppelter Kern-Treffer im EARLY_FILL: {second['name']} sperren (Lock, {locks_left} frei), "
                        f"danach {best['name']} nehmen – beide Kern-Skills gesichert."
                    ),
                )

            # L3: FULL_SCALE — two S-tier multipliers colliding tightly
            if (
                phase in (RunPhase.FULL_SCALE, RunPhase.CATHEDRAL_CYCLE)
                and best["kind"] == "passive"
                and second["kind"] == "passive"
                and best["score"] >= LOCK_FULL_SCALE_MIN_SCORE
                and second["score"] >= LOCK_FULL_SCALE_MIN_SCORE
                and (best["score"] - second["score"]) <= LOCK_DUAL_MAX_GAP
                and best["name"].split(" (", 1)[0] in FULL_SCALE_MULTIPLIERS
                and second["name"].split(" (", 1)[0] in FULL_SCALE_MULTIPLIERS
            ):
                return make_decision(
                    "lock",
                    second["index"],
                    0.87,
                    second["score"],
                    (
                        f"Zwei Top-Multiplikatoren ({best['name']} & {second['name']}): "
                        f"{second['name']} sperren (Lock, {locks_left} frei), dann {best['name']} wählen."
                    ),
                )

        # ------------------------------------------------------------------
        # Rule 5: Tie check & clean pick
        # ------------------------------------------------------------------
        top_ties = [a for a in ranked if abs(a["score"] - best["score"]) < 1e-6]
        if len(top_ties) > 1:
            # Only resolve a known, useful tie. Neither this rule nor a stable
            # catalog ID may authorize an ambiguous resource target.
            if (best["priority"] in ("high", "medium") and not best["off_build_filler"]
                    and len({a["canonical_id"] for a in top_ties}) == len(top_ties)
                    and all(a["source"] != "unknown" for a in top_ties)):
                criterion = "Katalog-ID" if best["priority"] == second["priority"] else "Profilregel"
                return make_decision("pick", best["index"], 0.5, best["score"],
                                     f"Gleichstand · {criterion} · {best['reason_de']}")
            return make_decision(
                "abstain",
                -1,
                0.50,
                best["score"],
                (
                    f"Gleichstand zwischen {', '.join(a['name'] for a in top_ties)} "
                    f"(je {best['score']:.1f}) – nach Boss-/Gegnerlage wählen."
                ),
            )

        second_score = second["score"] if second is not None else 0.0
        confidence = _compute_pick_confidence(best["score"], second_score, best["source"] != "unknown")
        reason = best["reason_de"]
        if phase == RunPhase.LOW_HP_SURVIVAL and hp_state == "critical":
            reason = f"[Kritische HP {hp_pct:.0f} %] {reason}"
        elif phase == RunPhase.CATHEDRAL_CYCLE and cycle_num:
            reason = f"[Kathedrale Zyklus {cycle_num}] {reason}"

        return make_decision(
            "pick",
            best["index"],
            confidence,
            best["score"],
            reason,
        )


_DEFAULT_STRATEGY: RunStrategyEngine | None = None


def get_strategy_engine() -> RunStrategyEngine:
    global _DEFAULT_STRATEGY
    if _DEFAULT_STRATEGY is None:
        _DEFAULT_STRATEGY = RunStrategyEngine()
    return _DEFAULT_STRATEGY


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
    return get_strategy_engine().recommend_action(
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
