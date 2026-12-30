from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest
from helpers import make_media, make_plan, span

from cutflow.errors import CutflowError
from cutflow.ffmpeg import graph_file_option_for
from cutflow.render import block_spans, check_suffix, keep_expression, render_args, render_graph
from cutflow.segments import FrameSpan, Span


def selected(expression: str, frames: int) -> list[int]:
    """Calculate FFmpeg's select expression in Python."""
    names = {
        "choose": lambda test, yes, no: yes if test else no,
        "lt": lambda a, b: a < b,
        "between": lambda x, low, high: low <= x <= high,
    }
    code = compile(expression.replace("if(", "choose("), "select", "eval")
    return [n for n in range(frames) if eval(code, {"__builtins__": {}}, {**names, "n": n})]


@pytest.mark.parametrize("cuts", [1, 2, 3, 7, 64, 333])
def test_the_select_expression_keeps_exactly_the_planned_frames(cuts: int) -> None:
    spans = [FrameSpan(5 + i * 9, 5 + i * 9 + 1 + i % 7) for i in range(cuts)]
    wanted = [n for part in spans for n in range(part.start, part.end)]
    assert selected(keep_expression(spans), 5 + cuts * 9 + 20) == wanted


@pytest.mark.parametrize("per_second", [Fraction(1000), Fraction(44_100, 44)])
def test_sound_neither_drifts_from_the_picture_nor_ends_early(per_second: Fraction) -> None:
    frame = Fraction(1001, 30000)
    kept = [Span(i * 50 * frame, (i * 50 + 17) * frame) for i in range(2000)]
    blocks = block_spans(kept, per_second)
    sound, picture = 0, Fraction(0)
    for part, block in zip(kept, blocks, strict=True):
        assert abs(block.start - part.start * per_second) <= Fraction(1, 2)
        assert abs(sound - picture * per_second) <= Fraction(1, 2)
        sound += block.length
        picture += part.length
    assert abs(sound - picture * per_second) <= Fraction(1, 2)


def test_the_command_line_stays_short_with_thousands_of_cuts() -> None:
    media = make_media(seconds=9000)
    plan = make_plan(media, *(span(i * 2 + 1, i * 2 + 2) for i in range(4000)))
    assert len(plan.kept) == 4001
    args = render_args(plan, "-/filter_complex", Path("graph.txt"), Path("out.mp4"))
    assert len(" ".join(args)) < 1000
    assert len(render_graph(plan)) > 32_767


def test_every_audio_track_is_kept() -> None:
    plan = make_plan(make_media(channels=(2, 1)), span(2, 3))
    graph = render_graph(plan)
    assert "[0:a:0]" in graph and "[0:a:1]" in graph
    args = render_args(plan, "-/filter_complex", Path("g"), Path("out.mkv"))
    assert args.count("-map") == 3


def test_the_graph_does_not_grow_a_filter_per_cut() -> None:
    plan = make_plan(make_media(), *(span(i, f"{i}.5") for i in range(50)))
    assert render_graph(plan).count("[") == 4  # one input and one output for picture and sound


def test_the_sound_is_cut_without_aselect() -> None:
    """In FFmpeg 8.0.1 that filter ignores its expression, and the sound kept its full length."""
    graph = render_graph(make_plan(make_media(), span(2, 3)))
    assert "aselect" not in graph
    assert "between(N/48," in graph and "atrim=start_pts=0" in graph


@pytest.mark.parametrize(
    ("libavutil", "option"),
    [
        ("libavutil      57. 28.100", "-filter_complex_script"),
        ("libavutil      58. 29.100", "-filter_complex_script"),
        ("libavutil      59.  8.100", "-/filter_complex"),
        ("libavutil      61.  1.100", "-/filter_complex"),
        ("an unknown build", "-/filter_complex"),
    ],
)
def test_the_graph_option_follows_the_ffmpeg_version(libavutil: str, option: str) -> None:
    assert graph_file_option_for(f"ffmpeg version X\n{libavutil} / {libavutil[14:]}\n") == option


def test_unsuitable_endings_are_refused() -> None:
    with pytest.raises(CutflowError, match=r"\.mp4"):
        check_suffix(make_media(), Path("out.wav"))
    with pytest.raises(CutflowError, match=r"\.wav"):
        check_suffix(make_media(rate=None), Path("out.mp4"))
    two_tracks = make_media(rate=None, channels=(1, 1))
    with pytest.raises(CutflowError, match=r"2 audio tracks and a \.wav file holds one"):
        check_suffix(two_tracks, Path("out.wav"))
    check_suffix(two_tracks, Path("out.m4a"))
