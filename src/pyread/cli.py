from __future__ import annotations

import json
import os
import random
import re
import sys
from urllib.parse import quote as url_quote
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
from contextlib import contextmanager, nullcontext
from functools import wraps
from concurrent.futures import ThreadPoolExecutor

import click
import requests
import typer
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich.markup import escape

from pyread import state
from pyread.terminal import key_reader
from pyread.core.budget import target_words
from pyread.core.cache import cached_text, read_cached_text
from pyread.core.timer import ReadingTimer
from pyread.core.text_model import SAMPLE_SIZE, clean_segments
from pyread.core.extractor import book_text_end, collect_segments, strip_front_matter
from pyread.core.fetcher import (
    book_description,
    available_identifier,
    fetch_book_text,
    search_books,
)

app = typer.Typer(help="A terminal-based reading tool.")
console = Console()


@contextmanager
def _screen():
    """Keep one alternate screen open across nested views."""
    with (nullcontext() if console.is_alt_screen else console.screen()):
        yield


def _wait_to_close(message: str) -> None:
    console.print(Text(message, style="dim"))
    try:
        click.getchar()
    except (KeyboardInterrupt, EOFError):
        pass


def _fullscreen_command(command):
    @wraps(command)
    def run(*args, **kwargs):
        if (console.is_alt_screen
                or kwargs.get("no_pager") or not sys.stdin.isatty() or not sys.stdout.isatty()):
            return command(*args, **kwargs)
        with _screen():
            try:
                return command(*args, **kwargs)
            finally:
                _wait_to_close("Press any key to close.")
    return run


# ---------- Pager helpers ----------

def _paginate(segments: list[tuple[str, int, int]], width: int, height: int) -> list[tuple[str, int]]:
    """Make bounded pages; resume at a paragraph start to avoid losing text."""
    pages = []
    lines: list[str] = []
    page_start = 0
    for paragraph, start, _ in segments:
        wrapped = [line.plain for line in Text(paragraph).wrap(console, max(1, width), overflow="fold")]
        if lines and len(lines) + 1 + len(wrapped) <= height:
            lines.append("")
        elif lines:
            pages.append(("\n".join(lines), page_start))
            lines = []
        while wrapped:
            if not lines:
                page_start = start
            available = height - len(lines)
            lines.extend(wrapped[:available])
            wrapped = wrapped[available:]
            if len(lines) == height:
                pages.append(("\n".join(lines), page_start))
                lines = []
    if lines:
        pages.append(("\n".join(lines), page_start))
    return pages


def _terminal_size() -> tuple[int, int]:
    """Prefer the output terminal's current size over stale COLUMNS/LINES."""
    try:
        size = os.get_terminal_size(console.file.fileno())
        if size.columns > 0 and size.lines > 0:
            return size.columns, size.lines
    except (AttributeError, OSError, ValueError):
        pass
    size = console.size
    return size.width, size.height


def _page_size(max_lines: int = 12) -> tuple[int, int]:
    """Reserve space for the border, controls and a bottom margin."""
    width, height = _terminal_size()
    return max(1, min(width - 4, 100)), max(1, min(max_lines, height - 8))


def _render_page(text: str, num: int, total: int, title: str, timer_expired: bool = False,
                 progress: str | None = None) -> None:
    width, height = _terminal_size()
    # Rich also consults COLUMNS when rendering; use the same measured dimensions
    # for wrapping and output so a stale environment cannot add extra rows.
    screen = Console(file=console.file, width=width, height=height,
                     force_terminal=console.is_terminal, color_system=console.color_system,
                     no_color=console.no_color)
    screen.clear()
    heading = Text(title, style="bold cyan", overflow="ellipsis", no_wrap=True)
    subtitle = f"{num} / {total}" + (f" · Book {progress}" if progress else "")
    screen.print(Panel(Text(text), title=heading, subtitle=subtitle,
                        border_style="cyan", padding=(0, 1), width=min(width, 104)),
                  width=width)
    controls_text = "Timer finished • " if timer_expired else ""
    controls_text += "n/space next  p previous  q save & quit"
    controls = Text(controls_text, style="yellow" if timer_expired else "dim", no_wrap=True, overflow="ellipsis")
    screen.print(controls, justify="center", crop=True, width=width)


def _read_interactive(
    segments: list[tuple[str, int, int]], title: str, total_chars: int,
    timer: ReadingTimer | None = None, page_lines: int = 12,
    progress: BookProgress | None = None, excerpt_start: int = 0,
) -> tuple[int, bool, int]:
    """Navigate pages, counting each completed page once per layout."""
    width, height = _page_size(page_lines)
    pages = state.cached_pages(segments, width, height, _paginate)
    idx = 0
    completed: set[int] = set()
    pages_read = 0
    while True:
        new_width, new_height = _page_size(page_lines)
        if (new_width, new_height) != (width, height):
            # Save completed counts before rebuilding; resume at a safe paragraph boundary.
            pages_read += len(completed)
            completed.clear()
            offset = pages[idx][1]
            width, height = new_width, new_height
            pages = state.cached_pages(segments, width, height, _paginate)
            idx = next((i for i, page in enumerate(pages) if page[1] >= offset), len(pages) - 1)
        _render_page(pages[idx][0], idx + 1, len(pages), title,
                     timer_expired=bool(timer and timer.expired.is_set()),
                     progress=progress.label(excerpt_start + pages[idx][1]) if progress else None)
        try:
            key = click.getchar()
        except (KeyboardInterrupt, EOFError):
            return pages[idx][1], False, pages_read + len(completed)

        if key in ("q", "Q"):
            return pages[idx][1], False, pages_read + len(completed)
        if key in ("n", "N", " ", "\r", "\n", "\x1b[C"):
            completed.add(idx)
            if idx < len(pages) - 1:
                idx += 1
            else:
                return total_chars, True, pages_read + len(completed)
        elif key in ("p", "P", "\x7f", "\x1b[D") and idx > 0:
            idx -= 1


