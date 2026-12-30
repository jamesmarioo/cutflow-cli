"""Write a CMX 3600 edit decision list.

The columns follow the CMX 3600 manual (907567 rev B, 1988): event number in columns 1-3, reel
in 6-13, channels in 15-18, transition in 21, and the four timecodes from 30, 42, 54 and 66.
The same manual ends every line with CR LF.
"""

from __future__ import annotations

import re
import unicodedata

from cutflow.errors import CutflowError
from cutflow.timeline import Timeline

MAX_EVENTS = 999
MAX_TITLE = 70
MAX_REEL = 8
# Auxiliary source, black and the master tape: a list can't use these as names of a source.
RESERVED_REELS = ("AX", "BL", "MSTR")


def to_edl(timeline: Timeline, reel: str) -> str:
    title = " ".join(timeline.name.split())[:MAX_TITLE].rstrip()
    lines = [f"TITLE: {title}", f"FCM: {'DROP FRAME' if timeline.drop else 'NON-DROP FRAME'}", ""]
    channels = _channels(timeline)
    for number, event in enumerate(timeline.events, 1):
        timecodes = (
            timeline.source_timecode(event.source.start),
            timeline.source_timecode(event.source.end),
            timeline.record_timecode(event.record.start),
            timeline.record_timecode(event.record.end),
        )
        lines.append(f"{number:03d}  {reel:<8} {channels:<5} C        {' '.join(timecodes)}")
        lines.append(f"* FROM CLIP NAME: {timeline.media.path.name}")
    return "\r\n".join([*lines, ""])


def _channels(timeline: Timeline) -> str:
    """V is the picture alone, B adds audio channel 1, AA/V adds the channels 1 and 2."""
    audio = timeline.media.audio
    if not audio:
        return "V"
    return "B" if audio[0].channels == 1 else "AA/V"


def reel_name(stem: str) -> str:
    """Shorten a file name to what CMX 3600 allows: `Gespräch 01` becomes `GESPRACH`."""
    plain = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    reel = re.sub(r"[^A-Z0-9_-]+", "_", plain.upper()).strip("_")[:MAX_REEL].rstrip("_")
    if not reel or reel in RESERVED_REELS:
        return f"CLIP_{reel}".rstrip("_")
    return reel


def check_reel(text: str) -> str:
    if not re.fullmatch(rf"[A-Za-z0-9_-]{{1,{MAX_REEL}}}", text):
        raise CutflowError(
            f"'{text}' can't be a reel name; CMX 3600 allows up to {MAX_REEL} letters and digits."
        )
    if text.upper() in RESERVED_REELS:
        raise CutflowError(f"'{text}' has a fixed meaning in CMX 3600; choose another reel name.")
    return text
