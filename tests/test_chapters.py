from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest
from helpers import EXAMPLES, make_media, make_plan, span

from cutflow import cutlist
from cutflow.chapters import Chapter, after_cuts, format_stamp, parse_stamp, violations
from cutflow.errors import CutflowError
from cutflow.markers import Clock, read_csv, read_edl, to_chapters
from cutflow.script import chapter_level, estimate, read_script
from cutflow.timecode import parse_rate


def chapters(*rows: tuple[int, str]) -> list[Chapter]:
    return [Chapter(Fraction(second), title) for second, title in rows]


GOOD = chapters((0, "Intro"), (60, "Middle"), (120, "End"))


def write(name: str, text: str) -> Path:
    path = Path(name)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_rules_accept_a_good_list() -> None:
    assert violations(GOOD) == []
    assert violations(GOOD, Fraction(130)) == []


@pytest.mark.parametrize(
    ("rows", "duration", "message"),
    [
        (GOOD[:2], None, "at least three chapters and this list has 2"),
        ([], None, "this list has 0"),
        (chapters((5, "A"), (20, "B"), (40, "C")), None, "first chapter starts at 00:05"),
        (chapters((0, "A"), (40, "B"), (20, "C")), None, "'C' at 00:20 comes after 'B' at 00:40"),
        (chapters((0, "A"), (40, "B"), (40, "C")), None, "have to ascend"),
        (chapters((0, "A"), (9, "B"), (40, "C")), None, "'A' lasts 9 s"),
        (GOOD, Fraction(129), "'End' lasts 9 s"),
        (GOOD, Fraction(100), "behind the end of the video at 01:40"),
    ],
)
def test_every_rule_explains_itself(
    rows: list[Chapter], duration: Fraction | None, message: str
) -> None:
    found = violations(rows, duration)
    assert len(found) == 1
    assert message in found[0]


def test_ten_seconds_are_enough() -> None:
    assert violations(chapters((0, "A"), (10, "B"), (20, "C")), Fraction(30)) == []


@pytest.mark.parametrize(
    ("second", "text"),
    [(0, "00:00"), (75, "01:15"), (3599, "59:59"), (3600, "1:00:00"), (37230, "10:20:30")],
)
def test_stamps(second: int, text: str) -> None:
    assert format_stamp(second) == text
    assert parse_stamp(text) == second


@pytest.mark.parametrize("text", ["", "5", "1:60", "1:75:00", "a:bc", "1:2", "-1:00"])
def test_what_is_not_a_stamp(text: str) -> None:
    assert parse_stamp(text) is None


@pytest.mark.parametrize(
    "heading",
    [
        "## 01:15 Setup",
        "## [01:15] Setup",
        "## (1:15) Setup",
        "## 01:15 - Setup",
        "## 01:15 – 02:30 Setup",
        "## [01:15-02:30] Setup",
        "## 01:15 | Setup ##",
        "## **01:15** Setup",
        "## [01:15](https://youtu.be/x?t=75) Setup",
        "## Setup (01:15)",
        "## Setup [01:15 - 02:30]",
        "## Setup – 1:15",
        "### 0:01:15: Setup",
        "## 01:15.500 Setup",
        "## [01:15.0 - 02:30,5] Setup",
        "## Setup (01:15.5)",
    ],
)
def test_ways_to_write_a_time_next_to_a_heading(heading: str) -> None:
    script = read_script(f"# Title\n\n{heading}\ntext\n")
    assert [(chapter.second, chapter.title) for chapter in script.times] == [(75, "Setup")]
    assert script.untimed == ("Title",)


@pytest.mark.parametrize(
    "heading", ["## Aspect ratio 16:9", "## At 10:30 in Vienna", "## 12:345 votes", "## v1:02x"]
)
def test_other_colons_are_no_times(heading: str) -> None:
    assert read_script(heading).times == ()


def test_lines_with_times_count_where_no_heading_has_one() -> None:
    lines = [
        "My video",
        "",
        "0:00 Intro",
        "- 1:10 Gear",
        "* (02:30) Test",
        "3. 1:02:03 End",
        "42 cats",
    ]
    times = read_script("\n".join(lines)).times
    assert [(c.second, c.title) for c in times] == [
        (0, "Intro"),
        (70, "Gear"),
        (150, "Test"),
        (3723, "End"),
    ]


