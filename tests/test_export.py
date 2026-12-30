from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote

import pytest
from helpers import make_media, make_plan, span

from cutflow import cutlist
from cutflow.cli import main
from cutflow.edl import check_reel, reel_name, to_edl
from cutflow.errors import CutflowError
from cutflow.timecode import parse_timecode
from cutflow.timeline import build_timeline
from cutflow.xmeml import path_url, to_xml

TIMECODE = r"\d\d:\d\d:\d\d[:;]\d\d"

# Which children Apple's DTD for version 5 allows, reduced to the elements cutflow writes.
ALLOWED = {
    "xmeml": {"sequence"},
    "sequence": {"name", "duration", "rate", "timecode", "media"},
    "rate": {"timebase", "ntsc"},
    "timecode": {"rate", "string", "frame", "displayformat"},
    "media": {"video", "audio"},
    "video": {"format", "track", "samplecharacteristics"},
    "audio": {"format", "track", "samplecharacteristics", "channelcount"},
    "format": {"samplecharacteristics"},
    "track": {"clipitem", "outputchannelindex"},
    "clipitem": {
        *("name", "duration", "rate", "start", "end", "in", "out"),
        *("file", "sourcetrack", "link"),
    },
    "file": {"name", "pathurl", "rate", "duration", "timecode", "media"},
    "sourcetrack": {"mediatype", "trackindex"},
    "link": {"linkclipref", "mediatype", "trackindex", "clipindex", "groupindex"},
    "samplecharacteristics": {
        *("rate", "width", "height", "pixelaspectratio", "fielddominance"),
        *("depth", "samplerate"),
    },
}


def plan(**media: object):
    return make_plan(make_media(**media), span(2, 3), span("4.5", "5.2"))


def edl(timeline, reel: str = "TALK") -> list[str]:
    return to_edl(timeline, reel).splitlines()


def tree(timeline) -> ET.Element:
    return ET.fromstring(to_xml(timeline))


def numbers(clips: list[ET.Element], tag: str) -> list[int]:
    return [int(clip.findtext(tag) or -1) for clip in clips]


def test_edl_layout() -> None:
    lines = edl(build_timeline(plan(seconds=10, start_timecode="10:00:00:00"), "My talk"))
    assert lines == [
        "TITLE: My talk",
        "FCM: NON-DROP FRAME",
        "",
        "001  TALK     AA/V  C        10:00:00:00 10:00:02:00 01:00:00:00 01:00:02:00",
        "* FROM CLIP NAME: talk.mov",
        "002  TALK     AA/V  C        10:00:03:00 10:00:04:13 01:00:02:00 01:00:03:13",
        "* FROM CLIP NAME: talk.mov",
        "003  TALK     AA/V  C        10:00:05:05 10:00:10:00 01:00:03:13 01:00:08:08",
        "* FROM CLIP NAME: talk.mov",
    ]
    assert to_edl(build_timeline(plan(), "x"), "A").count("\n") == to_edl(
        build_timeline(plan(), "x"), "A"
    ).count("\r\n")


def test_edl_columns_of_the_cmx_manual() -> None:
    event = edl(build_timeline(plan(), "x"), "ABCDEFGH")[3]
    assert (event[0:3], event[5:13], event[14:18], event[20]) == ("001", "ABCDEFGH", "AA/V", "C")
    assert [event[column : column + 11] for column in (29, 41, 53, 65)] == [
        "00:00:00:00",
        "00:00:02:00",
        "01:00:00:00",
        "01:00:02:00",
    ]


@pytest.mark.parametrize(
    ("channels", "code"), [((), "V"), ((1,), "B"), ((2,), "AA/V"), ((6,), "AA/V")]
)
def test_channels(channels: tuple[int, ...], code: str) -> None:
    assert edl(build_timeline(plan(channels=channels), "x"))[3].split()[2] == code


