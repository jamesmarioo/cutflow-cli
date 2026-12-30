"""Chapters from a Markdown script, with the times in it or estimated from its word count."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from cutflow.chapters import Chapter, parse_stamp

FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
# A code block can be indented, use a longer fence, and without an end it runs to the last line.
NOT_SPOKEN = re.compile(
    r"<!--.*?-->|^[ \t]*(`{3,}|~{3,})[^`\n]*$.*?(?:^[ \t]*\1[`~]*[ \t]*$|\Z)",
    re.DOTALL | re.MULTILINE,
)
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
WORD = re.compile(r"\w+(?:['\u2019-]\w+)*")

TIME = r"(?:\d{1,2}:)?\d{1,3}:\d{2}"
FRACTION = r"(?:[.,]\d+)?"
TIME_RANGE = rf"[\[(]?({TIME}){FRACTION}(?:\s*[-\u2013\u2014]\s*{TIME}{FRACTION})?[\])]?"
LEADING_TIME = re.compile(rf"{TIME_RANGE}(?!\w|:\d)\s*(?:[-\u2013\u2014:|]\s*)?(.*)")
TRAILING_TIME = re.compile(rf"(.*?)\s*(?:[-\u2013\u2014:|]\s*)?(?<![\w:]){TIME_RANGE}")
LIST_LINE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?=[\[(*_]*\d)")


@dataclass(frozen=True)
class Section:
    """A heading and the number of words below it, up to the next heading of any level."""

    level: int
    title: str
    words: int


@dataclass(frozen=True)
class Script:
    sections: tuple[Section, ...]
    times: tuple[Chapter, ...]
    """Chapters with a time written next to them, empty for a plain script."""
    untimed: tuple[str, ...]
    """Headings without a time in a script that has some."""

    @property
    def words(self) -> int:
        return sum(section.words for section in self.sections)


def read_script(text: str) -> Script:
    lines = NOT_SPOKEN.sub("", FRONT_MATTER.sub("", text)).splitlines()
    sections = _split(lines)
    headings = [section.title for section in sections if section.level]
    timed = [(title, _timed(title)) for title in headings]
    times = [chapter for _, chapter in timed if chapter]
    untimed = [title for title, chapter in timed if chapter is None]
    if not times:
        rows = (_timed(_plain(LIST_LINE.sub("", line))) for line in lines if LIST_LINE.match(line))
        times, untimed = [chapter for chapter in rows if chapter], []
    return Script(tuple(sections), tuple(times), tuple(untimed) if times else ())


def _split(lines: Sequence[str]) -> list[Section]:
    sections = [Section(0, "", 0)]
    for line in lines:
        heading = HEADING.match(line)
        if heading:
            sections.append(Section(len(heading[1]), _plain(heading[2]), 0))
        else:
            last = sections[-1]
            words = last.words + _count_words(line)
            sections[-1] = Section(last.level, last.title, words)
    return sections


def _plain(text: str) -> str:
    """Remove Markdown markup and keep what a reader sees."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\\([^\w\s])|[*`]+|(?<!\w)_+|_+(?!\w)", lambda found: found[1] or "", text)
    return " ".join(text.split())


def _count_words(line: str) -> int:
    """Words that are read out. `[B-roll: harbour]` is a note to the editor and isn't."""
    return len(WORD.findall(re.sub(r"\[[^\]]*\]", "", _plain(line))))


def _timed(text: str) -> Chapter | None:
    """Find a time at the start or the end of a line: `00:15 Intro`, `Intro (00:15)`."""
    leading = LEADING_TIME.fullmatch(text)
    trailing = TRAILING_TIME.fullmatch(text)
    if leading:
        stamp, title = leading[1], leading[2]
    elif trailing:
        title, stamp = trailing[1], trailing[2]
    else:
        return None
    second = parse_stamp(stamp)
    return None if second is None else Chapter(Fraction(second), title)


def chapter_level(sections: Sequence[Section]) -> int | None:
    """The highest heading level that occurs twice, so that a lone title doesn't count."""
    levels = sorted(section.level for section in sections if section.level)
    for level in levels:
        if levels.count(level) > 1:
            return level
    return levels[0] if levels else None


def estimate(sections: Sequence[Section], level: int, words_per_minute: int) -> list[Chapter]:
    chapters = []
    words = 0
    for section in sections:
        if section.level == level:
            chapters.append(Chapter(Fraction(words * 60, words_per_minute), section.title))
        words += section.words
    return chapters
