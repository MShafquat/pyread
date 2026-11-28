"""Local copies of source text; stable bytes keep saved bookmarks valid."""

import hashlib
import os
import tempfile
from pathlib import Path
from collections.abc import Callable


def _cache_path(directory: Path, identifier: str) -> Path:
    key = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    return directory / f"{key}.txt"


def read_cached_text(directory: Path, identifier: str) -> str | None:
    """Read the exact cached edition without contacting the network."""
    try:
        with _cache_path(directory, identifier).open(encoding="utf-8", newline="") as cached:
            return cached.read()
    except FileNotFoundError:
        return None


def cached_text(directory: Path, identifier: str, fetch: Callable[[], str]) -> str:
    """Read a previously downloaded edition, or atomically cache its text."""
    path = _cache_path(directory, identifier)
    cached = read_cached_text(directory, identifier)
    if cached is not None:
        return cached
    text = fetch()
    if not text.strip():
        raise ValueError("The book server returned an empty text.")
    directory.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=directory, prefix=".download-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(text)
        # Avoid replacing a copy used by another reader and invalidating offsets.
        try:
            os.link(temporary, path)
        except FileExistsError:
            with path.open(encoding="utf-8", newline="") as cached:
                return cached.read()
    finally:
        os.unlink(temporary)
    return text
