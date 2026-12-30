"""Write two sample clips with pauses at known positions into examples/sample/.

    python examples/make_sample.py

Needs FFmpeg on PATH. Both clips last 20 seconds, and the picture shows the running time and the
frame number, so that a cut can be checked by eye in any player or editor.
"""

import subprocess
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "sample"
SECONDS = 20
# Everything between these stretches is a pause, 6.4 seconds in total.
SOUND = [(0.8, 5), (6.5, 9), (9.6, 13), (15.5, 19)]

CLIPS = {
    # name: frame rate, timecode of the first frame
    "talk.mov": ("25", "10:00:00:00"),
    "talk-2997df.mov": ("30000/1001", "10:00:50;00"),
}


def tone(frequency: int) -> str:
    """A pulsing tone where there is sound, and faint noise all the time."""
    audible = "+".join(f"between(t,{start},{end})" for start, end in SOUND)
    pulse = f"0.09*sin(2*PI*{frequency}*t)*(0.7+0.3*sin(2*PI*4*t))"
    return f"{pulse}*({audible})+0.002*(random(0)-0.5)"


def main() -> None:
    FOLDER.mkdir(exist_ok=True)
    for name, (rate, timecode) in CLIPS.items():
        picture = f"testsrc2=size=640x360:rate={rate}:duration={SECONDS}"
        sound = f"aevalsrc='{tone(330)}|{tone(440)}':sample_rate=48000:duration={SECONDS}"
        command = ["ffmpeg", "-v", "error", "-y"]
        command += ["-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", sound]
        command += ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
        command += ["-c:a", "aac", "-b:a", "192k", "-timecode", timecode, str(FOLDER / name)]
        subprocess.run(command, check=True)
        print(f"wrote {FOLDER.name}/{name}")


if __name__ == "__main__":
    main()
