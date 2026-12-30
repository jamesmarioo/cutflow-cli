from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import EXAMPLES, needs_ffmpeg

from cutflow import __version__
from cutflow.cli import COMMANDS, main
from cutflow.commands import chapters as chapters_command

SRC = str(Path(__file__).parent.parent / "src")


def python_m(*args: str, **environment: str) -> subprocess.CompletedProcess[bytes]:
    env = os.environ | {"PYTHONPATH": SRC} | environment
    return subprocess.run([sys.executable, "-m", "cutflow", *args], capture_output=True, env=env)


def test_python_m_prints_the_version() -> None:
    result = python_m("--version")
    assert result.returncode == 0
    assert result.stdout.decode().strip() == f"cutflow {__version__}"


def test_help_names_every_command_and_exit_code(cli) -> None:
    code, out, _ = cli("--help")
    assert code == 0
    for name in COMMANDS:
        assert name in out
    assert "130" in out


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_explains_itself(cli, command: str) -> None:
    code, out, _ = cli(command, "--help")
    assert code == 0 and "usage:" in out


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["unknown"],
        ["silence"],
        ["silence", "a.mp4", "--threshold", "loud"],
        ["silence", "a.mp4", "--threshold", "3"],
        ["silence", "a.mp4", "--padding", "-1"],
        ["silence", "a.mp4", "--padding", "0.1,x"],
        ["silence", "a.mp4", "--track", "0"],
        ["silence", "a.mp4", "--min-silence", "0"],
        ["normalize", "a.mp4", "--target", "3"],
        ["normalize", "a.mp4", "--true-peak", "1"],
        ["normalize", "a.mp4", "--lra", "wide"],
        ["proxy", "a.mp4", "--codec", "mjpeg"],
        ["proxy", "a.mp4", "--size", "0"],
        ["chapters", "a.md", "--wpm", "fast"],
    ],
)
def test_wrong_usage_is_exit_code_2(cli, args: list[str]) -> None:
    code, out, err = cli(*args)
    assert (code, out) == (2, "")
    assert "error:" in err and "Traceback" not in err


@pytest.mark.parametrize("command", COMMANDS)
def test_a_missing_file_is_one_clear_sentence(cli, command: str) -> None:
    code, out, err = cli(command, "gone.mp4")
    assert (code, out) == (2, "")
    assert err == "error: gone.mp4 does not exist.\n"


@pytest.mark.parametrize("command", ["silence", "normalize", "export-edl", "chapters"])
def test_a_folder_is_not_a_file(cli, command: str) -> None:
    Path("folder").mkdir()
    code, _, err = cli(command, "folder")
    assert code == 2 and "folder is not a file" in err


@pytest.mark.parametrize("command", ["silence", "normalize", "export-edl", "proxy"])
@pytest.mark.parametrize(
    ("platform", "hint"),
    [("win32", "winget install"), ("darwin", "brew install"), ("linux", "apt install")],
)
def test_without_ffmpeg_the_error_says_how_to_install_it(
    cli, monkeypatch: pytest.MonkeyPatch, command: str, platform: str, hint: str
) -> None:
    Path("a.mp4").touch()
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("sys.platform", platform)
    code, out, err = cli(command, "a.mp4")
    assert (code, out) == (2, "")
    assert "ffprobe was not found on PATH" in err and hint in err


def test_chapters_need_no_ffmpeg(cli, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert cli("chapters", EXAMPLES / "script.md")[0] == 0


def test_ctrl_c_is_exit_code_130(cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(*args: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(chapters_command, "run", stop)
    code, out, err = cli("chapters", "a.md")
    assert (code, out, err) == (130, "", "stopped\n")


def test_output_for_an_old_console_code_page() -> None:
    Path("ä.md").write_text("## 0:00 東京 – Größe\n## 1:00 B\n## 2:00 C\n", encoding="utf-8")
    result = python_m("chapters", "ä.md", PYTHONIOENCODING="cp1252")
    assert result.returncode == 0, result.stderr
    assert result.stdout.decode("cp1252").splitlines()[0] == "00:00 ?? – Größe"


def test_a_closed_pipe_is_no_error() -> None:
    env = os.environ | {"PYTHONPATH": SRC}
    Path("a.md").write_text(
        "".join(f"## {n}:00 Chapter {n}\n" for n in range(900)), encoding="utf-8"
    )
    command = [sys.executable, "-m", "cutflow", "chapters", "a.md"]
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
    ) as process:
        assert process.stdout and process.stderr
        process.stdout.close()
        errors = process.stderr.read()
        assert (process.wait(), errors) == (0, b"")


def test_warnings_follow_the_results_they_are_about() -> None:
    command = [sys.executable, "-m", "cutflow", "chapters", str(EXAMPLES / "markers.edl")]
    env = os.environ | {"PYTHONPATH": SRC}
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    lines = result.stdout.decode().splitlines()
    assert lines[-1].startswith("warning:") and lines[-2].endswith("Verdict")


def test_no_color_codes_in_a_pipe_or_file() -> None:
    result = python_m("chapters", str(EXAMPLES / "markers.edl"))
    assert result.returncode == 1
    assert b"\x1b" not in result.stdout + result.stderr


class Terminal:
    """Stands in for a console that shows colours."""

    encoding = "utf-8"

    def __init__(self) -> None:
        self.text = ""

    def isatty(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self.text += text
        return len(text)

    def flush(self) -> None:
        pass


@pytest.mark.parametrize(
    ("switch", "colored"), [("", True), ("option", False), ("NO_COLOR", False)]
)
def test_color_switches(monkeypatch: pytest.MonkeyPatch, switch: str, colored: bool) -> None:
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    monkeypatch.setattr("sys.platform", "linux")  # Windows would ask the real console
    monkeypatch.setenv("TERM", "xterm")
    if switch == "NO_COLOR":
        monkeypatch.setenv("NO_COLOR", "1")
    options = ["--no-color"] if switch == "option" else []
    assert main(["chapters", "gone.md", *options]) == 2
    assert ("\x1b[31m" in terminal.text) is colored


@needs_ffmpeg
def test_a_text_file_instead_of_a_video(cli, clips: Path) -> None:
    for command in ("silence", "normalize", "export-edl", "proxy"):
        code, out, err = cli(command, clips / "notes.mp4")
        assert (code, out) == (2, ""), command
        assert err.count("\n") == 1 and "video" in err
