"""Session-local OCR reuse for the crops supplied by live.read and retry helpers."""
from hashlib import sha256
import re

from fast import MemoOCR
from ranking import KNOWN


_TITLES = {(500, 54), (375, 41)}
_DETAILS = (490, 348)
_EXACT_CROPS = frozenset({
    (11, (1990, 300)),  # live.passive_visible OPTIONS
    (7, (176, 88)),     # live.read right-edge stat retry
    (7, (484, 92)),     # live.retry_stats recover
    (7, (500, 84)),     # live.retry_stats Behemoth/Indomitable
    (7, (570, 94)),     # cathedral.check_line
    (7, (160, 96)),     # cathedral.split_stat
    (7, (150, 80)),     # cathedral.single_stat Max Health
    (7, (554, 108)),    # cathedral.single_stat percent
    (6, (510, 335)),    # cathedral.cycle_powers body
    (7, (224, 92)),     # cathedral.cycle_powers wrath armor
    (7, (420, 54)),     # cathedral.cycle_powers title
})


def _is_card_parser_retry(mode, size):
    # card_parser.recover_stats upscales (490 - left, 48) by 2x -> (even width <= 980, 96).
    w, h = size
    return mode == 7 and h == 96 and 2 <= w <= 980 and w % 2 == 0


def _key(image, mode):
    gray = image.convert("L")
    title = mode == 7 and image.size in _TITLES
    detail = mode == 6 and image.size == _DETAILS
    if title or detail:
        # Subtract the minimum without clipping. Equal fingerprints require
        # every pixel to shift equally, including signs, digits and targets.
        low, high = gray.getextrema()
        if high - low < 64:
            return None
        if low:
            gray = gray.point(lambda value: value - low)
    elif (mode, image.size) not in _EXACT_CROPS and not _is_card_parser_retry(mode, image.size):
        return None
    # Option and stat retries use exact OCR inputs, as in MemoOCR.
    return image.size, mode, sha256(gray.tobytes()).digest()


class FastVision(MemoOCR):
    """Drop-in for MemoOCR. Keep only digests and confident word tuples."""

    def __init__(self, ocr, limit=96, aliases=KNOWN):
        super().__init__(ocr, limit)
        self.aliases = aliases

    def _trusted(self, size, words):
        if not words or any(score < 85 or not word.strip() or "?" in word
                            for _, _, score, word in words):
            return False
        if size in _TITLES:
            # Same confidence threshold and apostrophe handling as live.read.
            from watch import classify
            return classify(words,self.aliases) is not None
        if size == _DETAILS:
            # A missing stat must get another chance on the next frame.
            return any(re.fullmatch(r"[+-]\d+%?", w) for _, _, _, w in words)
        return True

    def words(self, image, mode=11):
        key = _key(image, mode)
        if key is not None and key in self.cache:
            self.hits += 1
            self.cache.move_to_end(key)
            return list(self.cache[key])

        self.misses += 1
        words = self.ocr.words(image, mode)
        if key is not None and self.limit > 0 and self._trusted(image.size, words):
            self.cache[key] = tuple(words)
            if len(self.cache) > self.limit:
                self.cache.popitem(last=False)
        return words
