"""Small copies of camera files that an editor can decode and jump around in quickly."""

from __future__ import annotations

import glob
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from cutflow import ffmpeg
from cutflow.encoders import audio_encoder, container_flags
from cutflow.errors import CutflowError
from cutflow.probe import Media, Video

# The Resolve manual's name for the subfolder in which its own Proxy Generator puts proxies.
FOLDER = "Proxy"
SUFFIX = ".mov"
DEFAULT_SIZE = 720

SOURCES = (
    *(".mp4", ".mov", ".m4v", ".mkv", ".mxf", ".mts", ".m2ts", ".ts"),
    *(".avi", ".webm", ".mpg", ".mpeg", ".wmv", ".3gp"),
)


@dataclass(frozen=True)
class Codec:
    name: str
    options: tuple[str, ...]
    pcm: bool = True
    smallest: tuple[int, int] = (2, 2)


CODECS = {
    # A keyframe every 12 frames: an editor decodes at most that many to show any one of them.
    "h264": Codec(
        "H.264",
        ("-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-g", "12", "-pix_fmt", "yuv420p"),
        pcm=False,
    ),
    "dnxhr": Codec(
        "DNxHR LB",
        ("-c:v", "dnxhd", "-profile:v", "dnxhr_lb", "-pix_fmt", "yuv422p"),
        smallest=(256, 120),
    ),
    "prores": Codec(
        "ProRes Proxy", ("-c:v", "prores_ks", "-profile:v", "proxy", "-pix_fmt", "yuv422p10le")
    ),
}
DEFAULT_CODEC = "h264"


def proxy_path(source: Path) -> Path:
    return source.parent / FOLDER / f"{source.stem}{SUFFIX}"


def proxy_size(video: Video, short_side: int) -> tuple[int, int]:
    """Scale the shorter side down to `short_side`, never up, with even width and height."""
    scale = min(short_side / min(video.width, video.height), 1)
    return _even(video.width * scale), _even(video.height * scale)


def _even(length: float) -> int:
    return max(round(length / 2) * 2, 2)


def proxy_args(media: Media, codec: Codec, size: tuple[int, int], target: Path) -> list[str]:
    """Same frames, audio channels and timecode as the source, so that an editor can swap them.

    A phone clip stays lying down and keeps its rotation mark, exactly like the original.
    """
    width, height = size
    if media.video and media.video.sideways:
        width, height = height, width
    if width < codec.smallest[0] or height < codec.smallest[1]:
        raise CutflowError(
            f"{media.path} would become {width}x{height}, and {codec.name} starts at "
            f"{codec.smallest[0]}x{codec.smallest[1]}; use another --codec or a larger --size."
        )
    args = ["-noautorotate", "-i", ffmpeg.media_arg(media.path), "-map", "0:v:0"]
    for audio in media.audio:
        args += ["-map", f"0:a:{audio.index}"]
    args += ["-vf", f"scale={width}:{height}", *codec.options]
    if media.audio:
        args += _audio_options(media, codec, target)
    if media.start_timecode:
        args += ["-timecode", media.start_timecode]
    return [*args, *container_flags(target), ffmpeg.media_arg(target)]


def _audio_options(media: Media, codec: Codec, target: Path) -> list[str]:
    options = ["-af", ffmpeg.AUDIO_BY_TIMESTAMP]
    if codec.pcm:
        deep = any(audio.bits > 16 for audio in media.audio)
        return [*options, "-c:a", "pcm_s24le" if deep else "pcm_s16le"]
    return options + audio_encoder(target, media.audio[0])


def find_sources(inputs: Iterable[Path], *, recursive: bool) -> Iterator[Path]:
    """Files as given, and every video in the given folders except the proxies in them."""
    for path in (match for given in inputs for match in _expand(given)):
        if not path.is_dir():
            yield path
            continue
        for file in sorted(path.rglob("*") if recursive else path.iterdir()):
            inside = file.relative_to(path).parts[:-1]
            if any(part.lower() == FOLDER.lower() for part in inside):
                continue
            if file.suffix.lower() in SOURCES and file.is_file():
                yield file


def _expand(path: Path) -> list[Path]:
    """The shells of Windows hand over a pattern like `*.mp4` as it is."""
    if path.exists() or not set(str(path)) & set("*?"):
        return [path]
    matches = glob.glob(str(path).replace("[", "[[]"))
    return [Path(match) for match in sorted(matches)] or [path]
