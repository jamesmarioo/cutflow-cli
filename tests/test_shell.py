from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cutflow.shell import (
    is_powershell,
    make_folder_command,
    quote_command,
    write_file_command,
)

AWKWARD = [
    "plain.mp4",
    "with space.mp4",
    "O'Neill & Söhne; 100% $HOME (1).mp4",
    "typographic \u2018quotes\u2019.mp4",
    "-leading.dash",
    "select='between(n,0,10)',setpts=N/(25)/TB",
    "[0:v:0]",
    "a`b",
    "",
]
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


def shell(tmp_path: Path, text: str, *, powershell: bool) -> str:
    """Run `text` as a script, the closest thing to pasting it into a terminal."""
    if powershell:
        script = tmp_path / "pasted.ps1"
        script.write_text(text, encoding="utf-8-sig")
        command = [
            str(POWERSHELL),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ]
    else:
        script = tmp_path / "pasted.sh"
        script.write_text(text, encoding="utf-8", newline="\n")
        command = ["sh", str(script)]
    result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return result.stdout.decode("utf-8")


@pytest.mark.parametrize(
    "powershell",
    [
        pytest.param(True, marks=pytest.mark.skipif(not POWERSHELL, reason="no PowerShell here")),
        pytest.param(
            False, marks=pytest.mark.skipif(is_powershell(), reason="no POSIX shell here")
        ),
    ],
)
def test_awkward_arguments_survive_the_shell(tmp_path: Path, powershell: bool) -> None:
    code = "import json,sys; print(json.dumps(sys.argv[1:]))"
    # Windows PowerShell 5.1 drops empty arguments of external programs; cutflow has none.
    arguments = [arg for arg in AWKWARD if arg or not powershell]
    command = quote_command([sys.executable, "-c", code, *arguments], powershell=powershell)
    if powershell:
        command = f"& {command}"
    assert json.loads(shell(tmp_path, command, powershell=powershell)) == arguments


def test_plain_commands_stay_readable() -> None:
    args = ["ffmpeg", "-i", r"C:\Videos\a.mp4", "-c:v", "libx264", "out.mp4"]
    assert quote_command(args, powershell=True) == r"ffmpeg -i C:\Videos\a.mp4 -c:v libx264 out.mp4"
    assert quote_command(["ffmpeg", "-i", "a b.mp4"], powershell=False) == "ffmpeg -i 'a b.mp4'"


def test_files_and_folders_are_created_as_text_shows_them() -> None:
    assert (
        write_file_command("g.txt", "a;\nb", powershell=False) == "cat > g.txt <<'EOF'\na;\nb\nEOF"
    )
    here_string = write_file_command("g.txt", "a;\nb", powershell=True)
    assert here_string == "@'\na;\nb\n'@ | Set-Content -Encoding ascii g.txt"
    assert make_folder_command("a b", powershell=False) == "mkdir -p 'a b'"
    assert "New-Item -ItemType Directory -Force 'a b'" in make_folder_command(
        "a b", powershell=True
    )
