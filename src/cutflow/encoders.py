"""Encoder settings that depend on the output container."""

from __future__ import annotations

from pathlib import Path

from cutflow.probe import Audio, Video

VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".m4v")
AUDIO_SUFFIXES = (".wav", ".flac", ".mp3", ".m4a", ".opus")
SINGLE_TRACK_SUFFIXES = (".wav", ".flac", ".mp3")

# What YouTube recommends for uploads: https://support.google.com/youtube/answer/1722171
AAC_BITRATES = {1: "128k", 2: "384k"}
AAC_BITRATE_SURROUND = "512k"


def audio_encoder(target: Path, audio: Audio, stream: str = "a") -> list[str]:
    """Options for one audio stream, or for all of them with the default specifier."""
    codec, bitrate = f"-c:{stream}", f"-b:{stream}"
    match target.suffix.lower():
        case ".wav":
            return [codec, "pcm_s24le" if audio.bits > 16 else "pcm_s16le"]
        case ".flac":
            return [codec, "flac"]
        case ".mp3":
            return [codec, "libmp3lame", bitrate, "320k"]
        case ".opus":
            return [codec, "libopus", bitrate, "192k"]
    return [codec, "aac", bitrate, AAC_BITRATES.get(audio.channels, AAC_BITRATE_SURROUND)]


def video_encoder(video: Video) -> list[str]:
    """H.264, or HEVC for 10-bit footage such as HDR from a phone.

    Few players open H.264 with 10 bits. In a test with 4K footage these HEVC settings gave the
    same size and quality as H.264 with CRF 18. Apple's players want the tag `hvc1`.
    """
    if video.bits > 8:
        hevc = ["-c:v", "libx265", "-preset", "fast", "-crf", "20", "-tag:v", "hvc1"]
        return [*hevc, "-pix_fmt", "yuv420p10le"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def container_flags(target: Path) -> list[str]:
    """Put the index at the front so that playback can start before the file has loaded."""
    if target.suffix.lower() not in (".mp4", ".mov", ".m4v", ".m4a"):
        return []
    # What FFmpeg would choose for .m4v is a variant of MP4 that refuses HEVC.
    kind = ["-f", "mp4"] if target.suffix.lower() == ".m4v" else []
    return ["-movflags", "+faststart", *kind]
