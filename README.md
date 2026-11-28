# pyread

A terminal reading tool for public-domain texts from Open Library and the Internet Archive. Build a small reading pool and read excerpts sized to your available time. Progress is stored locally in `~/.pyread/state.db`.

## Setup

Requires Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pyread search psychology
```

Use the arrow keys (or `j` and `k`) to browse results. Press space to select books, then Enter to add them to your pool (up to five); Enter without a selection adds the highlighted book. Press `q` to cancel. When input is piped, enter comma-separated result numbers instead. Search defaults to nonfiction; use `--kind fiction` for fiction. Use `--limit` to retrieve more results.

```bash
uv run pyread list
uv run pyread stats
uv run pyread next --minutes 10
uv run pyread next --minutes 10 --timer 10
uv run pyread next --page-lines 8
uv run pyread next --continue
uv run pyread next --book 1
uv run pyread remove 1
```

The interactive reader opens in a separate terminal screen and returns to your shell when you quit. The reader uses `n`, space or the right arrow for the next page, `p` or the left arrow for the previous page, and `q` to save and quit. Pages show at most 12 text lines by default, leaving extra space in the terminal. Use `--page-lines` to change the maximum; smaller terminals automatically use fewer lines. It adjusts when the terminal is resized. It resumes at the start of the current paragraph, which can repeat text when a paragraph spans several pages. Use `--no-pager` to print an excerpt; printing also advances progress. A terminal without interactive input automatically uses this mode.

`--minutes` estimates how much text to fetch. Add `--timer MINUTES` for a separate interactive reading alert: the terminal bell rings when time is up, and a message appears when the page is next redrawn. The timer starts after the book loads and stops when you leave the reader; it does not close the reader or change saved progress. Terminal bell settings determine whether the sound is audible. Timers require an interactive terminal and cannot be used with `--no-pager`.

Texts are OCR scans, so quality varies. Search and reading require network access. Reading speeds are estimates and the excerpt may exceed the requested time to preserve paragraph boundaries.

Run tests with `uv run pytest`.

`stats` counts completed interactive screen pages from new sessions, not physical book pages. Page counts depend on terminal size; revisiting a page in the same layout does not count it again. Resizing can cause pages to be counted again. Printed excerpts do not add to the page count. Statistics are retained when a book is removed from the pool.

Run `uv run pyread --help` or `uv run pyread next --help` for all commands and options.
