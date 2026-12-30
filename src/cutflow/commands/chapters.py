"""`cutflow chapters`: a timestamp list for the YouTube description."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from cutflow import cutlist
from cutflow.chapters import Chapter, after_cuts, format_stamp, parse_stamp, violations
from cutflow.commands.options import positive_int
from cutflow.console import Console
from cutflow.errors import FINDINGS, OK, CutflowError
from cutflow.files import check_target, read_text, write_text
from cutflow.markers import USUAL_START, Clock, read_csv, read_edl, to_chapters
from cutflow.script import chapter_level, estimate, read_script
from cutflow.timecode import parse_rate

HELP = "turn a Markdown script or exported markers into YouTube chapters"

DEFAULT_WPM = 150


@dataclass(frozen=True)
class Result:
    chapters: list[Chapter]
    duration: Fraction | None = None
    estimated: bool = False


def _length(text: str) -> Fraction:
    second = parse_stamp(text)
    if second is None:
        raise argparse.ArgumentTypeError(f"'{text}' is not a length; write 12:34 or 1:02:03")
    return Fraction(second)


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "input", type=Path, help="Markdown script, marker CSV, or marker EDL from Resolve"
    )
    parser.add_argument(
        "-o", "--output", type=Path, metavar="OUT", help="write the list to a UTF-8 text file"
    )
    parser.add_argument(
        "--duration",
        type=_length,
        metavar="TIME",
        help="length of the video, to check the last chapter",
    )
    parser.add_argument(
        "--cuts",
        type=Path,
        metavar="CUTLIST",
        help="move the times to the file that 'cutflow silence' rendered; takes its --json output",
    )
    script = parser.add_argument_group("scripts without times")
    script.add_argument(
        "--wpm",
        type=positive_int,
        default=DEFAULT_WPM,
        help="speaking rate in words per minute for the estimate (default: %(default)s)",
    )
    script.add_argument(
        "--level",
        type=int,
        choices=range(1, 7),
        metavar="1-6",
        help="heading level that starts a chapter (default: the highest one used twice)",
    )
    markers = parser.add_argument_group("markers")
    markers.add_argument(
        "--timeline-start",
        metavar="TC",
        help=f"timecode at which the timeline starts (default: {USUAL_START} if all markers "
        "come after it, else 0)",
    )
    markers.add_argument(
        "--fps", help="frame rate; needed for 23.976 and non-drop 29.97, which run slow"
    )
    parser.add_argument("--json", action="store_true", help="print the chapters as JSON")
    parser.add_argument("--force", action="store_true", help="replace an existing output file")


def run(args: argparse.Namespace, console: Console) -> int:
    if args.output:
        for source in filter(None, (args.input, args.cuts)):
            check_target(args.output, source, force=args.force)
    text = read_text(args.input)
    if args.input.suffix.lower() in (".csv", ".tsv", ".edl"):
        result = _from_markers(args, text, console)
    else:
        result = _from_script(args, text, console)
    if args.cuts:
        result = _move(result, args.cuts)
    if args.duration is not None:
        result = Result(result.chapters, args.duration, result.estimated)

    problems = violations(result.chapters, result.duration)
    problems += [
        f"The chapter at {format_stamp(chapter.second)} has no title."
        for chapter in result.chapters
        if not chapter.title
    ]
    listing = _as_json(result, args.wpm, problems) if args.json else _as_text(result, args.wpm)
    if args.output:
        write_text(args.output, listing + "\n")
        console.note(f"wrote {args.output}")
    else:
        console.out(listing)
    for problem in problems:
        console.warn(problem)
    return FINDINGS if problems else OK


def _from_script(args: argparse.Namespace, text: str, console: Console) -> Result:
    script = read_script(text)
    if script.times:
        if script.untimed:
            console.note(f"without a time and left out: {', '.join(script.untimed)}")
        return Result(list(script.times))
    level = args.level or chapter_level(script.sections)
    if level is None:
        raise CutflowError(
            f"{args.input} has neither headings nor times; mark the chapters with '## '."
        )
    chapters = estimate(script.sections, level, args.wpm)
    if not chapters:
        raise CutflowError(f"{args.input} has no heading of level {level}.")
    if not script.words:
        raise CutflowError(f"{args.input} has headings but no text to estimate the times from.")
    return Result(chapters, Fraction(script.words * 60, args.wpm), estimated=True)


def _from_markers(args: argparse.Namespace, text: str, console: Console) -> Result:
    is_edl = args.input.suffix.lower() == ".edl"
    markers = read_edl(text) if is_edl else read_csv(text)
    if not markers:
        hint = "; export them with Timelines > Export > Timeline Markers to EDL" if is_edl else ""
        raise CutflowError(f"{args.input} contains no markers{hint}.")
    rate = parse_rate(args.fps) if args.fps else None
    chapters, assumed = to_chapters(markers, Clock(args.timeline_start, rate))
    if assumed:
        console.note(f"timeline start taken as {USUAL_START}; --timeline-start changes it")
    return Result(chapters)


def _move(result: Result, path: Path) -> Result:
    if result.estimated:
        raise CutflowError("--cuts moves times of a recording, and this script has only estimates.")
    plan = cutlist.load(path)
    return Result(after_cuts(result.chapters, plan.kept), plan.kept_length)


def _estimate_note(result: Result, wpm: int) -> str:
    assert result.duration is not None
    return (
        f"ESTIMATE at {wpm} words per minute, {format_stamp(int(result.duration))} in total. "
        "Replace the times after the edit."
    )


def _as_text(result: Result, wpm: int) -> str:
    lines = [f"{format_stamp(chapter.second)} {chapter.title}" for chapter in result.chapters]
    if result.estimated:
        lines.insert(0, _estimate_note(result, wpm))
    return "\n".join(lines)


def _as_json(result: Result, wpm: int, problems: Sequence[str]) -> str:
    data = {
        "estimated": result.estimated,
        "words_per_minute": wpm if result.estimated else None,
        "chapters": [
            {
                "second": chapter.second,
                "timestamp": format_stamp(chapter.second),
                "title": chapter.title,
            }
            for chapter in result.chapters
        ],
        "problems": list(problems),
    }
    return json.dumps(data, indent=2)
