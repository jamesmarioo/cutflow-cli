"""Argument types and option groups that several commands share."""

from __future__ import annotations

import argparse
from fractions import Fraction
from pathlib import Path

from cutflow.console import Console
from cutflow.probe import Media
from cutflow.silence import CutPlan, SilenceSettings

DEFAULTS = SilenceSettings()
# Below that every wave of a low voice would contain a pause.
MIN_PAUSE = Fraction(1, 20)
# Picture and sound of a recording rarely end at exactly the same moment.
NOTICEABLE = Fraction(1, 4)


def seconds(text: str) -> Fraction:
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise argparse.ArgumentTypeError(f"'{text}' is not a number of seconds") from None
    if value < 0:
        raise argparse.ArgumentTypeError("seconds can't be negative")
    return value


def pause(text: str) -> Fraction:
    value = seconds(text)
    if value < MIN_PAUSE:
        raise argparse.ArgumentTypeError(f"a pause lasts at least {float(MIN_PAUSE):g} s")
    return value


def padding(text: str) -> tuple[Fraction, Fraction]:
    before, separator, after = text.partition(",")
    return seconds(before), seconds(after if separator else before)


def positive_int(text: str) -> int:
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number above zero")
    return int(text)


def threshold(text: str) -> float:
    try:
        value = float(text.lower().removesuffix("db"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a level in dB") from None
    if not -120 <= value < 0:
        raise argparse.ArgumentTypeError("the threshold lies between -120 and 0 dB")
    return value


def add_detection_options(parser: argparse.ArgumentParser, note: str | None = None) -> None:
    group = parser.add_argument_group("detection", note)
    group.add_argument(
        "--threshold",
        type=threshold,
        default=DEFAULTS.threshold,
        metavar="DB",
        help="everything quieter counts as a pause (default: %(default)g)",
    )
    group.add_argument(
        "--min-silence",
        type=pause,
        default=DEFAULTS.min_silence,
        metavar="SEC",
        help="shortest pause to cut (default: 0.5)",
    )
    group.add_argument(
        "--padding",
        type=padding,
        default=(DEFAULTS.before, DEFAULTS.after),
        metavar="SEC[,SEC]",
        help="time to leave around speech; two values set before and after (default: 0.15)",
    )
    group.add_argument(
        "--min-keep",
        type=seconds,
        default=DEFAULTS.min_keep,
        metavar="SEC",
        help="drop sounds shorter than this, such as clicks (default: 0.2)",
    )
    add_track_option(group, "audio track to listen to")


def add_track_option(group: argparse._ActionsContainer, purpose: str) -> None:
    group.add_argument(
        "--track",
        type=positive_int,
        default=DEFAULTS.track,
        metavar="N",
        help=f"{purpose}, counted from 1 (default: 1)",
    )


def add_run_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run", action="store_true", help="print the FFmpeg commands and write nothing"
    )
    parser.add_argument("--force", action="store_true", help="replace an existing output file")


def detection_settings(args: argparse.Namespace) -> SilenceSettings:
    before, after = args.padding
    return SilenceSettings(
        threshold=args.threshold,
        min_silence=args.min_silence,
        before=before,
        after=after,
        min_keep=args.min_keep,
        track=args.track,
    )


def note_unreadable_audio(media: Media, console: Console) -> None:
    if media.unreadable_audio:
        console.note(
            f"{media.path.name}: {count(media.unreadable_audio, 'audio track')} left out, "
            "because FFmpeg has no decoder for it"
        )


def note_missing_picture(plan: CutPlan, console: Console) -> None:
    sound_ends = max((track.end or Fraction(0) for track in plan.media.audio), default=Fraction(0))
    rest = sound_ends - plan.duration
    if rest > NOTICEABLE:
        console.note(
            f"{plan.media.path.name}: the sound goes on for {float(rest):.1f} s after the last "
            "picture; that part is left out"
        )


def level_hint(plan: CutPlan) -> str:
    """What helps to pick another threshold; empty for a saved cut list, which has no levels."""
    if plan.mean_volume is None or plan.max_volume is None:
        return ""
    return (
        f" The recording averages {plan.mean_volume:g} dB and peaks at {plan.max_volume:g} dB; "
        "the threshold belongs between its background noise and the speech."
    )


def count(number: int, noun: str, plural: str | None = None) -> str:
    return f"{number} {noun if number == 1 else plural or noun + 's'}"


def beside(source: Path, suffix: str) -> Path:
    """`talk.mp4` and `.normalized.mp4` make `talk.normalized.mp4` in the same folder."""
    return source.with_name(source.stem + suffix)
