"""Write a Final Cut Pro 7 XML timeline (`xmeml` version 5), which DaVinci Resolve imports.

Format: Apple's Final Cut Pro XML Interchange Format, archived at
https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/FinalCutPro_XML/
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from cutflow.timeline import Event, Timeline

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'
FILE_ID = "file-1"


def to_xml(timeline: Timeline) -> str:
    root = ET.Element("xmeml", version="5")
    sequence = ET.SubElement(root, "sequence", id="sequence-1")
    _add(sequence, "name", timeline.name)
    _add(sequence, "duration", timeline.length)
    _add_rate(sequence, timeline)
    _add_timecode(sequence, timeline, timeline.record_start)
    media = ET.SubElement(sequence, "media")
    _add_video(media, timeline)
    if timeline.media.audio:
        _add_audio(media, timeline)
    ET.indent(root)
    return HEADER + ET.tostring(root, encoding="unicode") + "\n"


def path_url(path: Path) -> str:
    """`file://localhost/` and a percent-encoded path; a network share keeps its server name."""
    return path.resolve().as_uri().replace("file:///", "file://localhost/", 1)


def _add(parent: ET.Element, tag: str, value: object) -> None:
    ET.SubElement(parent, tag).text = str(value)


def _add_rate(parent: ET.Element, timeline: Timeline) -> None:
    rate = ET.SubElement(parent, "rate")
    _add(rate, "timebase", timeline.rate.nominal)
    _add(rate, "ntsc", "TRUE" if timeline.rate.ntsc else "FALSE")


def _add_timecode(parent: ET.Element, timeline: Timeline, start: int) -> None:
    timecode = ET.SubElement(parent, "timecode")
    _add_rate(timecode, timeline)
    label = timeline.source_timecode if parent.tag == "file" else timeline.record_timecode
    _add(timecode, "string", label(0))
    _add(timecode, "frame", start)
    _add(timecode, "displayformat", "DF" if timeline.drop else "NDF")


def _add_picture_format(parent: ET.Element, timeline: Timeline) -> None:
    video = timeline.media.video
    assert video is not None
    sample = ET.SubElement(parent, "samplecharacteristics")
    _add_rate(sample, timeline)
    _add(sample, "width", video.width)
    _add(sample, "height", video.height)
    _add(sample, "pixelaspectratio", "square")
    _add(sample, "fielddominance", "none")


def _add_sound_format(parent: ET.Element, timeline: Timeline) -> None:
    audio = timeline.media.audio[0]
    sample = ET.SubElement(parent, "samplecharacteristics")
    _add(sample, "depth", audio.bits)
    _add(sample, "samplerate", audio.sample_rate)


def _add_video(media: ET.Element, timeline: Timeline) -> None:
    video = ET.SubElement(media, "video")
    _add_picture_format(ET.SubElement(video, "format"), timeline)
    track = ET.SubElement(video, "track")
    for number, event in enumerate(timeline.events, 1):
        clip = _add_clip(track, timeline, event, _clip_id("video", 1, number))
        if number == 1:
            _describe_file(clip, timeline)
        else:
            ET.SubElement(clip, "file", id=FILE_ID)
        _add_links(clip, timeline, number)


def _add_audio(media: ET.Element, timeline: Timeline) -> None:
    """One track per channel, because Resolve takes every audio clip of such a file as mono."""
    audio = ET.SubElement(media, "audio")
    _add_sound_format(ET.SubElement(audio, "format"), timeline)
    for channel in range(1, timeline.media.audio[0].channels + 1):
        track = ET.SubElement(audio, "track")
        for number, event in enumerate(timeline.events, 1):
            clip = _add_clip(track, timeline, event, _clip_id("audio", channel, number))
            ET.SubElement(clip, "file", id=FILE_ID)
            source = ET.SubElement(clip, "sourcetrack")
            _add(source, "mediatype", "audio")
            _add(source, "trackindex", channel)
            _add_links(clip, timeline, number)
        _add(track, "outputchannelindex", channel)


def _clip_id(kind: str, track: int, number: int) -> str:
    return f"{kind}-{track}-{number}"


def _add_clip(track: ET.Element, timeline: Timeline, event: Event, clip_id: str) -> ET.Element:
    clip = ET.SubElement(track, "clipitem", id=clip_id)
    _add(clip, "name", timeline.media.path.name)
    _add(clip, "duration", timeline.source_frames)
    _add_rate(clip, timeline)
    _add(clip, "start", event.record.start)
    _add(clip, "end", event.record.end)
    _add(clip, "in", event.source.start)
    _add(clip, "out", event.source.end)
    return clip


def _describe_file(clip: ET.Element, timeline: Timeline) -> None:
    """The first clip describes the source file, the others refer to it by its id."""
    file = ET.SubElement(clip, "file", id=FILE_ID)
    _add(file, "name", timeline.media.path.name)
    _add(file, "pathurl", path_url(timeline.media.path))
    _add_rate(file, timeline)
    _add(file, "duration", timeline.source_frames)
    _add_timecode(file, timeline, timeline.source_start)
    media = ET.SubElement(file, "media")
    _add_picture_format(ET.SubElement(media, "video"), timeline)
    if timeline.media.audio:
        audio = ET.SubElement(media, "audio")
        _add_sound_format(audio, timeline)
        _add(audio, "channelcount", timeline.media.audio[0].channels)


def _add_links(clip: ET.Element, timeline: Timeline, number: int) -> None:
    """Tie picture and sound of one part together, so that they move and trim as one."""
    channels = timeline.media.audio[0].channels if timeline.media.audio else 0
    tracks = [("video", 1), *(("audio", channel) for channel in range(1, channels + 1))]
    if len(tracks) == 1:
        return
    for kind, track in tracks:
        link = ET.SubElement(clip, "link")
        _add(link, "linkclipref", _clip_id(kind, track, number))
        _add(link, "mediatype", kind)
        _add(link, "trackindex", track)
        _add(link, "clipindex", number)
        if kind == "audio":
            _add(link, "groupindex", 1)
