"""Builders for media descriptions and cut plans, so that most tests need no FFmpeg."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from cutflow.probe import Audio, Media, Video
from cutflow.segments import Span
from cutflow.silence import CutPlan, SilenceSettings, plan_cuts
from cutflow.timecode import parse_rate

DATA = Path(__file__).parent / "data"
EXAMPLES = Path(__file__).parent.parent / "examples"

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are not on PATH",
)


def span(start: float | str, end: float | str) -> Span:
    return Span(Fraction(str(start)), Fraction(str(end)))


def make_media(
    path: Path = Path("talk.mov"),
    *,
    rate: str | None = "25",
    seconds: int | str = 60,
    channels: tuple[int, ...] = (2,),
    start_timecode: str | None = None,
    variable_rate: bool = False,
) -> Media:
    """`rate=None` makes an audio file, `channels=()` a video without sound."""
    duration = Fraction(seconds)
    video = None
    if rate:
        fps = parse_rate(rate)
        video = Video(1280, 720, fps, fps.to_frames(duration))
    audio = tuple(Audio(count, 48_000, index=i) for i, count in enumerate(channels))
    return Media(path, duration, video, audio, start_timecode, variable_rate)


def make_plan(media: Media, *silences: Span) -> CutPlan:
    """A plan without padding, so that the kept parts are exactly what lies between."""
    zero = Fraction(0)
    settings = SilenceSettings(before=zero, after=zero, min_keep=zero)
    return plan_cuts(media, silences, settings)


def ffprobe(path: Path, *options: str) -> dict:
    command = ["ffprobe", "-v", "error", *options, "-show_streams", "-of", "json", str(path)]
    return json.loads(subprocess.run(command, capture_output=True, check=True).stdout)


def streams(path: Path, kind: str) -> list[dict]:
    return [stream for stream in ffprobe(path)["streams"] if stream["codec_type"] == kind]


def ffmpeg_log(path: Path, *options: str) -> str:
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), *options, "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, check=True)
    return result.stderr.decode("utf-8", "replace")


def ebur128(path: Path) -> tuple[float, float]:
    """Loudness and true peak from another filter than the one cutflow uses."""
    summary = ffmpeg_log(path, "-af", "ebur128=peak=true").rpartition("Summary:")[2]
    loudness = re.search(r"I:\s+(\S+) LUFS", summary)
    peak = re.search(r"Peak:\s+(\S+) dBFS", summary)
    assert loudness and peak
    return float(loudness[1]), float(peak[1])