@pytest.mark.parametrize("rate", ["23.976", "24", "25", "29.97", "30", "50", "59.94", "60"])
@pytest.mark.parametrize("drop", [False, True])
def test_hundreds_of_events_follow_each_other_without_gaps(rate: str, drop: bool) -> None:
    media = make_media(rate=rate, seconds=1300, start_timecode="09:50:00:00")
    cuts = make_plan(media, *(span(f"{i * 2}.31", f"{i * 2}.97") for i in range(640)))
    if drop and rate not in ("29.97", "59.94"):
        with pytest.raises(CutflowError, match="Drop-frame"):
            build_timeline(cuts, "x", drop=True)
        return
    timeline = build_timeline(cuts, "x", drop=drop)
    lines = edl(timeline)
    assert lines[1] == ("FCM: DROP FRAME" if drop else "FCM: NON-DROP FRAME")
    events = [re.findall(TIMECODE, line) for line in lines if re.match(r"\d{3} ", line)]
    assert len(events) == 641
    position = parse_timecode("01:00:00:00", timeline.rate, drop)
    start = parse_timecode("09:50:00:00", timeline.rate, drop)
    for event, part in zip(events, cuts.frames, strict=True):
        source_in, source_out, record_in, record_out = (
            parse_timecode(text, timeline.rate, drop) for text in event
        )
        assert (source_in - start, source_out - start) == (part.start, part.end)
        assert record_in == position
        position += part.length
        assert record_out == position


def test_drop_frame_follows_the_timecode_in_the_file() -> None:
    marked = plan(rate="29.97", start_timecode="01:00:00;00")
    assert build_timeline(marked, "x").drop
    assert not build_timeline(marked, "x", drop=False).drop
    assert not build_timeline(plan(rate="29.97"), "x").drop


def test_source_and_record_start() -> None:
    timeline = build_timeline(
        plan(start_timecode="10:00:00:00"),
        "x",
        source_start="02:00:00:00",
        record_start="00:00:00:00",
    )
    assert "02:00:00:00 02:00:02:00 00:00:00:00 00:00:02:00" in edl(timeline)[3]


def test_source_timecode_runs_past_midnight() -> None:
    timeline = build_timeline(plan(start_timecode="23:59:59:00"), "x")
    assert "23:59:59:00 00:00:01:00" in edl(timeline)[3]


def test_titles_are_cut_to_one_line_of_70_characters() -> None:
    assert (
        edl(build_timeline(plan(), "two\nlines " + "x" * 100))[0] == "TITLE: two lines " + "x" * 60
    )


@pytest.mark.parametrize(
    ("stem", "reel"),
    [
        ("A001_C002_0101", "A001_C00"),
        ("Gespräch 01", "GESPRACH"),
        ("my clip", "MY_CLIP"),
        ("bl", "CLIP_BL"),
        ("AX", "CLIP_AX"),
        ("東京", "CLIP"),
    ],
)
def test_reel_names(stem: str, reel: str) -> None:
    assert reel_name(stem) == reel
    assert check_reel(reel) == reel


@pytest.mark.parametrize("reel", ["TOOLONGNAME", "A B", "", "AX", "bl", "A,B"])
def test_unusable_reel_names_are_refused(reel: str) -> None:
    with pytest.raises(CutflowError):
        check_reel(reel)


def test_rates_that_timecode_cannot_count() -> None:
    odd = plan(rate="14.3")
    with pytest.raises(CutflowError, match="--fps"):
        build_timeline(odd, "x")
    assert build_timeline(odd, "x", fps="25").rate.name == "25"


def test_xml_header_and_allowed_elements() -> None:
    text = to_xml(build_timeline(plan(channels=(2,)), "x"))
    assert text.startswith(
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5">'
    )
    for element in ET.fromstring(text).iter():
        assert {child.tag for child in element} <= ALLOWED.get(element.tag, set()), element.tag


