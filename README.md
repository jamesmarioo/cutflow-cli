# cutflow-cli

Cut the pauses out of a recording, get the cuts as a timeline for DaVinci Resolve, and set the loudness, from the command line and on your own machine. For people who edit their own videos and don't want another subscription for the dull part.

[![CI](https://github.com/jamesmarioo/cutflow-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/jamesmarioo/cutflow-cli/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Python dependencies: none](https://img.shields.io/badge/python%20dependencies-none-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<!-- ![cutflow cuts the pauses, writes the timeline and sets the loudness](docs/demo.gif) -->

```console
$ cutflow silence talk.mov --render talk-cut.mov
talk.mov  00:20.000 at 25 fps
pauses from 0.5 s below -35 dB, padding 0.15 s

  1  00:00.640 - 00:05.160     4.520 s
  2  00:06.360 - 00:09.160     2.800 s
  3  00:09.440 - 00:13.160     3.720 s
  4  00:15.360 - 00:19.160     3.800 s

  ░░█████████████░░░░████████░███████████░░░░░░░███████████░░░

00:20.000 -> 00:14.840, 5.160 s (25.8%) shorter, 4 parts kept
wrote talk-cut.mov (00:14.840)
```

Try it on a video of yours, with [uv](https://docs.astral.sh/uv/) and FFmpeg installed. This only prints the cut list:

```console
uvx --from git+https://github.com/jamesmarioo/cutflow-cli cutflow silence your-video.mp4
```

## What it does

Before and after the actual edit there is work that needs no taste: finding pauses, matching levels, making proxies, typing timestamps. FFmpeg can do nearly all of it, if you know the filters. cutflow puts five of these jobs behind one command each, and shows you the FFmpeg command if you ask.

| Command | Result |
|---|---|
| [`silence`](#silence) | a list of the pauses, a JSON cut list, or the file without them |
| [`export-edl`](#export-edl) | the same cuts as CMX 3600 EDL and Final Cut Pro 7 XML, to finish in an editor |
| [`normalize`](#normalize) | two-pass loudness normalisation, measured again afterwards |
| [`proxy`](#proxy) | small copies for smooth editing |
| [`chapters`](#chapters) | a YouTube chapter list from a Markdown script or exported markers |

## Install

cutflow needs Python 3.11 or newer and FFmpeg on the PATH. It has no Python dependencies and makes no network connections.

```console
pipx install git+https://github.com/jamesmarioo/cutflow-cli
```

FFmpeg: `winget install Gyan.FFmpeg` on Windows, `brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Debian and Ubuntu.

To follow the examples below, clone the repository, run `python examples/make_sample.py`, and change to `examples/sample`. The script writes two 20-second clips with pauses at known positions (4.6 MB together).

## Usage

No command ever writes over its input. An existing output file is only replaced with `--force`. `cutflow COMMAND --help` lists all options.

### silence

`cutflow silence talk.mov` prints the list at the top of this page and writes nothing. `--render OUT` writes the shortened file: video as H.264 (CRF 18), or as HEVC for 10-bit footage such as HDR from a phone, audio in the format of the ending you choose, all audio tracks included. It works on audio files too; `.wav`, `.flac` and `.mp3` hold one track, `.m4a` takes several.

| Option | Meaning | Default |
|---|---|---|
| `--threshold DB` | everything quieter counts as a pause | `-35` |
| `--min-silence SEC` | shortest pause to cut | `0.5` |
| `--padding SEC[,SEC]` | time to leave around speech, or before and after separately | `0.15` |
| `--min-keep SEC` | sounds shorter than this are dropped, such as clicks | `0.2` |
| `--track N` | audio track to listen to | `1` |

If a recording has no pause below the threshold, or nothing above it, cutflow prints the average and peak level so that you can pick a better one.

`--json` prints the cut list for other programs, and for `export-edl` and `chapters --cuts`. `start` and `end` are seconds, the frame numbers belong to the frame rate of the video, and an end is the first frame that is no longer part of the segment:

```console
$ cutflow silence talk.mov --json
{
  "format": 1,
  "cutflow": "0.1.0",
...
  "segments": [
    {
      "start": 0.64,
      "end": 5.16,
      "start_frame": 16,
      "end_frame": 129
    },
...
```

### export-edl

Rendering is final. If you want to look at every cut first, export them and finish in the editor:

```console
$ cutflow export-edl talk.mov
talk  4 events, 00:14.840 (371 frames) at 25 fps
source from 10:00:00:00, timeline from 01:00:00:00
wrote talk.edl
wrote talk.xml
```

```text
TITLE: talk
FCM: NON-DROP FRAME

001  TALK     AA/V  C        10:00:00:16 10:00:05:04 01:00:00:00 01:00:04:13
* FROM CLIP NAME: talk.mov
002  TALK     AA/V  C        10:00:06:09 10:00:09:04 01:00:04:13 01:00:07:08
* FROM CLIP NAME: talk.mov
...
```

The input can be a video, with the same detection options as `silence`, or a saved cut list that you have edited: `cutflow silence talk.mov --json > cuts.json`, then `cutflow export-edl cuts.json`.

Which file to import into Resolve: take the XML. It contains the path of the source file, so Resolve can bring it into the Media Pool itself. For the EDL, the source has to be in the Media Pool already and the timeline frame rate has to be set beforehand. Both are described in the [Resolve 21 manual](https://documents.blackmagicdesign.com/UserManuals/DaVinci_Resolve_21_Reference_Manual.pdf), chapter 22. In Resolve: File > Import Timeline. An import into Resolve itself is not confirmed yet, see [what has been checked](#what-has-been-checked-and-what-hasnt).

- Source timecode comes from the file. `--source-start` replaces it, and without either it counts from 00:00:00:00.
- The timeline starts at 01:00:00:00, or at `--record-start`.
- 23.976, 24, 25, 29.97, 30, 48, 50, 59.94 and 60 fps are calculated with exact fractions. At 29.97 and 59.94, drop-frame follows the timecode in the file; `--drop-frame` and `--no-drop-frame` decide it yourself.
- `--reel` and `--title` set the names, `-o` the output: `x.edl` or `x.xml` writes one file, a name without ending both.
- `--fps` sets the rate for files that report a wrong or uncommon one.

You get a warning, and exit code 1, if no pause was found, and where an editor would probably show something else than planned: with a variable frame rate, more than 999 events in an EDL, or a second audio track that the timeline can't carry.

### normalize

```console
$ cutflow normalize talk.mov
talk.mov

              loudness    true peak    range
  before    -24.8 LUFS   -20.6 dBTP   3.0 LU
  after     -14.0 LUFS    -9.7 dBTP   3.0 LU
  target    -14.0 LUFS    -1.0 dBTP or lower

plain gain of +10.8 dB, dynamics unchanged
wrote talk.normalized.mov
```

The video stream is copied, only the chosen audio track (`--track`) is encoded again, at 48 kHz. "After" is a new measurement of the finished file. If it is more than 0.5 LU off the target, or the encoder has pushed the peak over the limit, you get a warning and exit code 1.

FFmpeg's `loudnorm` has a trap that this command makes visible. It is asked for a plain gain, but switches to a dynamic mode without a warning if the peak wouldn't fit under the limit. That mode changes the level over time, which can be audible. cutflow tells you when it happens, and which target would avoid it. An absurdly loud target shows it:

```console
$ cutflow normalize talk.mov --target -5 -o loud.mov
talk.mov

              loudness    true peak    range
  before    -24.8 LUFS   -20.6 dBTP   3.0 LU
  after      -5.0 LUFS    -0.9 dBTP   3.1 LU
  target     -5.0 LUFS    -1.0 dBTP or lower

dynamic mode, the level was adjusted over time: a plain gain of +19.8 dB would put the true peak at -0.7 dBTP; with --target -5.3 it would fit
wrote loud.mov
warning: The encoder raised the true peak to -0.9 dBTP; --true-peak -2 leaves it more room.
```

`--target` and `--true-peak` default to -14 LUFS and -1 dBTP. YouTube publishes no such number that I could find. -14 LUFS is the playback level [observed by the mastering engineer Ian Shepherd](https://www.meterplugs.com/blog/2019/09/18/youtube-changes-loudness-reference-to-14-lufs.html) since 2019, and the Resolve manual gives the same one for YouTube. `--lra` compresses to a loudness range; without it the range of the recording is kept.

### proxy

```console
$ cutflow proxy cam4k.mp4
cam4k.mp4  3840x2160 -> 1280x720 H.264, 125.5 MB -> 2.5 MB, Proxy/cam4k.mov
```

Give it files, folders or a pattern like `*.mp4`, with `--recursive` for subfolders. Each proxy goes into a folder `Proxy` beside its source and has the same name, frame count, frame rate, audio channels and embedded timecode. Existing proxies are skipped, so the command can run again after every card. One broken file doesn't stop the rest.

The shorter side is scaled to `--size` pixels, 720 by default, and never enlarged. The codec is a trade between space and speed. This is a synthetic 10-second clip (4K, 25 fps, H.264 at 100 Mbit/s, moving test picture with noise) on one Windows PC, decoded by FFmpeg with four threads:

| | Size | Decoding | Showing a random frame (median) |
|---|---|---|---|
| source | 125.5 MB | 71 fps | 517 ms |
| `--codec h264` (default) | 2.5 MB | 1653 fps | 18 ms |
| `--codec dnxhr` (DNxHR LB) | 20.5 MB | 2905 fps | 4 ms |
| `--codec prores` (ProRes Proxy) | 25.4 MB | 2111 fps | 7 ms |

<details>
<summary>How the clip was made</summary>

```console
ffmpeg -f lavfi -i testsrc2=s=3840x2160:r=25:d=10 -vf noise=alls=14:allf=t -c:v libx264 -preset veryfast -b:v 100M -maxrate 100M -bufsize 100M -g 25 -pix_fmt yuv420p cam4k.mp4
```

</details>

H.264 is the default because it is small and still quick to jump around in: there is a keyframe every 12 frames, so a jump never has to decode much. Real footage gives other sizes, and a source that is already small can end up with a larger DNxHR or ProRes proxy. On Linux take `dnxhr`: Resolve's free version doesn't read H.264 there ([codec list](https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_21_Supported_Codec_List.pdf)).

According to the Resolve manual, proxies from Blackmagic's own generator are linked by themselves if they lie in such a `Proxy` folder, and proxies from other programs can be linked by hand (right-click the clips, Link Proxy Media) if name, timecode and frame rate match. Whether Resolve also links these files by itself is not confirmed.

### chapters

From a Markdown script with times next to the headings (`## [01:10] Cutting the pauses`, `## Loudness (04:25)`), run from the `examples` folder:

```console
$ cutflow chapters script.md
without a time and left out: How I cut a talking-head video, What counts as a pause
00:00 Why the raw take is twice as long as it should be
01:10 Cutting the pauses
04:25 Loudness
07:40 What I still do by hand
```

From a script without times, estimated by word count and marked as such:

```console
$ cutflow chapters draft.md
ESTIMATE at 150 words per minute, 01:40 in total. Replace the times after the edit.
00:00 Hook
00:24 Test setup
00:58 Recordings
01:28 Verdict
```

From markers, as CSV with a time and a title column like `markers.csv` in the same folder, or as the EDL that Resolve writes with Timelines > Export > Timeline Markers to EDL:

```console
$ cutflow chapters markers.edl
timeline start taken as 01:00:00:00; --timeline-start changes it
00:00 Hook
00:31 Test setup
01:17 Recordings
01:23 Verdict
warning: 'Recordings' lasts 6 s, and YouTube wants at least 10 s.
```

The list is checked against [YouTube's rules](https://support.google.com/youtube/answer/9884579): the first chapter at 00:00, at least three of them, in ascending order, 10 seconds or longer each. cutflow explains a violation and leaves the list as it is. `--duration 12:34` includes the last chapter in the check.

Timecode at 23.976 and non-drop 29.97 falls 3.6 s behind the clock every hour. If your markers come from such a timeline, `--fps` with its rate corrects that.

If you noted times while recording and cut the pauses afterwards, `--cuts cuts.json` moves the times to where they are in the shortened file. `-o chapters.txt` writes UTF-8, which matters in Windows PowerShell, where `>` garbles umlauts.

## See the FFmpeg commands first

`--dry-run` prints the commands with quoting for your shell, PowerShell on Windows and POSIX elsewhere, and writes nothing:

```console
$ cutflow normalize talk.mov --dry-run
# pass 1: measure
ffmpeg -hide_banner -i talk.mov -map 0:a:0 -af loudnorm=I=-14:TP=-1:LRA=11:print_format=json -f null -

# pass 2: apply, with the values of pass 1
ffmpeg -hide_banner -i talk.mov -map '0:v?' -map 0:a:0 -map '0:s?' -c copy -filter:a:0 loudnorm=I=-14:TP=-1:LRA=11:measured_I=-24.83:measured_TP=-20.56:measured_LRA=3.00:measured_thresh=-36.06:offset=-0.07:linear=true:print_format=json -c:a:0 aac -b:a:0 384k -ar:a:0 48000 -movflags +faststart talk.normalized.mov
```

`normalize` and `silence --render` still read the file for this, because the second command depends on what the first one finds. `chapters` doesn't use FFmpeg and has no dry run.

## How it works

**Cutting.** FFmpeg's `silencedetect` finds the pauses. Kept parts are widened by the padding, merged where they touch, and rounded to whole frames. The render uses a single `select` filter for the picture and a short chain of filters for each audio track, passed to FFmpeg as a file, because a filter per cut gets slow and too long for a Windows command line. A test clip with 600 cuts came out with exactly the planned 23,375 frames, and the offset between picture and sound changed by about a millisecond at most. Three hours of audio with 5,400 cuts took about 20 seconds. Audio is placed by its timestamps, so a dropout or a sound card whose clock runs a little off doesn't shift it against the picture.

**Timecode.** Rates like 30000/1001 stay fractions. Every cut is rounded once to its nearest frame, at most half a frame away, and the timeline positions are added up in whole frames, so the rounding can't pile up over many cuts.

**Estimated chapters.** The start of a chapter is the number of words before it divided by `--wpm`. Headings, code blocks, comments, links' addresses and directions in square brackets like `[B-roll: harbour]` don't count. The default of 150 words per minute is a guess about you, not a measurement: read a page aloud, divide the words by the minutes, and pass your own number. If you really speak 130, a chapter estimated at 10:00 starts at 11:32. Pauses, inserts and ad-libs aren't in the estimate at all.

## What has been checked, and what hasn't

- Developed and tested with FFmpeg 9.0.2 on Windows 11 and Python 3.14. The whole test suite also passes with FFmpeg 8.0.1, the version in Ubuntu 26.04.
- All clips in these tests are generated: test patterns and tones, some with the oddities of real files (variable frame rate, trimmed without encoding, fragmented MP4, a drifting audio clock, 10-bit HDR). **Files from real cameras haven't been tried yet.**
- At all nine frame rates, a clip whose picture carries its frame number was cut and read back: every planned frame was there and no other. The drop-frame numbering was compared with the SMPTE rule for every frame of a day.
- Older FFmpeg versions are not confirmed. The option for filter files was renamed in 7.0 and cutflow picks the matching one.
- The XML was validated against Apple's published DTD for version 5. The EDL columns follow the CMX 3600 manual of 1988. **An import into DaVinci Resolve is not confirmed yet.**
- Drop-frame EDLs at 59.94 fps are not confirmed in any editor. Resolve's manual offers the drop-frame switch for EDLs at 30 fps only.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | done, but something needs your attention: a warning, a broken chapter rule, one failed file of several, nothing to render |
| 2 | wrong usage, unreadable input, or FFmpeg missing or failing |
| 130 | stopped with Ctrl+C; FFmpeg is stopped too, and no half-finished file stays behind |

## Limitations

- "Silence" means quiet, not "no speech". Music, traffic or a loud fan keep a pause alive, and a very quiet word can fall victim. Look at the list before you render.
- Cuts are hard: no crossfades and no zoom to hide a jump.
- `--render` encodes the video again. Subtitles, stored chapters and data tracks aren't carried over, nor is the cover art of an audio file.
- A video ends with its last picture. Sound that goes on longer is left out, with a note.
- The timeline carries the first audio track only.
- Audio that FFmpeg has no decoder for, like the spatial audio track of newer iPhones, is left out with a note.
- Interlaced footage isn't treated in any special way.

## Alternatives

- **DaVinci Resolve itself.** Version 21 has Clip > Audio Operations > Ripple Delete Silence with threshold, head and tail, Normalize Audio Levels, and chapters from markers for uploads to YouTube. If you are in Resolve anyway and have one clip to clean up, use that. cutflow makes sense for many files, before the project exists, in a script, or without Resolve.
- **[auto-editor](https://github.com/WyattBlue/auto-editor)** is the established tool for cutting silence. It also cuts by motion, can speed pauses up instead of removing them, normalises the audio while rendering if you ask, and exports to Premiere, Resolve, Final Cut Pro, Shotcut and Kdenlive. If automatic cutting is all you need, take it: the cutting in cutflow is simpler. The point of cutflow is to have the jobs around the cut in the same place, that is proxies, chapters, and a loudness pass that measures the finished file again.
- **[ffmpeg-normalize](https://github.com/slhck/ffmpeg-normalize)** is the better choice for whole albums or podcast archives: batch mode, presets, RMS and peak normalisation, and a Python API. cutflow normalises one file, measures the result, and tells you when the dynamics were touched.

## Development

```console
git clone https://github.com/jamesmarioo/cutflow-cli
cd cutflow-cli
python -m pip install -e ".[dev]"
pytest
```

The tests on real clips make their own short videos with FFmpeg and skip themselves if it is missing.

## License

MIT, see [LICENSE](LICENSE).