def test_a_script_with_windows_line_ends(cli) -> None:
    Path("a.md").write_bytes(b"\xef\xbb\xbf## 0:00 A\r\n\r\n## 1:00 B\r\n## 2:00 C\r\n")
    assert cli("chapters", "a.md")[:2] == (0, "00:00 A\n01:00 B\n02:00 C\n")


def test_times_in_the_text_are_ignored_where_headings_have_them() -> None:
    script = read_script("## 0:00 Intro\n0:05 show the logo\n## 1:00 End\n")
    assert [chapter.title for chapter in script.times] == ["Intro", "End"]


SCRIPT = """---
title: ignored words here
---
# The title

## One

one two three four five [B-roll: these words are not spoken] six

<!-- a comment
over two lines -->

### Part of one

seven eight nine **ten**

```
code is not read out
```

## Two

[A link](https://example.com/with/words) and ![a picture](x.png) don't count as more

## Three

end
"""


def test_the_estimate_counts_spoken_words_only() -> None:
    script = read_script(SCRIPT)
    assert [(s.level, s.title, s.words) for s in script.sections if s.level] == [
        (1, "The title", 0),
        (2, "One", 6),
        (3, "Part of one", 4),
        (2, "Two", 7),
        (2, "Three", 1),
    ]
    assert chapter_level(script.sections) == 2
    found = estimate(script.sections, 2, 60)
    assert [(c.second, c.title) for c in found] == [(0, "One"), (10, "Two"), (17, "Three")]


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("- step\n\n  ```sh\n  # no\n  ```\n## Two\n", id="indented"),
        pytest.param("````md\n```\n# no\n```\n````\n## Two\n", id="longer fence"),
        pytest.param("## Two\n~~~\n# no\n", id="without an end"),
        pytest.param("```x``` in a line\n## Two\n```\n# no\n```\n", id="inline code"),
    ],
)
def test_headings_in_code_blocks_are_no_chapters(code: str) -> None:
    script = read_script(f"## One\n{code}")
    assert [section.title for section in script.sections if section.level] == ["One", "Two"]


def test_escaped_characters_lose_their_backslash() -> None:
    script = read_script("## 0:00 Q\\&A, *5* \\* 3 in D:\\Rushes\n")
    assert script.times[0].title == "Q&A, 5 * 3 in D:\\Rushes"


def test_a_faster_speaker_gets_earlier_chapters(cli) -> None:
    draft = EXAMPLES / "draft.md"
    slow = json.loads(cli("chapters", draft, "--wpm", 100, "--json")[1])
    fast = json.loads(cli("chapters", draft, "--wpm", 200, "--json")[1])
    assert slow["estimated"] and slow["words_per_minute"] == 100
    for early, late in zip(fast["chapters"][1:], slow["chapters"][1:], strict=True):
        assert late["second"] == pytest.approx(2 * early["second"], abs=1)


def test_estimates_are_marked_in_the_text_and_in_the_file(cli) -> None:
    draft = EXAMPLES / "draft.md"
    code, out, _ = cli("chapters", draft)
    assert code == 0
    assert out.startswith("ESTIMATE at 150 words per minute")
    assert cli("chapters", draft, "-o", "chapters.txt")[0] == 0
    assert Path("chapters.txt").read_text(encoding="utf-8") == out


def test_heading_level(cli) -> None:
    path = write("script.md", "# A\nw\n# B\nw\n# C\nw\n## D\nw\n## E\nw\n")
    assert [c["title"] for c in json.loads(cli("chapters", path, "--json")[1])["chapters"]] == list(
        "ABC"
    )
    level_2 = json.loads(cli("chapters", path, "--json", "--level", 2)[1])
    assert [c["title"] for c in level_2["chapters"]] == list("DE")
    code, _, err = cli("chapters", path, "--level", 5)
    assert code == 2 and "no heading of level 5" in err


def test_words_before_the_first_chapter_are_reported_not_hidden(cli) -> None:
    text = "# T\n" + "word " * 50 + "\n" + "".join(f"## {n}\n{'w ' * 100}\n" for n in "ABC")
    code, out, err = cli("chapters", write("script.md", text))
    assert code == 1
    assert "00:20 A" in out
    assert "The first chapter starts at 00:20" in err


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "neither headings nor times"),
        ("just text", "neither headings"),
        ("# A\n# B", "no text"),
    ],
)
def test_scripts_without_chapters(cli, text: str, message: str) -> None:
    code, out, err = cli("chapters", write("script.md", text))
    assert (code, out) == (2, "")
    assert message in err


