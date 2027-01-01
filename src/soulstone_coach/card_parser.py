"""Conservative re-reading of the last stat line on an existing OCR crop."""
import re

from catalog import STAT_LABELS

_ARROW = r"(?:→|»|›|->)"


def _reading(words, unit, single):
    # A crop may include trailing label words. Never skip a dubious number.
    text = " ".join(w if score >= 80 else "?" for _, _, score, w in words)
    tail = text.split(":")[-1].strip().replace("−", "-")
    value = r"-\d+%" if single == "-" else r"\+\d+" + unit
    if single:
        return (tail,) if re.fullmatch(value, tail) else None
    pair = re.fullmatch(f"({value})(?:\\s*{_ARROW}\\s*|\\s+)({value})", tail)
    if pair and int(pair[1].rstrip("%")) < int(pair[2].rstrip("%")):
        return pair.groups()
    return None


def recover_stats(ocr, block, words, name, desc):
    """Require two matching crops and preserve any legible endpoint."""
    if not words or name not in STAT_LABELS:
        return desc
    label, sep, tail = desc.rpartition(":")
    if not sep or not any(label.casefold().endswith(s) for s in STAT_LABELS[name]):
        return desc
    unit = "" if name in ("Behemoth", "Indomitable") else "%"
    single = {"Indomitable": "+", "Nature's Guardian": "-"}.get(name)
    tail = tail.strip().replace("−", "-")
    seen = re.findall(r"[+-]\d+%?", tail)
    if single:
        # live.read may append a right-edge retry after the unknown token.
        if tail not in ("?", "+h", "") and not re.fullmatch(r"\? -\d+%", tail):
            return desc
    elif len(seen) >= 2 or not re.search(rf"\?|{_ARROW}", tail):
        return desc
    elif re.search(r"\d", re.sub(r"[+-]\d+%?", "", tail)):
        # An unsigned number is still evidence. Do not silently overwrite it.
        return desc
    y = max(w[1] for w in words)
    # Start just before the first stat token, including low-confidence words.
    start = max((i+1 for i,w in enumerate(words) if w[3].endswith(":")), default=0)
    left = max(0, words[start][0]-6) if start < len(words) else 220
    first = None
    for dy in (-16, -12):
        crop = block.crop((left, y + dy, 490, y + dy + 48))
        retry = ocr.words(crop.resize(((490-left)*2, 96)), 7)
        values = _reading(retry, unit, single)
        if not values or (first and first != values):
            return desc
        if seen:
            # Unknown or arrow before a single reading means the right end survived.
            side = -1 if re.match(rf"\?|{_ARROW}", tail) else 0
            if values[side] != seen[0]:
                return desc
        first = values
    return label + ": " + " ".join(first)
