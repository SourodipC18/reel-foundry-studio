"""Validate and render local edit revisions using the shared reel engine."""
import json
import math
import tempfile
from pathlib import Path


def source_details(source):
    from upload_video import probe_upload, validate_duration

    probe, _ = probe_upload(source)
    duration = round(validate_duration(probe) * 1000)
    audio = any(stream["codec_type"] == "audio" for stream in probe["streams"])
    video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video"
                 and not stream.get("disposition", {}).get("attached_pic"))
    dimensions = (video["width"], video["height"])
    rotation = next((side["rotation"] for side in video.get("side_data_list", []) if "rotation" in side),
                    video.get("tags", {}).get("rotate", 0))
    return duration, audio, dimensions[::-1] if round(float(rotation)) % 180 == 90 else dimensions


def validate_edit(data, result):
    if not isinstance(data, dict):
        raise ValueError("Invalid edit settings.")
    sections = data.get("sections")
    if not isinstance(sections, list) or not 1 <= len(sections) <= 8:
        raise ValueError("Choose one to eight source ranges.")
    duration = result["duration_ms"]
    total = 0
    for part in sections:
        if (not isinstance(part, list) or len(part) != 2 or any(type(value) is not int for value in part)
                or not 0 <= part[0] < part[1] <= duration or part[1] - part[0] < 500):
            raise ValueError("Each range must be at least half a second and fit inside the video.")
        total += part[1] - part[0]
    if not 1000 <= total <= 90000:
        raise ValueError("The finished reel must run from 1 to 90 seconds.")

    style, frame = data.get("style"), data.get("frame")
    caption_y, volume = data.get("caption_y"), data.get("volume")
    if style not in ("bold", "clean") or frame not in ("auto", "fit", "crop"):
        raise ValueError("Choose a supported caption style and framing.")
    if (type(caption_y) is not int or not 10 <= caption_y <= 90
            or type(volume) not in (int, float) or not math.isfinite(volume) or not 0 <= volume <= 2):
        raise ValueError("Caption height or volume is out of range.")

    words = result["transcript"]["words"]
    replacements = data.get("words", {})
    if not isinstance(replacements, dict) or len(replacements) > 1000:
        raise ValueError("Too many caption edits.")
    changes = []
    for key, text in replacements.items():
        if not key.isascii() or not key.isdecimal() or len(key) > 8:
            raise ValueError("Invalid caption edit.")
        index = int(key)
        if index >= len(words) or not isinstance(text, str) or len(text) > 80:
            raise ValueError("Caption words can contain up to 80 characters.")
        start, end, _ = words[index]
        changes.append([index, start, end, text])
    return {"sections": sections, "changes": changes, "style": style, "frame": frame, "volume": volume,
            "caption_y": caption_y, "caption_auto": data.get("caption_auto") is True}


def render_revision(studio, edit):
    from edit_render import render_edit
    from render import inspect

    folder = studio.directory / edit["job_id"]
    target = folder / f'{edit["position"]:02d}' / f'v{edit["revision"]}'
    if target.is_dir():
        return
    doc = json.loads(edit["document"])
    result = json.loads(edit["result"])
    source = folder / "source.mp4"
    _, audio, dimensions = source_details(source)
    seconds = sum(end - start for start, end in doc["sections"]) / 1000
    with tempfile.TemporaryDirectory(prefix="reel-", dir=studio.scratch) as work:
        work = Path(work)
        render_edit(source, work, doc, result["transcript"]["words"], edit["title"], None, dimensions,
                    lambda ms: studio.update_edit(edit, "running", min(98, round(ms / (10 * seconds)))),
                    source_has_audio=audio)
        if abs(float(inspect(work / "reel.mp4")["format"]["duration"]) - seconds) > .15:
            raise ValueError("Unexpected edit duration.")
        final = work / "export"
        final.mkdir()
        for name in ("reel.mp4", "captions.srt"):
            (work / name).rename(final / name)
        final.rename(target)
