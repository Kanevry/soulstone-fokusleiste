"""Minimal offline CLI for the MIT Assist-Only soulstone-coach package."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import build_static_explorer, plugin_contract, svg_badges


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="soulstone-coach")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Show assist-only isolation guarantees")
    exp = sub.add_parser("build-explorer", help="Rebuild static docs/index.html")
    exp.add_argument("--out", default="docs/index.html")
    badges = sub.add_parser("build-badges", help="Rebuild MIT SVG badge kit")
    badges.add_argument("--out", default="assets/badges")

    args = parser.parse_args(argv)
    pkg_dir = Path(__file__).resolve().parent
    if args.command == "status":
        plugin = plugin_contract.AssistOnlyPlugin()
        print(
            json.dumps(
                {
                    "plugin_id": plugin.plugin_id,
                    "mode": plugin.mode,
                    "input_allowed": plugin.input_allowed,
                    "supports_input_dispatch": plugin.supports_input_dispatch,
                    "allowed_modules": sorted(plugin.allowed_modules()),
                },
                indent=2,
            )
        )
        return 0
    if args.command == "build-explorer":
        meta = build_static_explorer.build_static_explorer(
            Path(args.out), soulstone_dir=pkg_dir
        )
        print(json.dumps(meta, indent=2))
        return 0
    if args.command == "build-badges":
        manifest = svg_badges.export_badge_kit(Path(args.out), soulstone_dir=pkg_dir)
        print(json.dumps(manifest["counts"], indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