@pytest.mark.parametrize(
    ("rate", "timebase", "ntsc"),
    [
        ("23.976", "24", "TRUE"),
        ("25", "25", "FALSE"),
        ("29.97", "30", "TRUE"),
        ("59.94", "60", "TRUE"),
    ],
)
def test_xml_rate(rate: str, timebase: str, ntsc: str) -> None:
    root = tree(build_timeline(plan(rate=rate), "x"))
    rates = {(r.findtext("timebase"), r.findtext("ntsc")) for r in root.iter("rate")}
    assert rates == {(timebase, ntsc)}


def test_xml_and_edl_describe_the_same_cuts() -> None:
    cuts = plan(rate="29.97", seconds=10)
    timeline = build_timeline(cuts, "x")
    root = tree(timeline)
    clips = root.findall("sequence/media/video/track/clipitem")
    assert numbers(clips, "in") == [part.start for part in cuts.frames]
    assert numbers(clips, "out") == [part.end for part in cuts.frames]
    assert numbers(clips, "start") == [0, *numbers(clips, "end")[:-1]]
    assert root.findtext("sequence/duration") == str(sum(part.length for part in cuts.frames))
    assert clips[0].findtext("duration") == "300"


def test_xml_timecode_of_file_and_sequence() -> None:
    root = tree(build_timeline(plan(rate="29.97", start_timecode="00:59:58;00"), "x"))
    file, sequence = root.find(".//file/timecode"), root.find("sequence/timecode")
    assert file is not None and sequence is not None
    assert (file.findtext("string"), file.findtext("frame")) == ("00:59:58;00", "107832")
    assert (sequence.findtext("string"), sequence.findtext("frame")) == ("01:00:00;00", "107892")
    assert file.findtext("displayformat") == "DF"


def test_xml_has_one_linked_track_per_audio_channel() -> None:
    root = tree(build_timeline(plan(channels=(2,)), "x"))
    tracks = root.findall("sequence/media/audio/track")
    assert [track.findtext("clipitem/sourcetrack/trackindex") for track in tracks] == ["1", "2"]
    ids = [clip.get("id") for clip in root.iter("clipitem")]
    assert len(ids) == len(set(ids)) == 9
    second_cut = [f"{kind}-2" for kind in ("video-1", "audio-1", "audio-2")]
    for clip in root.iter("clipitem"):
        links = [link.findtext("linkclipref") for link in clip.iter("link")]
        assert clip.get("id") in links
        if clip.get("id") in second_cut:
            assert links == second_cut


def test_xml_describes_the_file_once_and_refers_to_it() -> None:
    root = tree(build_timeline(plan(), "x"))
    files = list(root.iter("file"))
    assert {file.get("id") for file in files} == {"file-1"}
    assert [len(file) > 0 for file in files].count(True) == 1
    assert len(files[0]) > 0


def test_xml_without_sound_has_no_audio_and_no_links() -> None:
    root = tree(build_timeline(plan(channels=()), "x"))
    assert root.find(".//audio") is None and root.find(".//link") is None


def test_file_url_with_spaces_umlauts_and_reserved_characters(tmp_path: Path) -> None:
    path = tmp_path / "Gespräch O'Neill & Söhne #1 100%.mov"
    url = path_url(path)
    assert url.startswith("file://localhost/")
    assert url.isascii() and " " not in url and "#" not in url
    assert unquote(url.removeprefix("file://localhost")).endswith(path.resolve().as_posix())
    root = tree(build_timeline(plan(path=path), path.stem))
    assert root.findtext(".//pathurl") == url
    assert root.findtext(".//file/name") == path.name


def write_cut_list(cuts, name: str = "cuts.json") -> Path:
    path = Path(name)
    path.write_text(cutlist.dump(cuts), encoding="utf-8")
    return path


