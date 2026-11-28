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


def test_search_displays_description_for_highlighted_book(monkeypatch):
    results = [{"title": "A", "author": "B", "description": "A remarkable book."}]
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, width=60, height=20))
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.click, "getchar", lambda: "q")
    assert cli._select_search_results(results, "x") == []
    assert "About this book" in output.getvalue()
    assert "A remarkable book." in output.getvalue()


def test_language_setting_defaults_and_persists(tmp_path, monkeypatch):
    import pytest
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    assert state.get_setting("language") == "en"
    state.set_setting("language", "any")
    assert state.get_setting("language") == "any"
    with pytest.raises(ValueError):
        state.set_setting("language", "fr")


def test_search_with_description_fits_terminal(monkeypatch):
    output = StringIO()
    results = [{"title": f"Book {i}", "author": "Writer", "description": "A detailed story. " * 100} for i in range(20)]
    monkeypatch.setattr(cli, "console", Console(file=output, width=60, height=16))
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "stdout", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.click, "getchar", lambda: "q")
    cli._select_search_results(results, "books")
    assert len(output.getvalue().splitlines()) <= 15


def test_suggestions_use_saved_preferences_and_exclude_pool(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("categories", "history, science")
    state.add_book("owned")
    captured = []

    def search(topic, *, limit, language):
        assert topic in {"history", "science"} and language == "en"
        return [{"identifiers": ["owned"]}, {"identifiers": [topic]}]

    monkeypatch.setattr(cli, "search_books", search)
    monkeypatch.setattr(cli, "_add_search_results",
                        lambda results, *args: captured.extend(results))
    cli.suggest_cmd(category=None, kind="nonfiction")
    assert {book["category"] for book in captured} == {"history", "science"}
    assert all("owned" not in book["identifiers"] for book in captured)


def test_first_launch_can_skip_setup(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    setup_calls = []
    monkeypatch.setattr(cli, "_setup_preferences", lambda: setup_calls.append(True))
    monkeypatch.setattr(cli, "_menu", lambda *args, **kwargs: None)
    cli._home()
    cli._home()
    assert setup_calls == [True]
    assert state.get_setting("setup_complete") == "yes"
    assert state.get_setting("categories") == ""


def test_description_preview_truncates_at_word_boundaries():
    assert cli._preview_lines("one two three four", 7, 1).plain == "one…"
    assert cli._preview_lines("unbreakable word", 5, 2).plain == "…\nword"


def test_panel_preserves_initial_letters_on_wrapped_preview_lines():
    from rich.panel import Panel

    output = StringIO()
    terminal = Console(file=output, width=20)
    preview = cli._preview_lines("Alpha 漢字字 Bravo Charlie Deltalong", 16, 3)
    terminal.print(Panel(preview, padding=(0, 1)))
    rendered = output.getvalue()
    assert "│ Alpha 漢字" in rendered
    assert "│ Bravo Charlie" in rendered
    assert "│ Deltalong" in rendered



def test_preference_menu_saves_time_and_categories(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    actions = iter(["minutes", "30", "next-tab", "category:mystery", "next-tab", "category:history", "save"])
    monkeypatch.setattr(cli, "_menu", lambda *args, **kwargs: next(actions))
    cli._setup_preferences()
    assert state.get_setting("minutes") == "30"
    assert state.get_setting("categories") == "history, mystery"


def test_menu_arrow_selects_second_row(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, width=60, height=16))
    keys = iter(["\x1b[B", "\r"])
    monkeypatch.setattr(cli.click, "getchar", lambda: next(keys))
    assert cli._menu("Library", [("Book", "book"), ("Settings", "settings")]) == "settings"
    assert "› Settings" in output.getvalue()


def test_nested_views_keep_one_alternate_screen(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, force_terminal=True))
    with cli._screen():
        with cli._screen():
            assert cli.console.is_alt_screen
        assert cli.console.is_alt_screen
    assert not cli.console.is_alt_screen
    assert output.getvalue().count("\x1b[?1049h") == 1
    assert output.getvalue().count("\x1b[?1049l") == 1


def test_featured_quote_uses_saved_category_and_excludes_previous(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("categories", "history")
    queried = []

    def search(category, *, limit, language, parallel):
        assert not parallel
        queried.append((category, language))
        return [
            {"title": title, "author": "Author", "identifiers": [identifier]}
            for title, identifier in [
                ("Previous", "old"), ("Library book", "owned"), ("Fresh book", "gutenberg:42")
            ]
        ]

    monkeypatch.setattr(cli, "search_books", search)
    monkeypatch.setattr(cli, "available_identifier", lambda ids, language: ids[0])
    monkeypatch.setattr(cli, "fetch_book_text", lambda _: "One sentence. Two sentences. Three sentences.")
    featured = next(cli._featured_candidates([{"identifier": "owned"}], "old", [], "history", "en"))
    assert queried == [("history", "en")]
    assert featured.title == "Fresh book"
    assert len(featured.excerpt) == 3
    attribution = cli._quote_header(featured)[-1]
    assert "Fresh book" in attribution.plain
    assert any("https://www.gutenberg.org/ebooks/42" in span.style for span in attribution.spans)


def test_home_advertises_q_and_keeps_escape_for_submenus(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, width=60, height=16))
    keys = iter(["\x1b", "q"])
    monkeypatch.setattr(cli.click, "getchar", lambda: next(keys))
    assert cli._menu("Library", [("Read", "read")], home=True) is None
    assert output.getvalue().count("Enter Select   q Quit") == 2
    assert "Esc Back" not in output.getvalue()


def test_featured_queue_prepares_future_launches(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("categories", "history")
    candidates = [cli.FeaturedBook(f"id-{i}", f"Book {i}", "Author", "history", ("One.", "Two."))
                  for i in range(8)]
    monkeypatch.setattr(cli, "_featured_candidates", lambda *args: iter(candidates))
    workers = []
    monkeypatch.setattr(cli, "Thread", lambda **kwargs: SimpleNamespace(
        start=lambda: workers.append(kwargs["target"])
    ))

    featured, ready = cli._prepare_featured([])
    assert featured is None and ready.empty()
    workers.pop()()
    assert ready.get_nowait() == candidates[0]
    state.set_setting("last_featured", candidates[0].identifier)

    featured, _ = cli._prepare_featured([])
    assert featured.identifier == candidates[1].identifier
    assert len(workers) == 1


def test_first_launch_routes_to_suggestions_then_library(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    events = []

    def menu(title, rows, **kwargs):
        events.append(title)
        return {"Find your first book": "suggest", "Choose a topic": "mystery"}.get(title)

    monkeypatch.setattr(cli, "_menu", menu)
    monkeypatch.setattr(cli, "_setup_preferences", lambda: events.append("Settings"))
    monkeypatch.setattr(cli, "suggest_cmd", lambda **kwargs: events.append(kwargs))
    monkeypatch.setattr(cli, "_wait_to_close", lambda _: None)
    cli._home()
    cli._home()

    assert events == [
        "Settings", "Find your first book", "Choose a topic",
        {"category": "mystery", "kind": "fiction"}, "Your library",
        "Your library is empty", "Your library",
    ]


def test_reset_progress_requires_confirmation_and_keeps_books(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("setup_complete", "yes")
    state.add_book("sample", "Sample")
    state.record_reading(1, 100, 5, 60)

    actions = iter(["remove", "reset", "keep", None])
    monkeypatch.setattr(cli, "_menu", lambda *args, **kwargs: next(actions))
    cli._home()
    assert state.get_book(1)["offset"] == 100
    assert state.reading_stats()

    actions = iter(["remove", "reset", "reset", None])
    cli._home()
    assert state.get_book(1)["offset"] == 0
    assert state.last_read() is None
    assert state.reading_stats() == []
    assert state.get_setting("setup_complete") == "yes"


def test_removing_last_book_offers_discovery_without_settings(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("setup_complete", "yes")
    state.add_book("sample", "Sample")
    menus = []
    actions = iter(["remove", "1", "remove", "library", None])

    def menu(title, rows, **kwargs):
        menus.append(title)
        if title == "Your library is empty":
            assert [action for _, action in rows] == ["search", "suggest", "settings", "library"]
        return next(actions)

    monkeypatch.setattr(cli, "_menu", menu)
    cli._home()
    assert state.list_books() == []
    assert menus == ["Your library", "Edit library", "Remove Sample?",
                     "Your library is empty", "Your library"]


def test_reset_can_empty_library_after_confirmation(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("setup_complete", "yes")
    state.add_book("sample", "Sample")
    state.record_reading(1, 100, 5, 60)
    actions = iter(["remove", "reset-library", "keep", "remove", "reset-library", "reset", "library", None])
    menus = []

    def menu(title, rows, **kwargs):
        menus.append(title)
        if title == "Reset progress and remove all books?":
            assert rows[0][1] == "keep"
            assert state.get_book(1)["offset"] == 100
        return next(actions)

    monkeypatch.setattr(cli, "_menu", menu)
    cli._home()
    assert "Your library is empty" in menus
    assert state.list_books() == []
    assert state.reading_stats() == []
    assert state.get_setting("setup_complete") == "yes"


def test_empty_library_keeps_featured_book_when_returning_from_settings(tmp_path, monkeypatch):
    from queue import SimpleQueue

    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.set_setting("setup_complete", "yes")
    featured = cli.FeaturedBook("sample", "Featured Title", "Author", "history", ("One.", "Two."))
    monkeypatch.setattr(cli, "_prepare_featured", lambda books: (featured, SimpleQueue()))
    actions = iter(["settings", "library", None])
    menus = []

    def menu(title, rows, **kwargs):
        assert any(action == "featured" for _, action in rows)
        assert any("Featured Title" in str(line) for line in kwargs["header"])
        menus.append(title)
        return next(actions)

    monkeypatch.setattr(cli, "_menu", menu)
    monkeypatch.setattr(cli, "_setup_preferences", lambda: None)
    cli._home()
    assert menus == ["Your library is empty", "Your library is empty", "Your library"]