def _preview_lines(value: str, width: int, height: int) -> Text:
    """Wrap preview text and mark omitted content without slicing words."""
    lines: list[list[str]] = [[]]
    used = 0
    for word in value.split():
        cells = Text(word).cell_len
        if cells > width:
            word = "…"
            cells = 1
        if lines[-1] and used + 1 + cells > width:
            lines.append([])
            used = 0
        used += cells + bool(lines[-1])
        lines[-1].append(word)

    visible = [" ".join(words) for words in lines[:height]]
    if len(lines) > height:
        last_words = lines[height - 1]
        while last_words and Text(" ".join(last_words) + "…").cell_len > width:
            last_words.pop()
        visible[-1] = " ".join(last_words) + "…"
    # The preview is already wrapped to the panel's inner width.
    return Text("\n".join(visible), no_wrap=True, overflow="ignore")


def _select_search_results(results: list[dict], query: str) -> list[int]:
    """Choose results with keys on a terminal, or numbered input when piped."""
    suggested = any("category" in book for book in results)
    title = "Suggested books" if suggested else f"Results for {query!r}"
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        table = Table(title=Text(title))
        table.add_column("#", justify="right")
        table.add_column("Title")
        table.add_column("Author")
        table.add_column("Category" if suggested else "Source")
        for index, result in enumerate(results, 1):
            table.add_row(str(index), Text(result["title"]), Text(result["author"]), result.get("category", result.get("source", "Archive")))
        console.print(table)
        raw = Prompt.ask("Numbers to add, comma-separated (or q to cancel)", default="q")
        if raw.strip().lower() == "q":
            return []
        try:
            indices = list(dict.fromkeys(int(value.strip()) - 1 for value in raw.split(",")))
        except ValueError:
            console.print("[red]Invalid selection.[/red]")
            return []
        return [index for index in indices if 0 <= index < len(results)]

    with key_reader() as read_key:
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            return _browse_results(results, title, suggested, read_key, executor)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)


