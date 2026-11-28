# pyread

A terminal-based reading tool. `pyread` delivers excerpts sized to your
reading-time goal, respecting the difference between fiction (read
sequentially) and non-fiction (sampled by interest).

## Status

Early development. Currently a skeleton — the CLI entry point works,
reading features are being built slice by slice.

## Requirements

- Python 3.10+
- [uv](https://docs.astral.sh/uv/) for dependency and environment management

## Install (development)

```bash
# Install uv if you don't have it
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone and set up
git clone <repo-url> pyread
cd pyread
uv sync