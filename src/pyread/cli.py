import os
import random
import sys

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
from pyread.core.budget import target_words
from pyread.core.cache import cached_text
from pyread.core.timer import ReadingTimer
from pyread.core.extractor import collect_segments, strip_front_matter
from pyread.core.fetcher import (
    book_description,
    fetch_book_text,
    resolve_public_identifier,
    search_books,
)

app = typer.Typer(help="A terminal-based reading tool.")
console = Console()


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


def _render_page(text: str, num: int, total: int, title: str, timer_expired: bool = False) -> None:
    width, height = _terminal_size()
    # Rich also consults COLUMNS when rendering; use the same measured dimensions
    # for wrapping and output so a stale environment cannot add extra rows.
    screen = Console(file=console.file, width=width, height=height,
                     force_terminal=console.is_terminal, color_system=console.color_system,
                     no_color=console.no_color)
    screen.clear()
    heading = Text(title, style="bold cyan", overflow="ellipsis", no_wrap=True)
    screen.print(Panel(Text(text), title=heading, subtitle=f"{num} / {total}",
                        border_style="cyan", padding=(0, 1), width=min(width, 104)),
                  width=width)
    controls_text = "Timer finished • " if timer_expired else ""
    controls_text += "n/space next  p previous  q save & quit"
    controls = Text(controls_text, style="yellow" if timer_expired else "dim", no_wrap=True, overflow="ellipsis")
    screen.print(controls, justify="center", crop=True, width=width)


