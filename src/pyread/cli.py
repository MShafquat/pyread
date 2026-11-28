import os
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
from pyread.core.timer import ReadingTimer
from pyread.core.extractor import collect_segments, strip_front_matter
from pyread.core.fetcher import (
    fetch_ia_text,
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
    pages = _paginate(segments, width, height)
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
            pages = _paginate(segments, width, height)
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


def _select_search_results(results: list[dict], query: str) -> list[int]:
    """Choose results with keys on a terminal, or numbered input when piped."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        table = Table(title=Text(f"Results for {query!r}"))
        table.add_column("#", justify="right")
        table.add_column("Title")
        table.add_column("Author")
        for index, result in enumerate(results, 1):
            table.add_row(str(index), Text(result["title"]), Text(result["author"]))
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
    while True:
        # Leave room for the title, table borders, controls and the terminal's last row.
        page_size = max(1, min(8, console.size.height - 8))
        start = (cursor // page_size) * page_size
        console.clear()
        table = Table(title=Text(f"Results for {query!r} ({cursor + 1}/{len(results)})"),
                      expand=True)
        table.add_column("", width=2, no_wrap=True)
        table.add_column("", width=3, no_wrap=True)
        table.add_column("Title", overflow="ellipsis", no_wrap=True)
        table.add_column("Author", overflow="ellipsis", no_wrap=True)
        for index in range(start, min(start + page_size, len(results))):
            result = results[index]
            table.add_row("›" if index == cursor else " ",
                          Text("[x]" if index in selected else "[ ]"),
                          Text(result["title"]), Text(result["author"]),
                          style="bold black on cyan" if index == cursor else None)
        console.print(table)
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


@app.command("search")
def search_cmd(
    query: str = typer.Argument(..., help="Subject or genre to search for, such as science fiction."),
    kind: str = typer.Option("nonfiction", help="Reading speed to use: fiction or nonfiction."),
    limit: int = typer.Option(10, min=1, max=100, help="Maximum candidate results to fetch (1–100)."),
) -> None:
    """Search Open Library and add books to your pool."""
    if kind not in ("fiction", "nonfiction"):
        raise typer.BadParameter("Choose fiction or nonfiction.", param_hint="--kind")
    if state.count() >= state.MAX_POOL_SIZE:
        console.print(f"[yellow]Pool full ({state.MAX_POOL_SIZE}). Remove one first.[/yellow]")
        raise typer.Exit(1)

    with console.status(f"Searching for {query!r}..."):
        try:
            results = search_books(query, limit=limit)
        except requests.RequestException as e:
            console.print(f"[red]Search failed: {escape(str(e))}[/red]")
            raise typer.Exit(1)

    if not results:
        console.print(f"[red]No books found for {query!r}.[/red]")
        raise typer.Exit(1)

    indices = _select_search_results(results, query)
    if not indices:
        return
    if sys.stdout.isatty():
        console.clear()
    for index in indices:
        result = results[index]
        title = escape(result["title"])
        with console.status(f"Verifying {title}..."):
            try:
                identifier = resolve_public_identifier(result["identifiers"])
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
    table.add_column("Progress", justify="right")
    for b in books:
        marker = "→" if b["id"] == last_id else " "
        table.add_row(str(b["id"]), f"{marker} {b['title']}",
                      b["author"], b["genre"] or b["kind"], f"{b['offset']:,} chars" if b["offset"] else "Not started")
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
    minutes: int = typer.Option(15, min=1, help="Size the excerpt for approximately this many minutes (not a timer)."),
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

    target = target_words(minutes, book["kind"])

    # --- fetch raw text ---
    with console.status(f"Fetching {escape(book['title'])}..."):
        try:
            raw_text = fetch_ia_text(book["identifier"])
        except (FileNotFoundError, requests.RequestException) as e:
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
        console.print(f"[yellow]End of {escape(book['title'])} (offset {book['offset']}).[/yellow]")
        raise typer.Exit(1)

    # --- non-interactive: print panel, save full progress ---
    if not interactive:
        console.print()
        console.print(Panel(Text(excerpt), padding=(1, 2), border_style="cyan"))
        console.print(
            f"[dim]— {book['title']}, {book['author']} · "
            f"{book['genre'] or book['kind']} · {minutes} min · "
            f"+{chars} chars (total {start + chars})[/dim]",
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
        console.print(f"[green]Finished this excerpt from {book['title']}.[/green]")
        console.print("[dim]Run again for more, or: pyread next --continue[/dim]")
    else:
        console.print(
            f"[dim]Saved: {book['title']} @ offset {start + final_offset}[/dim]"
        )


if __name__ == "__main__":
    app()