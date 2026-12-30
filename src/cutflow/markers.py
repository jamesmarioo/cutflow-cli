"""Chapters from marker lists: CSV files and the marker EDL that DaVinci Resolve exports."""

from __future__ import annotations

import csv
import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from cutflow.chapters import Chapter, parse_stamp
from cutflow.errors import CutflowError
from cutflow.timecode import TIMECODE, FrameRate, is_drop_frame, parse_timecode

TIME_COLUMNS = ("time", "timecode", "timestamp", "start", "in", "record in", "source in")
TITLE_COLUMNS = ("title", "name", "marker name", "chapter", "marker", "label", "notes", "comment")

TC = r"\d{2}:\d{2}:\d{2}[:;.,]\d{2}"
EDL_EVENT = re.compile(rf"^\d+\s+\S+\s+\S+\s+C\s+{TC}\s+{TC}\s+({TC})\s+{TC}\s*$")
EDL_MARKER_NAME = re.compile(r"\|M:([^|]*)")
DEFAULT_NAME = re.compile(r"Marker \d+")
# Where an editor starts a timeline unless told otherwise.
USUAL_START = "01:00:00:00"
ONE_HOUR = Fraction(3600)


@dataclass(frozen=True)
class Marker:
    time: str
    title: str


@dataclass(frozen=True)
class Clock:
    """How to turn the times of a marker list into seconds from the start of the video."""

    timeline_start: str | None = None
    rate: FrameRate | None = None


def read_csv(text: str) -> list[Marker]:
    # Spreadsheets write emptied rows as separators only.
    lines = [line for line in text.splitlines() if line.strip("\t;, ")]
    if not lines:
        return []
    delimiter = max("\t;,", key=lines[0].count)
    try:
        rows = [[cell.strip() for cell in row] for row in csv.reader(lines, delimiter=delimiter)]
    except csv.Error as error:
        raise CutflowError(f"The marker list can't be read as CSV: {error}.") from None
    time_column = _find_column(rows[0], TIME_COLUMNS)
    if time_column is None:
        if len(rows) > 1 and not _looks_like_time(rows[0][0]):
            rows = rows[1:]  # column names in another language
        if not _looks_like_time(rows[0][0]):
            raise CutflowError(
                "The marker list needs a column named 'time' or 'timecode', "
                "or a time in the first column."
            )
        return [Marker(row[0], next((c for c in reversed(row[1:]) if c), "")) for row in rows]
    title_column = _find_column(rows[0], TITLE_COLUMNS)
    if title_column is None:
        raise CutflowError("The marker list needs a column named 'title' or 'name'.")
    return [
        Marker(row[time_column], row[title_column] if title_column < len(row) else "")
        for row in rows[1:]
        if time_column < len(row)
    ]


def _find_column(header: Sequence[str], names: Sequence[str]) -> int | None:
    cells = [cell.lower() for cell in header]
    return next((cells.index(name) for name in names if name in cells), None)


def _looks_like_time(cell: str) -> bool:
    if TIMECODE.fullmatch(cell):
        return True
    return parse_stamp(cell) is not None or _decimal(cell) is not None


def read_edl(text: str) -> list[Marker]:
    """Resolve writes one event per marker, and its note and name on the line after it."""
    markers: list[Marker] = []
    time = None
    for line in text.splitlines():
        event = EDL_EVENT.match(line)
        if event:
            time = event[1]
        elif time and line.strip() and not line.startswith("*"):
            markers.append(Marker(time, _marker_title(line)))
            time = None
    return markers


def _marker_title(line: str) -> str:
    note = line.partition("|")[0].strip()
    name = EDL_MARKER_NAME.search(line)
    if not name:
        return note
    title = name[1].strip()
    return note if note and DEFAULT_NAME.fullmatch(title) else title


def to_chapters(markers: Sequence[Marker], clock: Clock) -> tuple[list[Chapter], bool]:
    """The chapters, and whether a timeline start of one hour was assumed."""
    times = [_seconds(marker.time, clock.rate) for marker in markers]
    if clock.timeline_start:
        start = _seconds(clock.timeline_start, clock.rate)
        assumed = False
    else:
        in_frames = all(TIMECODE.fullmatch(marker.time) for marker in markers)
        assumed = bool(markers) and in_frames and min(times) >= ONE_HOUR
        start = _seconds(USUAL_START, clock.rate) if assumed else Fraction(0)
    if any(time < start for time in times):
        raise CutflowError(f"Some markers lie before the timeline start {clock.timeline_start}.")
    chapters = [Chapter(t - start, m.title) for t, m in zip(times, markers, strict=True)]
    return chapters, assumed


def _seconds(text: str, rate: FrameRate | None) -> Fraction:
    """Timecode without a known rate is read as clock time, which leaves out the frames."""
    text = text.strip()
    if TIMECODE.fullmatch(text):
        if rate:
            drop = rate.can_drop and is_drop_frame(text)
            return rate.to_seconds(parse_timecode(text, rate, drop))
        text = text[:-3]
    whole, _, fraction = text.partition(".")
    second = parse_stamp(whole)
    if second is not None and (not fraction or fraction.isdecimal()):
        return second + Fraction(f"0.{fraction or 0}")
    value = _decimal(text)
    if value is None:
        raise CutflowError(f"'{text}' in the marker list is not a time.")
    return value


def _decimal(text: str) -> Fraction | None:
    return Fraction(text) if re.fullmatch(r"\d+(?:\.\d+)?", text) else None
