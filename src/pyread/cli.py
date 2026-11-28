import typer

app = typer.Typer(help="A terminal-based reading tool.")


@app.command()
def version() -> None:
    """Print the pyread version."""
    from pyread import __version__
    typer.echo(f"pyread {__version__}")

@app.command("next")
@app.command("next")
def next_command() -> None:
    """Fetch your next reading excerpt."""
    import random
    from rich.console import Console
    from rich.panel import Panel
    from pyread.core.extractor import paragraphs
    from pyread.core.fetcher import find_book, fetch_ia_text

    console = Console(width=120)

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

    paras = paragraphs(text)
    if not paras:
        console.print("[red]No usable paragraphs.[/red]")
        raise typer.Exit(1)

    excerpt = random.choice(paras)

    console.print()
    console.print(
        Panel(
            excerpt,
            width=120,
            padding=(1, 2),
            border_style="dim",
        )
    )
    console.print(
        f"[dim]— {book['title']}, {book['author']}[/dim]",
        justify="right",
    )

if __name__ == "__main__":
    app()