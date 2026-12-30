"""Every command on real clips, checked with ffprobe and with filters cutflow doesn't use."""

from __future__ import annotations

import _thread
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import H264, TONE, UNEVEN
from helpers import ebur128, ffmpeg_log, ffprobe, needs_ffmpeg, streams
from test_shell import POWERSHELL, shell

from cutflow.console import clock
from cutflow.shell import is_powershell

pytestmark = needs_ffmpeg

FRAME = 1001 / 30000


def video(path: Path) -> dict:
    return streams(path, "video")[0]


def test_silence_lists_the_known_pauses(cli, clips: Path) -> None:
    code, out, err = cli("silence", clips / "talk.mov")
    assert (code, err) == (0, "")
    assert "3 parts kept" in out
    assert "drop" not in out

    code, out, _ = cli("silence", clips / "talk.mov", "--json", "--padding", "0")
    data = json.loads(out)
    assert code == 0
    assert [(s["start_frame"], s["end_frame"]) for s in data["segments"]] == [
        (0, 60),
        (90, 135),
        (156, 180),
    ]
    assert data["video"]["frame_rate"] == "30000/1001"
    assert data["start_timecode"] == "00:59:58;00"


@pytest.mark.parametrize(
    ("options", "parts"),
    [
        (["--min-silence", "0.9"], 2),
        (["--min-silence", "2"], 1),
        (["--padding", "0.4"], 2),
        (["--padding", "0.1,0.7"], 2),
        (["--min-keep", "1"], 2),
        (["--threshold", "-10"], 0),
    ],
)
def test_detection_options_change_the_cuts(
    cli, clips: Path, options: list[str], parts: int
) -> None:
    code, out, err = cli("silence", clips / "talk.mov", "--json", *options)
    assert len(json.loads(out)["segments"]) == parts
    assert code == (0 if parts else 1)
    assert ("counts as a pause" in err) == (parts == 0)


def test_rendered_video_has_the_planned_length(cli, clips: Path) -> None:
    code, out, _ = cli("silence", clips / "talk.mov", "--json", "--render", "cut.mp4")
    planned = json.loads(out)
    assert code == 0
    frames = sum(s["end_frame"] - s["start_frame"] for s in planned["segments"])
    picture, sound = video(Path("cut.mp4")), streams(Path("cut.mp4"), "audio")[0]
    assert int(picture["nb_frames"]) == frames
    assert float(picture["duration"]) == pytest.approx(planned["kept_seconds"], abs=0.001)
    assert float(sound["duration"]) == pytest.approx(planned["kept_seconds"], abs=0.025)
    assert sound["channels"] == 2


