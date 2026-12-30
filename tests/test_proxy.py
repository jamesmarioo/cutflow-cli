from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from helpers import make_media

from cutflow.errors import CutflowError
from cutflow.proxy import CODECS, find_sources, proxy_args, proxy_path, proxy_size


def option(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


@pytest.mark.parametrize(
    ("source", "short_side", "proxy"),
    [
        ((3840, 2160), 720, (1280, 720)),
        ((4096, 2160), 720, (1366, 720)),
        ((1920, 1080), 540, (960, 540)),
        ((1080, 1920), 720, (720, 1280)),
        ((1280, 720), 720, (1280, 720)),
        ((640, 360), 720, (640, 360)),
        ((641, 361), 720, (640, 360)),
        ((1919, 1079), 333, (592, 332)),
    ],
)
def test_the_size_is_even_and_never_enlarged(
    source: tuple[int, int], short_side: int, proxy: tuple[int, int]
) -> None:
    video = make_media().video
    assert video
    size = proxy_size(replace(video, width=source[0], height=source[1]), short_side)
    assert size == proxy
    assert size[0] % 2 == size[1] % 2 == 0


def test_a_proxy_lies_in_the_proxy_folder_beside_its_source() -> None:
    assert proxy_path(Path("day 1/A001.MP4")) == Path("day 1/Proxy/A001.mov")


def test_channels_and_timecode_are_carried_over() -> None:
    media = make_media(channels=(2, 1), start_timecode="01:00:00;00")
    args = proxy_args(media, CODECS["dnxhr"], (640, 360), Path("p.mov"))
    assert [args[i + 1] for i, arg in enumerate(args) if arg == "-map"] == [
        "0:v:0",
        "0:a:0",
        "0:a:1",
    ]
    assert option(args, "-timecode") == "01:00:00;00"
    assert option(args, "-c:a") == "pcm_s16le"
    assert "-timecode" not in proxy_args(make_media(), CODECS["h264"], (640, 360), Path("p.mov"))


@pytest.mark.parametrize(
    ("codec", "encoder"), [("h264", "libx264"), ("dnxhr", "dnxhd"), ("prores", "prores_ks")]
)
def test_codecs(codec: str, encoder: str) -> None:
    args = proxy_args(make_media(), CODECS[codec], (640, 360), Path("p.mov"))
    assert option(args, "-c:v") == encoder


def test_a_phone_clip_is_scaled_the_way_it_is_stored() -> None:
    media = make_media()
    assert media.video
    phone = replace(media, video=replace(media.video, width=1080, height=1920, sideways=True))
    args = proxy_args(phone, CODECS["h264"], (720, 1280), Path("p.mov"))
    assert option(args, "-vf") == "scale=1280:720"
    assert "-noautorotate" in args[: args.index("-i")]


def test_dnxhr_has_a_smallest_size() -> None:
    with pytest.raises(CutflowError, match="256x120"):
        proxy_args(make_media(), CODECS["dnxhr"], (178, 100), Path("p.mov"))
    assert proxy_args(make_media(), CODECS["h264"], (178, 100), Path("p.mov"))


def test_folders_are_searched_for_videos_only() -> None:
    names = ["b.MOV", "a.mp4", "notes.txt", "sub/c.mkv", "Proxy/a.mov", "sub/proxy/c.mov"]
    for name in names:
        path = Path("cards", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    found = [path.as_posix() for path in find_sources([Path("cards")], recursive=False)]
    assert found == ["cards/a.mp4", "cards/b.MOV"]
    found = [path.as_posix() for path in find_sources([Path("cards")], recursive=True)]
    assert found == ["cards/a.mp4", "cards/b.MOV", "cards/sub/c.mkv"]
    single = [Path("cards/notes.txt"), Path("gone.mp4")]
    assert list(find_sources(single, recursive=False)) == single


def test_a_pattern_the_shell_left_alone_is_expanded() -> None:
    folder = Path("card [1]")
    folder.mkdir()
    for name in ("a.mp4", "b.mp4", "notes.txt"):
        (folder / name).touch()
    pattern = folder / "*.mp4"
    assert list(find_sources([pattern], recursive=False)) == [folder / "a.mp4", folder / "b.mp4"]
    assert list(find_sources([Path("*.mov")], recursive=False)) == [Path("*.mov")]


def test_a_proxy_folder_given_by_name_is_searched() -> None:
    path = Path("Proxy/a.mov")
    path.parent.mkdir()
    path.touch()
    assert list(find_sources([Path("Proxy")], recursive=False)) == [path]


def test_an_empty_folder_is_an_error(cli) -> None:
    Path("empty").mkdir()
    code, out, err = cli("proxy", "empty")
    assert (code, out) == (2, "")
    assert "There is no video in empty" in err
