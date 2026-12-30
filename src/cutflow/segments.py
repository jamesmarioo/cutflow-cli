"""Interval arithmetic: from detected silences to the parts of a file that stay."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fractions import Fraction

from cutflow.timecode import FrameRate


@dataclass(frozen=True)
class Span:
    """A half-open stretch of time in seconds: `end` is the first moment that is not part of it."""

    start: Fraction
    end: Fraction

    @property
    def length(self) -> Fraction:
        return self.end - self.start


@dataclass(frozen=True)
class FrameSpan:
    """The same in whole frames."""

    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


def keep_spans(
    silences: Iterable[Span],
    duration: Fraction,
    *,
    before: Fraction,
    after: Fraction,
    min_keep: Fraction,
) -> list[Span]:
    """The parts between the silences, widened by the padding and merged where they touch.

    `min_keep` is compared with the sound itself, before the padding, so a click between two
    pauses is dropped no matter how generous the padding is.
    """
    sounds = []
    position = Fraction(0)
    for silence in sorted(silences, key=lambda span: span.start):
        start = min(max(silence.start, Fraction(0)), duration)
        if start > position:
            sounds.append(Span(position, start))
        position = max(position, min(silence.end, duration))
    if position < duration:
        sounds.append(Span(position, duration))

    kept: list[Span] = []
    for sound in sounds:
        if sound.length < min_keep:
            continue
        start = max(sound.start - before, Fraction(0))
        end = min(sound.end + after, duration)
        if kept and start <= kept[-1].end:
            kept[-1] = Span(kept[-1].start, max(kept[-1].end, end))
        else:
            kept.append(Span(start, end))
    return kept


def to_frame_spans(spans: Sequence[Span], rate: FrameRate, total_frames: int) -> list[FrameSpan]:
    """Round each cut to the nearest frame. Spans that touch afterwards become one."""
    result: list[FrameSpan] = []
    for span in spans:
        start = min(rate.to_frames(span.start), total_frames)
        end = min(rate.to_frames(span.end), total_frames)
        if result and start <= result[-1].end:
            result[-1] = FrameSpan(result[-1].start, max(result[-1].end, end))
        elif end > start:
            result.append(FrameSpan(start, end))
    return result


def to_time_spans(spans: Iterable[FrameSpan], rate: FrameRate) -> list[Span]:
    return [Span(rate.to_seconds(span.start), rate.to_seconds(span.end)) for span in spans]


def total_length(spans: Iterable[Span]) -> Fraction:
    return sum((span.length for span in spans), Fraction(0))
