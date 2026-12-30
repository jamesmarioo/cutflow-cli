"""The cut list as JSON: written by `cutflow silence --json`, read by `cutflow export-edl`."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Any

from cutflow import __version__
from cutflow.errors import CutflowError
from cutflow.files import read_text
from cutflow.probe import Audio, Media, Video
from cutflow.segments import FrameSpan, Span, to_frame_spans, to_time_spans
from cutflow.silence import CutPlan
from cutflow.timecode import parse_rate

FORMAT = 1


def dump(plan: CutPlan) -> str:
    media = plan.media
    data: dict[str, Any] = {
        "format": FORMAT,
        "cutflow": __version__,
        "source": str(media.path.resolve()),
        "duration": _seconds(plan.duration),
        "start_timecode": media.start_timecode,
        "video": None,
        "audio": [
            {"channels": audio.channels, "sample_rate": audio.sample_rate} for audio in media.audio
        ],
        "silences": [_span(span) for span in plan.silences],
        "segments": [_span(span) for span in plan.kept],
        "kept_seconds": _seconds(plan.kept_length),
        "removed_seconds": _seconds(plan.duration - plan.kept_length),
    }
    if media.video:
        data["video"] = {
            "width": media.video.width,
            "height": media.video.height,
            "frame_rate": str(media.video.rate.fps),
            "frames": media.video.frames,
            "variable_frame_rate": media.variable_rate,
        }
        for segment, frames in zip(data["segments"], plan.frames, strict=True):
            segment |= {"start_frame": frames.start, "end_frame": frames.end}
    # ASCII only: Windows PowerShell 5.1 garbles everything else on its way into a file.
    return json.dumps(data, indent=2)


def load(path: Path) -> CutPlan:
    """Read a cut list. `start` and `end` in seconds count; the frame numbers are for reading."""
    text = read_text(path)
    try:
        return _parse(json.loads(text))
    except json.JSONDecodeError as error:
        raise CutflowError(f"{path} is not valid JSON (line {error.lineno}).") from None
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError, RecursionError):
        raise CutflowError(
            f"{path} is not a cut list written by 'cutflow silence --json'."
        ) from None


def _parse(data: dict[str, Any]) -> CutPlan:
    if data["format"] != FORMAT:
        raise CutflowError(f"This cut list has format {data['format']}, cutflow reads {FORMAT}.")
    media = Media(
        path=Path(data["source"]),
        duration=_fraction(data["duration"]),
        video=_parse_video(data["video"]) if data["video"] else None,
        audio=tuple(Audio(int(a["channels"]), int(a["sample_rate"])) for a in data["audio"]),
        start_timecode=str(data["start_timecode"]) if data["start_timecode"] else None,
        variable_rate=bool(data["video"] and data["video"]["variable_frame_rate"]),
    )
    kept = [Span(_fraction(s["start"]), _fraction(s["end"])) for s in data["segments"]]
    _check_order(kept, media.duration)
    frames: list[FrameSpan] = []
    if media.video:
        frames = to_frame_spans(kept, media.video.rate, media.video.frames)
        kept = to_time_spans(frames, media.video.rate)
    return CutPlan(media, tuple(kept), tuple(frames))


def _parse_video(video: dict[str, Any]) -> Video:
    return Video(
        width=int(video["width"]),
        height=int(video["height"]),
        rate=parse_rate(str(video["frame_rate"])),
        frames=int(video["frames"]),
    )


def _check_order(segments: list[Span], duration: Fraction) -> None:
    position = Fraction(0)
    for number, segment in enumerate(segments, 1):
        if segment.start < position or segment.end <= segment.start:
            raise CutflowError(
                f"Segment {number} of the cut list starts before the previous one ends, "
                "or ends before it starts."
            )
        if segment.start >= duration:
            raise CutflowError(f"Segment {number} of the cut list lies behind the end of the file.")
        position = segment.end


def _span(span: Span) -> dict[str, Any]:
    return {"start": _seconds(span.start), "end": _seconds(span.end)}


def _seconds(value: Fraction) -> float:
    return round(float(value), 6)


def _fraction(value: object) -> Fraction:
    return Fraction(str(value))
