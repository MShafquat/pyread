import typer

app = typer.Typer(help="A terminal-based reading tool.")


@app.command()
def version() -> None:
    """Print the pyread version."""
    from pyread import __version__
    typer.echo(f"pyread {__version__}")

@app.command("next")
def next_command(
    minutes: int = typer.Option(15, help="Reading time in minutes."),
) -> None:
    """Fetch your next reading excerpt, sized to your time goal."""
    import random
    from rich.console import Console
    from rich.panel import Panel
    from rich.text import Text
    from pyread.core.budget import target_words
    from pyread.core.extractor import collect_until
    from pyread.core.fetcher import find_book, fetch_ia_text

    console = Console(width=120)
    target = target_words(minutes)

    book = find_book("psychology")
    if not book:
        console.print("[red]No digitized book found.[/red]")
        raise typer.Exit(1)

    with console.status(f"Fetching {book['title']}..."):
        try:
            text = fetch_ia_text(book["identifier"])
        except FileNotFoundError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(1)

    # Skip a random starting paragraph so repeated runs don't hit the same opening.
    excerpt, _ = collect_until(text, target)
    if not excerpt:
        console.print("[red]No usable paragraphs.[/red]")
        raise typer.Exit(1)

    console.print()
    console.print(Panel(Text(excerpt), width=120, padding=(1, 2), border_style="dim"))
    console.print(
        f"[dim]— {book['title']}, {book['author']} · {minutes} min · ~{target} words[/dim]",
        justify="right",
    )

if __name__ == "__main__":
    app()