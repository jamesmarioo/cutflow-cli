from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest
from helpers import DATA, make_media, make_plan, span

from cutflow import cutlist
from cutflow.errors import CutflowError
from cutflow.probe import Audio, Media
from cutflow.silence import (
    SilenceSettings,
    decoded_length,
    detect_args,
    parse_silences,
    parse_volume,
    plan_cuts,
)

LOG = (DATA / "silencedetect.log").read_text(encoding="utf-8")
# The pauses that examples/make_sample.py puts into the clip this log comes from.
PAUSES = [(0, 0.8), (5, 6.5), (9, 9.6), (13, 15.5), (19, 20)]


def test_recorded_log() -> None:
    silences = parse_silences(LOG, Fraction(20))
    assert len(silences) == len(PAUSES)
    for silence, (start, end) in zip(silences, PAUSES, strict=True):
        assert float(silence.start) == pytest.approx(start, abs=0.001)
        assert float(silence.end) == pytest.approx(end, abs=0.001)
    assert parse_volume(LOG) == {"mean": -28.3, "max": -20.6}


def test_the_length_of_a_sound_file_is_what_was_decoded() -> None:
    estimate = Media(Path("a.aac"), Fraction(16), audio=(Audio(2, 48_000),))
    assert decoded_length(LOG, estimate, 1) == 20
    two_tracks = Media(Path("a.mka"), Fraction(31), audio=(Audio(2, 48_000), Audio(2, 48_000)))
    assert decoded_length(LOG, two_tracks, 1) == 31


def test_a_silence_without_an_end_lasts_until_the_end_of_the_file() -> None:
    open_end = LOG[: LOG.rindex("silence_end")]
    assert parse_silences(open_end, Fraction(75))[-1].end == 75


def test_log_with_crlf_and_scientific_notation() -> None:
    log = "[x @ 1] silence_start: 1e-05\r\n[x @ 1] silence_end: 2.5 | silence_duration: 2.5\r\n"
    assert parse_silences(log, Fraction(9)) == [span("0.00001", "2.5")]


def test_log_without_silence() -> None:
    assert parse_silences("[info] nothing here\n", Fraction(9)) == []


def test_default_plan_for_the_recorded_log() -> None:
    plan = plan_cuts(make_media(seconds=20), parse_silences(LOG, Fraction(20)), SilenceSettings())
    assert [(part.start, part.end) for part in plan.frames] == [
        (16, 129),
        (159, 229),
        (236, 329),
        (384, 479),
    ]
    assert plan.kept_length == Fraction(371, 25)


def test_every_setting_reaches_ffmpeg() -> None:
    settings = SilenceSettings(threshold=-42.5, min_silence=Fraction(3, 4), track=2)
    args = detect_args(make_media(channels=(1, 2)), settings)
    assert "silencedetect=noise=-42.5dB:d=0.75" in " ".join(args)
    assert args[args.index("-map") + 1] == "0:a:1"


def test_tracks_are_counted_without_the_unreadable_ones() -> None:
    media = Media(Path("a.mov"), Fraction(5), None, (Audio(2, 48_000, index=1),))
    args = detect_args(media, SilenceSettings())
    assert args[args.index("-map") + 1] == "0:a:1"


def test_missing_tracks_are_explained() -> None:
    with pytest.raises(CutflowError, match="no audio track"):
        detect_args(make_media(channels=()), SilenceSettings())
    with pytest.raises(CutflowError, match="there is no track 3"):
        detect_args(make_media(channels=(1, 1)), SilenceSettings(track=3))


def test_cut_list_survives_a_round_trip(tmp_path: Path) -> None:
    media = make_media(
        tmp_path / "Gespräch 1.mov", rate="29.97", start_timecode="01:00:00;00", variable_rate=True
    )
    plan = make_plan(media, span(2, 3), span("4.5", "5.2"))
    text = cutlist.dump(plan)
    assert text.isascii()
    path = tmp_path / "cuts.json"
    path.write_text(text, encoding="utf-8")
    loaded = cutlist.load(path)
    assert loaded.frames == plan.frames
    assert loaded.kept == plan.kept
    assert loaded.media.path == media.path
    assert loaded.media.start_timecode == "01:00:00;00"
    assert loaded.media.variable_rate


def test_cut_list_from_a_powershell_redirect(tmp_path: Path) -> None:
    plan = make_plan(make_media(tmp_path / "a.mov"), span(2, 3))
    path = tmp_path / "cuts.json"
    path.write_text(cutlist.dump(plan).replace("\n", "\r\n"), encoding="utf-16", newline="")
    assert cutlist.load(path).kept == plan.kept


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"format": 2}, "format 2"),
        ({"segments": [{"start": 5, "end": 4}]}, "Segment 1"),
        ({"segments": [{"start": 0, "end": 4}, {"start": 3, "end": 6}]}, "Segment 2"),
        ({"segments": [{"start": 70, "end": 80}]}, "behind the end"),
        ({"segments": [{"start": "x", "end": 4}]}, "not a cut list"),
        ({"segments": None}, "not a cut list"),
    ],
)
def test_edited_cut_lists_are_checked(tmp_path: Path, change: dict, message: str) -> None:
    data = json.loads(cutlist.dump(make_plan(make_media(tmp_path / "a.mov"), span(2, 3))))
    path = tmp_path / "cuts.json"
    path.write_text(json.dumps(data | change), encoding="utf-8")
    with pytest.raises(CutflowError, match=message):
        cutlist.load(path)


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", '"text"', "{}", "null", pytest.param("[" * 200_000, id="nested too deeply")],
)
def test_other_json_is_not_a_cut_list(tmp_path: Path, text: str) -> None:
    path = tmp_path / "cuts.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CutflowError, match=r"cuts\.json"):
        cutlist.load(path)
