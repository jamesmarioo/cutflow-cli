"""Everything that is printed: results on stdout, notes, warnings and progress on stderr."""

from __future__ import annotations

import contextlib
import os
import sys
from fractions import Fraction
from typing import TextIO

from cutflow.segments import Span

ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def prepare_streams() -> None:
    """Make printing any file name safe, whatever encoding the console or the pipe has.

    An encoding the user has set with PYTHONIOENCODING stays; characters it lacks become '?'.
    """
    for stream in (sys.stdout, sys.stderr):
        if not hasattr(stream, "reconfigure"):
            continue
        if os.environ.get("PYTHONIOENCODING"):
            stream.reconfigure(errors="replace")
        else:
            stream.reconfigure(encoding="utf-8", errors="replace")


def _supports_color(stream: TextIO) -> bool:
    if not stream.isatty() or os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    if sys.platform != "win32":
        return True
    # Windows PowerShell 5.1 prints escape codes literally until the console is told otherwise.
    import ctypes
    import msvcrt

    kernel32 = ctypes.windll.kernel32
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
    mode = ctypes.c_ulong()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING))


def _can_encode(text: str, stream: TextIO) -> bool:
    try:
        text.encode(stream.encoding or "ascii")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


class Console:
    def __init__(self, *, no_color: bool = False) -> None:
        self._out_color = not no_color and _supports_color(sys.stdout)
        self._err_color = not no_color and _supports_color(sys.stderr)
        self._blocks = "█░" if _can_encode("█░", sys.stdout) else "#."

    def out(self, text: str = "") -> None:
        print(text)

    def note(self, text: str) -> None:
        # Without this a warning overtakes the results that were printed before it into a pipe.
        with contextlib.suppress(OSError):
            sys.stdout.flush()
        print(text, file=sys.stderr)

    def warn(self, text: str) -> None:
        label = "\x1b[33mwarning:\x1b[0m" if self._err_color else "warning:"
        self.note(f"{label} {text}")

    def error(self, text: str) -> None:
        label = "\x1b[31merror:\x1b[0m" if self._err_color else "error:"
        self.note(f"{label} {text}")

    def bold(self, text: str) -> str:
        return f"\x1b[1m{text}\x1b[0m" if self._out_color else text

    def dim(self, text: str) -> str:
        return f"\x1b[2m{text}\x1b[0m" if self._out_color else text

    def timeline(self, kept: list[Span], duration: Fraction, width: int = 60) -> str:
        """A strip in which every cell shows whether most of its time stays."""
        full, empty = self._blocks
        cells = []
        for index in range(width):
            start = duration * index / width
            end = duration * (index + 1) / width
            overlap = sum(
                (max(min(span.end, end) - max(span.start, start), Fraction(0)) for span in kept),
                Fraction(0),
            )
            cells.append(full if overlap * 2 >= end - start else empty)
        return "".join(cells)

    def progress(self, label: str, duration: Fraction | None) -> Progress:
        return Progress(label, duration)


class Progress:
    """One line on stderr that overwrites itself. Silent when stderr is not a terminal."""

    def __init__(self, label: str, duration: Fraction | None) -> None:
        self._label = label
        self._duration = float(duration) if duration else 0.0
        self._active = sys.stderr.isatty()
        self._shown = ""

    def update(self, seconds: float) -> None:
        if not self._active:
            return
        if self._duration:
            text = f"{self._label} {min(seconds / self._duration, 1):4.0%}"
        else:
            text = f"{self._label} {seconds:.0f} s"
        if text != self._shown:
            print(f"\r{text}", end="", file=sys.stderr, flush=True)
            self._shown = text

    def close(self) -> None:
        if self._shown:
            print(f"\r{' ' * len(self._shown)}\r", end="", file=sys.stderr, flush=True)
            self._shown = ""


def clock(seconds: Fraction) -> str:
    """`MM:SS.mmm`, with hours only where they are needed."""
    milliseconds = int(seconds * 1000 + Fraction(1, 2))
    minutes, rest = divmod(milliseconds, 60_000)
    hours, minutes = divmod(minutes, 60)
    text = f"{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}"
    return f"{hours}:{text}" if hours else text
