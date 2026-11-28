"""Small edition-trained unigram model for high-confidence OCR substitutions."""

import re
from collections import Counter

_WORD = re.compile(r"\b[a-zA-Z]{3,}\b")
_NOISY_WORD = re.compile(r"\b[A-Z]?[a-z]+[013578][a-z]+\b")
_CONFUSIONS = {
    "0": "o", "1": "il", "3": "e", "5": "s", "7": "t", "8": "b",
}


class OCRModel:
    """Rank lookalike corrections using clean words found in the same edition."""

    def __init__(self, reference: str):
        self._words = Counter(match.group().lower() for match in _WORD.finditer(reference))

    def clean(self, text: str) -> str:
        return _NOISY_WORD.sub(self._correct, text)

    def _correct(self, match: re.Match[str]) -> str:
        word = match.group()
        index = next(i for i, letter in enumerate(word) if letter.isdigit())
        candidates = [word[:index] + letter + word[index + 1:]
                      for letter in _CONFUSIONS[word[index]]]
        ranked = sorted(candidates, key=lambda candidate: self._words[candidate.lower()], reverse=True)
        best = ranked[0]
        confidence = self._words[best.lower()]
        runner_up = self._words[ranked[1].lower()] if len(ranked) > 1 else 0
        if confidence >= 3 and confidence >= 3 * runner_up:
            return best
        return word
