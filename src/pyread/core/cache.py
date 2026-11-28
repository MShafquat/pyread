"""Local copies of source text; stable bytes keep saved bookmarks valid."""

import hashlib
import os
import tempfile
from pathlib import Path
from collections.abc import Callable


def cached_text(directory: Path, identifier: str, fetch: Callable[[], str]) -> str:
    """Read a previously downloaded edition, or atomically cache its text."""
    key = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    path = directory / f"{key}.txt"
    try:
        with path.open(encoding="utf-8", newline="") as cached:
            return cached.read()
    except FileNotFoundError:
        pass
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
