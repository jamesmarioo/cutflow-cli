"""Two-pass loudness normalisation with FFmpeg's `loudnorm`."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from cutflow import ffmpeg
from cutflow.console import Progress
from cutflow.encoders import VIDEO_SUFFIXES, audio_encoder, container_flags
from cutflow.errors import CutflowError
from cutflow.probe import Media

STATS = re.compile(r'\{[^{}]*"input_i"[^{}]*\}')

DEFAULT_RANGE = 11.0
MAX_RANGE = 50.0
# loudnorm takes a measured range of exactly 0 for "not measured" and ignores the first pass.
MIN_RANGE = 0.01
SAMPLE_RATE = "48000"


@dataclass(frozen=True)
class Target:
    integrated: float = -14.0
    true_peak: float = -1.0
    range: float | None = None
    """None keeps the range of the recording, which leaves a plain gain possible."""


@dataclass(frozen=True)
class Loudness:
    integrated: float
    true_peak: float
    range: float
    threshold: float
    offset: float
    mode: str
    """`linear` or `dynamic`; says something about the second pass only."""


def parse_loudness(log: str) -> Loudness:
    blocks = STATS.findall(log)
    if not blocks:
        raise CutflowError("FFmpeg's loudnorm filter printed no measurement.")
    stats = json.loads(blocks[-1])
    return Loudness(
        integrated=float(stats["input_i"]),
        true_peak=float(stats["input_tp"]),
        range=float(stats["input_lra"]),
        threshold=float(stats["input_thresh"]),
        offset=float(stats["target_offset"]),
        mode=stats["normalization_type"],
    )


def check_usable(path: Path, measured: Loudness) -> None:
    if math.isinf(measured.integrated):
        raise CutflowError(
            f"The audio of {path} is silent or shorter than 0.4 s, so it has no loudness."
        )
    if measured.integrated >= 0:
        raise CutflowError(
            f"The audio of {path} measures {measured.integrated:+.1f} LUFS and loudnorm accepts "
            "nothing above 0; lower the recording first."
        )


def range_target(measured: Loudness, target: Target) -> float:
    if target.range is not None:
        return target.range
    return min(max(DEFAULT_RANGE, math.ceil(measured.range)), MAX_RANGE)


def gain(measured: Loudness, target: Target) -> float:
    return target.integrated - measured.integrated


def gain_obstacle(measured: Loudness, target: Target) -> str | None:
    """Why loudnorm will not use a plain gain, following the test in FFmpeg's af_loudnorm.c."""
    peak = measured.true_peak + gain(measured, target)
    if peak > target.true_peak:
        loudest = target.true_peak - measured.true_peak + measured.integrated
        loudest = math.floor(10 * loudest) / 10
        return (
            f"a plain gain of {gain(measured, target):+.1f} dB would put the true peak at "
            f"{peak:+.1f} dBTP; with --target {loudest:.1f} it would fit"
        )
    if measured.range > range_target(measured, target):
        return (
            f"the loudness range of {measured.range:.1f} LU is above the "
            f"{range_target(measured, target):g} LU asked for with --lra"
        )
    return None


def measure_filter(target: Target) -> str:
    lra = target.range if target.range is not None else DEFAULT_RANGE
    return f"loudnorm=I={target.integrated:g}:TP={target.true_peak:g}:LRA={lra:g}:print_format=json"


def apply_filter(measured: Loudness, target: Target) -> str:
    return (
        f"loudnorm=I={target.integrated:g}:TP={target.true_peak:g}"
        f":LRA={range_target(measured, target):g}"
        f":measured_I={measured.integrated:.2f}:measured_TP={measured.true_peak:.2f}"
        f":measured_LRA={max(measured.range, MIN_RANGE):.2f}"
        f":measured_thresh={measured.threshold:.2f}:offset={measured.offset:.2f}"
        ":linear=true:print_format=json"
    )


def measure_args(path: Path, stream: int, target: Target) -> list[str]:
    """First pass over audio stream `stream`, counted from 0 as in `0:a:0`."""
    return [
        *("-i", ffmpeg.media_arg(path)),
        *("-map", f"0:a:{stream}"),
        *("-af", measure_filter(target)),
        *("-f", "null", "-"),
    ]


def measure(path: Path, stream: int, target: Target, progress: Progress | None = None) -> Loudness:
    return parse_loudness(ffmpeg.run(measure_args(path, stream, target), progress))


def apply_args(
    media: Media, track: int, measured: Loudness, target: Target, output: Path
) -> list[str]:
    """Second pass: only the chosen audio track is encoded, everything else is copied."""
    args = ["-i", ffmpeg.media_arg(media.path)]
    if keeps_other_streams(output):
        args += ["-map", "0:v?"]
        for audio in media.audio:
            args += ["-map", f"0:a:{audio.index}"]
        if output.suffix.lower() == media.path.suffix.lower():
            args += ["-map", "0:s?"]
        args += ["-c", "copy"]
        stream = f"a:{track - 1}"
    else:
        args += ["-map", f"0:a:{media.audio[track - 1].index}"]
        stream = "a:0"
    args += [f"-filter:{stream}", apply_filter(measured, target)]
    args += audio_encoder(output, media.audio[track - 1], stream)
    # In dynamic mode loudnorm works and hands over its result at 192 kHz.
    args += [f"-ar:{stream}", SAMPLE_RATE]
    return [*args, *container_flags(output), ffmpeg.media_arg(output)]


def keeps_other_streams(output: Path) -> bool:
    return output.suffix.lower() in VIDEO_SUFFIXES
