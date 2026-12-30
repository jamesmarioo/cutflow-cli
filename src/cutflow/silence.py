"""Find the pauses in a recording and decide which parts of it stay."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from cutflow import ffmpeg
from cutflow.console import Progress
from cutflow.errors import CutflowError
from cutflow.probe import Media
from cutflow.segments import (
    FrameSpan,
    Span,
    keep_spans,
    to_frame_spans,
    to_time_spans,
    total_length,
)

SILENCE_EVENT = re.compile(r"silence_(start|end): (\S+)")
VOLUME = re.compile(r"(mean|max)_volume: (\S+) dB")
SAMPLES = re.compile(r"n_samples: (\d+)")


@dataclass(frozen=True)
class SilenceSettings:
    threshold: float = -35.0
    min_silence: Fraction = Fraction(1, 2)
    before: Fraction = Fraction(15, 100)
    after: Fraction = Fraction(15, 100)
    min_keep: Fraction = Fraction(2, 10)
    track: int = 1


@dataclass(frozen=True)
class CutPlan:
    """What stays of a file. For a video every cut lies on a frame boundary."""

    media: Media
    kept: tuple[Span, ...]
    frames: tuple[FrameSpan, ...] = ()
    silences: tuple[Span, ...] = ()
    mean_volume: float | None = None
    max_volume: float | None = None

    @property
    def duration(self) -> Fraction:
        video = self.media.video
        return video.rate.to_seconds(video.frames) if video else self.media.duration

    @property
    def kept_length(self) -> Fraction:
        return total_length(self.kept)


def detect_args(media: Media, settings: SilenceSettings) -> list[str]:
    if not media.audio:
        raise CutflowError(f"{media.path} has no audio track, so there are no pauses to find.")
    check_track(media, settings.track)
    filters = [
        ffmpeg.AUDIO_BY_TIMESTAMP,
        "volumedetect",
        # Audio that ends early is filled up, so that the rest is found as silence.
        f"apad=whole_dur={_number(media.duration)}",
        f"silencedetect=noise={settings.threshold:g}dB:d={_number(settings.min_silence)}",
    ]
    return [
        *("-i", ffmpeg.media_arg(media.path)),
        *("-map", f"0:a:{media.audio[settings.track - 1].index}"),
        *("-af", ",".join(filters)),
        *("-f", "null", "-"),
    ]


def check_track(media: Media, track: int) -> None:
    if not 1 <= track <= len(media.audio):
        raise CutflowError(
            f"{media.path} has {len(media.audio)} audio track(s); there is no track {track}."
        )


def parse_silences(log: str, duration: Fraction) -> list[Span]:
    """Read silencedetect's lines. A silence without an end lasts until the end of the file."""
    silences = []
    start: Fraction | None = None
    for kind, value in SILENCE_EVENT.findall(log):
        seconds = Fraction(value)
        if kind == "start":
            start = seconds
        elif start is not None:
            silences.append(Span(start, seconds))
            start = None
    if start is not None:
        silences.append(Span(start, duration))
    return silences


def parse_volume(log: str) -> dict[str, float]:
    return {kind: float(value) for kind, value in VOLUME.findall(log)}


def decoded_length(log: str, media: Media, track: int) -> Fraction:
    """The length of a raw AAC stream or an old MP3 is an estimate until all of it is decoded."""
    audio = media.audio[track - 1]
    samples = int(SAMPLES.findall(log)[-1])
    length = Fraction(samples, audio.channels * audio.sample_rate)
    return length if len(media.audio) == 1 else max(length, media.duration)


def plan_cuts(media: Media, silences: Sequence[Span], settings: SilenceSettings) -> CutPlan:
    kept = keep_spans(
        silences,
        media.duration,
        before=settings.before,
        after=settings.after,
        min_keep=settings.min_keep,
    )
    frames: list[FrameSpan] = []
    if media.video:
        frames = to_frame_spans(kept, media.video.rate, media.video.frames)
        kept = to_time_spans(frames, media.video.rate)
    return CutPlan(media, tuple(kept), tuple(frames), tuple(silences))


def detect(media: Media, settings: SilenceSettings, progress: Progress | None = None) -> CutPlan:
    log = ffmpeg.run(detect_args(media, settings), progress)
    if not media.video:
        media = replace(media, duration=decoded_length(log, media, settings.track))
    plan = plan_cuts(media, parse_silences(log, media.duration), settings)
    volume = parse_volume(log)
    return replace(plan, mean_volume=volume.get("mean"), max_volume=volume.get("max"))


def _number(value: Fraction) -> str:
    """A plain decimal: FFmpeg doesn't read fractions."""
    return f"{float(value):.6f}".rstrip("0").rstrip(".")
