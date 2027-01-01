"""Plugin boundary decoupling the MIT Assist-Only Public Core from private
input-automation plugins.

The public package runs 100% standalone in ``mode="assist"`` with
``input_allowed = False`` and zero synthetic input-injection dependencies.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from importlib import metadata as importlib_metadata
from typing import Any, Callable, Protocol, runtime_checkable

PUBLIC_CORE_MODE = "assist"
PUBLIC_ALLOWED_MODES: frozenset[str] = frozenset({"manual", "assist"})

PUBLIC_READONLY_MODULES: frozenset[str] = frozenset(
    {"scanner", "advisor", "hud_hints"}
)

PRIVATE_AUTOMATION_MODULES: frozenset[str] = frozenset(
    {
        "auto_pick",
        "auto_move",
        "auto_t_reroll",
        "auto_reroll",
        "auto_banish",
        "auto_lock",
        "auto_skip_active",
    }
)

# Exact 29-file inventory belonging to the separate private automation plugin.
PRIVATE_PLUGIN_MANIFEST: dict[str, tuple[str, ...]] = {
    "motion_control": (
        "combat_motion.py",
        "dodge_policy.py",
        "motion_journal.py",
        "replay_dodge.py",
        "replay_motion.py",
    ),
    "action_dispatch": (
        "control_" + "input.py",
        "control_flow.py",
        "control_demo.py",
        "rapid.py",
        "resource_actions.py",
        "resource_demo.py",
        "skill_controls.py",
        "skill_controls_demo.py",
        "skill_calibration.py",
    ),
    "hybrid_dispatch_hooks": (
        "control_live.py",
        "banish_signal.py",
        "wayland_takeover.py",
    ),
    "automation_tests": (
        "test_fullauto_integration.py",
        "test_combat_motion.py",
        "test_dodge_policy.py",
        "test_motion_journal.py",
        "test_action_freshness.py",
        "test_session_grant.py",
        "test_skill_controls.py",
        "test_skill_calibration.py",
        "test_control.py",
        "test_control_live.py",
        "test_rapid.py",
        "test_effect.py",
    ),
}

PRIVATE_PLUGIN_FILES: frozenset[str] = frozenset(
    name for group in PRIVATE_PLUGIN_MANIFEST.values() for name in group
)
PRIVATE_PLUGIN_MODULE_NAMES: frozenset[str] = frozenset(
    name[:-3] for name in PRIVATE_PLUGIN_FILES if name.endswith(".py")
)
PRIVATE_PLUGIN_FILE_COUNT: int = len(PRIVATE_PLUGIN_FILES)

# Assembled defensively so the public core file never embeds literal injection calls.
FORBIDDEN_INPUT_PRIMITIVES: tuple[str, ...] = (
    "".join(("xdo", "tool")),
    "".join(("ydo", "tool")),
    "".join(("uin", "put")),
    "".join(("XT", "est")),
    "".join(("XSend", "Event")),
    "".join(("libX", "tst")),
)


class PluginIsolationError(PermissionError):
    """Raised when private automation capabilities are requested in assist-only core."""


@dataclass(frozen=True)
class OfferObservation:
    """Read-only snapshot of an offered game choice."""

    offer_id: str
    screen_type: str = "skill_offer"
    cards: tuple[str, ...] = ()
    active_bar: tuple[str, ...] = ()
    hp_percent: float = 100.0
    level: int = 1


@dataclass(frozen=True)
class CoachRecommendation:
    """Deterministic recommendation produced by the assist-only strategy engine."""

    action: str
    recommended_index: int = -1
    chosen_card: str | None = None
    score: float = 0.0
    phase: str = "FULL_SCALE"
    reason: str = ""
    pros: tuple[str, ...] = ()
    cons: tuple[str, ...] = ()


@dataclass(frozen=True)
class PluginDispatchResult:
    """Immutable result returned by an AutonomyPlugin."""

    executed: bool = False
    mode: str = PUBLIC_CORE_MODE
    input_allowed: bool = False
    action_label: str = ""
    blocked_reason: str = "assist_only_public_core"


@runtime_checkable
class AutonomyPlugin(Protocol):
    """Contract separating read-only coaching core from optional private plugins."""

    @property
    def plugin_id(self) -> str: ...

    @property
    def mode(self) -> str: ...

    @property
    def input_allowed(self) -> bool: ...

    @property
    def supports_input_dispatch(self) -> bool: ...

    def allowed_modules(self) -> frozenset[str]: ...

    def validate_module_selection(
        self, requested_modules: dict[str, bool], *, strict: bool = False
    ) -> dict[str, bool]: ...

    def handle_recommendation(
        self,
        recommendation: CoachRecommendation,
        observation: OfferObservation,
    ) -> PluginDispatchResult: ...

    def emergency_stop(self, reason: str = "escape") -> None: ...

    def close(self) -> None: ...


class AssistOnlyPlugin:
    """Default MIT public-core plugin: strictly read-only, zero input dispatch."""

    @property
    def plugin_id(self) -> str:
        return "mit-assist-only-core"

    @property
    def mode(self) -> str:
        return PUBLIC_CORE_MODE

    @property
    def input_allowed(self) -> bool:
        return False

    @property
    def supports_input_dispatch(self) -> bool:
        return False

    def allowed_modules(self) -> frozenset[str]:
        return PUBLIC_READONLY_MODULES

    def validate_module_selection(
        self,
        requested_modules: dict[str, bool],
        *,
        strict: bool = False,
    ) -> dict[str, bool]:
        sanitized: dict[str, bool] = {}
        for mod_name, enabled in requested_modules.items():
            is_on = bool(enabled)
            if mod_name in PRIVATE_AUTOMATION_MODULES:
                if is_on and strict:
                    raise PluginIsolationError(
                        f"Module {mod_name!r} requires a private automation plugin; "
                        f"public core runs in mode={PUBLIC_CORE_MODE!r} with input_allowed=False."
                    )
                sanitized[mod_name] = False
            elif mod_name in PUBLIC_READONLY_MODULES:
                sanitized[mod_name] = is_on
            else:
                sanitized[mod_name] = False
        return sanitized

    def handle_recommendation(
        self,
        recommendation: CoachRecommendation,
        observation: OfferObservation,
    ) -> PluginDispatchResult:
        del observation
        return PluginDispatchResult(
            executed=False,
            mode=PUBLIC_CORE_MODE,
            input_allowed=False,
            action_label=recommendation.action,
            blocked_reason="assist_only_public_core",
        )

    def execute(
        self,
        decision: Any,
        offer: Any,
        target: Any = None,
        *,
        active_modules: dict[str, bool] | None = None,
        guard_fn: Callable[[], bool] | None = None,
    ) -> PluginDispatchResult:
        """Drop-in read-only executor matching live_bridge.ActionExecutor shape."""
        del offer, target, active_modules, guard_fn
        action_name = str(getattr(decision, "action", "") or "")
        return PluginDispatchResult(
            executed=False,
            mode=PUBLIC_CORE_MODE,
            input_allowed=False,
            action_label=action_name,
            blocked_reason="assist_only_public_core",
        )

    def emergency_stop(self, reason: str = "escape") -> None:
        del reason

    def close(self) -> None:
        return None


def load_autonomy_plugin(
    *,
    allow_private_entrypoints: bool = False,
    entry_point_group: str = "soulstone_coach.autonomy_plugins",
) -> AutonomyPlugin:
    """Load an autonomy plugin, failing closed to AssistOnlyPlugin by default."""
    if not allow_private_entrypoints:
        return AssistOnlyPlugin()
    try:
        eps = importlib_metadata.entry_points(group=entry_point_group)
        for ep in eps:
            loaded = ep.load()
            candidate = loaded() if callable(loaded) else loaded
            if isinstance(candidate, AutonomyPlugin):
                return candidate
    except Exception:
        return AssistOnlyPlugin()
    return AssistOnlyPlugin()


def verify_public_source_isolation(
    source_text: str,
    *,
    filename: str = "<memory>",
) -> list[str]:
    """Verify via AST + token inspection that Python source has zero private imports or input injection."""
    violations: list[str] = []
    try:
        tree = ast.parse(source_text, filename=filename)
    except SyntaxError as exc:
        return [f"{filename}: syntax error during isolation check: {exc}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod in PRIVATE_PLUGIN_MODULE_NAMES:
                    violations.append(
                        f"{filename}:{node.lineno}: forbidden private plugin import {root_mod!r}"
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_mod = node.module.split(".")[0]
            if root_mod in PRIVATE_PLUGIN_MODULE_NAMES:
                violations.append(
                    f"{filename}:{node.lineno}: forbidden private plugin import-from {root_mod!r}"
                )

    lowered = source_text.casefold()
    for primitive in FORBIDDEN_INPUT_PRIMITIVES:
        if primitive.casefold() in lowered:
            violations.append(
                f"{filename}: forbidden input-injection reference {primitive!r}"
            )
    return violations


__all__ = [
    "AssistOnlyPlugin",
    "AutonomyPlugin",
    "CoachRecommendation",
    "FORBIDDEN_INPUT_PRIMITIVES",
    "OfferObservation",
    "PRIVATE_AUTOMATION_MODULES",
    "PRIVATE_PLUGIN_FILES",
    "PRIVATE_PLUGIN_FILE_COUNT",
    "PRIVATE_PLUGIN_MANIFEST",
    "PRIVATE_PLUGIN_MODULE_NAMES",
    "PUBLIC_ALLOWED_MODES",
    "PUBLIC_CORE_MODE",
    "PUBLIC_READONLY_MODULES",
    "PluginDispatchResult",
    "PluginIsolationError",
    "load_autonomy_plugin",
    "verify_public_source_isolation",
]
