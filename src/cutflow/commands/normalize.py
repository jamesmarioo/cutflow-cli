"""`cutflow normalize`: bring a file to a loudness target and report what was reached."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from cutflow import ffmpeg
from cutflow.commands.options import (
    add_run_options,
    add_track_option,
    beside,
    note_unreadable_audio,
)
from cutflow.console import Console
from cutflow.encoders import AUDIO_SUFFIXES, VIDEO_SUFFIXES
from cutflow.errors import FINDINGS, OK, CutflowError
from cutflow.files import check_target, whole_file
from cutflow.loudness import (
    MAX_RANGE,
    Loudness,
    Target,
    apply_args,
    check_usable,
    gain,
    gain_obstacle,
    keeps_other_streams,
    measure,
    measure_args,
    parse_loudness,
)
from cutflow.probe import Media, probe
from cutflow.silence import check_track

HELP = "two-pass loudness normalisation, measured again afterwards"

DEFAULTS = Target()
# EBU R 128 accepts 0.5 LU where the exact level isn't practical; peaks get rounding room only.
LOUDNESS_TOLERANCE = 0.5
PEAK_TOLERANCE = 0.05


def _between(low: float, high: float, unit: str) -> Callable[[str], float]:
    def convert(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"has to lie between {low:g} and {high:g} {unit}")
        return value

    return convert


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path, help="video or audio file")
    parser.add_argument(
        "-o", "--output", type=Path, metavar="OUT", help="default: NAME.normalized.EXT"
    )
    parser.add_argument(
        "--target",
        type=_between(-70, -5, "LUFS"),
        default=DEFAULTS.integrated,
        metavar="LUFS",
        help="integrated loudness (default: %(default)g)",
    )
    parser.add_argument(
        "--true-peak",
        type=_between(-9, 0, "dBTP"),
        default=DEFAULTS.true_peak,
        metavar="DBTP",
        help="highest true peak (default: %(default)g)",
    )
    parser.add_argument(
        "--lra",
        type=_between(1, MAX_RANGE, "LU"),
        metavar="LU",
        help="compress to this loudness range (default: keep the range of the recording)",
    )
    add_track_option(parser, "audio track to normalise")
    add_run_options(parser)


def run(args: argparse.Namespace, console: Console) -> int:
    media = probe(args.input)
    if not media.audio:
        raise CutflowError(f"{media.path} has no audio track to normalise.")
    check_track(media, args.track)
    output = args.output or beside(media.path, f".normalized{media.path.suffix}")
    _check_suffix(output)
    if not args.dry_run:
        check_target(output, media.path, force=args.force)
    target = Target(args.target, args.true_peak, args.lra)

    progress = console.progress("Measuring", media.duration)
    stream = media.audio[args.track - 1].index
    before = measure(media.path, stream, target, progress)
    check_usable(media.path, before)
    if args.dry_run:
        console.out("# pass 1: measure")
        console.out(ffmpeg.preview(measure_args(media.path, stream, target)))
        console.out("\n# pass 2: apply, with the values of pass 1")
        console.out(ffmpeg.preview(apply_args(media, args.track, before, target, output)))
        return OK

    note_unreadable_audio(media, console)
    after, mode = _apply(media, args.track, before, target, output, console)
    _print_result(media, args.track, before, after, target, console)
    if mode == "linear":
        console.out(f"plain gain of {gain(before, target):+.1f} dB, dynamics unchanged")
    else:
        reason = gain_obstacle(before, target) or "FFmpeg gave no reason"
        console.out(f"dynamic mode, the level was adjusted over time: {reason}")
    console.out(f"wrote {output}")
    return _verdict(after, target, console)


def _check_suffix(output: Path) -> None:
    allowed = VIDEO_SUFFIXES + AUDIO_SUFFIXES
    if output.suffix.lower() not in allowed:
        raise CutflowError(
            f"cutflow can't write '{output.suffix}' files; "
            f"name an output with -o that ends in one of {', '.join(allowed)}."
        )


def _apply(
    media: Media, track: int, before: Loudness, target: Target, output: Path, console: Console
) -> tuple[Loudness, str]:
    with whole_file(output) as partial:
        args = apply_args(media, track, before, target, partial)
        progress = console.progress("Normalising", media.duration)
        log = ffmpeg.run(["-y", *args], progress)
        written = track - 1 if keeps_other_streams(output) else 0
        progress = console.progress("Checking", media.duration)
        after = measure(partial, written, target, progress)
    return after, parse_loudness(log).mode


def _print_result(
    media: Media,
    track: int,
    before: Loudness,
    after: Loudness,
    target: Target,
    console: Console,
) -> None:
    label = f", audio track {track} of {len(media.audio)}" if len(media.audio) > 1 else ""
    console.out(f"{console.bold(media.path.name)}{label}\n")
    console.out(f"  {'':8}{'loudness':>12}{'true peak':>13}{'range':>9}")
    for name, value in (("before", before), ("after", after)):
        console.out(
            f"  {name:8}{value.integrated:>7.1f} LUFS{value.true_peak:>8.1f} dBTP"
            f"{value.range:>6.1f} LU"
        )
    console.out(
        f"  {'target':8}{target.integrated:>7.1f} LUFS{target.true_peak:>8.1f} dBTP or lower\n"
    )


def _verdict(after: Loudness, target: Target, console: Console) -> int:
    findings = False
    missed_by = after.integrated - target.integrated
    if abs(missed_by) > LOUDNESS_TOLERANCE:
        console.warn(f"The result is {abs(missed_by):.1f} LU away from the target.")
        findings = True
    if after.true_peak > target.true_peak + PEAK_TOLERANCE:
        console.warn(
            f"The encoder raised the true peak to {after.true_peak:.1f} dBTP; "
            f"--true-peak {target.true_peak - 1:g} leaves it more room."
        )
        findings = True
    return FINDINGS if findings else OK
