# Soulstone Fokusleiste — Assist-Only Patch 1.5d2 Coach, SQLite/FTS5 Explorer & MCP Server

**Live Build Explorer (GitHub Pages):** https://kanevry.github.io/soulstone-fokusleiste/

An offline, MIT-licensed Patch `1.5d2` companion for *Soulstone Survivors* featuring:
- **Static Build Explorer (`docs/index.html`):** zero-dependency *Diegetische Fokusleiste* web UI covering `524` cards, `20` builds, `20` runes, `12` Titan Hunt arenas, and `204` original geometric SVG emblems.
- **SQLite STRICT + Dual-FTS5 Knowledge DB (`knowledge_db.py`):** `unicode61` exact/prefix search plus `trigram` OCR typo rescue (`< 1 ms`).
- **Local `stdio` MCP Server (`soulstone_mcp.py` & `mcp_server.py`):** read-only JSON-RPC 2.0 tools for card offer evaluation, *Dafür / Dagegen* reasoning, progression planning, rune validation, and catalog queries.
- **Assist-Only Plugin Contract (`plugin_contract.py`):** cleanly separates read-only coaching (`mode="assist"`, `input_allowed=False`) from any external runtime extension.

> Unofficial community tool; not affiliated with or endorsed by Game Smithing Limited.

## Assist-Only Architecture & Plugin Contract

The public core ships strictly in **`mode="assist"`** (`input_allowed = False`, `supports_input_dispatch = False`) via `AssistOnlyPlugin`:

- Zero synthetic keyboard or mouse injection.
- Zero game memory reading or DLL/mod injection.
- Zero bundled third-party game artwork, icons, or tooltip prose (`assets/badges/` contains `204` MIT-licensed geometric SVGs).
- Extensible via the `AutonomyPlugin` protocol (`soulstone_coach.plugin_contract`) for custom local assist consumers.

## Quickstart

```sh
# 1) Inspect assist-only isolation guarantees
PYTHONPATH=src python3 -m soulstone_coach.cli status

# 2) Build and query the local SQLite STRICT + Dual-FTS5 knowledge database
PYTHONPATH=src python3 -m soulstone_coach.knowledge_db --db /tmp/soulstone_15d2.sqlite3 --ingest
PYTHONPATH=src python3 -m soulstone_coach.knowledge_db --db /tmp/soulstone_15d2.sqlite3 --search "Co rrosive"

# 3) Regenerate the zero-dependency static GitHub Pages explorer
PYTHONPATH=src python3 -m soulstone_coach.cli build-explorer --out docs/index.html

# 4) Run the standalone test suite
python3 -m unittest discover -s tests -v
```

## `soulstone-mcp` Local `stdio` Configuration

Add the local read-only MCP server to your client configuration:

```json
{
  "mcpServers": {
    "soulstone-mcp": {
      "command": "python3",
      "args": ["-m", "soulstone_coach.soulstone_mcp", "--offline-hud"],
      "env": {
        "PYTHONPATH": "src"
      }
    }
  }
}
```

Exposed read-only tools: `evaluate_offer`, `explain_pros_cons`, `plan_progression`, `query_15d2_catalog`, `summarize_run_journal`, and optional loopback `get_live_hud_state` (default disabled via `--offline-hud`).

## Verified Patch 1.5d2 Benchmarks

| Component | Measured Latency | Budget |
| --- | ---: | --- |
| `native/ss_pixels.rs` (`count_bar_slots`, zero-crate Rust) | **17.44 us p50** / 19.68 us p95 | `< 50 us` |
| `progression_advisor.score_offer` (`524`-card catalog) | **40.62 us mean** | `< 100 us` |
| `run_strategy.recommend_action` | **66.99 us p50** / 69.98 us p95 | `< 100 us` |
| `knowledge_db.py` trigram OCR rescue (`n=120`) | **0.52 ms p50** / 0.79 ms p95 | `< 1.0 ms` |
| `soulstone_mcp.py` `stdio` `evaluate_offer` (`n=10`) | **0.67 ms p50** / 1.04 ms p95 | `< 5.0 ms` |

## Privacy & License

- 100% offline by default: zero telemetry, zero cookies, zero remote requests, zero cloud uploads.
- Static explorer (`docs/index.html`) loads zero external scripts, fonts, or images.
- Licensed under the **MIT License** (`LICENSE`). See `NOTICE` for trademark and asset disclaimers.
