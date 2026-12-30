"""`cutflow silence`: list the cuts, hand them on as JSON, or render the shortened file."""

from __future__ import annotations

import argparse
import tempfile
from fractions import Fraction
from pathlib import Path

from cutflow import cutlist, ffmpeg
from cutflow.commands.options import (
    add_detection_options,
    add_run_options,
    count,
    detection_settings,
    level_hint,
    note_missing_picture,
    note_unreadable_audio,
)
from cutflow.console import Console, clock
from cutflow.errors import FINDINGS, OK, CutflowError
from cutflow.files import check_target, whole_file
from cutflow.probe import Media, probe
from cutflow.render import check_suffix, render_args, render_graph
from cutflow.shell import GRAPH_FILE, is_powershell, write_file_command
from cutflow.silence import CutPlan, SilenceSettings, detect, detect_args

HELP = "find pauses, list the cuts, and optionally render the file without them"


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", type=Path, help="video or audio file")
    parser.add_argument("--render", type=Path, metavar="OUT", help="write the cut file")
    add_detection_options(parser)
    parser.add_argument("--json", action="store_true", help="print the cut list as JSON")
    add_run_options(parser)


def run(args: argparse.Namespace, console: Console) -> int:
    if args.json and args.dry_run:
        raise CutflowError("--json and --dry-run exclude each other; use one of them.")
    media = probe(args.input)
    settings = detection_settings(args)
    if args.render:
        check_suffix(media, args.render)
    if args.dry_run and not args.render:
        console.out(ffmpeg.preview(detect_args(media, settings)))
        return OK
    if args.render and not args.dry_run:
        check_target(args.render, media.path, force=args.force)

    plan = detect(media, settings, console.progress("Looking for pauses", media.duration))
    note_missing_picture(plan, console)
    if args.dry_run:
        return _preview(plan, settings, args.render, console)
    if args.json:
        console.out(cutlist.dump(plan))
    else:
        _print_plan(plan, settings, console)
    if not plan.kept:
        console.warn(_nothing_left(plan, settings))
        return FINDINGS
    if not args.render:
        return OK
    if plan.kept_length == plan.duration:
        console.warn(f"There is nothing to cut, so {args.render} was not written.")
        return FINDINGS

    note_unreadable_audio(media, console)
    _render(plan, args.render, console)
    say = console.note if args.json else console.out
    say(f"wrote {args.render} ({clock(probe(args.render).duration)})")
    return OK


def _render(plan: CutPlan, target: Path, console: Console) -> None:
    progress = console.progress("Rendering", plan.kept_length)
    with tempfile.TemporaryDirectory(prefix="cutflow-") as folder, whole_file(target) as partial:
        graph = Path(folder) / GRAPH_FILE
        graph.write_text(render_graph(plan), encoding="ascii")
        option = ffmpeg.graph_file_option()
        ffmpeg.run(["-y", *render_args(plan, option, graph, partial)], progress)


def _preview(plan: CutPlan, settings: SilenceSettings, target: Path, console: Console) -> int:
    console.out("# find the pauses")
    console.out(ffmpeg.preview(detect_args(plan.media, settings)))
    if not plan.kept:
        console.warn(_nothing_left(plan, settings))
        return FINDINGS
    console.out("\n# save the filter graph, then cut")
    console.out(write_file_command(GRAPH_FILE, render_graph(plan), powershell=is_powershell()))
    option = ffmpeg.graph_file_option()
    console.out(ffmpeg.preview(render_args(plan, option, Path(GRAPH_FILE), target)))
    return OK


def _print_plan(plan: CutPlan, settings: SilenceSettings, console: Console) -> None:
    console.out(console.bold(plan.media.path.name) + "  " + _describe(plan.media, plan.duration))
    console.out(
        console.dim(
            f"pauses from {float(settings.min_silence):g} s below {settings.threshold:g} dB, "
            f"padding {_padding(settings)}"
        )
    )
    if not plan.kept:
        return
    console.out()
    width = len(str(len(plan.kept)))
    for number, span in enumerate(plan.kept, 1):
        length = f"{float(span.length):.3f}"
        console.out(f"  {number:>{width}}  {clock(span.start)} - {clock(span.end)}  {length:>8} s")
    console.out(f"\n  {console.timeline(list(plan.kept), plan.duration)}\n")
    removed = plan.duration - plan.kept_length
    if not removed:
        console.out(f"No pause to cut.{level_hint(plan)}")
        return
    share = float(removed / plan.duration)
    console.out(
        f"{clock(plan.duration)} -> {clock(plan.kept_length)}, "
        f"{float(removed):.3f} s ({share:.1%}) shorter, {count(len(plan.kept), 'part')} kept"
    )


def _describe(media: Media, duration: Fraction) -> str:
    text = clock(duration)
    if media.video:
        text += f" at {media.video.rate.name} fps"
        if media.variable_rate:
            text += " (variable; a rendered file gets this rate throughout)"
    return text


def _padding(settings: SilenceSettings) -> str:
    before, after = float(settings.before), float(settings.after)
    return f"{before:g} s" if before == after else f"{before:g} s before and {after:g} s after"


def _nothing_left(plan: CutPlan, settings: SilenceSettings) -> str:
    return (
        f"Everything in {plan.media.path} counts as a pause at {settings.threshold:g} dB."
        f"{level_hint(plan)}"
    )
