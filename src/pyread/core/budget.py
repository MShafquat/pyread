WPM_NONFICTION = 238
WPM_FICTION = 260


def target_words(minutes: int, kind: str = "nonfiction") -> int:
    """Estimate how many words a reader can cover in `minutes`.

    Uses genre-specific silent reading speeds (Brysbaert 2019):
    non-fiction ≈ 238 wpm, fiction ≈ 260 wpm.
    """
    if minutes < 0:
        raise ValueError("minutes must be non-negative")
    wpm = WPM_FICTION if kind == "fiction" else WPM_NONFICTION
    return int(minutes * wpm)