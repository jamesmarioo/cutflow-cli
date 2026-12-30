"""YouTube chapters: the list itself, YouTube's rules for it, and moving it along with cuts.

The rules are quoted from https://support.google.com/youtube/answer/9884579, read in December
2026: the first timestamp is 00:00, there are at least three in ascending order, and a chapter
lasts at least 10 seconds.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

from cutflow.segments import Span

MIN_CHAPTERS = 3
MIN_SECONDS = 10
STAMP = re.compile(r"(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)")


@dataclass(frozen=True)
class Chapter:
    start: Fraction
    title: str

    @property
    def second(self) -> int:
        """YouTube knows whole seconds. Rounding down never skips the first word."""
        return int(self.start)


def parse_stamp(text: str) -> int | None:
    """`75:30`, `1:15:30` and `00:00` in seconds, None for anything else."""
    match = STAMP.fullmatch(text)
    if not match:
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    if match[1] and minutes > 59:
        return None
    return (hours * 60 + minutes) * 60 + seconds


def format_stamp(second: int) -> str:
    minutes, ss = divmod(second, 60)
    hours, mm = divmod(minutes, 60)
    return f"{hours}:{mm:02d}:{ss:02d}" if hours else f"{mm:02d}:{ss:02d}"


def violations(chapters: Sequence[Chapter], duration: Fraction | None = None) -> list[str]:
    """What keeps YouTube from showing these chapters, one sentence each."""
    found = []
    if len(chapters) < MIN_CHAPTERS:
        found.append(f"YouTube needs at least three chapters and this list has {len(chapters)}.")
    if chapters and chapters[0].second != 0:
        found.append(
            f"The first chapter starts at {format_stamp(chapters[0].second)}, "
            "and YouTube needs one at 00:00."
        )
    for chapter, following in pairwise(chapters):
        length = following.second - chapter.second
        if length <= 0:
            found.append(
                f"'{following.title}' at {format_stamp(following.second)} comes after "
                f"'{chapter.title}' at {format_stamp(chapter.second)}; the times have to ascend."
            )
        elif length < MIN_SECONDS:
            found.append(_too_short(chapter, length))
    if chapters and duration is not None:
        rest = int(duration) - chapters[-1].second
        if rest <= 0:
            found.append(
                f"'{chapters[-1].title}' at {format_stamp(chapters[-1].second)} lies behind the "
                f"end of the video at {format_stamp(int(duration))}."
            )
        elif rest < MIN_SECONDS:
            found.append(_too_short(chapters[-1], rest))
    return found


def _too_short(chapter: Chapter, length: int) -> str:
    return f"'{chapter.title}' lasts {length} s, and YouTube wants at least {MIN_SECONDS} s."


def after_cuts(chapters: Sequence[Chapter], kept: Sequence[Span]) -> list[Chapter]:
    """Move times from the recording to the file that is left when only `kept` stays."""
    moved = []
    for chapter in chapters:
        earlier = [span for span in kept if span.start < chapter.start]
        position = sum((min(s.end, chapter.start) - s.start for s in earlier), Fraction(0))
        moved.append(Chapter(position, chapter.title))
    return moved