def _browse_results(results, title, suggested, read_key, executor) -> list[int]:
    cursor = 0
    selected: set[int] = set()
    descriptions = {}
    pending = None
    while True:
        # Leave room for the title, table borders, controls and the terminal's last row.
        terminal_width, terminal_height = _terminal_size()
        detail_lines = min(3, max(0, terminal_height - 11))
        page_size = max(1, min(8, terminal_height - 10 - detail_lines))
        start = (cursor // page_size) * page_size
        console.clear()
        table = Table(title=Text(f"{title} ({cursor + 1}/{len(results)})"),
                      expand=True)
        table.add_column("", width=2, no_wrap=True)
        table.add_column("", width=3, no_wrap=True)
        table.add_column("Title", overflow="ellipsis", no_wrap=True)
        table.add_column("Author", overflow="ellipsis", no_wrap=True)
        table.add_column("Category" if suggested else "Source", overflow="ellipsis", no_wrap=True)
        for index in range(start, min(start + page_size, len(results))):
            result = results[index]
            table.add_row("›" if index == cursor else " ",
                          Text("[x]" if index in selected else "[ ]"),
                          Text(result["title"]), Text(result["author"]),
                          Text(result.get("category", result.get("source", "Archive"))),
                          style="bold black on cyan" if index == cursor else None)
        console.print(table)
        if detail_lines:
            result = results[cursor]
            if pending and pending[1].done():
                index, future = pending
                descriptions[index] = future.result()
                pending = None
            if cursor not in descriptions and pending is None:
                if result.get("work_key"):
                    pending = (cursor, executor.submit(book_description, result))
                else:
                    descriptions[cursor] = result.get("description", "")
            description = descriptions.get(cursor, "Loading…") or "No description available."
            subjects = results[cursor].get("subjects") or []
            width = max(1, min(terminal_width, console.width) - 4)
            subject_line = None
            if subjects and detail_lines > 1:
                subject_line = _preview_lines("Subjects: " + ", ".join(subjects[:4]), width, 1)
            summary = _preview_lines(
                "Description: " + description, width, detail_lines - bool(subject_line)
            )
            if subject_line:
                summary.append("\n").append_text(subject_line)
            console.print(Panel(summary, title="About this book", border_style="dim", padding=(0, 1)))
        console.print(Text("↑/↓ move  space select  enter add  q cancel", style="dim",
                           no_wrap=True, overflow="ellipsis"), crop=True)
        try:
            key = read_key(0.1 if detail_lines and pending else None)
            if key is None:
                continue
        except (KeyboardInterrupt, EOFError):
            return []
        if key in ("q", "Q", "\x1b"):
            return []
        if key in ("\x1b[A", "\x1bOA", "k", "K"):
            cursor = max(0, cursor - 1)
        elif key in ("\x1b[B", "\x1bOB", "j", "J"):
            cursor = min(len(results) - 1, cursor + 1)
        elif key == " ":
            if cursor in selected:
                selected.remove(cursor)
            else:
                selected.add(cursor)
        elif key in ("\r", "\n"):
            return sorted(selected) if selected else [cursor]


# ---------- Commands ----------

@app.command()
def version() -> None:
    """Print the pyread version."""
    from pyread import __version__
    typer.echo(f"pyread {__version__}")


SUGGESTION_TABS = {
    "Fiction": ("science fiction", "mystery", "fantasy", "classics"),
    "Nonfiction": ("history", "philosophy", "psychology", "science", "biography", "travel"),
}


def _menu(title: str, rows: list[tuple[str, str]], cursor: int = 0,
          header: tuple[str | Text, ...] = (), *, tabs: bool = False, home: bool = False,
          poll: Callable[[], tuple[str | Text, ...] | None] | None = None) -> str | None:
    """Choose a row immediately with arrows and Enter, restoring the shell on exit."""
    with _screen(), key_reader() as read_key:
        while True:
            width, height = _terminal_size()
            shown_header = header[-max(0, height - 7):] if height > 7 else ()
            visible = max(1, height - 5 - len(shown_header))
            start = max(0, cursor - visible + 1)
            body = Text()
            for index in range(start, min(start + visible, len(rows))):
                label, _ = rows[index]
                line = Text(("› " if index == cursor else "  ") + " ".join(label.split()))
                line.truncate(max(1, min(width, console.width) - 4), overflow="ellipsis")
                body.append_text(line)
                if index == cursor:
                    body.stylize("bold black on cyan", len(body) - len(line))
                if index + 1 < min(start + visible, len(rows)):
                    body.append("\n")
            console.clear()
            for line in shown_header:
                content = line if isinstance(line, Text) else Text(line, style="bold cyan")
                console.print(content, width=width, no_wrap=True, overflow="ellipsis")
            console.print(Panel(body, title=Text(title), border_style="cyan",
                                padding=(0, 1)), width=width)
            controls = "←/→ Tabs   " if tabs else ""
            hint = "↑/↓ Move   Enter Select"
            hint += "   q Quit" if home else "   Esc Back"
            console.print(Text(controls + hint, no_wrap=True,
                               overflow="ellipsis", style="dim"), width=width)
            try:
                if poll:
                    while (key := read_key(0.25)) is None:
                        selected = rows[cursor][1]
                        updated = poll()
                        if updated is not None:
                            header = updated
                            poll = None
                            cursor = next(i for i, (_, action) in enumerate(rows) if action == selected)
                            break
                    if key is None:
                        continue
                else:
                    key = read_key()
            except (KeyboardInterrupt, EOFError):
                return None
            if key in ("q", "Q") or (not home and key == "\x1b"):
                return None
            if tabs and key in ("\x1b[D", "\x1bOD"):
                return "previous-tab"
            if tabs and key in ("\x1b[C", "\x1bOC", "\t"):
                return "next-tab"
            if key in ("\r", "\n", " "):
                return rows[cursor][1]
            if key in ("\x1b[A", "\x1bOA", "k"):
                cursor = max(0, cursor - 1)
            elif key in ("\x1b[B", "\x1bOB", "j"):
                cursor = min(len(rows) - 1, cursor + 1)


def _setup_preferences() -> None:
    language = state.get_setting("language")
    minutes = int(state.get_setting("minutes"))
    categories = set(filter(None, map(str.strip, state.get_setting("categories").split(","))))
    known = {category for choices in SUGGESTION_TABS.values() for category in choices}
    extra = tuple(sorted(categories - known))
    tab_names = ("General", *SUGGESTION_TABS)
    tab_index = 0
    cursor = 0
    while True:
        tab = tab_names[tab_index]
        if tab == "General":
            rows = [
                (f"Search language   {'English' if language == 'en' else 'Any language'}", "language"),
                (f"Reading time   {minutes} min", "minutes"),
                ("Choose suggestion topics", "suggestions"),
            ]
        else:
            choices = SUGGESTION_TABS[tab] + (extra if tab == "Nonfiction" else ())
            rows = [(f"{'✓' if category in categories else '○'} {category.title()}", f"category:{category}")
                    for category in choices]
        rows.append(("Save and return", "save"))
        header = ("Suggest books", "  ".join(f"[{name}]" if name == tab else name for name in tab_names))
        action = _menu("Settings", rows, cursor, header, tabs=True)
        if action is None:
            return
        if action in ("previous-tab", "next-tab", "suggestions"):
            step = -1 if action == "previous-tab" else 1
            tab_index = (tab_index + step) % len(tab_names)
            cursor = 0
            continue
        cursor = next(index for index, (_, key) in enumerate(rows) if key == action)
        if action == "save":
            state.set_setting("language", language)
            state.set_setting("minutes", str(minutes))
            state.set_setting("categories", ", ".join(sorted(categories)))
            return
        if action == "language":
            language = "any" if language == "en" else "en"
        elif action == "minutes":
            times = sorted({5, 10, 15, 20, 30, 45, 60, minutes})
            selection = _menu("Reading time", [(f"{time} minutes", str(time)) for time in times],
                              times.index(minutes))
            if selection is not None:
                minutes = int(selection)
        else:
            categories.symmetric_difference_update({action.removeprefix("category:")})


def _reading_time(seconds: int | None) -> str:
    if seconds is None:
        return "Time unavailable"
    minutes, remainder = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {remainder:02d}s"
    return f"{minutes}m {remainder:02d}s" if minutes else f"{remainder}s"


# Generated with pyfiglet -f standard PYREAD.
HOME_BANNER = (
    ' ______   ______  _____    _    ____',
    '|  _ \\ \\ / /  _ \\| ____|  / \\  |  _ \\',
    '| |_) \\ V /| |_) |  _|   / _ \\ | | | |',
    '|  __/ | | |  _ <| |___ / ___ \\| |_| |',
    '|_|    |_| |_| \\_\\_____/_/   \\_\\____/',
)

@dataclass(frozen=True)
class FeaturedBook:
    identifier: str
    title: str
    author: str
    category: str
    excerpt: tuple[str, ...]


def _featured_candidates(books: list[dict], previous: str, queued: list[FeaturedBook],
                         topics: str, language: str) -> Iterator[FeaturedBook]:
    categories = [topic.strip() for topic in topics.split(",") if topic.strip()]
    if not categories:
        return
    if previous.isdecimal():
        previous = f"gutenberg:{previous}"
    excluded = {book["identifier"] for book in books} | {previous} | {book.identifier for book in queued}
    directory = state.DB_PATH.parent / "books"
    random.shuffle(categories)
    for category in categories[:3]:
        try:
            candidates = search_books(category, limit=20, language=language, parallel=False)
        except requests.RequestException:
            continue
        random.shuffle(candidates)
        eligible = [book for book in candidates if excluded.isdisjoint(book["identifiers"])]
        for book in eligible[:5]:
            if not excluded.isdisjoint(book["identifiers"]):
                continue
            identifier = available_identifier(book["identifiers"][:3], language)
            if not identifier:
                continue
            try:
                raw = cached_text(directory, identifier, lambda: fetch_book_text(identifier))
            except (OSError, ValueError, requests.RequestException):
                continue
            content, _ = strip_front_matter(raw)
            passage = " ".join(text for text, _, _ in collect_segments(content, 160))
            sentences = re.findall(r'[^.!?]*[.!?]+[”"]?(?=\s|$)', passage)
            excerpt = tuple(sentence.strip() for sentence in sentences[:3] if sentence.strip())
            if len(excerpt) >= 2:
                excluded.update(book["identifiers"])
                yield FeaturedBook(identifier, book["title"], book["author"], category, excerpt)

FEATURED_QUEUE_SIZE = 5


def _prepare_featured(books: list[dict]) -> tuple[FeaturedBook | None, SimpleQueue]:
    topics = state.get_setting("categories")
    language = state.get_setting("language")
    previous = state.get_setting("last_featured")
    owned = {book["identifier"] for book in books}
    queued = []
    payload = json.loads(state.get_setting("featured_queue"))
    if payload.get("topics") == topics and payload.get("language") == language:
        queued = [FeaturedBook(**entry) for entry in payload["books"]
                  if entry["identifier"] not in owned and entry["identifier"] != previous]
    featured = queued.pop(0) if queued else None
    ready = SimpleQueue()

    def save():
        state.set_setting("featured_queue", json.dumps({
            "topics": topics, "language": language, "books": [asdict(book) for book in queued],
        }))

    if featured:
        save()
    if topics and len(queued) < FEATURED_QUEUE_SIZE:
        def refill():
            try:
                previous_id = featured.identifier if featured else previous
                for candidate in _featured_candidates(books, previous_id, queued, topics, language):
                    if topics != state.get_setting("categories") or language != state.get_setting("language"):
                        break
                    queued.append(candidate)
                    save()
                    if not featured and len(queued) == 1:
                        ready.put(candidate)
                    if len(queued) >= FEATURED_QUEUE_SIZE + (not featured):
                        break
            finally:
                ready.put(None)

        Thread(target=refill, daemon=True, name="pyread-featured").start()
    return featured, ready


def _quote_header(book: FeaturedBook) -> tuple[Text, ...]:
    width = max(1, min(_terminal_size()[0], console.width) - 2)
    excerpt = f"“{' '.join(book.excerpt)}”"
    preview = _preview_lines(excerpt, width, 5).plain.splitlines()
    if book.identifier.startswith("gutenberg:"):
        number = book.identifier.removeprefix("gutenberg:")
        url = f"https://www.gutenberg.org/ebooks/{number}"
    else:
        url = f"https://archive.org/details/{url_quote(book.identifier, safe='')}"
    attribution = Text("— ", style="bold")
    attribution.append(book.title, style=f"underline cyan link {url}")
    attribution.append(f" · {book.author} · {book.category.title()}", style="bold")
    return (*(Text(line, style="italic") for line in preview), attribution)


@dataclass(frozen=True)
class BookProgress:
    start: int
    end: int

    def fraction(self, offset: int) -> float:
        length = self.end - self.start
        if length <= 0:
            return 0.0
        return min(1.0, max(0.0, (offset - self.start) / length))

    def label(self, offset: int) -> str:
        length = self.end - self.start
        percent = (offset - self.start) * 100 // length if length > 0 else 0
        return f"{min(100, max(0, percent))}%"


def _book_progress(text: str) -> BookProgress:
    return BookProgress(strip_front_matter(text)[1], book_text_end(text))


def _saved_book_labels(books: list[dict]) -> tuple[dict[int, str], str | None]:
    labels = {}
    closest = None
    best_fraction = 0.0
    for book in books:
        text = read_cached_text(state.DB_PATH.parent / "books", book["identifier"])
        edition = _book_progress(text) if text else None
        progress = edition.label(book["offset"]) if edition else (
            "Not started" if not book["offset"] else "Progress unavailable"
        )
        labels[book["id"]] = f"{book['title']} · {progress}"
        fraction = edition.fraction(book["offset"]) if edition else 0.0
        if best_fraction < fraction < 1:
            closest = labels[book["id"]]
            best_fraction = fraction
    return labels, closest


def _stats_highlights(stats: list[dict]) -> list[str]:
    measured = [row for row in stats if row["seconds"] is not None]
    seconds = sum(row["seconds"] for row in measured)
    lines = [
        f"{_reading_time(seconds)} read  |  {sum(row['pages'] for row in stats):,} pages",
    ]
    if measured:
        favorite = max(measured, key=lambda row: row["seconds"])
        lines.append(f"Most read: {favorite['title']} · {_reading_time(favorite['seconds'])}")
    else:
        lines.append("Most read: no timed sessions yet")
    return lines


def _home() -> None:
    first_launch = state.get_setting("setup_complete") == "no"
    if first_launch:
        _setup_preferences()
        state.set_setting("setup_complete", "yes")
    empty_prompted = False
    featured, ready = _prepare_featured(state.list_books())
    awaiting = featured is None and bool(state.get_setting("categories"))
    if featured:
        state.set_setting("last_featured", featured.identifier)
    while True:
        books = state.list_books()
        discovery = first_launch or (not books and not empty_prompted)
        title = "Find your first book" if first_launch else "Your library is empty"
        first_launch = False
        empty_prompted = not books
        last = state.last_read()
        labels, closest = _saved_book_labels(books)
        rows = []
        if last:
            rows.append((f"Continue · {labels.get(last['id'], last['title'])}", "continue"))
        rows.extend((labels[book["id"]], str(book["id"]))
                    for book in books)
        if featured:
            rows.append((f"Read featured book · {featured.title}", "featured"))
        rows.append(("Search for books", "search"))
        stats = state.reading_stats()
        if books or stats:
            rows.append(("Edit library", "remove"))
        if state.get_setting("categories"):
            rows.append(("Random book suggestions", "suggest"))
        rows.extend([("Settings", "settings"), ("Quit", "quit")])
        width, height = _terminal_size()
        banner = HOME_BANNER if width >= max(map(len, HOME_BANNER)) and height >= 19 else ("PYREAD",)
        highlights = tuple(_stats_highlights(stats))
        if closest:
            highlights += (f"Closest to finishing · {closest}",)
        quote = _quote_header(featured) if featured else ()
        def show_ready():
            nonlocal featured, awaiting
            if not awaiting:
                return None
            try:
                book = ready.get_nowait()
            except Empty:
                return None
            awaiting = False
            if book is None:
                return (*banner, *highlights)
            if (book.category not in {topic.strip() for topic in state.get_setting("categories").split(",")}
                    or any(item["identifier"] == book.identifier for item in state.list_books())):
                return (*banner, *highlights)
            featured = book
            state.set_setting("last_featured", book.identifier)
            rows.insert(len(rows) - 1, (f"Read featured book · {book.title}", "featured"))
            return (*banner, *highlights, *_quote_header(book))

        if discovery:
            rows = [
                ("Search for books", "search"),
                ("Browse random book suggestions", "suggest"),
                ("Settings", "settings"),
                ("Go to your library", "library"),
            ]
            if featured:
                rows.insert(2, (f"Read featured book · {featured.title}", "featured"))
        action = _menu(title if discovery else "Your library", rows,
                       header=(*banner, *highlights, *quote), home=not discovery,
                       poll=show_ready if awaiting else None)
        if discovery and action in (None, "library"):
            continue
        if action in (None, "quit"):
            return
        if action == "settings":
            preferences = (state.get_setting("categories"), state.get_setting("language"))
            _setup_preferences()
            if not featured and preferences != (state.get_setting("categories"), state.get_setting("language")):
                featured, ready = _prepare_featured(books)
                awaiting = featured is None and bool(state.get_setting("categories"))
                if featured:
                    state.set_setting("last_featured", featured.identifier)
            if discovery and not books:
                empty_prompted = False
            continue
        if action == "remove":
            edits = [(f"Remove · {book['title']}", str(book["id"])) for book in books]
            edits.append(("Reset all reading progress", "reset"))
            if books:
                edits.append(("Reset progress and remove all books", "reset-library"))
            selected = _menu("Edit library", edits)
            if selected == "reset-library":
                confirmed = _menu(
                    "Reset progress and remove all books?",
                    [("Keep library", "keep"), ("Remove all books and progress", "reset")],
                    header=("Clears the library, bookmarks, pages read, and reading time.",
                            "Your settings and downloads are kept."),
                )
                if confirmed == "reset":
                    state.reset_progress(remove_books=True)
            elif selected == "reset":
                confirmed = _menu(
                    "Reset all reading progress?",
                    [("Keep progress", "keep"), ("Clear all progress", "reset")],
                    header=("Clears bookmarks, pages read, and reading time for every book.",
                            "Your library and settings are kept."),
                )
                if confirmed == "reset":
                    state.reset_progress()
            elif selected is not None:
                book = next(book for book in books if str(book["id"]) == selected)
                if _menu(f"Remove {book['title']}?", [("Keep book", "keep"), ("Remove book", "remove")]) == "remove":
                    state.remove_book(book["id"])
            continue
        console.clear()
        try:
            if action == "featured" and featured:
                _open_featured_book(featured)
            elif action == "suggest":
                category = None
                kind = "nonfiction"
                if not state.get_setting("categories"):
                    category = _menu("Choose a topic", [
                        (topic.title(), topic)
                        for topics in SUGGESTION_TABS.values() for topic in topics
                    ])
                    if category is None:
                        continue
                    if category in SUGGESTION_TABS["Fiction"]:
                        kind = "fiction"
                suggest_cmd(category=category, kind=kind)
            elif action == "search":
                query = Prompt.ask("Search by title, author, or subject", default="", console=console).strip()
                if query:
                    search_cmd(query, "nonfiction", 10, None)
            else:
                next_command(None, action == "continue", int(action) if action.isdecimal() else None,
                             12, None, False)
        except typer.Exit:
            pass
        _wait_to_close("Press any key to return to the library.")


def _open_featured_book(book: FeaturedBook) -> None:
    saved = next((item for item in state.list_books() if item["identifier"] == book.identifier), None)
    action = "Read book" if saved else "Add and read"
    if _menu(book.title, [(action, "read"), ("Back", "back")],
             header=_quote_header(book)) != "read":
        return
    console.clear()
    kind = "fiction" if book.category in SUGGESTION_TABS["Fiction"] else "nonfiction"
    if not saved and not state.add_book(book.identifier, title=book.title, author=book.author,
                          kind=kind, genre=book.category):
        console.print("Your library is full. Remove a book before adding this one.")
        return
    saved = saved or next(item for item in state.list_books() if item["identifier"] == book.identifier)
    next_command(None, False, saved["id"], 12, None, False)


@app.callback(invoke_without_command=True)
def launch(ctx: typer.Context) -> None:
    """Open the keyboard-driven library when started without a command."""
    if ctx.invoked_subcommand is None:
        if sys.stdin.isatty() and sys.stdout.isatty():
            with _screen():
                _home()
        else:
            console.print(ctx.get_help(), markup=False, highlight=False)


@app.command("config")
@_fullscreen_command
def config_cmd(
    language: str | None = typer.Option(None, "--language", help="Default search language: en or any."),
    interactive: bool = typer.Option(False, "--interactive", help="Open interactive setup."),
) -> None:
    """Show or update reading preferences."""
    if interactive or (language is None and sys.stdin.isatty() and sys.stdout.isatty()):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise typer.BadParameter("Interactive setup requires a terminal.", param_hint="--interactive")
        _setup_preferences()
        state.set_setting("setup_complete", "yes")
        return
    if language is not None:
        try:
            state.set_setting("language", language)
        except ValueError as error:
            raise typer.BadParameter(str(error), param_hint="--language") from error
        console.print(f"[green]Default search language set to {language}.[/green]")
    else:
        console.print(f"Default search language: [bold]{state.get_setting('language')}[/bold]")
        console.print(f"Reading time: {state.get_setting('minutes')} minutes")
        console.print(Text("Favorite categories: " + (state.get_setting("categories") or "Disabled")))


@app.command("search")
@_fullscreen_command
def search_cmd(
    query: str = typer.Argument(..., help="Subject or genre to search for, such as science fiction."),
    kind: str = typer.Option("nonfiction", help="Reading speed to use: fiction or nonfiction."),
    limit: int = typer.Option(10, min=1, max=100, help="Maximum candidate results to fetch (1–100)."),
    language: str | None = typer.Option(None, "--language", help="Override configured language: en or any."),
) -> None:
    """Search Open Library and add books to your pool."""
    language = language or state.get_setting("language")
    if language not in ("en", "any"):
        raise typer.BadParameter("Choose en or any.", param_hint="--language")
    if kind not in ("fiction", "nonfiction"):
        raise typer.BadParameter("Choose fiction or nonfiction.", param_hint="--kind")
    if state.count() >= state.MAX_POOL_SIZE:
        console.print(f"[yellow]Pool full ({state.MAX_POOL_SIZE}). Remove one first.[/yellow]")
        raise typer.Exit(1)

    with console.status(f"Searching for {query!r}..."):
        try:
            results = search_books(query, limit=limit, language=language)
        except requests.RequestException as e:
            console.print(f"[red]Search failed: {escape(str(e))}[/red]")
            raise typer.Exit(1)

    if not results:
        console.print(f"[red]No books found for {query!r}.[/red]")
        raise typer.Exit(1)

    _add_search_results(results, query, kind, language)


@app.command("suggest")
@_fullscreen_command
def suggest_cmd(
    category: str | None = typer.Option(None, "--category", help="Use this category for one suggestion list."),
    kind: str = typer.Option("nonfiction", help="Reading speed to use: fiction or nonfiction."),
) -> None:
    """Suggest random books from a favorite category."""
    if kind not in ("fiction", "nonfiction"):
        raise typer.BadParameter("Choose fiction or nonfiction.", param_hint="--kind")
    categories = [value.strip() for value in (category or state.get_setting("categories")).split(",")
                  if value.strip()]
    if not categories:
        console.print("Set favorite categories with pyread config --interactive, or supply --category.")
        return
    if state.count() >= state.MAX_POOL_SIZE:
        console.print("[yellow]Your reading pool is full. Remove a book before adding suggestions.[/yellow]")
        return
    language = state.get_setting("language")
    owned = {book["identifier"] for book in state.list_books()}
    topics = list(dict.fromkeys(categories))
    random.shuffle(topics)
    suggestions = []

    with console.status("Finding books across your categories…"):
        with ThreadPoolExecutor(max_workers=4) as executor:
            searches = [(topic, executor.submit(search_books, topic, limit=30, language=language))
                        for topic in topics]
            groups = []
            for topic, future in searches:
                try:
                    books = future.result()
                except requests.RequestException:
                    continue
                random.shuffle(books)
                groups.append((topic, iter(books)))

        while groups and len(suggestions) < 8:
            remaining = []
            for topic, books in groups:
                for book in books:
                    if owned.isdisjoint(book["identifiers"]):
                        suggested_kind = ("fiction" if topic in SUGGESTION_TABS["Fiction"] else
                                          "nonfiction" if topic in SUGGESTION_TABS["Nonfiction"] else kind)
                        suggestions.append(dict(book, category=topic, kind=suggested_kind if category is None else kind))
                        owned.update(book["identifiers"])
                        remaining.append((topic, books))
                        break
                if len(suggestions) == 8:
                    break
            groups = remaining

    if not suggestions:
        console.print("No new suggestions available. Try again or change your categories.")
        return
    _add_search_results(suggestions, "Suggested books", kind, language)


def _add_search_results(results: list[dict], query: str, kind: str, language: str) -> None:
    with console.status("Checking which books have downloadable text…"):
        with ThreadPoolExecutor(max_workers=6) as executor:
            identifiers = executor.map(
                lambda book: available_identifier(book["identifiers"], language), results
            )
            results = [dict(book, available_id=identifier,
                            source="Gutenberg" if identifier.startswith("gutenberg:") else "Internet Archive")
                       for book, identifier in zip(results, identifiers) if identifier]
    if not results:
        console.print("No downloadable books could be verified. Try another search.")
        return
    if sys.stdin.isatty() and sys.stdout.isatty():
        with _screen():
            indices = _select_search_results(results, query)
    else:
        indices = _select_search_results(results, query)
    if sys.stdout.isatty():
        console.clear()
    if not indices:
        return
    for index in indices:
        result = results[index]
        title = escape(result["title"])
        identifier = result["available_id"]
        if state.add_book(identifier, title=result["title"], author=result["author"],
                          kind=result.get("kind", kind), genre=result.get("category", query)):
            console.print(f"[green]Added:[/green] {title} — {escape(result['author'])}")
        else:
            console.print(f"[yellow]Already in pool or full: {title}[/yellow]")
        if state.count() >= state.MAX_POOL_SIZE:
            console.print(f"[yellow]Pool now full ({state.MAX_POOL_SIZE}).[/yellow]")
            return


@app.command("list")
@_fullscreen_command
def list_cmd() -> None:
    """Show your reading pool."""
    books = state.list_books()
    if not books:
        console.print("[dim]Pool is empty. Try: pyread search psychology[/dim]")
        return

    last = state.last_read()
    last_id = last["id"] if last else None

    table = Table(title=f"Reading pool ({len(books)}/{state.MAX_POOL_SIZE})")
    table.add_column("ID", style="dim", width=3)
    table.add_column("Title")
    table.add_column("Author", style="cyan")
    table.add_column("Kind/Genre", style="green")
    table.add_column("Pages read", justify="right")
    page_totals = state.pages_by_book()
    for b in books:
        marker = "→" if b["id"] == last_id else " "
        table.add_row(str(b["id"]), f"{marker} {b['title']}",
                      b["author"], b["genre"] or b["kind"], f"{page_totals.get(b['identifier'], 0):,}" if b["offset"] else "Not started")
    console.print(table)


@app.command("stats")
@_fullscreen_command
def stats_cmd() -> None:
    """Show completed screen pages and reading sessions."""
    stats = state.reading_stats()
    if not stats:
        console.print("[dim]No completed pages recorded yet. Advance a page while reading to begin.[/dim]")
        return
    for line in _stats_highlights(stats):
        console.print(Text(line, style="bold"))
    console.print("[dim]Pages depend on terminal size; printing excerpts does not count pages.[/dim]")


@app.command("remove")
@_fullscreen_command
def remove_cmd(book_id: int = typer.Argument(..., help="Book ID from pyread list.")) -> None:
    """Remove a book from your pool."""
    if state.remove_book(book_id):
        console.print(f"[green]Removed book {book_id}.[/green]")
    else:
        console.print(f"[red]No book with id {book_id}.[/red]")
        raise typer.Exit(1)


@app.command("next")
@_fullscreen_command
def next_command(
    minutes: int | None = typer.Option(None, min=1, help="Override the configured excerpt duration."),
    continue_last: bool = typer.Option(False, "--continue", "-c",
                                       help="Resume the last-read book."),
    book_id: int | None = typer.Option(None, "--book", "-b",
                                help="Read a specific book by pool id."),
    page_lines: int = typer.Option(12, "--page-lines", min=1,
        help="Maximum text lines per reader page (default: 12)."),
    timer_minutes: int | None = typer.Option(None, "--timer", min=1,
        help="Alert after this many minutes while reading interactively."),
    no_pager: bool = typer.Option(False, "--no-pager",
                                   help="Print excerpt and exit (no interactive reader)."),
    clean_text: bool = typer.Option(True, "--clean-text/--no-clean-text", help="Use the built-in text model to fix broken spacing."),
) -> None:
    """Fetch the next excerpt from your pool."""
    if book_id is not None and continue_last:
        raise typer.BadParameter("Choose either --book or --continue, not both.")
    interactive = not no_pager and sys.stdin.isatty() and sys.stdout.isatty()
    if timer_minutes is not None and not interactive:
        raise typer.BadParameter("--timer requires an interactive terminal without --no-pager.")

    # --- pick a book ---
    if book_id is not None:
        book = state.get_book(book_id)
        if not book:
            console.print(f"[red]No book with id {book_id}.[/red]")
            raise typer.Exit(1)
    elif continue_last:
        book = state.last_read()
        if not book:
            console.print("[red]No last-read book yet.[/red]")
            raise typer.Exit(1)
    else:
        last = state.last_read()
        book = state.pick_random(exclude_id=last["id"] if last else None)
        if not book:
            console.print("[red]Pool is empty. Try: pyread search psychology[/red]")
            raise typer.Exit(1)

    minutes = minutes if minutes is not None else int(state.get_setting("minutes"))
    target = target_words(minutes, book["kind"])

    # --- fetch raw text ---
    with console.status(f"Fetching {escape(book['title'])}..."):
        try:
            raw_text = cached_text(state.DB_PATH.parent / "books", book["identifier"],
                                   lambda: fetch_book_text(book["identifier"]))
        except (FileNotFoundError, ValueError, requests.RequestException) as e:
            console.print(f"[red]{escape(str(e))}[/red]")
            raise typer.Exit(1)

    # --- compute absolute start in RAW coordinates ---
    progress = _book_progress(raw_text)
    start = max(book["offset"], progress.start)
    text = raw_text[start:]

    segments = collect_segments(text, target)
    if clean_text is not False and segments:
        sample_start = max(progress.start, start - SAMPLE_SIZE // 4)
        segments = clean_segments(segments, raw_text[sample_start:sample_start + SAMPLE_SIZE])
    excerpt = "\n\n".join(segment[0] for segment in segments)
    chars = segments[-1][2] if segments else 0
    if not excerpt:
        console.print(f"[yellow]You have reached the end of {escape(book['title'])}.[/yellow]")
        raise typer.Exit(1)

    # --- non-interactive: print panel, save full progress ---
    if not interactive:
        console.print()
        console.print(Panel(Text(excerpt), padding=(1, 2), border_style="cyan"))
        console.print(
            f"[dim]— {escape(book['title'])}, {escape(book['author'])} · "
            f"{escape(book['genre'] or book['kind'])} · {minutes} min · "
            "excerpt saved[/dim]",
            justify="right",
        )
        state.record_reading(book["id"], start + chars, 0)
        return

    # Pagination follows the current terminal size and preserves safe resume points.
    timer = ReadingTimer(timer_minutes * 60, on_expire=console.bell) if timer_minutes else None
    if timer:
        timer.start()
    try:
        # Keep redraws in a dedicated screen so terminal scrollback and the
        # shell prompt cannot move the page away from the visible viewport.
        with _screen():
            started = monotonic()
            final_offset, read_to_end, pages_read = _read_interactive(
                segments, book["title"], chars, timer, page_lines, progress, start
            )
    finally:
        if timer:
            timer.cancel()
    state.record_reading(book["id"], start + final_offset, pages_read, int(monotonic() - started))
    if console.is_alt_screen:
        console.clear()

    if read_to_end:
        console.print(f"[green]Finished this excerpt from {escape(book['title'])} · {pages_read} page(s) read.[/green]")
        console.print("[dim]Run again for more, or: pyread next --continue[/dim]")
    else:
        console.print(
            f"[dim]Saved: {escape(book['title'])} · {pages_read} page(s) read this session.[/dim]"
        )


if __name__ == "__main__":
    app()