def test_command_writes_both_files_from_a_cut_list(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    cuts = write_cut_list(plan(path=source))
    code, out, err = cli("export-edl", cuts)
    assert (code, err) == (0, "")
    assert "3 events" in out
    assert Path("cuts.edl").read_bytes().startswith(b"TITLE: talk\r\n")
    assert ET.parse("cuts.xml").getroot().tag == "xmeml"

    code, _, err = cli("export-edl", cuts)
    assert code == 2 and "--force" in err
    assert cli("export-edl", cuts, "--force")[0] == 0


def test_command_options(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    cuts = write_cut_list(plan(path=source, rate="29.97"))
    options = ["--drop-frame", "--source-start", "02:00:00;00", "--record-start", "00:00:00;00"]
    code, out, _ = cli("export-edl", cuts, "-o", "a.edl", *options, "--title", "T", "--reel", "R1")
    assert code == 0 and "drop-frame" in out
    assert not Path("a.xml").exists()
    lines = Path("a.edl").read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["TITLE: T", "FCM: DROP FRAME"]
    assert lines[3].split()[1] == "R1"
    assert "02:00:00;00 02:00:02;00 00:00:00;00 00:00:02;00" in lines[3]
    assert cli("export-edl", cuts, "-o", "b.xml")[0] == 0
    assert Path("b.xml").exists() and not Path("b.edl").exists()
    Path("edit").mkdir()
    assert cli("export-edl", cuts, "-o", "edit")[0] == 0
    assert {path.name for path in Path("edit").iterdir()} == {"cuts.edl", "cuts.xml"}


def test_command_warns_about_what_an_editor_would_get_wrong(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    many = make_media(source, seconds=3000)
    cases = {
        "variable frame rate": plan(path=source, variable_rate=True),
        "numbers events up to 999": make_plan(
            many, *(span(f"{i * 2}.3", f"{i * 2}.9") for i in range(1200))
        ),
        "2 audio tracks": plan(path=source, channels=(2, 1)),
        "isn't there": plan(path=Path("gone.mov")),
    }
    for warning, cuts in cases.items():
        code, _, err = cli("export-edl", write_cut_list(cuts), "--force")
        assert code == 1 and warning in err
    code, _, err = cli("export-edl", write_cut_list(plan(path=source)), "--fps", "30", "--force")
    assert code == 1 and "runs at 25 fps and the timeline at 30" in err


def test_numbers_typed_into_a_cut_list(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    data = json.loads(cutlist.dump(plan(path=source)))
    data["video"]["frame_rate"] = 25
    Path("cuts.json").write_text(json.dumps(data), encoding="utf-8")
    assert cli("export-edl", "cuts.json")[0] == 0
    Path("cuts.json").write_text(json.dumps(data | {"start_timecode": 36000}), encoding="utf-8")
    code, _, err = cli("export-edl", "cuts.json", "--force")
    assert code == 2 and "'36000' is not a timecode" in err


def test_a_cut_list_may_keep_everything(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    code, out, err = cli("export-edl", write_cut_list(make_plan(make_media(source))))
    assert (code, err) == (0, "") and "1 event," in out


def test_command_refuses_what_has_no_timeline(cli) -> None:
    source = Path("talk.mov")
    source.touch()
    empty = make_plan(make_media(source), span(0, 60))
    assert "nothing to put on a timeline" in cli("export-edl", write_cut_list(empty))[2]
    sound = make_plan(make_media(source, rate=None), span(2, 3))
    assert "no picture" in cli("export-edl", write_cut_list(sound))[2]


def test_dry_run_with_a_cut_list_needs_no_ffmpeg_and_writes_nothing() -> None:
    cuts = write_cut_list(plan(path=Path("talk.mov")))
    assert main(["export-edl", str(cuts), "--dry-run"]) == 0
    assert not Path("cuts.edl").exists()


def test_length_in_seconds_uses_the_exact_rate() -> None:
    timeline = build_timeline(plan(rate="29.97", seconds=10), "x")
    assert timeline.rate.to_seconds(timeline.length) == Fraction(timeline.length * 1001, 30000)
