"""`cutflow export-edl`: hand the cuts to an editor as CMX 3600 EDL and Final Cut Pro 7 XML."""

from __future__ import annotations

import argparse
from pathlib import Path

from cutflow import cutlist, ffmpeg
from cutflow.commands.options import (
    add_detection_options,
    add_run_options,
    beside,
    count,
    detection_settings,
    level_hint,
    note_missing_picture,
)
from cutflow.console import Console, clock
from cutflow.edl import MAX_EVENTS, check_reel, reel_name, to_edl
from cutflow.errors import FINDINGS, OK, CutflowError
from cutflow.files import check_target, write_text
from cutflow.probe import probe
from cutflow.silence import CutPlan, detect, detect_args
from cutflow.timeline import RECORD_START, Timeline, build_timeline
from cutflow.xmeml import to_xml

HELP = "write the cuts as EDL and XML timeline for DaVinci Resolve"


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "input", type=Path, help="video file, or a cut list saved from 'cutflow silence --json'"
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        metavar="OUT",
        help="NAME.edl or NAME.xml writes that one, a NAME without ending or a folder both "
        "(default: both beside the input)",
    )
    group = parser.add_argument_group("timeline")
    group.add_argument("--fps", help="frame rate, if the one in the file is wrong")
    group.add_argument(
        "--drop-frame",
        action=argparse.BooleanOptionalAction,
        help="count in drop-frame timecode (default: like the timecode in the file)",
    )
    group.add_argument(
        "--source-start",
        metavar="TC",
        help="timecode of the first source frame (default: from the file, else 00:00:00:00)",
    )
    group.add_argument(
        "--record-start",
        default=RECORD_START,
        metavar="TC",
        help="timecode at which the timeline starts (default: %(default)s)",
    )
    group.add_argument("--title", help="name of the timeline (default: the file name)")
    group.add_argument("--reel", help="reel name in the EDL (default: made from the file name)")
    add_detection_options(parser, "without effect on a cut list, which has its cuts already")
    add_run_options(parser)


def run(args: argparse.Namespace, console: Console) -> int:
    is_cut_list = args.input.suffix.lower() == ".json"
    targets = _targets(args.output, args.input)
    if args.dry_run:
        if not is_cut_list:
            media = probe(args.input)
            console.out(ffmpeg.preview(detect_args(media, detection_settings(args))))
        console.out(f"# cutflow then writes {' and '.join(str(target) for target in targets)}")
        return OK
    plan = _load_or_detect(args, console, is_cut_list)
    if not plan.kept:
        raise CutflowError(
            f"There is nothing to put on a timeline: no part of {args.input} stays."
            f"{level_hint(plan)}"
        )
    note_missing_picture(plan, console)
    timeline = build_timeline(
        plan,
        args.title or plan.media.path.stem,
        fps=args.fps,
        drop=args.drop_frame,
        source_start=args.source_start,
        record_start=args.record_start,
    )
    reel = check_reel(args.reel) if args.reel else reel_name(plan.media.path.stem)
    for target in targets:
        for source in (args.input, plan.media.path):
            check_target(target, source, force=args.force)
    for target in targets:
        text = to_edl(timeline, reel) if target.suffix.lower() == ".edl" else to_xml(timeline)
        write_text(target, text)

    _print_summary(timeline, console)
    for target in targets:
        console.out(f"wrote {target}")
    warnings = _warnings(timeline, targets)
    if not is_cut_list and plan.kept_length == plan.duration:
        warnings.insert(0, f"No pause was found, so the timeline is uncut.{level_hint(plan)}")
    for warning in warnings:
        console.warn(warning)
    return FINDINGS if warnings else OK


def _targets(output: Path | None, source: Path) -> list[Path]:
    if output is None:
        output = beside(source, "")
    elif output.is_dir():
        output = output / source.stem
    elif output.suffix.lower() in (".edl", ".xml"):
        return [output]
    return [output.with_name(f"{output.name}{suffix}") for suffix in (".edl", ".xml")]


def _load_or_detect(args: argparse.Namespace, console: Console, is_cut_list: bool) -> CutPlan:
    if is_cut_list:
        return cutlist.load(args.input)
    media = probe(args.input)
    if media.video is None:
        raise CutflowError(f"{media.path} has no picture, and a timeline needs a video.")
    progress = console.progress("Looking for pauses", media.duration)
    return detect(media, detection_settings(args), progress)


def _print_summary(timeline: Timeline, console: Console) -> None:
    rate = timeline.rate
    counting = ""
    if rate.can_drop:
        counting = " drop-frame" if timeline.drop else " non-drop-frame"
    console.out(
        f"{console.bold(timeline.name)}  {count(len(timeline.events), 'event')}, "
        f"{clock(rate.to_seconds(timeline.length))} ({timeline.length} frames) "
        f"at {rate.name} fps{counting}"
    )
    console.out(
        f"source from {timeline.source_timecode(0)}, timeline from {timeline.record_timecode(0)}"
    )


def _warnings(timeline: Timeline, targets: list[Path]) -> list[str]:
    media = timeline.media
    assert media.video is not None
    warnings = []
    if media.variable_rate:
        warnings.append(
            f"{media.path.name} has a variable frame rate, so an editor can land on other frames "
            "than the ones listed here. Convert it to a constant rate first, or let "
            "'cutflow silence --render' do the cutting."
        )
    if timeline.rate != media.video.rate and media.video.rate.standard:
        warnings.append(
            f"{media.path.name} runs at {media.video.rate.name} fps and the timeline at "
            f"{timeline.rate.name}; an editor that counts source frames will miss the cuts."
        )
    if len(timeline.events) > MAX_EVENTS and any(t.suffix.lower() == ".edl" for t in targets):
        warnings.append(
            f"CMX 3600 numbers events up to {MAX_EVENTS} and this list has "
            f"{len(timeline.events)}; use the XML, or raise --min-silence for fewer cuts."
        )
    if len(media.audio) > 1:
        warnings.append(
            f"{media.path.name} has {len(media.audio)} audio tracks and the timeline carries "
            "the first one; add the others in the editor."
        )
    if not media.path.exists():
        warnings.append(f"The cut list points to {media.path}, and that file isn't there.")
    return warnings
