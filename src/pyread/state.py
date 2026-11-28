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
CREATE TABLE IF NOT EXISTS reading_sessions (
    id INTEGER PRIMARY KEY,
    book_identifier TEXT NOT NULL,
    title TEXT NOT NULL,
    pages INTEGER NOT NULL DEFAULT 0,
    read_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _migrate(conn: sqlite3.Connection) -> None:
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

def set_offset(book_id: int, offset: int) -> None:
    with _conn() as c:
        c.execute(
            "UPDATE books SET offset=?, last_read_at=strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id=?",
            (offset, book_id),
        )

def record_reading(book_id: int, offset: int, pages: int) -> None:
    """Save a bookmark and record completed interactive pages atomically."""
    with _conn() as c:
        book = c.execute("SELECT identifier, title FROM books WHERE id=?", (book_id,)).fetchone()
        if book is None:
            return
        c.execute(
            "UPDATE books SET offset=?, last_read_at=strftime('%Y-%m-%d %H:%M:%f', 'now') WHERE id=?",
            (offset, book_id),
        )
        if pages:
            c.execute("INSERT INTO reading_sessions (book_identifier, title, pages) VALUES (?, ?, ?)",
                      (book["identifier"], book["title"], pages))


def reading_stats() -> list[dict]:
    """Summarize completed screen pages, including books removed from the pool."""
    with _conn() as c:
        rows = c.execute(
            "SELECT book_identifier, title, SUM(pages) AS pages, COUNT(*) AS sessions "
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