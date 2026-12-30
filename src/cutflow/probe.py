"""What cutflow needs to know about a media file, read with ffprobe."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any

from cutflow.errors import CutflowError
from cutflow.ffmpeg import find_tool, media_arg
from cutflow.timecode import STANDARD_RATES, FrameRate, parse_rate

# Frame timing is checked in up to three windows of this many seconds.
WINDOW = Fraction(8)
# Matroska rounds timestamps to a millisecond, so an even stream shows up to 1 ms of jitter.
JITTER = Fraction(15, 10_000)
IRREGULAR_SHARE = Fraction(5, 100)
# Frames at the edge of a window can be missing because they are stored out of display order.
REORDER_MARGIN = 16
# Audio without a decoder. Newer iPhones add a track of spatial audio in Apple's own format.
UNREADABLE_CODECS = ("apple_apac", "none", "unknown")


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    rate: FrameRate
    frames: int
    bits: int = 8
    sideways: bool = False
    """The picture is stored lying down and turned for display, as phones do it."""


@dataclass(frozen=True)
class Audio:
    channels: int
    sample_rate: int
    bits: int = 16
    index: int = 0
    """Position among all audio streams of the file, the way `0:a:INDEX` counts."""
    end: Fraction | None = None
    """When the track ends, if the file says so."""


@dataclass(frozen=True)
class Media:
    path: Path
    duration: Fraction
    video: Video | None = None
    audio: tuple[Audio, ...] = ()
    start_timecode: str | None = None
    variable_rate: bool = False
    unreadable_audio: int = 0


def probe(path: Path) -> Media:
    if not path.exists():
        raise CutflowError(f"{path} does not exist.")
    if not path.is_file():
        raise CutflowError(f"{path} is not a file.")
    result = _ffprobe("-show_format", "-show_streams", "-of", "json", "-i", media_arg(path))
    if result.returncode != 0:
        raise CutflowError(f"FFmpeg can't read {path} as video or audio.")
    data = json.loads(result.stdout)
    media = parse_probe(path, data)
    return replace(media, variable_rate=_has_uneven_frames(media, data))


def _ffprobe(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [find_tool("ffprobe"), "-v", "error", *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )


def parse_probe(path: Path, data: dict[str, Any]) -> Media:
    """Turn ffprobe's JSON into a `Media`."""
    container = data.get("format", {})
    streams = data.get("streams", [])
    # FFmpeg plays plain text as a terminal animation and a picture as a one-frame video.
    kind = container.get("format_name", "")
    if kind == "tty" or kind.endswith("_pipe") or kind == "image2":
        raise CutflowError(f"{path} is neither a video nor an audio file.")

    video = _video_stream(streams)
    all_audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
    audio = [
        _parse_audio(stream, container, index)
        for index, stream in enumerate(all_audio)
        if (stream.get("codec_name") or "unknown") not in UNREADABLE_CODECS
    ]
    if video is None and not audio:
        raise CutflowError(f"{path} contains neither video nor audio.")

    duration = _fraction(container.get("duration")) or max(
        (_fraction(s.get("duration")) or Fraction(0) for s in streams), default=Fraction(0)
    )
    if not duration:
        raise CutflowError(
            f"{path} doesn't say how long it is; copy it once with "
            f"'ffmpeg -i INPUT -c copy OUTPUT' and use the copy."
        )
    return Media(
        path=path,
        duration=duration,
        video=_parse_video(video, container, duration) if video else None,
        audio=tuple(audio),
        start_timecode=_start_timecode(video, streams, container),
        unreadable_audio=len(all_audio) - len(audio),
    )


