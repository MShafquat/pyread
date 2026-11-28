"""Exercise the reader against a real terminal device, not a StringIO console."""

import os
import pty
import re
import struct
import subprocess
import sys
import termios
import fcntl


def test_reader_fits_real_terminal_with_stale_environment():
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 20, 80, 0, 0))
        code = '''from pyread.cli import _page_size, _paginate, _render_page
width, height = _page_size()
page = _paginate([("words and more words " * 200, 0, 1000)], width, height)[0][0]
_render_page(page, 1, 10, "Book title")
'''
        env = os.environ.copy()
        env.update(COLUMNS="30", LINES="80", TERM="xterm-256color")
        process = subprocess.Popen([sys.executable, "-c", code], stdin=slave, stdout=slave,
                                   stderr=slave, env=env)
        os.close(slave)
        slave = -1
        chunks = []
        while True:
            try:
                chunk = os.read(master, 8192)
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
        assert process.wait(timeout=5) == 0
        output = b"".join(chunks).decode()
        output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
        lines = output.splitlines()
        assert "Book title" in lines[0]
        assert len(lines) <= 16
        assert all(len(line) <= 80 for line in lines)
    finally:
        os.close(master)
        if slave >= 0:
            os.close(slave)


def test_pager_uses_alternate_screen_for_multiple_pages(tmp_path):
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 176, 0, 0))
        code = '''import click
from pyread.cli import console, _read_interactive
from pyread import state
from pathlib import Path
import os
state.DB_PATH = Path(os.environ["PYREAD_TEST_DB"])
keys = iter(["n", "q"])
click.getchar = lambda: next(keys)
with console.screen():
    _read_interactive([("words and more words " * 500, 0, 10000)], "Book title", 10000)
'''
        env = os.environ.copy()
        env.update(TERM="xterm-256color", COLUMNS="176", LINES="32", PYREAD_TEST_DB=str(tmp_path / "state.db"))
        process = subprocess.Popen([sys.executable, "-c", code], stdin=slave, stdout=slave,
                                   stderr=slave, env=env)
        os.close(slave)
        slave = -1
        chunks = []
        while True:
            try:
                data = os.read(master, 8192)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        assert process.wait(timeout=5) == 0
        output = b"".join(chunks)
        assert b"\x1b[?1049h" in output
        assert b"\x1b[?1049l" in output
        assert output.count(b"\x1b[H") >= 2
        assert output.count(b"Book title") == 2
    finally:
        os.close(master)
        if slave >= 0:
            os.close(slave)


def test_key_reader_splits_batched_arrow_keys(monkeypatch):
    from types import SimpleNamespace

    from pyread import terminal

    master, slave = pty.openpty()
    try:
        monkeypatch.setattr(terminal.sys, "stdin", SimpleNamespace(fileno=lambda: slave))
        original = termios.tcgetattr(slave)
        with terminal.key_reader() as read:
            os.write(master, b"\x1b[B\x1b[B\x1b[Aq")
            assert [read(0.2) for _ in range(4)] == ["\x1b[B", "\x1b[B", "\x1b[A", "q"]
        flags = termios.ECHO | termios.ICANON
        assert termios.tcgetattr(slave)[3] & flags == original[3] & flags
    finally:
        os.close(master)
        os.close(slave)
