"""Import bounded public YouTube media into the native Reel pipeline."""
import re
import shutil
import subprocess
import time
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError
from upload_video import MAX_BYTES, normalize, probe_upload, validate_duration
from render import FFMPEG


class SourceUnavailable(Exception):
    pass


def media_url(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and (parsed.hostname or "").endswith(".googlevideo.com")
            and parsed.port in (None, 443) and not parsed.username and not parsed.password)


def select_streams(formats):
    available = [f for f in reversed(formats) if f.get("protocol") in ("https", "m3u8_native")
                 and media_url(f.get("url", "")) and not f.get("has_drm")]
    videos = [f for f in available if f.get("vcodec") not in (None, "none") and (f.get("height") or 0) <= 1080]
    audio = [f for f in available if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    combined = [f for f in videos if f.get("acodec") not in (None, "none")]
    def fits(tracks):
        return sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in tracks) <= MAX_BYTES

    for track in sorted(combined, key=lambda f: f.get("ext") != "mp4"):
        if fits([track]):
            return [track]
    for video in videos:
        if video.get("acodec") in (None, "none"):
            for track in audio:
                if fits([video, track]):
                    return [video, track]
    raise SourceUnavailable("YouTube offered no downloadable video with audio within 256 MiB.")


def choose_format(context):
    tracks = select_streams(context["formats"])
    if len(tracks) == 1:
        yield tracks[0]
    else:
        yield {"format_id": "+".join(f["format_id"] for f in tracks), "ext": "mkv",
               "requested_formats": tracks, "protocol": "+".join(f["protocol"] for f in tracks)}


def download(video_id, folder, report):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video_id):
        raise SourceUnavailable("Invalid YouTube video ID.")
    watch = "https://www.youtube.com/watch?v=" + video_id
    report("Checking the public YouTube video.")
    received = {}
    next_report = 0
    deadline = time.monotonic() + 900

    def progress(event):
        nonlocal next_report
        if event["status"] not in ("downloading", "finished"):
            return
        filename = event["filename"]
        received[filename] = max(received.get(filename, 0), event.get("downloaded_bytes") or 0)
        total = sum(received.values())
        now = time.monotonic()
        if total > MAX_BYTES or now > deadline:
            raise SourceUnavailable("The YouTube download exceeded the studio's size or time limit.")
        if now >= next_report:
            report(f"Downloading from YouTube · {total / 1048576:.1f} MiB received.")
            next_report = now + 3

    def validate(info, *, incomplete=False):
        if info.get("id") != video_id or info.get("extractor_key") != "Youtube":
            raise SourceUnavailable("The studio could not verify the YouTube video.")
        if info.get("is_live") or info.get("live_status") in ("is_upcoming", "post_live"):
            raise SourceUnavailable("This broadcast is not available as a finished recording.")
        if not 15 <= (info.get("duration") or 0) <= 7200:
            raise SourceUnavailable("The studio needs a recording between 15 seconds and 120 minutes.")

    options = {
        "quiet": True, "no_warnings": True, "logger": SilentLogger(), "cachedir": False,
        "noplaylist": True, "socket_timeout": 20, "retries": 1, "fragment_retries": 1,
        "skip_unavailable_fragments": False, "extractor_retries": 1, "max_filesize": MAX_BYTES,
        "progress_hooks": [progress], "format": choose_format, "match_filter": validate,
        "ffmpeg_location": shutil.which(FFMPEG) or FFMPEG, "outtmpl": str(folder / "media.%(ext)s"),
    }
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(watch, download=True)
    except DownloadError as exc:
        reason = str(exc).lower()
        if any(s in reason for s in ("sign in", "not a bot", "403", "429", "private video", "unavailable")):
            raise SourceUnavailable("YouTube declined public access from the studio.") from exc
        raise SourceUnavailable("The studio could not retrieve this video from YouTube.") from exc
    if not info:
        raise SourceUnavailable("YouTube did not return a video.")
    validate(info)
    duration = info["duration"]
    report("Checking the downloaded video and audio.")
    files = [p for p in folder.glob("media.*") if p.suffix in (".mp4", ".mkv", ".webm", ".mov")
             and p.stem == "media"]
    if len(files) != 1 or not 0 < files[0].stat().st_size <= MAX_BYTES:
        raise SourceUnavailable("YouTube did not deliver a complete video within 256 MiB.")
    raw = files[0]
    try:
        probe, compatible = probe_upload(raw)
        seconds = validate_duration(probe)
        if abs(seconds - duration) > 2 or not any(s["codec_type"] == "audio" for s in probe["streams"]):
            raise SourceUnavailable("The downloaded media was incomplete.")
        if not compatible:
            report("Preparing the downloaded video for editing.")
            target = folder / "playable.mp4"
            probe = normalize(raw, target, seconds)
            raw = target
        if raw.stat().st_size > MAX_BYTES:
            raise SourceUnavailable("The playable video exceeds 256 MiB.")
    except (ValueError, subprocess.SubprocessError) as exc:
        raise SourceUnavailable("The downloaded footage could not be prepared for editing.") from exc
    return raw, probe, {"title": info.get("title") or video_id, "creator": info.get("uploader") or "YouTube"}


class SilentLogger:
    # Provider diagnostics can contain signed media URLs. Publish only curated messages.
    def debug(self, message):
        pass

    warning = error = debug
