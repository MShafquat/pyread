# pyread

A terminal reading tool for publicly available books from Open Library / Internet Archive and Project Gutenberg (via Gutendex). Build a small reading pool and read excerpts sized to your available time. Progress is stored locally in `~/.pyread/state.db`. Availability and public-domain status can vary by country.

## Setup

Requires Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pyread search psychology
```

Use the arrow keys (or `j` and `k`) to browse results. Press space to select books, then Enter to add them to your pool (up to five); Enter without a selection adds the highlighted book. Press `q` to cancel. When input is piped, enter comma-separated result numbers instead. Search accepts a topic, title, or author and combines results from the available catalogs. The source is shown alongside each result, and the highlighted result shows a description or subject information when available. Search defaults to nonfiction; use `--kind fiction` for fiction. Use `--limit` to retrieve more results. English-language results are the default. Catalog language data can be incomplete, and Open Library works may have editions in several languages.


Set the default search language or override it for one search:

```bash
uv run pyread config                  # show preferences
uv run pyread config --language any   # search all languages by default
uv run pyread config --language en    # restore English
uv run pyread search history --language any
```

Run `uv run pyread` to open the library. Use ↑/↓ or `j`/`k` to move,
Enter to select, and Esc to go back. Open a saved book directly, resume the
last book, search, or choose **Edit library** to remove a book. The home screen shows total reading time, pages read, and the book with the most recorded time.

The first interactive library launch opens Settings. Select language or
reading time to change it, toggle the categories you want suggestions from,
then choose **Save and return**. Esc discards edits. Open Settings again from
the library or with `uv run pyread config`. After first-launch settings, choose
search, random suggestions, or go straight to your library. Later launches open
the library directly. The reading time sets the default
excerpt length. `pyread next --minutes 10` overrides it for one session.

Run `uv run pyread suggest` to browse a random shortlist across your
saved categories. Use `uv run pyread suggest --category history` to pick a
category for one run. Choose which books to add using the search selector.

For Python integrations, use `pyread.state.get_setting("language")` and `pyread.state.set_setting("language", "en")`. Supported values are `en` and `any`. Preferences are stored in the local state database.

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

Internet Archive texts are often OCR scans, so quality varies. Search requires network access. Once a book has been downloaded, its exact text is cached in `~/.pyread/books/` and can be read offline; the first download still needs a network connection. Recent page layouts are cached in the local database and rebuilt when the text or terminal dimensions change. Keep the cached text when moving or backing up your database, since bookmarks refer to that exact edition. If a catalog or mirror is unavailable, results and downloads may be limited. Reading speeds are estimates and the excerpt may exceed the requested time to preserve paragraph boundaries.

Run tests with `uv run pytest`.

`stats` counts completed interactive screen pages from new sessions, not physical book pages. Page counts depend on terminal size; revisiting a page in the same layout does not count it again. Resizing can cause pages to be counted again. Printed excerpts do not add to the page count. Statistics are retained when a book is removed from the pool.

Run `uv run pyread --help` or `uv run pyread next --help` for all commands and options.

Search ranks Project Gutenberg editions first. When a matching Internet Archive
scan is available, it can serve as a fallback when adding the book. You can
target an edition by ID, for example `uv run pyread search gutenberg:1301` for
Carlyle’s *The French Revolution*. Downloads check Gutenberg mirrors first.

Catalog and mirror information: [Open Library Search API](https://openlibrary.org/dev/docs/api/search), [Gutendex API](https://gutendex.com/), and [Project Gutenberg mirrors](https://www.gutenberg.org/help/mirroring.html).

Reading stats include time spent with the interactive reader open. Older sessions retain their page counts, with no recorded duration.


In Settings, use Left/Right or Tab to switch between General, Fiction, and
Nonfiction. Toggle topics with Enter. The featured excerpt on the home screen
opens a preview and an option to add the book and start reading. At launch, Pyread looks for
a different downloadable book from your saved suggestion topics. The feature
stays fixed during that session and appears when a suitable excerpt is available.

Book progress is an estimate based on your saved position in the cached edition.
The reader also shows the current excerpt page. OCR cleanup removes recognizable
scan artifacts while retaining the original cached text for bookmarks.

Empty-library discovery includes Settings and keeps the featured excerpt visible when available.

The home screen highlights the unfinished cached book with the highest progress.

Pyread's built-in cleanup model learns common words and word pairs from a
small sample of the book. It uses those patterns to fix likely broken or
run-together words. It runs in Python with no model download, GPU, or
background service, and leaves uncertain text alone. Use
`uv run pyread next --no-clean-text` to skip the model for an excerpt.
