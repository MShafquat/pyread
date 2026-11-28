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


def test_gutenberg_boilerplate_is_not_part_of_excerpt():
    raw = ("Metadata\n*** START OF THE PROJECT GUTENBERG EBOOK EXAMPLE ***\n\n"
           "Actual text.\n\n*** END OF THE PROJECT GUTENBERG EBOOK EXAMPLE ***\n\nLicense")
    content, offset = strip_front_matter(raw)
    assert raw[offset:] == content
    excerpt, consumed = collect_until(content, 100)
    assert excerpt == "Actual text."
    assert content[consumed:].startswith("\n\n*** END")


def test_book_cache_preserves_newlines_and_works_offline(tmp_path):
    from pyread.core.cache import cached_text

    text = "first\r\nsecond\r\n"
    assert cached_text(tmp_path, "book", lambda: text) == text
    def offline():
        raise AssertionError("should use cached text")
    assert cached_text(tmp_path, "book", offline) == text


def test_page_cache_reuses_layout_and_keys_on_size(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    calls = []
    def paginate(segments, width, height):
        calls.append((width, height))
        return [("page", 10)]
    segments = [("text", 10, 20)]
    assert state.cached_pages(segments, 80, 12, paginate) == [("page", 10)]
    assert state.cached_pages(segments, 80, 12, paginate) == [("page", 10)]
    state.cached_pages(segments, 40, 12, paginate)
    assert calls == [(80, 12), (40, 12)]


def test_printed_excerpt_uses_cache_and_reports_no_raw_offsets(tmp_path, monkeypatch):
    from io import StringIO
    from rich.console import Console
    from pyread import cli, state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    assert state.add_book("sample", "Test book", "Author")
    output = StringIO()
    monkeypatch.setattr(cli, "console", Console(file=output, width=80))
    monkeypatch.setattr(cli, "fetch_book_text", lambda _: "First sentence. Another sentence. " * 20)
    cli.next_command(minutes=1, continue_last=False, book_id=1, page_lines=12,
                     timer_minutes=None, no_pager=True)
    assert "offset" not in output.getvalue().lower()
    assert "chars" not in output.getvalue().lower()
    assert state.get_book(1)["offset"] > 0
    monkeypatch.setattr(cli, "fetch_book_text", lambda _: (_ for _ in ()).throw(AssertionError("offline")))
    # Reading from a saved cached book does not contact the source again.
    state.set_offset(1, 0)
    cli.next_command(minutes=1, continue_last=False, book_id=1, page_lines=12,
                     timer_minutes=None, no_pager=True)


def test_illustration_list_does_not_become_opening_page():
    raw = ("FRrontisPiecE—Mary Queen of Scots leaving France. "
           "The Archbishop of Canterbury and the Danes .\n\n"
           "The seizure of Guy Fawkes\n\n"
           "CHAPTER I.\n\nThe story begins here .")
    content, offset = strip_front_matter(raw)
    # Scans may duplicate a letter in the frontispiece label.
    assert content == raw[offset:]
    assert content.startswith("CHAPTER I.")
    assert collect_until(content, 100)[0].endswith("The story begins here.")


def test_stats_keep_reading_time_for_session_without_completed_pages(tmp_path, monkeypatch):
    from pyread import state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    state.add_book("book", "Example")
    state.record_reading(1, 20, 2)
    state.record_reading(1, 20, 0, 75)
    row = state.reading_stats()[0]
    assert (row["pages"], row["sessions"], row["seconds"]) == (2, 2, 75)


def test_cleaning_strips_scan_symbols_and_control_sequences():
    text = "First sentence. | «© Second sentence.\n¦ ¦ ¦\n\x1b[31mThird sentence.\x1b[0m"
    assert collect_until(text, 100)[0] == "First sentence. Second sentence. Third sentence."


def test_book_progress_excludes_gutenberg_boilerplate():
    from pyread.cli import _book_progress

    raw = ("*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n\n"
           "abcdefghij\n\n*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\nLicense")
    progress = _book_progress(raw)
    assert progress.label(progress.start + 5) == "50%"
    assert progress.label(progress.end) == "100%"


def test_language_model_applies_supported_spacing_edits_without_moving_bookmarks():
    from pyread.core.text_model import clean_segments

    segments = [
        ("The morn ing with birds singingnear home.", 10, 50),
        ("Model X100 and familiar words stay intact.", 52, 100),
    ]
    reference = ("The morning was quiet. Birds were singing near home. " * 5)
    assert clean_segments(segments, reference) == [
        ("The morning with birds singing near home.", 10, 50), segments[1],
    ]


def test_closest_to_finishing_excludes_complete_and_unstarted_books(tmp_path, monkeypatch):
    from pyread import cli, state

    monkeypatch.setattr(state, "DB_PATH", tmp_path / "state.db")
    monkeypatch.setattr(cli, "read_cached_text", lambda *_: "x" * 100)
    books = [{"id": i, "identifier": str(i), "title": title, "offset": offset}
             for i, (title, offset) in enumerate([("Done", 100), ("Later", 0), ("Early", 40), ("Near", 85)])]
    labels, closest = cli._saved_book_labels(books)
    assert closest == "Near · 85%"
    assert labels[0] == "Done · 100%"


def test_running_head_is_removed_and_interrupted_prose_rejoined():
    from pyread.core.extractor import collect_segments

    raw = ("They carried the leaden Virgin\n\n"
           "10 DEATH OP LOUIS XV. [bk. I. CH. ll.\n\n"
           "in their hatband.\n\n"
           "CHAPTER III. A real heading.")
    segments = collect_segments(raw, 2)
    assert segments == [("They carried the leaden Virgin in their hatband.",
                         0, raw.index("\n\nCHAPTER"))]
    assert collect_segments(raw, 100)[-1][0] == "CHAPTER III. A real heading."


def test_model_joins_symbol_interrupted_words_when_supported():
    from pyread.core.text_model import TextModel

    model = TextModel("forethought " * 5)
    assert model.clean("With fore> thought; value> limit.") == "With forethought; value> limit."


def test_running_head_with_ocr_page_number_is_removed():
    raw = ("They carried the leaden Virgin\n\n"
           "la DEATH OF LOUIS XV. [bK. I. CH. II.\n\n"
           "in their hatband.\n\n"
           "la DEATH OF LOUIS XV.")
    excerpt, _ = collect_until(raw, 100)
    assert excerpt == "They carried the leaden Virgin in their hatband.\n\nla DEATH OF LOUIS XV."


def test_date_running_heads_and_stray_carets_are_removed():
    raw = ("It was ^hurled forth into history.\n\n1774] VIATICUM 15\n\n"
           "1788] LOMENIE'S DEATH-THROES 99\n\n"
           "In such a France, the formula x^2 still appears.")
    excerpt, _ = collect_until(raw, 100)
    assert excerpt == ("It was hurled forth into history.\n\n"
                       "In such a France, the formula x^2 still appears.")
