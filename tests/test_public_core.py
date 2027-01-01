"""Standalone offline verification suite for the clean-room MIT soulstone-coach repo."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PKG = SRC / "soulstone_coach"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from soulstone_coach import AssistOnlyPlugin  # noqa: E402
from knowledge_db import KnowledgeDB  # noqa: E402
from progression_advisor import ProgressionAdvisor  # noqa: E402


class TestPublicCore(unittest.TestCase):
    def test_assist_only_plugin_contract(self) -> None:
        plugin = AssistOnlyPlugin()
        self.assertEqual(plugin.mode, "assist")
        self.assertFalse(plugin.input_allowed)
        self.assertFalse(plugin.supports_input_dispatch)

    def test_advisor_catalog_and_rune_guard(self) -> None:
        data_dir = PKG / "data"
        adv = ProgressionAdvisor(
            profiles_path=data_dir / "meta_profiles.json",
            seed_catalog_path=data_dir / "catalog.csv",
            offline_db_path=data_dir / "__disabled__.sqlite3",
            sentinel_html_path=data_dir / "__disabled__.html",
            synergy_overlay_path=data_dir / "synergy_15d2.json",
        )
        self.assertEqual(len(adv.builds), 20)
        self.assertIn("bloodbane_crossbow", adv.builds)
        self.assertIn("bloodmage_blood_chaos", adv.builds)
        blocked = adv.validate_runes(["generalist"], active_skills=["Explosive Arrows", "Cluster Bomb"])
        self.assertFalse(blocked["valid"])
        self.assertTrue(blocked["blocked_by_patch_1_5d2"])

    def test_knowledge_db_ingest_and_trigram_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "knowledge.sqlite3"
            with KnowledgeDB(db_path) as db:
                db.ingest_all(root=PKG, runs_dir=Path(tmp) / "runs")
                counts = db.get_counts()
                self.assertEqual(counts["cards"], 524)
                self.assertEqual(counts["builds"], 20)
                self.assertEqual(counts["runes"], 20)
                self.assertEqual(counts["titan_pools"], 12)
                hit = db.search_catalog("Co rrosive")
                names = [r["canonical_name"] for r in hit.get("results", [])]
                self.assertIn("Corrosive", names)

    def test_soulstone_mcp_stdio_initialize_and_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "knowledge.sqlite3"
            env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
            env["PYTHONPATH"] = str(SRC)
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "evaluate_offer",
                        "arguments": {
                            "character": "demon_hunter",
                            "build_id": "bloodbane_crossbow",
                            "offers": [{"name": "Multi Cast"}, {"name": "Altar of Chaos"}, {"name": "Corrosive"}],
                        },
                    },
                },
            ]
            proc = subprocess.run(
                [sys.executable, "-m", "soulstone_coach.soulstone_mcp", "--db", str(db_path), "--offline-hud"],
                input="\n".join(json.dumps(r) for r in reqs) + "\n",
                capture_output=True,
                text=True,
                cwd=ROOT,
                env=env,
                check=True,
                timeout=20,
            )
            lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 3)
            self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "soulstone-mcp")
            tools = [t["name"] for t in lines[1]["result"]["tools"]]
            self.assertIn("evaluate_offer", tools)
            self.assertIn("query_15d2_catalog", tools)
            self.assertFalse(lines[2]["result"]["isError"])

    def test_static_explorer_integrity(self) -> None:
        import re
        html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn("SoulstoneExplorerEngine", html)
        self.assertIn("<svg", html)
        urls = {u.rstrip("\\") for u in re.findall(r"https?://[^\s\"'<>]+", html)}
        self.assertTrue(urls <= {"http://www.w3.org/2000/svg"}, urls)


if __name__ == "__main__":
    unittest.main()
