"""English source messages, with an optional German stdio session."""
import json
from pathlib import Path
from typing import Any

# Configure once before loading advisor or Titan data for the stdio process.
_german: dict[str, str] = {}


def configure(language: str) -> None:
    global _german
    path = Path(__file__).parent / "data/de.json"
    _german = json.loads(path.read_text(encoding="utf-8")) if language == "de" else {}


def message(english: str, *args: object) -> str:
    template = _german.get(english) or english
    return template.format(*args) if args else template


def localize(value: Any) -> Any:
    """Translate exact catalog strings, leaving identifiers and types intact."""
    if not _german or value == "Passive":
        return value
    if isinstance(value, dict):
        return {key: localize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [localize(item) for item in value]
    return message(value) if isinstance(value, str) else value


def public_fields(value: Any) -> Any:
    """Keep legacy field names and expose language-neutral names for new clients."""
    if isinstance(value, list):
        return [public_fields(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: public_fields(item) for key, item in value.items()}
    for key in value:
        if key.endswith("_de"):
            alias = {"dafuer_de": "pros", "dagegen_de": "cons"}.get(key, key[:-3])
            result.setdefault(alias, result[key])
    return result
