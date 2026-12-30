"""Read text from any editor or shell, and write files that are either whole or absent."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

from cutflow.errors import CutflowError

# Scripts, marker lists and cut lists stay far below this; a video given by mistake doesn't.
MAX_TEXT_BYTES = 20_000_000


def read_text(path: Path) -> str:
    """UTF-8 with or without BOM, and the UTF-16 that `>` writes in Windows PowerShell 5.1."""
    if not path.exists():
        raise CutflowError(f"{path} does not exist.")
    if not path.is_file():
        raise CutflowError(f"{path} is not a file.")
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise CutflowError(f"{path} is too large for a text file.")
    raw = path.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return raw.decode(encoding, errors="replace").replace("\r\n", "\n")


def write_text(target: Path, text: str) -> None:
    with whole_file(target) as partial:
        partial.write_text(text, encoding="utf-8", newline="")


def check_target(target: Path, source: Path, *, force: bool) -> None:
    """Refuse to write over the input, and over anything else without --force."""
    if target.exists():
        if source.exists() and target.samefile(source):
            raise CutflowError(f"{target} is the input file; choose another output name.")
        if target.is_dir():
            raise CutflowError(f"{target} is a folder; give a file name for the output.")
        if not force:
            raise CutflowError(f"{target} already exists; add --force to replace it.")
    if not target.parent.is_dir():
        raise CutflowError(f"The folder {target.parent} does not exist.")


@contextlib.contextmanager
def whole_file(target: Path) -> Iterator[Path]:
    """Hand out a temporary name beside `target` and give it the real one only after success."""
    partial = target.with_name(f"{target.stem}.partial-{os.getpid()}{target.suffix}")
    try:
        yield partial
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        raise
    try:
        os.replace(partial, target)
    except OSError as error:
        # A player or an editor that has the old file open must not cost a finished render.
        raise CutflowError(
            f"{target} can't be replaced ({error.strerror}); it may be open in another program. "
            f"The finished file is {partial}."
        ) from None
