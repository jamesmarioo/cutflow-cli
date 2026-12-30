"""Find FFmpeg, preview its commands and run them."""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path

from cutflow.console import Progress
from cutflow.errors import CutflowError
from cutflow.shell import is_powershell, quote_command

# `-/filter_complex FILE` came with FFmpeg 7.0 (libavutil 59). The older name for the same thing,
# `-filter_complex_script FILE`, was removed in 9.0.
FIRST_AVUTIL_WITH_FILE_OPTIONS = 59

# Not part of the previewed command: they only make the log and the progress machine-readable.
HOUSEKEEPING = ["-nostdin", "-loglevel", "level+info", "-nostats", "-progress", "pipe:1"]

# Counting samples only gives the right time if none are missing. This fills gaps from 30 ms, also
# the one before audio that begins late, and evens out a sound card whose clock runs differently.
AUDIO_BY_TIMESTAMP = "aresample=async=1000:min_hard_comp=0.03:first_pts=0"

LOG_PREFIX = re.compile(r"^(?:\[[^\]]* @ [^\]]*\] )*")
POLL_SECONDS = 0.2
STOP_SECONDS = 5


def find_tool(name: str) -> str:
    path = shutil.which(name)
    if path:
        return path
    if sys.platform == "win32":
        how = "Install it with 'winget install Gyan.FFmpeg' and open a new terminal."
    elif sys.platform == "darwin":
        how = "Install it with 'brew install ffmpeg'."
    else:
        how = "Install it with your package manager, for example 'sudo apt install ffmpeg'."
    raise CutflowError(f"{name} was not found on PATH. {how}")


def media_arg(path: Path) -> str:
    """FFmpeg reads `a:b.mp4` as a protocol and `-x.mp4` as an option; `file:` prevents both."""
    text = str(path)
    if text.startswith("-") or ":" in text[len(path.drive) :]:
        return f"file:{text}"
    return text


def preview(args: Sequence[str]) -> str:
    """The command as the reader would type it."""
    return quote_command(["ffmpeg", "-hide_banner", *args], powershell=is_powershell())


def graph_file_option() -> str:
    """The name under which this FFmpeg reads a filter graph from a file."""
    version = subprocess.run(
        [find_tool("ffmpeg"), "-version"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    return graph_file_option_for(version.stdout)


def graph_file_option_for(version_text: str) -> str:
    match = re.search(r"^libavutil\s+(\d+)\.", version_text, re.MULTILINE)
    if match and int(match[1]) < FIRST_AVUTIL_WITH_FILE_OPTIONS:
        return "-filter_complex_script"
    return "-/filter_complex"


def run(args: Sequence[str], progress: Progress | None = None) -> str:
    """Run FFmpeg and return its log. A failure and Ctrl+C both leave no process behind."""
    command = [find_tool("ffmpeg"), "-hide_banner", *HOUSEKEEPING, *args]
    log: list[str] = []
    with subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    ) as process:
        readers = [
            threading.Thread(target=log.extend, args=(process.stderr,), daemon=True),
            threading.Thread(target=_follow, args=(process.stdout, progress), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            # Windows holds back Ctrl+C during a single long wait and during a read from a pipe.
            while process.poll() is None:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(POLL_SECONDS)
        except BaseException:
            _stop(process)
            raise
        finally:
            for reader in readers:
                reader.join(STOP_SECONDS)
            if progress:
                progress.close()
    text = "".join(log)
    if process.returncode != 0:
        raise CutflowError(f"FFmpeg stopped with an error: {failure_reason(text)}")
    return text


def _follow(lines: Iterable[str], progress: Progress | None) -> None:
    """Read FFmpeg's progress reports, which have to be read even if nobody wants them."""
    for line in lines:
        key, _, value = line.strip().partition("=")
        if progress and key == "out_time_us" and value.lstrip("-").isdigit():
            progress.update(max(int(value), 0) / 1_000_000)


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def failure_reason(log: str) -> str:
    """The first line FFmpeg marked as an error; the later ones are mostly consequences."""
    for line in log.splitlines():
        message = LOG_PREFIX.sub("", line.strip())
        for level in ("[error] ", "[fatal] "):
            if message.startswith(level):
                return message.removeprefix(level).rstrip(".")
    lines = [line.strip() for line in log.splitlines() if line.strip()]
    return lines[-1] if lines else "no message"