def _read_interactive(
    segments: list[tuple[str, int, int]], title: str, total_chars: int,
    timer: ReadingTimer | None = None, page_lines: int = 12,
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
                     timer_expired=bool(timer and timer.expired.is_set()))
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
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        table = Table(title=Text(f"Results for {query!r}"))
        table.add_column("#", justify="right")
        table.add_column("Title")
        table.add_column("Author")
        table.add_column("Source")
        for index, result in enumerate(results, 1):
            table.add_row(str(index), Text(result["title"]), Text(result["author"]), result.get("source", "Archive"))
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

    cursor = 0
    selected: set[int] = set()
    descriptions: dict[int, str] = {}
    while True:
        # Leave room for the title, table borders, controls and the terminal's last row.
        terminal_width, terminal_height = _terminal_size()
        detail_lines = min(3, max(0, terminal_height - 11))
        page_size = max(1, min(8, terminal_height - 10 - detail_lines))
        start = (cursor // page_size) * page_size
        console.clear()
        table = Table(title=Text(f"Results for {query!r} ({cursor + 1}/{len(results)})"),
                      expand=True)
        table.add_column("", width=2, no_wrap=True)
        table.add_column("", width=3, no_wrap=True)
        table.add_column("Title", overflow="ellipsis", no_wrap=True)
        table.add_column("Author", overflow="ellipsis", no_wrap=True)
        table.add_column("Source", overflow="ellipsis", no_wrap=True)
        for index in range(start, min(start + page_size, len(results))):
            result = results[index]
            table.add_row("›" if index == cursor else " ",
                          Text("[x]" if index in selected else "[ ]"),
                          Text(result["title"]), Text(result["author"]),
                          Text(result.get("source", "Archive")),
                          style="bold black on cyan" if index == cursor else None)
        console.print(table)
        if detail_lines:
            if cursor not in descriptions:
                result = results[cursor]
                descriptions[cursor] = book_description(result)
            description = descriptions[cursor] or "No description available."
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
            key = click.getchar()
        except (KeyboardInterrupt, EOFError):
            return []
        if key in ("q", "Q", "\x1b"):
            return []
        if key in ("\x1b[A", "k", "K"):
            cursor = max(0, cursor - 1)
        elif key in ("\x1b[B", "j", "J"):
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


CATEGORY_CHOICES = (
    "science fiction", "mystery", "fantasy", "classics", "history",
    "philosophy", "psychology", "science", "biography", "travel",
)


def _menu(title: str, rows: list[tuple[str, str]], cursor: int = 0) -> str | None:
    """Choose a row immediately with arrows and Enter, restoring the shell on exit."""
    with console.screen():
        while True:
            width, height = _terminal_size()
            visible = max(1, height - 5)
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
            console.print(Panel(body, title=Text(title), border_style="cyan",
                                padding=(0, 1)), width=width)
            console.print(Text("↑/↓ Move   Enter Select   Esc Back", no_wrap=True,
                               overflow="ellipsis", style="dim"), width=width)
            try:
                key = click.getchar()
            except (KeyboardInterrupt, EOFError):
                return None
            if key in ("q", "\x1b"):
                return None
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
    choices = (*CATEGORY_CHOICES, *sorted(categories.difference(CATEGORY_CHOICES)))
    cursor = 0
    while True:
        rows = [
            (f"Search language   {'English' if language == 'en' else 'Any language'}", "language"),
            (f"Reading time   {minutes} min", "minutes"),
            *((f"{'✓' if category in categories else '○'} Suggest {category}", f"category:{category}")
              for category in choices),
            ("Save and return", "save"),
        ]
        action = _menu("Settings · select categories to enable suggestions", rows, cursor)
        if action is None:
            return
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


def _home() -> None:
    if state.get_setting("setup_complete") == "no":
        _setup_preferences()
        state.set_setting("setup_complete", "yes")
    while True:
        books = state.list_books()
        pages = state.pages_by_book()
        last = state.last_read()
        rows = []
        if last:
            rows.append((f"Continue · {last['title']}", "continue"))
        rows.extend((f"{book['title']} · {pages.get(book['identifier'], 0)} pages", str(book["id"]))
                    for book in books)
        rows.append(("Search for books", "search"))
        if state.get_setting("categories"):
            rows.append(("Random book suggestions", "suggest"))
        rows.extend([("Reading stats", "stats"), ("Settings", "settings"), ("Quit", "quit")])
        action = _menu(f"Pyread · Library {len(books)}/{state.MAX_POOL_SIZE}", rows)
        if action in (None, "quit"):
            return
        if action == "settings":
            _setup_preferences()
            continue
        if action == "stats":
            stats = state.reading_stats()
            _menu("Reading stats", [
                *((f"{row['title']} · {row['pages']} pages · {row['sessions']} sessions", "back")
                  for row in stats),
                ("Back to library" if stats else "No pages recorded yet · Back", "back"),
            ])
            continue
        try:
            if action == "suggest":
                suggest_cmd(category=None, kind="nonfiction")
            elif action == "search":
                query = Prompt.ask("Search by title, author, or subject", default="", console=console).strip()
                if query:
                    search_cmd(query, "nonfiction", 10, None)
            else:
                next_command(None, action == "continue", int(action) if action.isdecimal() else None,
                             12, None, False)
        except typer.Exit:
            pass
        console.print("[dim]Press any key to return to the library.[/dim]")
        try:
            click.getchar()
        except (KeyboardInterrupt, EOFError):
            return


@app.callback(invoke_without_command=True)
def launch(ctx: typer.Context) -> None:
    """Open the keyboard-driven library when started without a command."""
    if ctx.invoked_subcommand is None:
        if sys.stdin.isatty() and sys.stdout.isatty():
            _home()
        else:
            console.print(ctx.get_help(), markup=False, highlight=False)


@app.command("config")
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
    topic = random.choice(categories)
    language = state.get_setting("language")
    try:
        with console.status(Text(f"Finding suggestions for {topic}…")):
            candidates = search_books(topic, limit=30, language=language)
    except requests.RequestException as error:
        console.print(Text(f"Suggestions unavailable: {error}", style="red"))
        raise typer.Exit(1) from error
    owned = {book["identifier"] for book in state.list_books()}
    candidates = [book for book in candidates if owned.isdisjoint(book["identifiers"])]
    if not candidates:
        console.print(Text(f"No new suggestions found for {topic}."))
        return
    _add_search_results(random.sample(candidates, min(8, len(candidates))), topic, kind, language)


def _add_search_results(results: list[dict], query: str, kind: str, language: str) -> None:
    if sys.stdin.isatty() and sys.stdout.isatty():
        with console.screen():
            indices = _select_search_results(results, query)
    else:
        indices = _select_search_results(results, query)
    if not indices:
        return
    for index in indices:
        result = results[index]
        title = escape(result["title"])
        with console.status(f"Verifying {title}..."):
            try:
                identifier = resolve_public_identifier(result["identifiers"], language=language)
            except requests.RequestException as e:
                console.print(f"[red]Verification failed: {escape(str(e))}[/red]")
                continue
        if not identifier:
            console.print(f"[yellow]Skipping {title}: no public text.[/yellow]")
            continue
        if state.add_book(identifier, title=result["title"], author=result["author"],
                          kind=kind, genre=query):
            console.print(f"[green]Added:[/green] {title} — {escape(result['author'])}")
        else:
            console.print(f"[yellow]Already in pool or full: {title}[/yellow]")
        if state.count() >= state.MAX_POOL_SIZE:
            console.print(f"[yellow]Pool now full ({state.MAX_POOL_SIZE}).[/yellow]")
            return


@app.command("list")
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
def stats_cmd() -> None:
    """Show completed screen pages and reading sessions."""
    stats = state.reading_stats()
    if not stats:
        console.print("[dim]No completed pages recorded yet. Advance a page while reading to begin.[/dim]")
        return
    table = Table(title="Reading statistics")
    table.add_column("Book", style="cyan")
    table.add_column("Pages", justify="right")
    table.add_column("Sessions", justify="right")
    for row in stats:
        table.add_row(Text(row["title"]), str(row["pages"]), str(row["sessions"]))
    console.print(table)
    console.print(f"[bold]Total: {sum(row['pages'] for row in stats):,} screen pages[/bold]")
    console.print("[dim]Pages depend on terminal size; printing excerpts does not count pages.[/dim]")


@app.command("remove")
def remove_cmd(book_id: int = typer.Argument(..., help="Book ID from pyread list.")) -> None:
    """Remove a book from your pool."""
    if state.remove_book(book_id):
        console.print(f"[green]Removed book {book_id}.[/green]")
    else:
        console.print(f"[red]No book with id {book_id}.[/red]")
        raise typer.Exit(1)


@app.command("next")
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
    _, strip_at = strip_front_matter(raw_text)
    start = max(book["offset"], strip_at)
    text = raw_text[start:]

    segments = collect_segments(text, target)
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
        with console.screen():
            final_offset, read_to_end, pages_read = _read_interactive(
                segments, book["title"], chars, timer, page_lines
            )
    finally:
        if timer:
            timer.cancel()
    state.record_reading(book["id"], start + final_offset, pages_read)

    if read_to_end:
        console.print(f"[green]Finished this excerpt from {escape(book['title'])} · {pages_read} page(s) read.[/green]")
        console.print("[dim]Run again for more, or: pyread next --continue[/dim]")
    else:
        console.print(
            f"[dim]Saved: {escape(book['title'])} · {pages_read} page(s) read this session.[/dim]"
        )


if __name__ == "__main__":
    app()