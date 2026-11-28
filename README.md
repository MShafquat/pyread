# pyread

[![Build](https://github.com/MShafquat/pyread/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/MShafquat/pyread/actions/workflows/build.yml)
[![Tests](https://github.com/MShafquat/pyread/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/MShafquat/pyread/actions/workflows/tests.yml)

A terminal reader for books from Project Gutenberg and the Internet Archive.
Find a book, read an excerpt sized to your time, and pick up where you left off.

## Install

Requires Python 3.11 or later.

```sh
python -m pip install "git+https://github.com/MShafquat/pyread.git"
pyread
```

Use **↑/↓** to move, **Enter** to select, and **q** to quit. First launch opens
Settings, where you can set your reading time and choose suggestion topics.

```sh
pyread search "science fiction"
pyread suggest
pyread next --continue
pyread stats
```

Downloads and reading progress are stored in `~/.pyread/`. Downloaded books
can be read offline. Run `pyread --help` for all commands.

## Development

```sh
uv sync --locked
uv run --locked pytest -q
uv build --no-sources
```

Stable GitHub releases publish to PyPI once you configure [Trusted Publishing](https://docs.pypi.org/trusted-publishers/).
For an existing release, run **Publish to PyPI** from the Actions tab with its
version tag and select **Upload to PyPI**.