def _video_stream(streams: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The first real video stream; cover art of a podcast episode doesn't count."""
    for stream in streams:
        cover_art = stream.get("disposition", {}).get("attached_pic")
        if stream.get("codec_type") == "video" and not cover_art:
            return stream
    return None


def _parse_video(stream: dict[str, Any], container: dict[str, Any], duration: Fraction) -> Video:
    rate = _frame_rate(stream)
    width, height = int(stream["width"]), int(stream["height"])
    sideways = _is_sideways(stream)
    if sideways:
        width, height = height, width
    depth = re.search(r"p0?(\d\d)(?:le|be)$", stream.get("pix_fmt", ""))
    return Video(
        width=width,
        height=height,
        rate=rate,
        frames=_frame_count(stream, container, duration, rate),
        bits=int(depth[1]) if depth else 8,
        sideways=sideways,
    )


def _frame_count(
    stream: dict[str, Any], container: dict[str, Any], duration: Fraction, rate: FrameRate
) -> int:
    """How many frames there are at a constant `rate` from the start of the file.

    The number stored in the file is lower than that at a variable rate, higher after a trim
    without encoding, and covers the beginning only in some fragmented files.
    """
    frames = rate.to_frames(_end(stream, container) or duration)
    stored = str(stream.get("nb_frames", ""))
    return int(stored) if stored.isdigit() and abs(int(stored) - frames) <= 1 else frames


def _end(stream: dict[str, Any], container: dict[str, Any]) -> Fraction | None:
    """When a stream ends, from the start of the file. Matroska doesn't tell."""
    length = _fraction(stream.get("duration"))
    if not length:
        return None
    # In a transport stream the sound often starts before the picture.
    start = _fraction(stream.get("start_time")) or Fraction(0)
    first = _fraction(container.get("start_time")) or Fraction(0)
    return length + max(start - first, Fraction(0))


def _parse_audio(stream: dict[str, Any], container: dict[str, Any], index: int) -> Audio:
    bits = stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 16
    return Audio(
        channels=int(stream.get("channels", 1)),
        sample_rate=int(stream.get("sample_rate", 48_000)),
        bits=int(bits) or 16,
        index=index,
        end=_end(stream, container),
    )


def _is_sideways(stream: dict[str, Any]) -> bool:
    for side_data in stream.get("side_data_list", []):
        if abs(int(side_data.get("rotation", 0))) in (90, 270):
            return True
    return False


def _frame_rate(stream: dict[str, Any]) -> FrameRate:
    """The average rate if it is a standard one, else the nominal rate the stream declares."""
    average = _fraction(stream.get("avg_frame_rate"))
    nominal = _fraction(stream.get("r_frame_rate"))
    if not average and not nominal:
        raise CutflowError("The video stream has no frame rate.")
    for fps in (average, nominal):
        if fps:
            rate = parse_rate(str(fps))
            if rate.fps in STANDARD_RATES.values():
                return rate
    return FrameRate(average or nominal or Fraction(0))


def _start_timecode(
    video: dict[str, Any] | None, streams: list[dict[str, Any]], container: dict[str, Any]
) -> str | None:
    """QuickTime keeps it on the video or a data stream, MXF on the container."""
    for source in [video or {}, *streams, container]:
        timecode = source.get("tags", {}).get("timecode")
        if timecode:
            return str(timecode)
    return None


def _fraction(value: object) -> Fraction | None:
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None


def _has_uneven_frames(media: Media, data: dict[str, Any]) -> bool:
    stream = _video_stream(data["streams"])
    if media.video is None or stream is None:
        return False
    if rates_disagree(
        _fraction(stream.get("r_frame_rate")),
        _fraction(stream.get("avg_frame_rate")),
        media.video.frames,
    ):
        return True
    return any(
        timing_is_uneven(_timestamps(media.path, window), media.video.rate.fps)
        for window in _windows(media.duration)
    )


def rates_disagree(nominal: Fraction | None, average: Fraction | None, frames: int) -> bool:
    """Whether counting frames at the nominal rate would end up more than two frames off.

    Interlaced streams declare the field rate, exactly twice the average, and are fine.
    """
    if not nominal or not average:
        return False
    if abs(nominal / average - 2) < Fraction(1, 1000):
        return False
    return abs(nominal / average - 1) * frames > 2


def timing_is_uneven(timestamps: Sequence[Fraction], fps: Fraction) -> bool:
    """Whether more than a few gaps between frames differ from one frame duration."""
    ordered = sorted(timestamps)
    if len(ordered) > 4 * REORDER_MARGIN:
        ordered = ordered[REORDER_MARGIN:-REORDER_MARGIN]
    gaps = [later - earlier for earlier, later in pairwise(ordered)]
    if not gaps:
        return False
    irregular = sum(1 for gap in gaps if abs(gap - 1 / fps) > JITTER)
    return irregular > len(gaps) * IRREGULAR_SHARE


def _windows(duration: Fraction) -> list[str]:
    """ffprobe intervals: the whole of a short file, else its start, middle and end."""
    if duration <= 4 * WINDOW:
        return ["0%+" + str(int(4 * WINDOW))]
    starts = [Fraction(0), duration / 2, duration - WINDOW]
    return [f"{int(start)}%+{int(WINDOW)}" for start in starts]


def _timestamps(path: Path, window: str) -> list[Fraction]:
    result = _ffprobe(
        *("-select_streams", "v:0"),
        *("-show_entries", "packet=pts_time"),
        *("-of", "csv=p=0"),
        *("-read_intervals", window),
        *("-i", media_arg(path)),
    )
    values = (_fraction(line.strip().rstrip(",")) for line in result.stdout.splitlines())
    return [value for value in values if value is not None]
