from __future__ import annotations

from fractions import Fraction

import pytest

from cutflow.errors import CutflowError
from cutflow.timecode import (
    STANDARD_RATES,
    format_timecode,
    is_drop_frame,
    parse_rate,
    parse_timecode,
)


@pytest.mark.parametrize(
    ("rate", "frame", "text"),
    [
        ("29.97", 0, "00:00:00;00"),
        ("29.97", 1799, "00:00:59;29"),
        ("29.97", 1800, "00:01:00;02"),
        ("29.97", 17981, "00:09:59;29"),
        ("29.97", 17982, "00:10:00;00"),
        ("29.97", 107892, "01:00:00;00"),
        ("29.97", 292372, "02:42:35;14"),  # the example in Apple's XML documentation
        ("59.94", 3599, "00:00:59;59"),
        ("59.94", 3600, "00:01:00;04"),
        ("59.94", 215784, "01:00:00;00"),
    ],
)
def test_known_drop_frame_values(rate: str, frame: int, text: str) -> None:
    assert format_timecode(frame, parse_rate(rate), drop=True) == text
    assert parse_timecode(text, parse_rate(rate), drop=True) == frame


@pytest.mark.parametrize("name", STANDARD_RATES)
def test_an_hour_of_non_drop_timecode_has_nominal_frames(name: str) -> None:
    rate = parse_rate(name)
    frames = {"23.976": 24, "29.97": 30, "59.94": 60}.get(name) or int(name)
    assert format_timecode(frames * 3600, rate) == "01:00:00:00"
    assert parse_timecode("01:00:00:00", rate) == frames * 3600
    assert format_timecode(frames * 3600 - 1, rate) == f"00:59:59:{frames - 1:02d}"


@pytest.mark.parametrize(("name", "day"), [("29.97", 2_589_408), ("59.94", 5_178_816)])
def test_drop_frame_round_trip_over_a_day(name: str, day: int) -> None:
    rate = parse_rate(name)
    previous = ""
    for frame in range(0, day, 997):
        text = format_timecode(frame, rate, drop=True)
        assert text > previous
        assert parse_timecode(text, rate, drop=True) == frame
        previous = text
    assert format_timecode(day, rate, drop=True) == "00:00:00;00"


def test_drop_frame_stays_close_to_the_clock() -> None:
    rate = parse_rate("29.97")
    frame = rate.to_frames(Fraction(3 * 3600))
    assert format_timecode(frame, rate, drop=True).startswith(("02:59:59", "03:00:00"))
    assert format_timecode(frame, rate) == "02:59:49:06"


@pytest.mark.parametrize("text", ["00:01:00;00", "00:59:00;01", "12:34:00;01"])
def test_dropped_numbers_are_refused(text: str) -> None:
    with pytest.raises(CutflowError, match="does not exist in drop-frame"):
        parse_timecode(text, parse_rate("29.97"), drop=True)


@pytest.mark.parametrize("text", ["", "1:2:3:4", "00:00:10", "00:61:00:00", "00:00:00:25", "ab:cd"])
def test_broken_timecode_is_refused(text: str) -> None:
    with pytest.raises(CutflowError, match="timecode"):
        parse_timecode(text, parse_rate("25"))


@pytest.mark.parametrize(
    ("text", "fps"),
    [
        ("25", Fraction(25)),
        ("25/1", Fraction(25)),
        ("29.97", Fraction(30000, 1001)),
        ("30000/1001", Fraction(30000, 1001)),
        ("2997/100", Fraction(30000, 1001)),
        ("23.98", Fraction(24000, 1001)),
        ("23.976", Fraction(24000, 1001)),
        ("24", Fraction(24)),
        ("59.94", Fraction(60000, 1001)),
        ("60", Fraction(60)),
        ("12.5", Fraction(25, 2)),
    ],
)
def test_rates_are_read_as_exact_fractions(text: str, fps: Fraction) -> None:
    assert parse_rate(text).fps == fps


@pytest.mark.parametrize("text", ["", "abc", "0", "-25", "1/0"])
def test_nonsense_rates_are_refused(text: str) -> None:
    with pytest.raises(CutflowError, match="not a frame rate"):
        parse_rate(text)


def test_drop_frame_notation() -> None:
    assert is_drop_frame("01:00:00;00")
    assert not is_drop_frame("01:00:00:00")
    assert not is_drop_frame("soon")
