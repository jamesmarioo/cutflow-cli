from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from cutflow.cli import main

SIZE = "320x180"
SOUND = "between(t,0,2)+between(t,3,4.5)+between(t,5.2,6)"


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test sees the settings or files of the person who runs it."""
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(home))
    for name in ("NO_COLOR", "PYTHONIOENCODING"):
        monkeypatch.delenv(name, raising=False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)


@pytest.fixture
def cli(capsys: pytest.CaptureFixture[str]) -> Callable[..., tuple[int, str, str]]:
    """Run a command in this process and return exit code, stdout and stderr."""

    def run(*args: object) -> tuple[int, str, str]:
        capsys.readouterr()
        try:
            code = main([str(arg) for arg in args])
        except SystemExit as stop:
            code = int(stop.code or 0)
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def _make(target: Path, *args: str) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(target)], check=True)
    return target


def _picture(rate: str = "30000/1001", seconds: int = 6) -> list[str]:
    return ["-f", "lavfi", "-i", f"testsrc2=size={SIZE}:rate={rate}:duration={seconds}"]


def _sound(expression: str, seconds: int = 6) -> list[str]:
    return ["-f", "lavfi", "-i", f"aevalsrc='{expression}':sample_rate=48000:duration={seconds}"]


H264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
TONE = f"0.1*sin(2*PI*440*t)*({SOUND})"
# Leaves out some frames, like a phone that saves battery.
UNEVEN = "select='not(eq(mod(n,7),3))*not(eq(mod(n,11),5))'"


@pytest.fixture(scope="session")
def clips(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Six-second clips with pauses from 2 to 3 and from 4.5 to 5.2 seconds."""
    folder = tmp_path_factory.mktemp("clips")
    stereo = _sound(f"{TONE}|0.5*{TONE}")
    timecode = ["-timecode", "00:59:58;00"]
    _make(folder / "talk.mov", *_picture(), *stereo, *H264, "-c:a", "pcm_s16le", *timecode)
    _make(folder / "voice.wav", *_sound(TONE))
    _make(folder / "silent.wav", *_sound("0", 2))
    _make(folder / "steady.wav", *_sound("0.1*sin(2*PI*440*t)", 2))
    # A quiet tone with a loud click every second: there is no room for a plain gain.
    clicks = "0.01*sin(2*PI*440*t)+0.7*lt(mod(t,1),0.002)*sin(2*PI*2000*t)"
    _make(folder / "clicks.wav", *_sound(clicks))
    _make(folder / "mute.mp4", *_picture(seconds=2), *H264)
    _make(folder / "uneven.mp4", *_picture("30"), *_sound(TONE), "-vf", UNEVEN, *H264)
    phone = _make(
        folder / "upright.mov",
        *_picture("30", 2),
        *_sound(TONE, 2),
        *("-map", "0:v", "-map", "1:a", "-map", "1:a"),
        *(*H264, "-c:a:0", "aac", "-c:a:1", "pcm_s16le"),
    )
    turned = folder / "phone.mov"
    _make(turned, "-display_rotation", "90", "-i", str(phone), "-map", "0", "-c", "copy")
    # What a newer iPhone writes: a second track in a format that FFmpeg can't decode.
    turned.write_bytes(turned.read_bytes().replace(b"sowt", b"apac"))
    (folder / "notes.mp4").write_text("this is not a video\n", encoding="utf-8")
    return folder
