from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import DATA, make_media

from cutflow.errors import CutflowError
from cutflow.loudness import (
    Loudness,
    Target,
    apply_args,
    apply_filter,
    check_usable,
    gain,
    gain_obstacle,
    measure_filter,
    parse_loudness,
)

LOG = (DATA / "loudnorm.log").read_text(encoding="utf-8")
MEASURED = Loudness(-24.83, -20.56, 3.0, -36.06, -0.07, "dynamic")


def options(filter_text: str) -> dict[str, str]:
    return dict(re.findall(r"[=:](\w+)=([^:=]+)", filter_text))


def test_recorded_log() -> None:
    assert parse_loudness(LOG) == MEASURED


def test_the_last_measurement_counts_and_other_braces_are_ignored() -> None:
    other = '[info] {"some": "json"}\n'
    second = LOG.replace("-24.83", "-14.02")
    assert parse_loudness(LOG + other + second + other).integrated == -14.02


def test_log_without_a_measurement() -> None:
    with pytest.raises(CutflowError, match="no measurement"):
        parse_loudness("[error] something else\n")


def test_first_pass_asks_for_the_youtube_defaults() -> None:
    assert options(measure_filter(Target())) == {
        "I": "-14",
        "TP": "-1",
        "LRA": "11",
        "print_format": "json",
    }


def test_second_pass_gets_every_value_of_the_first() -> None:
    assert options(apply_filter(MEASURED, Target(-16, -1.5))) == {
        "I": "-16",
        "TP": "-1.5",
        "LRA": "11",
        "measured_I": "-24.83",
        "measured_TP": "-20.56",
        "measured_LRA": "3.00",
        "measured_thresh": "-36.06",
        "offset": "-0.07",
        "linear": "true",
        "print_format": "json",
    }


def test_a_range_of_zero_is_not_passed_on_as_not_measured() -> None:
    steady = replace(MEASURED, range=0.0)
    assert options(apply_filter(steady, Target()))["measured_LRA"] == "0.01"


def test_a_wide_range_is_kept_unless_lra_is_given() -> None:
    wide = replace(MEASURED, range=17.3)
    assert options(apply_filter(wide, Target()))["LRA"] == "18"
    assert gain_obstacle(wide, Target()) is None
    assert options(apply_filter(wide, Target(range=9)))["LRA"] == "9"
    assert "17.3 LU" in (gain_obstacle(wide, Target(range=9)) or "")


def test_the_peak_obstacle_names_a_target_that_works() -> None:
    peaky = replace(MEASURED, integrated=-30.0, true_peak=-4.0)
    reason = gain_obstacle(peaky, Target())
    assert reason and "+12.0 dBTP" in reason
    suggested = re.search(r"--target (\S+)", reason)
    assert suggested and float(suggested[1]) == -27.0
    assert gain_obstacle(peaky, Target(integrated=-27.0)) is None
    assert gain(peaky, Target(integrated=-27.0)) == 3.0


@pytest.mark.parametrize(
    ("level", "message"), [(float("-inf"), "silent or shorter"), (0.4, "accepts nothing above 0")]
)
def test_levels_that_loudnorm_cannot_use(level: float, message: str) -> None:
    with pytest.raises(CutflowError, match=message):
        check_usable(Path("a.wav"), replace(MEASURED, integrated=level))


def test_only_the_chosen_track_is_encoded_and_the_picture_is_copied() -> None:
    media = make_media(Path("in.mov"), channels=(2, 1, 6))
    args = apply_args(media, 2, MEASURED, Target(), Path("out.mov"))
    text = " ".join(args)
    assert "-c copy" in text
    assert "-filter:a:1 loudnorm=" in text
    assert "-c:a:1 aac -b:a:1 128k -ar:a:1 48000" in text
    assert [args[i + 1] for i, arg in enumerate(args) if arg == "-map"] == [
        "0:v?",
        "0:a:0",
        "0:a:1",
        "0:a:2",
        "0:s?",
    ]


def test_an_audio_file_as_output_takes_only_the_chosen_track() -> None:
    media = make_media(Path("in.mov"), channels=(2, 1))
    args = apply_args(media, 2, MEASURED, Target(), Path("out.wav"))
    assert [args[i + 1] for i, arg in enumerate(args) if arg == "-map"] == ["0:a:1"]
    assert "pcm_s16le" in args
