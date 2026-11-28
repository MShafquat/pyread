import hashlib
import json
import random
import sqlite3
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path

DB_PATH = Path.home() / ".pyread" / "state.db"
MAX_POOL_SIZE = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    identifier TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'nonfiction',
    genre TEXT NOT NULL DEFAULT '',
    offset INTEGER NOT NULL DEFAULT 0,
    added_at TEXT,
    last_read_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS page_cache (
    cache_key TEXT PRIMARY KEY,
    pages TEXT NOT NULL,
    used_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f', 'now'))
);
CREATE TABLE IF NOT EXISTS reading_sessions (
    id INTEGER PRIMARY KEY,
    book_identifier TEXT NOT NULL,
    title TEXT NOT NULL,
    pages INTEGER NOT NULL DEFAULT 0,
    seconds INTEGER,
    read_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    sessions = {row["name"] for row in conn.execute("PRAGMA table_info(reading_sessions)")}
    if "seconds" not in sessions:
        conn.execute("ALTER TABLE reading_sessions ADD COLUMN seconds INTEGER")
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(books)")}
    for col, ddl in (
        ("author",       "ALTER TABLE books ADD COLUMN author TEXT NOT NULL DEFAULT ''"),
        ("kind",         "ALTER TABLE books ADD COLUMN kind TEXT NOT NULL DEFAULT 'nonfiction'"),
        ("genre",        "ALTER TABLE books ADD COLUMN genre TEXT NOT NULL DEFAULT ''"),
        ("added_at",     "ALTER TABLE books ADD COLUMN added_at TEXT"),
        ("last_read_at", "ALTER TABLE books ADD COLUMN last_read_at TEXT"),
    ):
        if col not in cols:
            conn.execute(ddl)


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    try:
        with conn:
            yield conn
    finally:
        conn.close()



DEFAULT_SETTINGS = {"language": "en", "categories": "", "setup_complete": "no", "minutes": "15", "last_featured": "", "featured_queue": "{}"}


def get_setting(key: str) -> str:
    """Return a supported setting, using its default for existing installations."""
    if key not in DEFAULT_SETTINGS:
        raise KeyError(key)
    with _conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else DEFAULT_SETTINGS[key]


def set_setting(key: str, value: str) -> None:
    """Persist a validated setting."""
    if key not in DEFAULT_SETTINGS:
        raise KeyError(key)
    if key == "language" and value not in ("en", "any"):
        raise ValueError("Language must be 'en' or 'any'.")
    if key == "setup_complete" and value not in ("yes", "no"):
        raise ValueError("Setup status must be yes or no.")
    if key == "minutes" and (not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 180):
        raise ValueError("Reading time must be between 1 and 180 minutes.")
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

def count() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM books").fetchone()[0]


def add_book(identifier: str, title="", author="", kind="nonfiction", genre="") -> bool:
    """Return True if added; False if pool full or already present."""
    with _conn() as c:
        n = c.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        if n >= MAX_POOL_SIZE:
            return False
        try:
            c.execute(
                "INSERT INTO books (identifier, title, author, kind, genre, added_at) "
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (identifier, title, author, kind, genre),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def get_book(book_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
    return dict(row) if row else None


def list_books() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM books ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def remove_book(book_id: int) -> bool:
    with _conn() as c:
        cur = c.execute("DELETE FROM books WHERE id=?", (book_id,))
        return cur.rowcount > 0

def reset_progress(*, remove_books: bool = False) -> None:
    """Clear reading history and either reset bookmarks or empty the library."""
    with _conn() as conn:
        if remove_books:
            conn.execute("DELETE FROM books")
        else:
            conn.execute("UPDATE books SET offset=0, last_read_at=NULL")
        conn.execute("DELETE FROM reading_sessions")


def set_offset(book_id: int, offset: int) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE books SET offset=?, last_read_at=strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id=?",
            (offset, book_id),
        )

def record_reading(book_id: int, offset: int, pages: int, seconds: int | None = None) -> None:
    """Save a bookmark and record completed interactive pages atomically."""
    with _conn() as c:
        book = c.execute("SELECT identifier, title FROM books WHERE id=?", (book_id,)).fetchone()
        if book is None:
            return
        c.execute(
            "UPDATE books SET offset=?, last_read_at=strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id=?",
            (offset, book_id),
        )
        if pages or seconds:
            c.execute("INSERT INTO reading_sessions (book_identifier, title, pages, seconds) VALUES (?, ?, ?, ?)",
                      (book["identifier"], book["title"], pages, seconds))


def cached_pages(segments: list[tuple[str, int, int]], width: int, height: int,
                 paginate) -> list[tuple[str, int]]:
    """Cache recent page layouts, keyed by text, offsets and terminal dimensions."""
    encoded = json.dumps([1, segments, width, height], ensure_ascii=False).encode("utf-8")
    key = hashlib.sha256(encoded).hexdigest()
    with _conn() as c:
        row = c.execute("SELECT pages FROM page_cache WHERE cache_key=?", (key,)).fetchone()
        if row:
            c.execute("UPDATE page_cache SET used_at=strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE cache_key=?", (key,))
            return [(page, offset) for page, offset in json.loads(row[0])]
    pages = paginate(segments, width, height)
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO page_cache (cache_key, pages) VALUES (?, ?)",
                  (key, json.dumps(pages, ensure_ascii=False)))
        c.execute("DELETE FROM page_cache WHERE cache_key NOT IN "
                  "(SELECT cache_key FROM page_cache ORDER BY used_at DESC LIMIT 30)")
    return pages


def pages_by_book() -> dict[str, int]:
    return {row["book_identifier"]: row["pages"] for row in reading_stats()}


def reading_stats() -> list[dict]:
    """Summarize completed screen pages, including books removed from the pool."""
    with _conn() as c:
        rows = c.execute(
            "SELECT book_identifier, title, SUM(pages) AS pages, COUNT(*) AS sessions, SUM(seconds) AS seconds "
            "FROM reading_sessions GROUP BY book_identifier ORDER BY pages DESC, title"
        ).fetchall()
    return [dict(row) for row in rows]


def advance_offset(book_id: int, chars: int) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE books SET offset = offset + ?, last_read_at = datetime('now') WHERE id=?",
            (chars, book_id),
        )


def last_read() -> dict | None:
    with _conn() as c:
        row = c.execute(
            "SELECT * FROM books WHERE last_read_at IS NOT NULL "
            "ORDER BY last_read_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def pick_random(exclude_id: int | None = None) -> dict | None:
    books = list_books()
    if not books:
        return None
    candidates = [b for b in books if b["id"] != exclude_id] or books
    return random.choice(candidates)