"""The kept parts laid out on a timeline: the numbers that the EDL and the XML share."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from cutflow.errors import CutflowError
from cutflow.probe import Media
from cutflow.segments import FrameSpan, to_frame_spans
from cutflow.silence import CutPlan
from cutflow.timecode import FrameRate, format_timecode, is_drop_frame, parse_rate, parse_timecode

RECORD_START = "01:00:00:00"


@dataclass(frozen=True)
class Event:
    """One part of the source and its place on the timeline, both counted from frame 0."""

    source: FrameSpan
    record: FrameSpan


@dataclass(frozen=True)
class Timeline:
    name: str
    media: Media
    rate: FrameRate
    drop: bool
    source_start: int
    record_start: int
    source_frames: int
    events: tuple[Event, ...]

    @property
    def length(self) -> int:
        return self.events[-1].record.end if self.events else 0

    def source_timecode(self, frame: int) -> str:
        return format_timecode(self.source_start + frame, self.rate, self.drop)

    def record_timecode(self, frame: int) -> str:
        return format_timecode(self.record_start + frame, self.rate, self.drop)


def lay_out(spans: Iterable[FrameSpan]) -> tuple[Event, ...]:
    """Put the parts one after the other, without a gap and without an overlap."""
    events = []
    position = 0
    for span in spans:
        events.append(Event(span, FrameSpan(position, position + span.length)))
        position += span.length
    return tuple(events)


def build_timeline(
    plan: CutPlan,
    name: str,
    *,
    fps: str | None = None,
    drop: bool | None = None,
    source_start: str | None = None,
    record_start: str = RECORD_START,
) -> Timeline:
    """Without `source_start` the timecode in the file counts, and 00:00:00:00 if it has none.

    Without `drop` the timeline follows the notation of that timecode.
    """
    media = plan.media
    if media.video is None:
        raise CutflowError(f"{media.path} has no picture, and a timeline needs a video.")
    rate = parse_rate(fps) if fps else media.video.rate
    if not rate.standard:
        raise CutflowError(
            f"{media.path} runs at {rate.name} fps, which timecode can't count; "
            "convert it to a standard rate or name the rate of your timeline with --fps."
        )
    source_text = source_start or media.start_timecode or "00:00:00:00"
    if drop is None:
        drop = rate.can_drop and is_drop_frame(source_text)
    if drop and not rate.can_drop:
        raise CutflowError(
            "Drop-frame timecode exists at 29.97 and 59.94 fps only, "
            f"and this timeline runs at {rate.name} fps."
        )
    source_frames = rate.to_frames(plan.duration)
    if rate == media.video.rate:
        spans = list(plan.frames)
    else:
        spans = to_frame_spans(plan.kept, rate, source_frames)
    return Timeline(
        name=name,
        media=media,
        rate=rate,
        drop=drop,
        source_start=parse_timecode(source_text, rate, drop),
        record_start=parse_timecode(record_start, rate, drop),
        source_frames=source_frames,
        events=lay_out(spans),
    )
