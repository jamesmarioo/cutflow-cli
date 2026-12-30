"""Frame rates and SMPTE timecode, calculated with fractions only.

29.97 is 30000/1001. Rounding it to a float is harmless for one cut and wrong after an hour,
so seconds are `Fraction` and everything on a timeline is a whole number of frames.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from cutflow.errors import CutflowError

STANDARD_RATES: dict[str, Fraction] = {
    "23.976": Fraction(24000, 1001),
    "24": Fraction(24),
    "25": Fraction(25),
    "29.97": Fraction(30000, 1001),
    "30": Fraction(30),
    "48": Fraction(48),
    "50": Fraction(50),
    "59.94": Fraction(60000, 1001),
    "60": Fraction(60),
}

# Containers store 29.97 as 2997/100 or 30000/1001, people type 23.98. The closest pair of real
# rates (23.976 and 24) is 0.1 % apart, so a fifth of that can't confuse two of them.
SNAP_TOLERANCE = Fraction(2, 10_000)

HOURS_PER_DAY = 24
TIMECODE = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})([:;.,])(\d{2})")


@dataclass(frozen=True)
class FrameRate:
    fps: Fraction

    @property
    def nominal(self) -> int:
        """The frames a second holds in timecode: 24 for 23.976, 30 for 29.97."""
        return round(self.fps)

    @property
    def ntsc(self) -> bool:
        return self.fps.denominator == 1001

    @property
    def standard(self) -> bool:
        return self.fps in STANDARD_RATES.values()

    @property
    def can_drop(self) -> bool:
        """Drop-frame numbering exists only for 29.97 and 59.94."""
        return self.ntsc and self.nominal in (30, 60)

    @property
    def name(self) -> str:
        for name, fps in STANDARD_RATES.items():
            if fps == self.fps:
                return name
        return f"{float(self.fps):.3f}".rstrip("0").rstrip(".")

    def to_frames(self, seconds: Fraction) -> int:
        """The nearest frame boundary, which is at most half a frame away."""
        return int(seconds * self.fps + Fraction(1, 2))

    def to_seconds(self, frames: int) -> Fraction:
        return frames / self.fps


def parse_rate(text: str) -> FrameRate:
    """Read `25`, `29.97` or `30000/1001`; values next to a standard rate become that rate."""
    try:
        fps = Fraction(text.strip())
    except (ValueError, ZeroDivisionError):
        raise CutflowError(f"'{text}' is not a frame rate; try 25, 29.97 or 30000/1001.") from None
    if fps <= 0:
        raise CutflowError(f"'{text}' is not a frame rate; it has to be above zero.")
    for standard in STANDARD_RATES.values():
        if abs(fps - standard) <= standard * SNAP_TOLERANCE:
            return FrameRate(standard)
    return FrameRate(fps)


def _dropped_per_minute(rate: FrameRate) -> int:
    return rate.nominal // 15


def format_timecode(frame: int, rate: FrameRate, drop: bool = False) -> str:
    """Frame count to `HH:MM:SS:FF`, or `HH:MM:SS;FF` in drop-frame. Wraps after 24 hours."""
    base = rate.nominal
    if drop:
        skipped = _dropped_per_minute(rate)
        per_minute = base * 60 - skipped
        per_ten_minutes = per_minute * 10 + skipped
        frame %= per_ten_minutes * 6 * HOURS_PER_DAY
        tens, rest = divmod(frame, per_ten_minutes)
        frame += tens * 9 * skipped
        if rest >= skipped:
            frame += (rest - skipped) // per_minute * skipped
    else:
        frame %= base * 3600 * HOURS_PER_DAY
    seconds, ff = divmod(frame, base)
    minutes, ss = divmod(seconds, 60)
    hh, mm = divmod(minutes, 60)
    return f"{hh:02d}:{mm:02d}:{ss:02d}{';' if drop else ':'}{ff:02d}"


def parse_timecode(text: str, rate: FrameRate, drop: bool = False) -> int:
    """`HH:MM:SS:FF` to a frame count from midnight."""
    match = TIMECODE.fullmatch(text.strip())
    if not match:
        raise CutflowError(f"'{text}' is not a timecode; write it as HH:MM:SS:FF.")
    hh, mm, ss, ff = (int(match[i]) for i in (1, 2, 3, 5))
    if hh >= HOURS_PER_DAY or mm > 59 or ss > 59 or ff >= rate.nominal:
        raise CutflowError(f"'{text}' is not a valid timecode at {rate.name} fps.")
    minutes = hh * 60 + mm
    frame = (minutes * 60 + ss) * rate.nominal + ff
    if drop:
        skipped = _dropped_per_minute(rate)
        if ss == 0 and mm % 10 and ff < skipped:
            raise CutflowError(f"'{text}' does not exist in drop-frame timecode.")
        frame -= skipped * (minutes - minutes // 10)
    return frame


def is_drop_frame(timecode: str) -> bool:
    """FFmpeg and most cameras mark drop-frame with a semicolon before the frames."""
    match = TIMECODE.fullmatch(timecode.strip())
    return bool(match) and match[4] == ";"
