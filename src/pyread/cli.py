import typer

app = typer.Typer(help="A terminal-based reading tool.")


@app.command()
def version() -> None:
    """Print the pyread version."""
    from pyread import __version__
    typer.echo(f"pyread {__version__}")

@app.command("next")
def next_command() -> None:
    """Fetch your next reading excerpt. (not implemented yet)"""
    typer.echo("pyread next: under implementation")

if __name__ == "__main__":
    app()