@pytest.mark.parametrize("rate", ["24000/1001", "25", "50", "60000/1001"])
def test_the_rendered_frames_are_the_planned_ones(cli, rate: str) -> None:
    """Each frame shows its own number: as many white columns as `n % 60`."""
    bars = "geq=lum='255*lt(X,mod(N,60)*2)':cb=128:cr=128"
    subprocess.run(
        [
            *("ffmpeg", "-v", "error"),
            *("-f", "lavfi", "-i", f"color=black:s=120x16:r={rate}:d=6,format=yuv420p,{bars}"),
            *("-f", "lavfi", "-i", f"aevalsrc='{TONE}':s=48000:d=6"),
            *(*H264, "-crf", "5", "-c:a", "pcm_s16le", "bars.mov"),
        ],
        check=True,
    )
    plan = json.loads(cli("silence", "bars.mov", "--json", "--render", "cut.mov")[1])
    raw = ["-f", "rawvideo", "-pix_fmt", "gray", "-"]
    pixels = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "cut.mov", *raw], capture_output=True, check=True
    ).stdout
    rows = [pixels[start : start + 120] for start in range(0, len(pixels), 120 * 16)]
    shown = [sum(value > 127 for value in row) // 2 for row in rows]
    parts = [range(s["start_frame"], s["end_frame"]) for s in plan["segments"]]
    assert len(parts) == 3
    assert shown == [number % 60 for part in parts for number in part]


@pytest.mark.parametrize("clock", ["1", "1.002"])
def test_picture_and_sound_stay_together(cli, clock: str) -> None:
    """The picture is white exactly while a tone sounds, in the cut file and in a proxy.

    A sound card that runs 0.2 % slow is 80 ms off after 40 seconds if nobody corrects it.
    """
    white = "drawbox=c=white:t=fill:enable='lt(mod(t,1),0.4)'"
    tone = f"0.3*sin(2*PI*600*t)*lt(mod(t*{clock},1),0.4)"
    subprocess.run(
        [
            *("ffmpeg", "-v", "error"),
            *("-f", "lavfi", "-i", f"color=black:s=64x64:r=30000/1001:d=40,{white}"),
            *("-f", "lavfi", "-i", f"aevalsrc='{tone}':s=48000:d=40,asetpts=PTS*{clock}"),
            *("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"),
            *("-c:a", "pcm_s16le", "blink.mkv"),
        ],
        check=True,
    )
    code, out, _ = cli(
        *("silence", "blink.mkv", "--min-silence", "0.3", "--padding", "0.1"),
        *("--json", "--render", "cut.mp4"),
    )
    assert code == 0 and len(json.loads(out)["segments"]) == 40
    assert cli("proxy", "blink.mkv", "--codec", "prores")[0] == 0

    for path in (Path("cut.mp4"), Path("Proxy/blink.mov")):
        dark = ffmpeg_log(path, "-vf", "blackdetect=d=0.05:pix_th=0.1", "-an")
        quiet = ffmpeg_log(path, "-af", "silencedetect=noise=-30dB:d=0.05", "-vn")
        black_ends = [float(value) for value in re.findall(r"black_end:(\S+)", dark)]
        silence_ends = [float(value) for value in re.findall(r"silence_end: (\S+)", quiet)]
        assert len(black_ends) >= 39
        for black, silence in zip(black_ends[:39], silence_ends[:39], strict=True):
            assert black == pytest.approx(silence, abs=FRAME + 0.01)


def test_chapters_with_old_times_are_left_out(cli, clips: Path) -> None:
    chapter = "[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=6\ntitle=All\n"
    Path("meta.txt").write_text(f";FFMETADATA1\n{chapter}", encoding="utf-8")
    source = ["-i", str(clips / "talk.mov"), "-i", "meta.txt", "-map_metadata", "1"]
    subprocess.run(["ffmpeg", "-v", "error", *source, "-c", "copy", "with.mov"], check=True)
    assert cli("silence", "with.mov", "--render", "cut.mov")[0] == 0
    assert ffprobe(Path("with.mov"), "-show_chapters")["chapters"]
    assert not ffprobe(Path("cut.mov"), "-show_chapters")["chapters"]


def test_rendering_an_audio_file(cli, clips: Path) -> None:
    code, _, _ = cli("silence", clips / "voice.wav", "--render", "cut.wav", "--padding", "0")
    assert code == 0
    assert float(streams(Path("cut.wav"), "audio")[0]["duration"]) == pytest.approx(4.3, abs=0.01)


def test_a_sound_file_without_a_stored_length_is_read_to_its_end(cli) -> None:
    """FFmpeg guesses the length from the bit rate at the start, which is higher for noise."""
    sound = "if(lt(t,5),0.3*(random(0)*2-1),0.1*sin(2*PI*440*t))*lt(mod(t,3),2)"
    source = ["-f", "lavfi", "-i", f"aevalsrc='{sound}':s=48000:d=29"]
    subprocess.run(["ffmpeg", "-v", "error", *source, "-b:a", "128k", "voice.aac"], check=True)
    assert float(ffprobe(Path("voice.aac"), "-show_format")["format"]["duration"]) < 28
    plan = json.loads(cli("silence", "voice.aac", "--json")[1])
    assert plan["duration"] == pytest.approx(29, abs=0.05)
    assert len(plan["segments"]) == 10


def test_nothing_to_cut_and_nothing_left(cli, clips: Path) -> None:
    code, out, err = cli("silence", clips / "steady.wav", "--render", "x.wav")
    assert code == 1 and "No pause to cut" in out and "nothing to cut" in err
    code, _, err = cli("silence", clips / "silent.wav", "--render", "x.wav")
    assert code == 1 and "Everything in" in err
    code, _, err = cli("silence", clips / "mute.mp4")
    assert code == 2 and "no audio track" in err
    assert not Path("x.wav").exists()


@pytest.mark.parametrize(
    ("before", "after", "length"),
    [
        pytest.param([], ["-vf", UNEVEN], 6, id="variable rate"),
        pytest.param(["-ss", "0.7"], ["-c", "copy"], 5.3, id="trimmed without encoding"),
        pytest.param([], ["-movflags", "frag_keyframe", "-g", "30"], 6, id="fragmented"),
        pytest.param([], ["-vf", "scale=321:181", "-pix_fmt", "yuv444p"], 6, id="odd size"),
    ],
)
def test_awkward_clips_keep_their_last_words(
    cli, clips: Path, before: list[str], after: list[str], length: float
) -> None:
    source = [*before, "-i", str(clips / "talk.mov")]
    subprocess.run(["ffmpeg", "-v", "error", *source, *after, "clip.mp4"], check=True)
    code, out, err = cli("silence", "clip.mp4", "--json", "--render", "cut.mp4")
    plan = json.loads(out)
    assert (code, err) == (0, f"wrote cut.mp4 ({clock(plan['kept_seconds'])})\n")
    # Without an edit list, as in a fragmented file, the picture starts two frames late.
    assert plan["duration"] == pytest.approx(length, abs=0.1)
    assert plan["segments"][-1]["end"] == pytest.approx(length, abs=0.1)
    frames = sum(s["end_frame"] - s["start_frame"] for s in plan["segments"])
    assert int(video(Path("cut.mp4"))["nb_frames"]) == frames


def test_ten_bit_footage_becomes_hevc_with_the_same_colours(cli, clips: Path) -> None:
    hdr = "setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    encoder = ["-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le"]
    source = ["-i", str(clips / "talk.mov"), "-vf", hdr]
    subprocess.run(["ffmpeg", "-v", "error", *source, *encoder, "hdr.mov"], check=True)
    for name in ("cut.mp4", "cut.m4v", "cut.mkv"):
        assert cli("silence", "hdr.mov", "--render", name)[0] == 0
        picture = video(Path(name))
        assert (picture["codec_name"], picture["pix_fmt"]) == ("hevc", "yuv420p10le")
        assert (picture["color_primaries"], picture["color_transfer"]) == ("bt2020", "arib-std-b67")
    assert video(Path("cut.m4v"))["codec_tag_string"] == "hvc1"


def test_sound_after_the_last_picture_is_mentioned(cli, clips: Path) -> None:
    inputs = ["-i", str(clips / "mute.mp4"), "-i", str(clips / "voice.wav")]
    subprocess.run(["ffmpeg", "-v", "error", *inputs, "-c:v", "copy", "long.mp4"], check=True)
    for command in (["silence"], ["export-edl"]):
        assert "the sound goes on for 4.0 s after" in cli(*command, "long.mp4")[2]


def test_export_says_why_nothing_was_cut(cli, clips: Path) -> None:
    for sound in ("steady", "silent"):
        inputs = ["-i", str(clips / "mute.mp4"), "-i", str(clips / f"{sound}.wav")]
        copies = ["-c:v", "copy", "-c:a", "pcm_s16le", f"{sound}.mov"]
        subprocess.run(["ffmpeg", "-v", "error", *inputs, *copies], check=True)
    code, out, err = cli("export-edl", "steady.mov")
    assert code == 1 and "1 event," in out
    assert "No pause was found" in err and "peaks at -20 dB" in err
    code, _, err = cli("export-edl", "silent.mov")
    assert code == 2 and "nothing to put on a timeline" in err and "peaks at -91 dB" in err


def test_a_variable_rate_is_noticed(cli, clips: Path) -> None:
    assert "variable" in cli("silence", clips / "uneven.mp4")[1]
    code, _, err = cli("export-edl", clips / "uneven.mp4", "-o", "u")
    assert code == 1 and "variable frame rate" in err


def test_normalize_reaches_the_target_with_a_plain_gain(cli, clips: Path) -> None:
    code, out, err = cli("normalize", clips / "talk.mov", "-o", "loud.mov")
    assert (code, err) == (0, "")
    assert "plain gain" in out
    loudness, peak = ebur128(Path("loud.mov"))
    assert loudness == pytest.approx(-14, abs=0.2)
    assert peak <= -1
    shown = re.search(r"after\s+(\S+) LUFS\s+(\S+) dBTP", out)
    assert shown and float(shown[1]) == pytest.approx(loudness, abs=0.11)
    assert float(shown[2]) == pytest.approx(peak, abs=0.2)
    sound = streams(Path("loud.mov"), "audio")[0]
    assert sound["sample_rate"] == "48000"
    before, after = video(clips / "talk.mov"), video(Path("loud.mov"))
    for key in ("codec_name", "nb_frames", "bit_rate", "duration"):
        assert before[key] == after[key]


def test_normalize_says_when_ffmpeg_leaves_the_plain_gain(cli, clips: Path) -> None:
    code, out, _ = cli("normalize", clips / "clicks.wav", "-o", "loud.wav")
    assert "dynamic mode" in out and "would put the true peak at" in out
    hint = re.search(r"--target (\S+) it would fit", out)
    assert hint
    code, out, _ = cli("normalize", clips / "clicks.wav", "-o", "plain.wav", "--target", hint[1])
    assert code == 0 and "plain gain" in out


def test_normalize_other_targets(cli, clips: Path) -> None:
    options = ["--target", "-23", "--true-peak", "-2"]
    assert cli("normalize", clips / "voice.wav", "-o", "ebu.wav", *options)[0] == 0
    loudness, peak = ebur128(Path("ebu.wav"))
    assert loudness == pytest.approx(-23, abs=0.2)
    assert peak <= -2


def test_normalize_explains_files_without_loudness(cli, clips: Path) -> None:
    code, _, err = cli("normalize", clips / "silent.wav")
    assert code == 2 and "silent" in err
    code, _, err = cli("normalize", clips / "mute.mp4")
    assert code == 2 and "no audio track" in err
    code, _, err = cli("normalize", clips / "talk.mov", "-o", "loud.xyz")
    assert code == 2 and "'.xyz'" in err


def test_export_from_a_video(cli, clips: Path) -> None:
    code, out, err = cli("export-edl", clips / "talk.mov", "-o", "talk")
    assert (code, err) == (0, "")
    assert "drop-frame" in out and "source from 00:59:58;00" in out
    lines = Path("talk.edl").read_text(encoding="utf-8").splitlines()
    assert "FCM: DROP FRAME" in lines
    assert lines[3].endswith("00:59:58;00 01:00:00;04 01:00:00;00 01:00:02;04")
    root = ET.parse("talk.xml").getroot()
    assert len(root.findall(".//clipitem")) == 9


@pytest.mark.parametrize("codec", ["h264", "dnxhr", "prores"])
def test_proxy_keeps_frames_channels_and_timecode(cli, codec: str) -> None:
    source = Path("talk.mov")
    subprocess.run(
        [
            *("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=1"),
            *("-f", "lavfi", "-i", "sine=r=48000:d=1", "-map", "0", "-map", "1", "-map", "1"),
            *("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"),
            *("-c:a", "pcm_s16le", "-ac:a:0", "2", "-timecode", "10:00:00:00", str(source)),
        ],
        check=True,
    )
    code, out, _ = cli("proxy", source, "--codec", codec, "--size", "180")
    assert code == 0 and "1280x720 -> 320x180" in out
    proxy = Path("Proxy/talk.mov")
    picture = video(proxy)
    assert (picture["width"], picture["height"], picture["nb_frames"]) == (320, 180, "25")
    assert picture["r_frame_rate"] == "25/1"
    assert picture["tags"]["timecode"] == "10:00:00:00"
    assert [stream["channels"] for stream in streams(proxy, "audio")] == [2, 1]


def test_proxies_of_a_folder(cli, clips: Path) -> None:
    Path("cards/day 2").mkdir(parents=True)
    shutil.copy(clips / "talk.mov", "cards/A001.mov")
    shutil.copy(clips / "phone.mov", "cards/day 2/Gespräch O'Neill.mov")
    shutil.copy(clips / "notes.mp4", "cards/broken.mp4")
    code, out, err = cli("proxy", "cards", "--recursive")
    assert code == 1
    assert "2 proxies written, 0 already there, 1 failed" in out
    assert "broken.mp4" in err and "1 audio track left out" in err
    phone = video(Path("cards/day 2/Proxy/Gespräch O'Neill.mov"))
    assert (phone["width"], phone["height"]) == (320, 180)
    assert abs(phone["side_data_list"][0]["rotation"]) == 90

    first = Path("cards/Proxy/A001.mov").stat().st_mtime_ns
    assert "0 proxies written, 2 already there, 1 failed" in cli("proxy", "cards", "--recursive")[1]
    assert Path("cards/Proxy/A001.mov").stat().st_mtime_ns == first
    assert cli("proxy", "cards/A001.mov", "--force")[0] == 0
    assert Path("cards/Proxy/A001.mov").stat().st_mtime_ns != first


def test_a_folder_that_takes_no_proxies_does_not_stop_the_batch(cli, clips: Path) -> None:
    for folder in ("card", "disk"):
        Path(folder).mkdir()
        shutil.copy(clips / "mute.mp4", Path(folder, "a.mp4"))
    Path("card/Proxy").touch()  # fails like a card whose write protection is on
    code, out, err = cli("proxy", "card", "disk")
    assert code == 1 and "1 proxy written, 0 already there, 1 failed" in out
    assert "can't be created" in err and Path("disk/Proxy/a.mov").exists()


def test_hint_for_linux(cli, clips: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("cutflow.commands.proxy.sys", SimpleNamespace(platform="linux"))
    shutil.copy(clips / "mute.mp4", "a.mp4")
    assert "--codec dnxhr" in cli("proxy", "a.mp4")[2]
    assert cli("proxy", "a.mp4", "--codec", "dnxhr", "--force")[2] == ""


def test_two_sources_never_share_a_proxy(cli, clips: Path) -> None:
    shutil.copy(clips / "mute.mp4", "A.mp4")
    shutil.copy(clips / "talk.mov", "A.mov")
    code, _, err = cli("proxy", "A.mp4", "A.mov")
    assert code == 1 and "would share the proxy A.mov" in err


def test_a_phone_clip_with_an_undecodable_track(cli, clips: Path) -> None:
    code, _, err = cli("normalize", clips / "phone.mov", "-o", "loud.mov")
    assert code == 0 and "1 audio track left out" in err
    assert len(streams(Path("loud.mov"), "audio")) == 1


def test_nothing_is_overwritten_by_accident(cli, clips: Path) -> None:
    source = Path("talk.mov")
    shutil.copy(clips / "talk.mov", source)
    original = source.read_bytes()
    Path("out.mov").write_text("precious", encoding="utf-8")
    for command in (["silence", source, "--render"], ["normalize", source, "-o"]):
        code, _, err = cli(*command, "out.mov")
        assert code == 2 and "already exists" in err
        assert Path("out.mov").read_text(encoding="utf-8") == "precious"
        code, _, err = cli(*command, source, "--force")
        assert code == 2 and "is the input file" in err
        code, _, err = cli(*command, "gone/out.mov")
        assert code == 2 and "does not exist" in err
    assert source.read_bytes() == original
    assert cli("silence", source, "--render", "out.mov", "--force")[0] == 0
    assert int(video(Path("out.mov"))["nb_frames"]) > 0


def test_an_interrupted_run_leaves_no_half_finished_file(
    cli, clips: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first progress report acts as Ctrl+C."""
    monkeypatch.setattr("cutflow.console.Progress.update", lambda *args: _thread.interrupt_main())
    shutil.copy(clips / "talk.mov", "talk.mov")
    code, _, err = cli("proxy", "talk.mov")
    assert (code, err) == (130, "stopped\n")
    assert list(Path("Proxy").iterdir()) == []


def test_a_failing_encoder_leaves_no_file_and_one_sentence(
    cli, clips: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cutflow.render.video_encoder", lambda video: ["-c:v", "no_such_encoder"])
    code, _, err = cli("silence", clips / "talk.mov", "--render", "cut.mp4")
    assert code == 2 and "no_such_encoder" in err and "Traceback" not in err
    assert list(Path().iterdir()) == []


@pytest.mark.skipif(is_powershell() and not POWERSHELL, reason="no PowerShell here")
def test_previewed_commands_can_be_pasted(cli, clips: Path, tmp_path: Path) -> None:
    source = Path("Gespräch O'Neill & Söhne.mov")
    shutil.copy(clips / "talk.mov", source)
    previews = [
        ["silence", source, "--render", "cut 1.mov"],
        ["normalize", source, "-o", "loud 1.mov"],
        ["proxy", source],
    ]
    text = ""
    for args in previews:
        code, out, _ = cli(*args, "--dry-run")
        assert code == 0
        text += out + "\n"
    assert [path.name for path in Path().iterdir()] == [source.name]

    shell(tmp_path, text, powershell=is_powershell())
    pasted = {path: path.read_bytes() for path in (Path("cut 1.mov"), Path("loud 1.mov"))}
    frames = video(Path("Proxy") / source.name)["nb_frames"]
    for args in previews:
        assert cli(*args, "--force")[0] == 0
    for path, content in pasted.items():
        assert video(path)["nb_frames"] and path.stat().st_size == pytest.approx(
            len(content), rel=0.01
        )
    assert video(Path("Proxy") / source.name)["nb_frames"] == frames


def test_dry_run_of_the_detection(cli, clips: Path) -> None:
    code, out, _ = cli("silence", clips / "talk.mov", "--dry-run")
    assert code == 0 and out.startswith("ffmpeg -hide_banner -i ") and "silencedetect" in out
    code, out, _ = cli("export-edl", clips / "talk.mov", "--dry-run", "-o", "x")
    assert code == 0 and "silencedetect" in out and "x.edl and x.xml" in out
    code, out, err = cli("silence", clips / "talk.mov", "--dry-run", "--json")
    assert code == 2 and "exclude each other" in err
    assert list(Path().iterdir()) == []
