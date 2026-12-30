"""`cutflow proxy`: small copies for smooth editing, one file or whole folders."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cutflow import ffmpeg
from cutflow.commands.options import (
    add_run_options,
    count,
    note_unreadable_audio,
    positive_int,
)
from cutflow.console import Console
from cutflow.errors import FAILED, FINDINGS, OK, CutflowError
from cutflow.files import whole_file
from cutflow.probe import Media, Video, probe
from cutflow.proxy import (
    CODECS,
    DEFAULT_CODEC,
    DEFAULT_SIZE,
    FOLDER,
    find_sources,
    proxy_args,
    proxy_path,
    proxy_size,
)
from cutflow.shell import is_powershell, make_folder_command

HELP = "make small copies for smooth editing in DaVinci Resolve"


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("inputs", type=Path, nargs="+", metavar="INPUT", help="videos or folders")
    parser.add_argument("--recursive", action="store_true", help="include subfolders")
    parser.add_argument(
        "--codec",
        choices=CODECS,
        default=DEFAULT_CODEC,
        help="h264 is small; dnxhr and prores decode faster and need several times the space "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--size",
        type=positive_int,
        default=DEFAULT_SIZE,
        metavar="PIXELS",
        help="length of the shorter side, never enlarged (default: %(default)s)",
    )
    add_run_options(parser)


def run(args: argparse.Namespace, console: Console) -> int:
    sources = list(dict.fromkeys(find_sources(args.inputs, recursive=args.recursive)))
    if not sources:
        folders = ", ".join(str(path) for path in args.inputs)
        raise CutflowError(f"There is no video in {folders}.")
    owners: dict[str, Path] = {}
    folders_shown: set[Path] = set()
    written = present = failed = 0
    for number, source in enumerate(sources, 1):
        target = proxy_path(source)
        owner = owners.setdefault(os.path.normcase(target), source)
        try:
            if owner is not source:
                raise CutflowError(
                    f"{source} and {owner.name} would share the proxy {target.name}; rename one."
                )
            if target.exists() and not args.force:
                console.out(f"{source.name}  already has a proxy")
                present += 1
                continue
            media = _probe_video(source)
            if args.dry_run:
                _preview(media, args, target, folders_shown, console)
                continue
            progress_label = f"Proxy {number} of {len(sources)}"
            _write(media, args, target, progress_label, console)
            written += 1
        except CutflowError as error:
            console.error(str(error))
            failed += 1
    if not args.dry_run and len(sources) > 1:
        console.out(
            f"\n{count(written, 'proxy', 'proxies')} written, {present} already there, "
            f"{failed} failed"
        )
    if written and args.codec == "h264" and sys.platform.startswith("linux"):
        console.note(
            "On Linux only Resolve Studio reads H.264; --codec dnxhr works in the free one."
        )
    if failed == len(sources):
        return FAILED
    return FINDINGS if failed else OK


def _probe_video(source: Path) -> Media:
    media = probe(source)
    if media.video is None:
        raise CutflowError(f"{source} has no picture to make a proxy of.")
    return media


def _write(
    media: Media, args: argparse.Namespace, target: Path, label: str, console: Console
) -> None:
    video = media.video
    assert isinstance(video, Video)
    codec = CODECS[args.codec]
    size = proxy_size(video, args.size)
    note_unreadable_audio(media, console)
    with whole_file(target) as partial:
        command = proxy_args(media, codec, size, partial)
        try:
            target.parent.mkdir(exist_ok=True)
        except OSError as error:
            raise CutflowError(f"{target.parent} can't be created: {error.strerror}.") from None
        ffmpeg.run(["-y", *command], console.progress(label, media.duration))
    console.out(
        f"{media.path.name}  {video.width}x{video.height} -> {size[0]}x{size[1]} {codec.name}, "
        f"{_megabytes(media.path)} -> {_megabytes(target)}, {FOLDER}/{target.name}"
    )


def _preview(
    media: Media, args: argparse.Namespace, target: Path, folders: set[Path], console: Console
) -> None:
    assert media.video is not None
    command = proxy_args(media, CODECS[args.codec], proxy_size(media.video, args.size), target)
    if target.parent not in folders:
        console.out(make_folder_command(str(target.parent), powershell=is_powershell()))
        folders.add(target.parent)
    console.out(ffmpeg.preview(command))


def _megabytes(path: Path) -> str:
    return f"{path.stat().st_size / 1_000_000:.1f} MB"