CSV_FILES = {
    "comma": "Time,Title\n0:00,Intro\n1:15,Setup\n",
    "semicolon with BOM": "\ufefftimecode;name\n00:00:00:00;Intro\n00:01:15:12;Setup\n",
    "tabs, more columns": "Marker Name\tText\tIn\nIntro\t\t00:00:00:00\nSetup\tx\t00:01:15:12\n",
    "no header": "0,Intro\n75.9,Setup\n",
    "column names in German": "Zeit;Titel\n0:00;Intro\n1:15;Setup\n",
    "Audacity labels": "0.000000\t0.000000\tIntro\n75.400000\t80.000000\tSetup\n",
    "emptied rows of a spreadsheet": ",,\nTime,Title,\n0:00,Intro,\n,,\n1:15,Setup,\n,,\n",
    "quoted, CRLF, empty line": '"start","notes"\r\n"0:00","Intro"\r\n\r\n"1:15","Setup"\r\n',
}


@pytest.mark.parametrize("text", CSV_FILES.values(), ids=CSV_FILES)
def test_csv_dialects(cli, text: str) -> None:
    code, out, _ = cli("chapters", write("markers.csv", text))
    assert code == 1  # two chapters are fewer than YouTube wants
    assert out.splitlines() == ["00:00 Intro", "01:15 Setup"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "contains no markers"),
        ("time,title\n", "contains no markers"),
        ("a,b\nc,d\n", "column named 'time'"),
        ("time,color\n0:00,red\n", "column named 'title'"),
        ("time,title\nsoon,Intro\n", "'soon' in the marker list is not a time"),
    ],
)
def test_unusable_csv(cli, text: str, message: str) -> None:
    code, out, err = cli("chapters", write("markers.csv", text))
    assert (code, out) == (2, "")
    assert message in err


def test_a_csv_cell_beyond_all_bounds(cli) -> None:
    code, _, err = cli("chapters", write("m.csv", f'time,title\n0:00,"{"x" * 200_000}"\n'))
    assert code == 2 and "can't be read as CSV" in err


def test_resolve_marker_edl() -> None:
    markers = read_edl((EXAMPLES / "markers.edl").read_text(encoding="utf-8"))
    found, assumed = to_chapters(markers, Clock())
    assert assumed
    assert [(c.second, c.title) for c in found] == [
        (0, "Hook"),
        (31, "Test setup"),
        (77, "Recordings"),
        (83, "Verdict"),
    ]


def test_marker_notes_replace_default_names() -> None:
    event = "001  001      V     C        01:00:05:00 01:00:05:01 01:00:05:00 01:00:05:01\n"
    assert (
        read_edl(event + "The note |C:ResolveColorBlue |M:Marker 1 |D:1\n")[0].title == "The note"
    )
    assert read_edl(event + " |C:ResolveColorBlue |M:Marker 1 |D:1\n")[0].title == "Marker 1"
    assert read_edl(event + "A note |C:ResolveColorBlue |M:Name |D:1\n")[0].title == "Name"
    assert read_edl(event + "Only a note\n")[0].title == "Only a note"


def test_an_edl_of_cuts_has_no_markers(cli) -> None:
    event = "001  A V C 00:00:00:00 00:00:01:00 01:00:00:00 01:00:01:00\n* FROM CLIP NAME: a\n"
    code, _, err = cli("chapters", write("cuts.edl", event))
    assert code == 2 and "Timeline Markers to EDL" in err


def test_timeline_start_and_frame_rate() -> None:
    markers = read_csv("time,title\n01:00:00:00,A\n02:00:00:00,B\n")
    assert [c.second for c in to_chapters(markers, Clock())[0]] == [0, 3600]
    assert [c.second for c in to_chapters(markers, Clock("00:00:00:00"))[0]] == [3600, 7200]
    slow = Clock("01:00:00:00", parse_rate("29.97"))
    assert [c.second for c in to_chapters(markers, slow)[0]] == [0, 3603]
    drop = read_csv("time,title\n01:00:00;00,A\n02:00:00;00,B\n")
    assert [c.second for c in to_chapters(drop, Clock("01:00:00;00", parse_rate("29.97")))[0]] == [
        0,
        3599,
    ]
    with pytest.raises(CutflowError, match="before the timeline start"):
        to_chapters(markers, Clock("01:30:00:00"))


