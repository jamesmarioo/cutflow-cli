"""Build the FFmpeg command that writes the cut file."""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path

from cutflow import ffmpeg
from cutflow.encoders import (
    AUDIO_SUFFIXES,
    SINGLE_TRACK_SUFFIXES,
    VIDEO_SUFFIXES,
    audio_encoder,
    container_flags,
    video_encoder,
)
from cutflow.errors import CutflowError
from cutflow.probe import Media, Video
from cutflow.segments import FrameSpan, Span
from cutflow.silence import CutPlan

# Sound is cut to the millisecond, a thirtieth of a frame at the usual rates or less.
AUDIO_BLOCKS_PER_SECOND = 1000


def check_suffix(media: Media, target: Path) -> None:
    allowed = VIDEO_SUFFIXES if media.video else AUDIO_SUFFIXES
    if target.suffix.lower() not in allowed:
        kind = "video" if media.video else "audio"
        raise CutflowError(f"The {kind} output has to end in one of {', '.join(allowed)}.")
    if len(media.audio) > 1 and target.suffix.lower() in SINGLE_TRACK_SUFFIXES:
        raise CutflowError(
            f"{media.path} has {len(media.audio)} audio tracks and a {target.suffix} file holds "
            "one; .m4a takes them all."
        )


def render_graph(plan: CutPlan) -> str:
    """One filter picks the kept frames and one per track the matching pieces of audio.

    A `trim` per cut and a `concat` would be the usual way. FFmpeg looks at every filter of a
    graph at every step though, so that three hours with 5400 cuts take many minutes.

    `aselect` is the obvious filter for the audio, but in FFmpeg 8.0.1 it lets everything pass. So
    each block to drop gets a time before zero, where `atrim` removes it.
    """
    chains = []
    if plan.media.video:
        fps = plan.media.video.rate.fps
        chains.append(
            f"[0:v:0]fps={fps}:start_time=0,select='{keep_expression(plan.frames)}',"
            f"setpts=N/({fps})/TB{even_size(plan.media.video)}[video]"
        )
    for track, audio in enumerate(plan.media.audio):
        size = max(audio.sample_rate // AUDIO_BLOCKS_PER_SECOND, 1)
        blocks = block_spans(plan.kept, Fraction(audio.sample_rate, size))
        chains.append(
            f"[0:a:{audio.index}]{ffmpeg.AUDIO_BY_TIMESTAMP},asetnsamples=n={size}:p=0,"
            f"asetpts='if({keep_expression(blocks, f'N/{size}')},PTS,-S)',atrim=start_pts=0,"
            f"asetpts=N/SR/TB,asetnsamples=n=1024:p=0"
            f"[audio{track}]"
        )
    return ";\n".join(chains)


def even_size(video: Video) -> str:
    """H.264 shares colour between two rows and columns, so an odd size loses its last one."""
    odd = video.width % 2 or video.height % 2
    return ",crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0" if odd else ""


def keep_expression(spans: Sequence[FrameSpan], number: str = "n") -> str:
    """A binary search over the frame number, so that thousands of cuts stay cheap."""
    if len(spans) == 1:
        return f"between({number},{spans[0].start},{spans[0].end - 1})"
    middle = len(spans) // 2
    left = keep_expression(spans[:middle], number)
    right = keep_expression(spans[middle:], number)
    return f"if(lt({number},{spans[middle].start}),{left},{right})"


def block_spans(kept: Sequence[Span], per_second: Fraction) -> list[FrameSpan]:
    """The kept parts in blocks of audio.

    A frame at 29.97 fps lasts 33.37 blocks. Each length is therefore taken from the position on
    the output timeline, which keeps the rounding of one part from adding to the next.
    """
    spans = []
    position = Fraction(0)
    for span in kept:
        first = round(position * per_second)
        position += span.length
        start = round(span.start * per_second)
        spans.append(FrameSpan(start, start + round(position * per_second) - first))
    return spans


def output_labels(plan: CutPlan) -> list[str]:
    labels = ["[video]"] if plan.media.video else []
    return labels + [f"[audio{track}]" for track in range(len(plan.media.audio))]


def render_args(plan: CutPlan, graph_option: str, graph_file: Path, target: Path) -> list[str]:
    args = ["-i", ffmpeg.media_arg(plan.media.path), graph_option, str(graph_file)]
    for label in output_labels(plan):
        args += ["-map", label]
    if plan.media.video:
        args += [*video_encoder(plan.media.video), "-r", str(plan.media.video.rate.fps)]
    args += audio_encoder(target, plan.media.audio[0])
    # Chapters stored in the source would keep their old times.
    args += ["-map_chapters", "-1"]
    return [*args, *container_flags(target), ffmpeg.media_arg(target)]
