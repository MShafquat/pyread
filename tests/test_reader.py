from pyread.cli import _paginate
from pyread.core.extractor import collect_segments, collect_until, strip_front_matter


def test_excerpt_offsets_refer_to_original_ocr():
    first = "A long paragraph with a hyphen-\nated word and a [12] page marker. " * 3
    second = "Another complete paragraph that follows the previous one without losing any words. " * 3
    raw = "[4]\n\n" + first + "\n\n\n" + second
    excerpt, consumed = collect_until(raw, 10)
    assert "hyphenated" in excerpt
    assert "[12]" not in excerpt
    assert raw[consumed:].lstrip().startswith("Another")
    assert collect_until(raw[consumed:], 10)[0].startswith("Another")


def test_pagination_bounds_long_paragraph_and_preserves_words():
    paragraph = " ".join(f"word{i}" for i in range(100))
    pages = _paginate([(paragraph, 12, 500)], width=20, height=4)
    assert len(pages) > 1
    assert all(len(text.splitlines()) <= 4 for text, _ in pages)
    assert " ".join(text.replace("\n", " ") for text, _ in pages).split() == paragraph.split()
    assert all(offset == 12 for _, offset in pages)


def test_front_matter_offset_handles_multiple_blank_lines():
    prose = "This is a sentence. This is another sentence. " * 4
    raw = "TITLE\n\n\n\n" + prose
    content, offset = strip_front_matter(raw)
    assert raw[offset:] == content == prose


def test_reader_fits_terminal_with_wide_characters(monkeypatch):
    from io import StringIO
    from rich.console import Console
    import pyread.cli as cli

    output = StringIO()
    terminal = Console(file=output, width=30, height=12, force_terminal=False)
    monkeypatch.setattr(cli, "console", terminal)
    width, height = cli._page_size()
    pages = cli._paginate([("漢字 and words " * 60, 0, 600)], width, height)
    cli._render_page(pages[0][0], 1, len(pages), "A title")
    assert len(output.getvalue().splitlines()) <= 11
    from rich.cells import cell_len
    assert all(cell_len(line) <= 30 for line in output.getvalue().splitlines())


def test_reading_statistics_survive_book_removal(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    assert state.add_book("book", "A book")
    book = state.list_books()[0]
    state.record_reading(book["id"], 100, 3)
    state.record_reading(book["id"], 200, 0)
    assert state.get_book(book["id"])["offset"] == 200
    state.remove_book(book["id"])
    assert state.reading_stats()[0]["pages"] == 3
    assert state.reading_stats()[0]["sessions"] == 1


def test_cleaner_preserves_short_paragraphs_and_carets():
    text = "Short dialogue.\n\nAn equation x^2 remains.\n\n[12]\n\nMore words."
    excerpt, consumed = collect_until(text, 100)
    assert "Short dialogue." in excerpt
    assert "x^2" in excerpt
    assert "More words." in excerpt
    assert "[12]" not in excerpt
    assert consumed == len(text)


def test_front_matter_does_not_skip_prose_before_later_chapter():
    prose = "This opening has complete sentences. It contains enough prose to read. " * 3
    raw = prose + "\n\nCHAPTER II\n\nLater text."
    assert strip_front_matter(raw)[1] == 0


def test_reader_leaves_bottom_space_at_common_terminal_sizes(monkeypatch):
    from io import StringIO
    from rich.console import Console
    from rich.cells import cell_len
    import pyread.cli as cli

    for width, height in [(40, 12), (80, 24), (120, 40)]:
        output = StringIO()
        monkeypatch.setattr(cli, "console", Console(file=output, width=width, height=height))
        page_width, page_height = cli._page_size()
        text = "Long 漢字 text with enough words to fill a page. " * 100
        page = cli._paginate([(text, 0, len(text))], page_width, page_height)[0][0]
        cli._render_page(page, 1, 5, "Book title")
        lines = output.getvalue().splitlines()
        assert "Book title" in lines[0]
        assert len(lines) <= height - 4
        assert all(cell_len(line) <= width for line in lines)


def test_reader_uses_actual_terminal_size_over_environment(monkeypatch):
    from io import StringIO
    import os
    from rich.console import Console
    import pyread.cli as cli

    class TerminalOutput(StringIO):
        def fileno(self):
            return 42

    output = TerminalOutput()
    monkeypatch.setattr(cli, "console", Console(file=output, width=200, height=80))
    monkeypatch.setattr(cli.os, "get_terminal_size", lambda fd: os.terminal_size((50, 15)))
    width, height = cli._page_size()
    assert (width, height) == (46, 7)
    page = cli._paginate([("word " * 200, 0, 1000)], width, height)[0][0]
    cli._render_page(page, 1, 10, "Book title")
    lines = output.getvalue().splitlines()
    assert "Book title" in lines[0]
    assert len(lines) <= 15 - 4
    assert all(len(line) <= 50 for line in lines)


def test_cleaner_removes_scanned_page_numbers():
    text = "First paragraph.\n\n17\n\nSecond paragraph.\n\n1984"
    excerpt, _ = collect_until(text, 100)
    assert "17" not in excerpt
    assert "1984" in excerpt
    assert "Second paragraph." in excerpt


def test_stale_narrow_console_width_does_not_rewrap_pages(monkeypatch):
    from io import StringIO
    import os
    from rich.console import Console
    import pyread.cli as cli

    class TerminalOutput(StringIO):
        def fileno(self):
            return 42

    output = TerminalOutput()
    monkeypatch.setattr(cli, "console", Console(file=output, width=30, height=80))
    monkeypatch.setattr(cli.os, "get_terminal_size", lambda fd: os.terminal_size((80, 20)))
    width, height = cli._page_size()
    page = cli._paginate([("words and more words " * 200, 0, 1000)], width, height)[0][0]
    cli._render_page(page, 1, 10, "Book title")
    lines = output.getvalue().splitlines()
    assert "Book title" in lines[0]
    assert len(lines) <= 16
    assert all(len(line) <= 80 for line in lines)


def test_page_line_limit_and_terminal_height(monkeypatch):
    import pyread.cli as cli

    monkeypatch.setattr(cli, "_terminal_size", lambda: (176, 32))
    assert cli._page_size() == (100, 12)
    assert cli._page_size(8) == (100, 8)
    assert cli._page_size(40) == (100, 24)
    monkeypatch.setattr(cli, "_terminal_size", lambda: (80, 12))
    assert cli._page_size(12) == (76, 4)
