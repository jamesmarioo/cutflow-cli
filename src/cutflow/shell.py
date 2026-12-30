"""Quote a command so that it can be pasted into the reader's shell."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Sequence

# PowerShell also ends a single-quoted string at a typographic quote, so all of them are doubled.
POWERSHELL_QUOTES = re.compile("(['\u2018\u2019\u201a\u201b])")
POWERSHELL_PLAIN = re.compile(r"[A-Za-z0-9_./\\:=+-]+")

GRAPH_FILE = "cutflow-graph.txt"


def is_powershell() -> bool:
    return os.name == "nt"


def quote_command(args: Sequence[str], *, powershell: bool) -> str:
    if not powershell:
        return shlex.join(args)
    return " ".join(_quote_powershell(arg) for arg in args)


def _quote_powershell(arg: str) -> str:
    # `-foo.bar` without quotes reaches a program as two arguments.
    splits = arg.startswith("-") and "." in arg
    if POWERSHELL_PLAIN.fullmatch(arg) and not splits:
        return arg
    return "'" + POWERSHELL_QUOTES.sub(r"\1\1", arg) + "'"


def make_folder_command(folder: str, *, powershell: bool) -> str:
    if powershell:
        return f"New-Item -ItemType Directory -Force {_quote_powershell(folder)} | Out-Null"
    return shlex.join(["mkdir", "-p", folder])


def write_file_command(name: str, content: str, *, powershell: bool) -> str:
    """A command that creates the text file another command refers to."""
    if powershell:
        return f"@'\n{content}\n'@ | Set-Content -Encoding ascii {name}"
    return f"cat > {name} <<'EOF'\n{content}\nEOF"
