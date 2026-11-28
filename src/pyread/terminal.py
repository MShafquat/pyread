"""Read individual terminal keys without echoing buffered input."""

import os
import re
import select
import sys
from contextlib import contextmanager

import click

try:
    import termios
    import tty
except ImportError:
    termios = tty = None


@contextmanager
def key_reader():
    try:
        fd = sys.stdin.fileno()
        settings = termios.tcgetattr(fd) if termios else None
    except (AttributeError, OSError, ValueError, termios.error if termios else OSError):
        settings = None
    if settings is None:
        yield lambda timeout=None: click.getchar()
        return

    pending = bytearray()

    def read(timeout=None):
        if not pending:
            if not select.select([fd], [], [], timeout)[0]:
                return None
            pending.extend(os.read(fd, 64))
            if not pending:
                raise EOFError
        if pending.startswith(b"\x1b"):
            while len(pending) < 3 and select.select([fd], [], [], 0.03)[0]:
                chunk = os.read(fd, 64)
                if not chunk:
                    break
                pending.extend(chunk)
            match = re.match(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|O.)", pending)
            if match:
                sequence = match.group()
                del pending[:len(sequence)]
                return sequence.decode("ascii", "replace")
        key = pending.pop(0)
        if key == 3:
            raise KeyboardInterrupt
        if key == 4:
            raise EOFError
        return chr(key)

    try:
        tty.setcbreak(fd)
        yield read
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, settings)
