"""Public English defaults, translated messages, artifacts and stdio contracts."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PKG = SRC / "soulstone_coach"
DATA = PKG / "data"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(PKG))

from soulstone_coach import build_static_explorer as web
from progression_advisor import ProgressionAdvisor, VALID_GOALS
import titan_hunt

GERMAN = re.compile(
    r"[äöüß]|\b(?:und|oder|der|die|das|(?-i:mit)|ohne|fuer|nicht|kein[e]?|Fluch|Schaden|"
    r"Runen|Karten?|Punkte|Stufe|Waffe|Treffer|Ziel|Dafuer|Dagegen|Mitte|Rechts|"
    r"Frequenz|Auswahl|Angriffe|Zusatzschaden|heuristisch|Skalierung|pruefen|"
    r"Neuwurf|Wiederholungen|Unbekannte[rn]?|Leiste|Empfehlung|Stapel)\b", re.I
)


def prose(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key not in ("aliases", "aliases_de", "aliases_json", "matched_alias"):
                yield from prose(child)
    elif isinstance(value, list):
        for child in value:
            yield from prose(child)
    elif isinstance(value, str):
        yield value


class EnglishTest(unittest.TestCase):
    def assertEnglish(self, value):
        for sentence in prose(value):
            if GERMAN.search(sentence):
                self.fail(GERMAN.search(sentence).group() + " in " + sentence[:120])

    def test_catalogs_and_advisor(self):
        for path in [*DATA.glob("*.json"), PKG / "strategy_sources.json"]:
            if path.name not in {"de.json", "explorer_de.json"}:
                self.assertEnglish(json.loads(path.read_text()))
        self.assertEnglish((DATA / "catalog.csv").read_text())
        self.assertEqual((PKG / "strategy_sources.json").read_bytes(),
                         (DATA / "strategy_sources.json").read_bytes())
        advisor = ProgressionAdvisor()
        for goal in VALID_GOALS:
            for unlocked in (True, False):
                self.assertEnglish(advisor.plan_next_step(goal, titan_hunt_unlocked=unlocked))
        self.assertEnglish(advisor.validate_runes(["generalist", "generalist", "invalid"]))
        self.assertEnglish(advisor.score_offer(["Touch of Wrath", "Touch of Evil", "Touch of Decadence"], hp_percent=20))
        self.assertEnglish(titan_hunt.recommend_titan(["Faydum", "Underson"], "sentinel").to_dict())
        for hp in (20, 50, 95):
            for vials in (2, 4):
                self.assertEnglish(titan_hunt.recommend_portal_or_continue(vials, hp).to_dict())

    def test_translation_coverage_and_placeholders(self):
        de = json.loads((DATA / "de.json").read_text())
        for path in PKG.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "message":
                    if not isinstance(node.args[0], ast.Constant):
                        self.assertIn(ast.unparse(node.args[0]).split("[")[0], ("POSITION_LABELS", "value"))
                        continue
                    key = node.args[0].value
                    self.assertIn(key, de, path.name)
                    self.assertEqual(key.count("{}"), len(node.args) - 1, key)
        for key, translation in de.items():
            self.assertEnglish(key)
            self.assertTrue(translation.strip(), key)
            self.assertEqual(key.count("{}"), translation.count("{}"), key)
        ui = json.loads((DATA / "explorer_de.json").read_text())
        for key in re.findall(r'translate\("([^"]+)"\)', web._JS_UI + web._JS_ENGINE):
            self.assertTrue(ui.get(key), key)
        for key in re.findall(r'(?:aria-label|placeholder)="([^"]+)"', web.build_explorer_html(web.load_clean_explorer_dataset()).split('<script')[0]):
            self.assertTrue(ui.get(key), key)
        for key, text in ui.items():
            self.assertEnglish(key)
            self.assertTrue(text.strip())
            self.assertCountEqual(re.findall(r"{\w+}", key), re.findall(r"{\w+}", text))
        dataset = web.load_clean_explorer_dataset()
        for collection, fields in [("builds", ("notes",)), ("runes", ("effect", "early_warning")),
                                   ("specials", ("reason",))]:
            for record in dataset[collection].values():
                for field in fields:
                    if record[field]:
                        self.assertIn(record[field], de)

    def test_page_and_assets(self):
        html = (ROOT / "docs/index.html").read_text()
        self.assertEqual(html, web.build_explorer_html(web.load_clean_explorer_dataset()))
        self.assertIn('<html lang="en">', html)
        self.assertEnglish(html.split('<script id="ss-de"')[0])
        self.assertEnglish(re.findall(r'"([^"\n]+)"', web._JS_ENGINE + web._JS_UI))
        badges = ROOT / "assets/badges"
        manifest = json.loads((badges / "manifest.json").read_text())
        self.assertEqual(len(manifest["files"]), 204)
        for path, entry in manifest["files"].items():
            data = (badges / path).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"], path)
            self.assertTrue(ET.fromstring(data).tag.endswith("svg"))
        for name, height in [("offer", 560), ("build", 800)]:
            data = (ROOT / f"assets/screenshots/{name}.png").read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (1280, height))

    def stdio(self, module, german=False):
        offer = {"offers": ["Altar of Chaos", "Multi Cast", "Corrosive"],
                 "character": "demon_hunter", "build_id": "bloodbane_crossbow"}
        calls = [
            ("evaluate_offer", offer),
            ("explain_pros_cons", offer),
            ("plan_progression", {"goal": "unlock_modes", "proposed_runes": ["generalist"],
                                  "active_skills": ["Explosive Arrows", "Cluster Bomb"]}),
        ]
        options = ["--language", "de"] if german else []
        if module == "soulstone_mcp":
            options += ["--offline-hud", "--db", ":memory:", "--runs-dir", "unused"]
            calls += [
                ("evaluate_offer", {"offers": ["Faydum", "Underson"], "screen_type": "titan_select"}),
                ("evaluate_offer", {"offers": ["Sandstorm"], "screen_type": "titan_power_draft"}),
                ("evaluate_offer", {"offers": ["Portal"], "screen_type": "primordial_portal_choice"}),
                ("summarize_run_journal", {}),
                ("get_live_hud_state", {}),
                ("query_15d2_catalog", {"query": "Co rrosive"}),
            ]
        else:
            calls += [("validate_runes", {"runes": ["generalist"]}),
                      ("recommend_titan", {"offered_titans": ["Faydum", "Underson"]})]
        requests = [("initialize", {}), ("tools/list", {})]
        requests += [("tools/call", {"name": name, "arguments": args}) for name, args in calls]
        requests += [("resources/read", {"uri": "soulstone://patch/1.5d2/rules"})]
        requests += [("tools/call", {"name": "unknown", "arguments": {}})]
        frames = [json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
                  for i, (method, params) in enumerate(requests)]
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-m", "soulstone_coach." + module, *options],
                cwd=tmp, env=dict(os.environ, HOME=tmp, PYTHONPATH=str(SRC), LANGUAGE="de"),
                input="\n".join(frames) + "\n", text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies), len(requests))
        for request, reply in zip(requests[:-1], replies[:-1]):
            self.assertIn("result", reply, request)
            payload = reply["result"]
            self.assertFalse(payload.get("isError"), (request, payload))
            if not german:
                if "structuredContent" in payload:
                    self.assertEnglish(payload["structuredContent"])
                elif "contents" in payload:
                    self.assertEnglish(json.loads(payload["contents"][0]["text"]))
                else:
                    self.assertEnglish(payload)
        self.assertIn("Unknown tool", str(replies[-1]))
        if module == "soulstone_mcp":
            self.assertTrue(replies[4]["result"]["structuredContent"]["rune_validation"]["blocked_by_patch_1_5d2"])
            self.assertEqual(replies[2]["result"]["structuredContent"]["card_index"], 1)
        return replies[2]["result"]["structuredContent"]

    def test_stdio_english_and_explicit_german(self):
        for module in ["soulstone_mcp", "mcp_server"]:
            en = self.stdio(module)
            de = self.stdio(module, True)
            self.assertEqual(en["chosen_card"], "Multi Cast")
            self.assertEqual(en["chosen_card"], de["chosen_card"])
            if module == "soulstone_mcp":
                self.assertIn("Pro:", en["coach_summary"])
                self.assertIn("Dafür:", de["coach_summary"])
                self.assertEqual(en["pros"], en["dafuer_de"])
                self.assertEqual(en["cons"], en["dagegen_de"])
            else:
                self.assertNotEqual(en["summary"], de["summary"])
