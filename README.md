# Soulstone Fokusleiste

**Compare a card offer, check your six skills and plan your next rune unlock in Soulstone Survivors.** This unofficial companion uses a fixed patch 1.5d2 snapshot. It runs offline and leaves every decision and game input to you.

[Open the Build Explorer](https://kanevry.github.io/soulstone-fokusleiste/) · [Run locally](#run-locally) · [Connect an AI assistant](#connect-an-ai-assistant) · [Agent guide](AGENTS.md)

![English offer view for Bloodbane Crossbow. Multi Cast leads with 89 points, ahead of Altar of Chaos at 65 and Corrosive at 50.](assets/screenshots/offer.png)

## Try a decision

1. Open **HUD** with the Bloodbane Crossbow preset. Multi Cast leads by 24 points. It can improve casts across the bar but offers no direct protection. Scores rank options within an offer. They do not predict damage percentages.
2. Open **Edit cards & stats**. Enter `Touch of Evil`, `Touch of Decadence` and `Touch of Wrath` in order. Move HP from 85% to 20%. The recommendation shifts from damage to movement speed for safer dodges.
3. Choose **Check Generalist**, then **Builds**. The default bar has eight distinct skill types. Generalist needs twenty. Repeated types instead contribute to Synchrony.

![The Builds view shows six skill slots, tags, eight distinct types and a 25.5% Synchrony bonus from 17 repeats. The rune panel explains each patch rule.](assets/screenshots/build.png)

The explorer includes 524 cards, 20 builds, 20 runes and 12 Titan entries. **Verified** and **heuristic** labels distinguish evidence from estimates. A preset can include locked runes. Confirm unlocks and current patch values in the game.

English is the default even in a German browser. Choose **Deutsch** in the header to switch without losing the current build. Only an explicit language choice is saved in browser storage. If storage is unavailable, the switch works until you reload. Game names and search aliases retain their original spellings.

## Run locally

Clone the project with Git. Open [docs/index.html](docs/index.html) in a browser for the complete offline interface. No server, account, game installation or Python is needed for the page.

```sh
git clone https://github.com/Kanevry/soulstone-fokusleiste.git
cd soulstone-fokusleiste
```

For the CLI and MCP tools, use Python 3.11+ with SQLite 3.37+ and FTS5 including the trigram tokenizer. The commands below run from the repository root in a POSIX shell and use only the Python standard library.

```sh
export PYTHONPATH=src
python3 -m soulstone_coach.cli status
python3 -m unittest discover -s tests -v
```

Expect `"mode": "assist"`, `"input_allowed": false`, `"supports_input_dispatch": false` and a test run ending in `OK`.

### Look up a misread card

Build an isolated database from the bundled snapshot. The empty runs path keeps personal journals out of this example. Use a fresh database after switching from older German data.

```sh
work=$(mktemp -d)
python3 -m soulstone_coach.knowledge_db --db "$work/coach.sqlite3" --runs-dir "$work/runs" --ingest
python3 -m soulstone_coach.knowledge_db --db "$work/coach.sqlite3" --search "Co rrosive"
```

Expect 524 cards, 20 builds, 20 runes and 12 Titan pools. The search uses `trigram_rescue` and returns `Corrosive`. The `matched_alias` field records the original spelling, including German aliases.

## Connect an AI assistant

Start the read-only Model Context Protocol server from the project root. For a client with a different working directory, replace `src` and `unused-runs` with absolute paths. The example uses an in-memory database, an unused journal directory and no live HUD requests.

```json
{
  "mcpServers": {
    "soulstone-mcp": {
      "command": "python3",
      "args": ["-m", "soulstone_coach.soulstone_mcp", "--offline-hud", "--db", ":memory:", "--runs-dir", "unused-runs"],
      "env": {"PYTHONPATH": "src"}
    }
  }
}
```

Try this prompt once connected.

```text
Use soulstone-mcp in read-only mode. Call evaluate_offer for character
demon_hunter, build_id bloodbane_crossbow and offers ["Altar of Chaos",
"Multi Cast", "Corrosive"] in that order. Give the best card, one benefit
and one drawback. Then call plan_progression for goal unlock_modes with
proposed_runes ["generalist"] and active_skills ["Explosive Arrows",
"Cluster Bomb"]. Explain the patch restriction. Use only the bundled
snapshot. Do not query live HUD state or journals or send game input.
```

Expect **Multi Cast** at zero-based index 1 and a warning that Generalist needs 20 distinct types. The Python coach includes run-phase adjustments, so scores can differ from the lightweight web calculator.

The other tools are `explain_pros_cons`, `query_15d2_catalog`, `summarize_run_journal` and `get_live_hud_state`. The last returns `hud_offline` with the configuration above. Without `--offline-hud` a HUD request can query a local loopback endpoint. Check what your MCP client shares with its model before using personal data.

Both `soulstone_coach.soulstone_mcp` and the smaller `soulstone_coach.mcp_server` accept `--language de` for German coaching. English is the default. Use `pros`, `cons` and `coach_summary` for new offer integrations. Legacy keys including `dafuer_de`, `dagegen_de` and `coach_summary_de` are retained and follow the selected coaching language. Raw SQL returns stored values. Protocol and CLI help are in English.

## Contribute

See [AGENTS.md](AGENTS.md) for the source map, regeneration commands and browser checks. If this companion helped you choose a build, a voluntary [GitHub star](https://github.com/Kanevry/soulstone-fokusleiste) helps other players find it.

Released under the [MIT license](LICENSE). The screenshots show the project’s own UI and original geometric emblems. No game artwork is bundled. This project is independent of Game Smithing Limited. See [NOTICE](NOTICE).
