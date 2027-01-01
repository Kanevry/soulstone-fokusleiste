"""Zero-dependency local stdio JSON-RPC 2.0 MCP server (soulstone-mcp).

Exposes deterministic Patch 1.5d2 read-only tools grounded in the clean-room
engine: evaluate_offer, explain_pros_cons, plan_progression, validate_runes,
and recommend_titan. Zero input injection, zero network, zero writes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

PKG_DIR = Path(__file__).resolve().parent
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

from coach_language import configure, public_fields  # noqa: E402
import progression_advisor  # noqa: E402
import run_strategy  # noqa: E402
import titan_hunt  # noqa: E402

READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "evaluate_offer",
        "description": "Deterministically evaluate 1-4 offered cards under Patch 1.5d2 rules.",
        "annotations": READ_ONLY_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "required": ["offers"],
            "properties": {
                "offers": {"type": "array"},
                "character": {"type": "string", "default": "sentinel"},
                "character_stage": {"type": "string", "default": "advanced"},
                "build_id": {"type": "string"},
                "goal": {"type": "string", "default": "farm_prestige_stones"},
                "owned_skills": {"type": "array", "default": []},
                "hp_percent": {"type": "number", "default": 100},
                "level": {"type": "integer", "default": 1},
            },
        },
    },
    {
        "name": "explain_pros_cons",
        "description": "Return structured pros and cons for offered cards.",
        "annotations": READ_ONLY_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "required": ["offers"],
            "properties": {
                "offers": {"type": "array"},
                "character": {"type": "string", "default": "sentinel"},
                "character_stage": {"type": "string", "default": "advanced"},
                "build_id": {"type": "string"},
                "owned_skills": {"type": "array", "default": []},
                "hp_percent": {"type": "number", "default": 100},
            },
        },
    },
    {
        "name": "plan_progression",
        "description": "Compute prioritized Patch 1.5d2 progression steps and Curse 36 vs 44 comparison.",
        "annotations": READ_ONLY_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "required": ["goal"],
            "properties": {
                "goal": {"type": "string"},
                "material_need": {"type": "boolean", "default": False},
                "titan_hunt_unlocked": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "validate_runes",
        "description": "Validate a 9-point rune loadout against Patch 1.5d2 traps.",
        "annotations": READ_ONLY_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "required": ["runes"],
            "properties": {
                "runes": {"type": "array"},
                "active_skills": {"type": "array", "default": []},
                "distinct_debuffs": {"type": "integer"},
                "character_stage": {"type": "string", "default": "advanced"},
            },
        },
    },
    {
        "name": "recommend_titan",
        "description": "Score offered Titan Hunt bosses deterministically for the active build.",
        "annotations": READ_ONLY_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "required": ["offered_titans"],
            "properties": {
                "offered_titans": {"type": "array"},
                "build_id": {"type": "string", "default": "sentinel_siege_recurve"},
                "hp_percent": {"type": "number", "default": 100},
                "goal": {"type": "string", "default": "farm_prestige_stones"},
                "target_materials": {"type": "array", "default": []},
            },
        },
    },
)


class CleanRoomMcpServer:
    """In-memory dispatcher backed by sanitized Patch 1.5d2 JSON datasets."""

    def __init__(self, data_dir: Path | None = None) -> None:
        base = data_dir or (PKG_DIR / "data")
        self.data_dir = base
        self.advisor = progression_advisor.ProgressionAdvisor(
            profiles_path=base / "meta_profiles.json",
            seed_catalog_path=base / "catalog.csv",
            offline_db_path=base / "__disabled__.sqlite3",
            sentinel_html_path=base / "__disabled__.html",
            synergy_overlay_path=base / "synergy_15d2.json",
        )
        self.strategy = run_strategy.RunStrategyEngine(advisor=self.advisor)
        self.titan_catalog = titan_hunt.load_titan_catalog(base / "titan_hunt_catalog.json")

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "evaluate_offer":
            raw_offers = list(args.get("offers") or ())
            character = str(args.get("character") or "sentinel")
            stage = str(args.get("character_stage") or "advanced")
            build_id = args.get("build_id") or None
            owned = tuple(str(x) for x in (args.get("owned_skills") or ()))
            hp = float(args.get("hp_percent", 100.0))
            level = int(args.get("level", 1))
            goal = str(args.get("goal") or "farm_prestige_stones")
            scored = self.advisor.score_offer(
                raw_offers,
                character=character,
                character_stage=stage,
                build_id=build_id,
                active_skills=owned,
                hp_percent=hp,
                level=level,
                goal=goal,
            )
            return {
                "patch": "1.5d2",
                "mode": "assist",
                "input_allowed": False,
                "recommended_index": scored.get("chosen_index", -1),
                "chosen_card": scored.get("chosen_card"),
                "recommended_position": scored.get("recommendation", ""),
                "build_id": scored.get("build_id", ""),
                "cards": scored.get("card_scores", []),
                "summary": scored.get("learning_tip_de", ""),
            }

        if name == "explain_pros_cons":
            raw_offers = list(args.get("offers") or ())
            scored = self.advisor.score_offer(
                raw_offers,
                character=str(args.get("character") or "sentinel"),
                character_stage=str(args.get("character_stage") or "advanced"),
                build_id=args.get("build_id") or None,
                active_skills=tuple(str(x) for x in (args.get("owned_skills") or ())),
                hp_percent=float(args.get("hp_percent", 100.0)),
            )
            cards_out = []
            for idx, card in enumerate(scored.get("card_scores", [])):
                pros = list(card.get("pros") or ())
                cons = list(card.get("cons") or ())
                if not pros and card.get("reason"):
                    pros.append(str(card["reason"]))
                if not cons and card.get("warnings"):
                    cons.extend(str(w) for w in card["warnings"][:3])
                if not pros:
                    pros.append("Deterministic score " + str(card.get("score", 0)))
                if not cons:
                    cons.append("Verify live run HP and slot context before locking.")
                cards_out.append(
                    {
                        "index": idx,
                        "name": card.get("name", ""),
                        "score": card.get("score", 0),
                        "pros": pros,
                        "cons": cons,
                    }
                )
            return {
                "patch": "1.5d2",
                "build_id": scored.get("build_id", ""),
                "cards": cards_out,
            }

        if name == "plan_progression":
            return self.advisor.plan_next_step(
                str(args.get("goal") or "farm_prestige_stones"),
                material_need=bool(args.get("material_need", False)),
                titan_hunt_unlocked=bool(args.get("titan_hunt_unlocked", False)),
            )

        if name == "validate_runes":
            return self.advisor.validate_runes(
                list(args.get("runes") or ()),
                active_skills=list(args.get("active_skills") or ()),
                distinct_debuffs=args.get("distinct_debuffs"),
                character_stage=str(args.get("character_stage") or "advanced"),
            )

        if name == "recommend_titan":
            return titan_hunt.recommend_titan(
                list(args.get("offered_titans") or ()),
                build_profile=str(args.get("build_id") or "sentinel_siege_recurve"),
                hp_pct=float(args.get("hp_percent", 100.0)),
                target_materials=list(args.get("target_materials") or ()),
            ).to_dict()

        raise KeyError(f"Unknown tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method", "")
        req_id = req.get("id")
        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": {"name": "soulstone-mcp", "version": "2.3.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": list(TOOLS)}}
        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "resources": [
                        {"uri": "soulstone://patch/1.5d2/rules", "mimeType": "application/json", "name": "Patch 1.5d2 Rules"},
                        {"uri": "soulstone://catalog/1.5d2/cards", "mimeType": "application/json", "name": "Clean-Room 524 Cards"},
                        {"uri": "soulstone://titans/1.5d2", "mimeType": "application/json", "name": "Titan Hunt Catalog"},
                    ]
                },
            }
        if method == "resources/read":
            uri = str((req.get("params") or {}).get("uri") or "")
            if uri == "soulstone://patch/1.5d2/rules":
                payload = self.advisor.get_meta_summary()
            elif uri == "soulstone://catalog/1.5d2/cards":
                payload = json.loads((self.data_dir / "synergy_15d2.json").read_text(encoding="utf-8"))
            elif uri == "soulstone://titans/1.5d2":
                payload = self.titan_catalog
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Unknown resource: {uri}"}}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, ensure_ascii=False)}]},
            }
        if method == "tools/call":
            params = req.get("params") or {}
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                out = public_fields(self._call_tool(tname, targs))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                        "structuredContent": out,
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                }
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--language", choices=("en", "de"), default="en")
    configure(parser.parse_args().language)
    server = CleanRoomMcpServer()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = server.handle_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
