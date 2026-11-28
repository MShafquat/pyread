"""A bounded word language model for local, conservative text cleanup."""

import re
from collections import Counter

_WORD = re.compile(r"\b[A-Za-z]{3,24}\b")
_PAIR = re.compile(r"(?=\b([A-Za-z]{3,24}) +([A-Za-z]{3,24})\b)")
_BROKEN = re.compile(r"(?=\b([A-Za-z]{2,24})(?:[|¦�>][ \t]*| )([a-z]{2,24})\b)")
SAMPLE_SIZE = 128_000


class TextModel:
    """Learn word and adjacent word frequencies from a small text sample."""

    def __init__(self, reference: str):
        sample = reference[:SAMPLE_SIZE].lower()
        self.words = Counter(match.group() for match in _WORD.finditer(sample))
        self.pairs = Counter(match.groups() for match in _PAIR.finditer(sample))

    def clean(self, text: str) -> str:
        parts = []
        start = 0
        for match in _BROKEN.finditer(text):
            if match.start() < start:
                continue
            left, right = match.groups()
            a, b = left.lower(), right.lower()
            combined = self.words[a + b]
            separate = self.pairs[a, b]
            if (combined >= 4 and combined >= 4 * separate
                    and min(self.words[a], self.words[b]) <= 1):
                parts.extend((text[start:match.start()], left + right))
                start = match.end(2)
        parts.append(text[start:])
        return _WORD.sub(self._split, "".join(parts))

    def _split(self, match: re.Match[str]) -> str:
        word = match.group()
        if not word.islower() or self.words[word] > 1:
            return word
        options = [(self.pairs[word[:i], word[i:]], i) for i in range(3, len(word) - 2)]
        ranked = sorted((option for option in options if option[0] >= 4), reverse=True)
        if len(ranked) != 1:
            return word
        _, split = ranked[0]
        return word[:split] + " " + word[split:]


def clean_segments(segments: list[tuple[str, int, int]], reference: str) -> list[tuple[str, int, int]]:
    """Clean text without moving the original bookmark coordinates."""
    model = TextModel(reference)
    return [(model.clean(text), start, end) for text, start, end in segments]
