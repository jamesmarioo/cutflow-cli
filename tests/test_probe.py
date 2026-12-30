from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from cutflow.errors import CutflowError
from cutflow.probe import parse_probe, rates_disagree, timing_is_uneven

PATH = Path("clip.mov")


def video(**changes: Any) -> dict[str, Any]:
    return {
        "codec_type": "video",
        "codec_name": "h264",
        "width": 1920,
        "height": 1080,
        "pix_fmt": "yuv420p",
        "avg_frame_rate": "25/1",
        "r_frame_rate": "25/1",
        "nb_frames": "250",
        "duration": "10.000000",
    } | changes


def audio(**changes: Any) -> dict[str, Any]:
    return {
        "codec_type": "audio",
        "codec_name": "aac",
        "channels": 2,
        "sample_rate": "48000",
    } | changes


def data(*streams: dict[str, Any], **container: Any) -> dict[str, Any]:
    return {"format": {"format_name": "mov", "duration": "10.0"} | container, "streams": streams}


def test_a_plain_video() -> None:
    media = parse_probe(PATH, data(video(), audio()))
    assert media.duration == 10
    assert media.video and media.video.frames == 250
    assert media.video.rate.name == "25"
    assert [track.channels for track in media.audio] == [2]


def test_frames_are_calculated_where_the_container_does_not_count_them() -> None:
    stream = video(nb_frames=None, duration=None, avg_frame_rate="30000/1001")
    media = parse_probe(PATH, data(stream, duration="100.1"))
    assert media.video and media.video.frames == 3000


@pytest.mark.parametrize(
    ("stream", "container", "frames"),
    [
        # A variable rate stores fewer frames, a trim without encoding keeps the hidden ones.
        ({"nb_frames": "140", "avg_frame_rate": "70/3", "duration": "6"}, {}, 180),
        ({"nb_frames": "180", "duration": "5.3"}, {}, 159),
        # The stored number settles what rounding leaves open.
        ({"nb_frames": "301", "duration": "10"}, {}, 301),
        # A transport stream whose sound starts half a second before the picture.
        ({"nb_frames": None, "start_time": "1.9", "duration": "5.5"}, {"start_time": "1.4"}, 180),
    ],
)
def test_the_stored_number_of_frames_counts_only_if_it_fits_the_length(
    stream: dict[str, Any], container: dict[str, Any], frames: int
) -> None:
    rates = {"avg_frame_rate": "30/1", "r_frame_rate": "30/1"}
    media = parse_probe(PATH, data(video(**rates | stream), **container))
    assert media.video and media.video.frames == frames


def test_the_average_rate_wins_only_if_it_is_a_real_rate() -> None:
    interlaced = parse_probe(PATH, data(video(r_frame_rate="50/1")))
    assert interlaced.video and interlaced.video.rate.name == "25"
    phone = parse_probe(PATH, data(video(avg_frame_rate="53160/1787", r_frame_rate="30/1")))
    assert phone.video and phone.video.rate.name == "30"
    odd = parse_probe(PATH, data(video(avg_frame_rate="100/7", r_frame_rate="100/7")))
    assert odd.video and not odd.video.rate.standard


def test_cover_art_is_not_a_picture() -> None:
    cover = video(disposition={"attached_pic": 1})
    media = parse_probe(PATH, data(cover, audio()))
    assert media.video is None


@pytest.mark.parametrize(
    ("angle", "size"), [(90, (1080, 1920)), (-90, (1080, 1920)), (180, (1920, 1080))]
)
def test_size_as_displayed(angle: int, size: tuple[int, int]) -> None:
    media = parse_probe(PATH, data(video(side_data_list=[{"rotation": angle}])))
    assert media.video and (media.video.width, media.video.height) == size


def test_ten_bit_and_24_bit_are_noticed() -> None:
    media = parse_probe(PATH, data(video(pix_fmt="yuv422p10le"), audio(bits_per_raw_sample="24")))
    assert media.video and media.video.bits == 10
    assert media.audio[0].bits == 24


@pytest.mark.parametrize("codec", ["apple_apac", "unknown", "none", None])
def test_undecodable_tracks_are_left_out_and_counted(codec: str | None) -> None:
    media = parse_probe(PATH, data(video(), audio(codec_name=codec), audio()))
    assert media.unreadable_audio == 1
    assert [track.index for track in media.audio] == [1]


def test_timecode_from_the_video_a_data_stream_or_the_container() -> None:
    tags = {"tags": {"timecode": "10:00:00:00"}}
    data_stream = {"codec_type": "data"} | tags
    assert parse_probe(PATH, data(video(**tags))).start_timecode == "10:00:00:00"
    assert parse_probe(PATH, data(video(), data_stream)).start_timecode == "10:00:00:00"
    assert parse_probe(PATH, data(video(), **tags)).start_timecode == "10:00:00:00"
    assert parse_probe(PATH, data(video())).start_timecode is None


@pytest.mark.parametrize("name", ["tty", "png_pipe", "image2"])
def test_text_and_pictures_are_refused(name: str) -> None:
    with pytest.raises(CutflowError, match="neither a video nor an audio file"):
        parse_probe(PATH, data(video(), format_name=name))


def test_nothing_to_work_with() -> None:
    with pytest.raises(CutflowError, match="neither video nor audio"):
        parse_probe(PATH, data())
    with pytest.raises(CutflowError, match="how long it is"):
        parse_probe(PATH, data(audio(), duration="N/A"))


def test_two_rates_that_disagree_mean_a_variable_rate() -> None:
    assert rates_disagree(Fraction(30), Fraction(163, 6), 163)
    assert not rates_disagree(Fraction(30), Fraction(30), 10_000)
    assert not rates_disagree(Fraction(50), Fraction(25), 10_000)
    assert not rates_disagree(None, Fraction(25), 100)


def test_uneven_timestamps_mean_a_variable_rate() -> None:
    even = [Fraction(n, 25) for n in range(200)]
    rounded = [Fraction(round(n * 1000 * 1001 / 30000), 1000) for n in range(200)]
    uneven = [time for n, time in enumerate(even) if n % 7]
    assert not timing_is_uneven(even, Fraction(25))
    assert not timing_is_uneven(rounded, Fraction(30000, 1001))
    assert not timing_is_uneven(list(reversed(even)), Fraction(25))
    assert timing_is_uneven(uneven, Fraction(25))
    assert not timing_is_uneven([], Fraction(25))
