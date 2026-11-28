from io import StringIO
from types import SimpleNamespace

from rich.console import Console

from pyread import cli


def test_keyboard_navigation_and_multiselect(monkeypatch):
    results = [{"title": f"Book {i}", "author": "Author"} for i in range(12)]
    keys = iter(["\x1b[B"] * 9 + [" ", "\x1b[A", " ", "\r"])
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, width=60, height=14, force_terminal=True))
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.click, "getchar", lambda: next(keys))

    assert cli._select_search_results(results, "fiction") == [8, 9]
    assert "Book 9" in output.getvalue()
    assert "[x]" in output.getvalue()
    assert "\x1b[" in output.getvalue()


def test_enter_selects_highlighted_and_q_cancels(monkeypatch):
    results = [{"title": "A", "author": "B"}]
    monkeypatch.setattr(cli, "console", Console(file=StringIO(), width=50, height=15))
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.click, "getchar", lambda: "\r")
    assert cli._select_search_results(results, "x") == [0]
    monkeypatch.setattr(cli.click, "getchar", lambda: "q")
    assert cli._select_search_results(results, "x") == []