def test_timeline_options_reach_the_command(cli) -> None:
    path = write("m.csv", "time,title\n01:00:00:00,A\n01:30:00:00,B\n02:00:00:00,C\n")
    out = cli("chapters", path, "--timeline-start", "01:00:00:00", "--fps", "23.976")[1]
    assert out.splitlines() == ["00:00 A", "30:01 B", "1:00:03 C"]


def test_after_cuts() -> None:
    kept = [span(1, 4), span(6, 10)]
    moved = after_cuts(chapters((0, "a"), (1, "b"), (3, "c"), (5, "d"), (7, "e"), (12, "f")), kept)
    assert [float(chapter.start) for chapter in moved] == [0, 0, 2, 3, 4, 7]


def test_cuts_option_moves_the_times_and_checks_the_new_end(cli) -> None:
    plan = make_plan(make_media(seconds=100), span(10, 20), span(50, 55))
    cuts = write("cuts.json", cutlist.dump(plan))
    path = write("m.csv", "time,title\n0:00,A\n0:30,B\n1:00,C\n")
    assert cli("chapters", path, "--cuts", cuts)[:2] == (0, "00:00 A\n00:20 B\n00:45 C\n")
    late = write("late.csv", "time,title\n0:00,A\n0:30,B\n1:35,C\n")
    code, _, err = cli("chapters", late, "--cuts", cuts)
    assert code == 1 and "'C' lasts 5 s" in err
    code, _, err = cli("chapters", EXAMPLES / "draft.md", "--cuts", cuts)
    assert code == 2 and "only estimates" in err
    code, _, err = cli("chapters", path, "--cuts", cuts, "-o", cuts, "--force")
    assert code == 2 and "cuts.json is the input file" in err


def test_duration_option_checks_the_last_chapter(cli) -> None:
    path = write("m.csv", "time,title\n0:00,A\n0:30,B\n1:00,C\n")
    assert cli("chapters", path, "--duration", "1:30")[0] == 0
    code, _, err = cli("chapters", path, "--duration", "1:05")
    assert code == 1 and "'C' lasts 5 s" in err
    assert cli("chapters", path, "--duration", "soon")[0] == 2


def test_json_carries_the_problems(cli) -> None:
    code, out, _ = cli("chapters", write("m.csv", "time,title\n0:05,Größe\n"), "--json")
    data = json.loads(out)
    assert code == 1
    assert data["estimated"] is False
    assert data["chapters"] == [{"second": 5, "timestamp": "00:05", "title": "Größe"}]
    assert len(data["problems"]) == 2


def test_a_missing_title_is_reported(cli) -> None:
    headings = write("a.md", "## 0:00 A\n## 1:00\n## 2:00 C\n")
    markers = write("a.csv", "time,title\n0:00,A\n1:00\n2:00,C\n")
    for path in (headings, markers):
        code, _, err = cli("chapters", path)
        assert code == 1 and "The chapter at 01:00 has no title" in err


def test_output_file_is_utf8_and_not_overwritten(cli) -> None:
    path = write("a.md", "## 0:00 Größe\n## 1:00 – 東京\n## 2:00 Ende\n")
    assert cli("chapters", path, "-o", "out.txt")[0] == 0
    expected = "00:00 Größe\n01:00 東京\n02:00 Ende\n"
    assert Path("out.txt").read_bytes() == expected.encode()
    code, _, err = cli("chapters", path, "-o", "out.txt")
    assert code == 2 and "--force" in err
    assert cli("chapters", path, "-o", "out.txt", "--force")[0] == 0
    assert "is the input file" in cli("chapters", path, "-o", "a.md", "--force")[2]


def test_a_long_script(cli) -> None:
    text = "".join(f"## Part {n}\n{'word ' * 500}\n" for n in range(2000))
    code, out, _ = cli("chapters", write("long.md", text))
    assert code == 0
    assert len(out.splitlines()) == 2001
    assert out.splitlines()[-1] == "111:03:20 Part 1999"


def test_a_file_that_is_far_too_large_for_text(cli) -> None:
    with Path("video.md").open("wb") as file:
        file.truncate(30_000_000)
    code, _, err = cli("chapters", "video.md")
    assert code == 2 and "too large for a text file" in err
