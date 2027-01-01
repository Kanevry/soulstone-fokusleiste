# Working on Soulstone Fokusleiste

This public repository is a stand-alone, assist-only companion for Soulstone Survivors patch 1.5d2. Work on a feature branch. Keep changes reproducible from this checkout alone.

## Project map

| Path under `src/soulstone_coach/` | Responsibility |
| --- | --- |
| `build_static_explorer.py` | HTML, CSS, embedded JS scoring and the UI for GitHub Pages |
| `svg_badges.py` | Original geometric badges and their manifest |
| `data/` | English profiles, card aliases, Titan evidence and example run |
| `coach_language.py`, `data/de.json`, `data/explorer_de.json` | Coaching and page translations |
| `progression_advisor.py`, `run_strategy.py`, `titan_hunt.py` | Scoring, rune checks, run phases and Titan advice |
| `knowledge_db.py` | SQLite ingestion and FTS5 search |
| `cli.py`, `soulstone_mcp.py`, `mcp_server.py` | Command line, primary stdio server and compact stdio server |
| `plugin_contract.py` | Assist-only boundary |

Keep `strategy_sources.json` identical to `data/strategy_sources.json`. Edit the generator before regenerating `docs/index.html`. Use English source messages and provide German equivalents with matching placeholders. Browser locale must never override the default or an explicit selection. Keep canonical names, multilingual OCR aliases, JSON keys, tool names and score semantics stable.

## Check a change

Run in an isolated environment from the repository root with Python 3.11+ and SQLite FTS5. Use disposable storage for databases and example journals.

```sh
export PYTHONPATH=src
python3 -m soulstone_coach.cli status
python3 -m soulstone_coach.cli build-explorer --out docs/index.html
python3 -m soulstone_coach.cli build-badges --out assets/badges
python3 -m unittest discover -s tests -v
git diff --check
```

Expect 524 cards, 20 builds, 20 runes, 12 Titans, 110 inline emblems and 204 SVG files in the full kit. Review generated diffs, including the badge manifest. The stdio tests exercise both servers and verify English and explicit German output.

For the optional browser test use an isolated, network-disabled container with Node.js, `puppeteer-core` and a compatible Chromium executable. Set `CHROME` to that executable. The harness disables Chromium sandboxing inside the container. Run `node tests/browser.cjs` to check desktop, mobile, storage failures and language switching. Append `--capture` only when intentionally refreshing the English README screenshots. Inspect both images and update their alt text if the example changes.

## Boundaries

- Keep `mode="assist"`, `input_allowed=False` and input dispatch disabled. Do not automate game input, access game memory or inject code.
- Use only the public snapshot and synthetic fixtures. Keep personal profiles, journals, local paths, credentials, game art, proprietary tooltips and third-party dumps out of commits.
- Keep the page self-contained with no remote assets, analytics or tracking. Use `--offline-hud` and an empty journal directory for MCP checks.
- Mark estimates as heuristic. Avoid claims about later patch versions without new evidence.
- Report test results and limitations. Obtain explicit authorization before pushing, opening a PR, merging or deploying.
