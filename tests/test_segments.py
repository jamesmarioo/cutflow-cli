from __future__ import annotations

from fractions import Fraction
from itertools import pairwise

import pytest
from helpers import span

from cutflow.segments import FrameSpan, Span, keep_spans, to_frame_spans
from cutflow.timecode import STANDARD_RATES, parse_rate
from cutflow.timeline import lay_out

TEN = Fraction(10)


def keep(
    *silences: Span, before: str = "0", after: str = "0", min_keep: str = "0"
) -> list[tuple[float, float]]:
    kept = keep_spans(
        silences,
        TEN,
        before=Fraction(before),
        after=Fraction(after),
        min_keep=Fraction(min_keep),
    )
    return [(float(part.start), float(part.end)) for part in kept]


def test_no_silence_keeps_everything() -> None:
    assert keep() == [(0, 10)]


def test_only_silence_keeps_nothing() -> None:
    assert keep(span(0, 10)) == []


def test_silence_at_both_ends_and_in_the_middle() -> None:
    assert keep(span(0, 1), span(4, 6), span(9, 10)) == [(1, 4), (6, 9)]


def test_padding_goes_to_the_right_sides() -> None:
    assert keep(span(4, 6), before="0.5", after="0.25") == [(0, 4.25), (5.5, 10)]


def test_padding_larger_than_the_pause_merges_the_parts() -> None:
    assert keep(span(4, 4.5), span(7, 9), before="0.3", after="0.3") == [(0, 7.3), (8.7, 10)]


def test_padding_that_exactly_fills_the_pause_merges_too() -> None:
    assert keep(span(4, 5), before="0.5", after="0.5") == [(0, 10)]


def test_padding_stops_at_the_ends_of_the_file() -> None:
    assert keep(span(0, 1), span(9, 10), before="3", after="3") == [(0, 10)]


def test_a_click_between_two_pauses_is_dropped_whatever_the_padding() -> None:
    click = (span(2, 4), span(4.1, 6))
    assert keep(*click, before="0.5", after="0.5", min_keep="0.2") == [(0, 2.5), (5.5, 10)]
    assert keep(*click, before="0.5", after="0.5", min_keep="0.05") == [
        (0, 2.5),
        (3.5, 4.6),
        (5.5, 10),
    ]


def test_silences_beyond_the_file_and_out_of_order() -> None:
    assert keep(span(8, 12), span(-1, 2), span(1, 3)) == [(3, 8)]


def test_frame_spans_touching_after_rounding_become_one() -> None:
    spans = [span(0, 1), span("1.01", 2), span(3, 4)]
    assert to_frame_spans(spans, parse_rate("25"), 100) == [FrameSpan(0, 50), FrameSpan(75, 100)]


def test_a_part_shorter_than_half_a_frame_disappears() -> None:
    assert to_frame_spans([span("1.001", "1.002")], parse_rate("25"), 100) == []


def test_frame_spans_end_with_the_file() -> None:
    assert to_frame_spans([span(1, 9)], parse_rate("25"), 100) == [FrameSpan(25, 100)]


@pytest.mark.parametrize("name", STANDARD_RATES)
def test_thousands_of_cuts_neither_overlap_nor_drift(name: str) -> None:
    rate = parse_rate(name)
    step = Fraction(7341, 10_000)
    spans = [Span(i * step, i * step + step / 2) for i in range(5000)]
    frames = to_frame_spans(spans, rate, rate.to_frames(5000 * step))
    assert len(frames) == 5000
    for exact, rounded in zip(spans, frames, strict=True):
        assert abs(rate.to_seconds(rounded.start) - exact.start) <= 1 / rate.fps / 2
        assert abs(rate.to_seconds(rounded.end) - exact.end) <= 1 / rate.fps / 2

    events = lay_out(frames)
    assert events[0].record.start == 0
    for event, following in pairwise(events):
        assert event.record.end == following.record.start
        assert event.record.length == event.source.length
    assert events[-1].record.end == sum(part.length for part in frames)
