"""Validate local video containers and prepare browser-compatible editing sources."""
import subprocess

from render import FFMPEG, inspect

INPUT_FORMATS = "mov,matroska,webm,avi,mpegts,mpeg"
MAX_BYTES = 256 * 1024 * 1024


def probe_upload(file):
    try:
        probe = inspect(file, input_formats=INPUT_FORMATS)
        videos = [stream for stream in probe["streams"] if stream["codec_type"] == "video"]
        if not any(not stream.get("disposition", {}).get("attached_pic") for stream in videos):
            raise ValueError("Missing video stream.")
        video = videos[0]
        browser_video = (not video.get("disposition", {}).get("attached_pic")
                         and video["codec_name"] == "h264" and video.get("pix_fmt") == "yuv420p")
        with file.open("rb") as reader:
            is_mp4 = reader.read(12)[4:8] == b"ftyp"
        browser_audio = all(stream["codec_name"] == "aac" for stream in probe["streams"]
                            if stream["codec_type"] == "audio")
        return probe, is_mp4 and browser_video and browser_audio
    except (ValueError, KeyError, StopIteration, subprocess.SubprocessError) as exc:
        raise ValueError("The uploaded video could not be read. Choose a playable video file.") from exc


def validate_duration(probe):
    try:
        duration = float(probe["format"]["duration"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("The uploaded video has no readable duration.") from exc
    if not 15 <= duration <= 7200:
        raise ValueError("The source must run between 15 seconds and 120 minutes.")
    return duration


def normalize(source, target, original_duration):
    try:
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                        "-format_whitelist", INPUT_FORMATS, "-threads", "1", "-i", str(source),
                        "-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn", "-map_metadata", "-1",
                        "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "24",
                        "-filter_threads", "1", "-vf",
                        "scale=w='min(iw,1920)':h='min(ih,1920)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                        "-fs", str(MAX_BYTES), "-movflags", "+faststart", str(target)],
                       check=True, timeout=1200)
        probe, compatible = probe_upload(target)
        if not compatible or target.stat().st_size > MAX_BYTES or abs(validate_duration(probe) - original_duration) > 1:
            raise ValueError("Conversion did not preserve the full video.")
        return probe
    except (ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("The uploaded video could not be converted within the size or time limit. Try an H.264 MP4.") from exc
