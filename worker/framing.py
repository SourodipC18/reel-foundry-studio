"""Choose and render stable phone layouts for individual shots."""

import os
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from gpt_review import enabled, object_schema, review


def choose_crop(frames, fraction):
    if len(frames) < 4 or fraction >= 0.98:
        return None
    frames = frames.astype(np.float32)
    width = frames.shape[-1]
    window = max(1, round(width * fraction))
    delta = np.abs(np.diff(frames, axis=0))
    # A changing composition, slide or HUD should retain its full width.
    if (delta.mean(axis=(1, 2)) > 35).any():
        return None
    activity = np.maximum(delta - 7, 0).mean(axis=1)
    edges = np.abs(np.diff(frames, axis=2, prepend=frames[:, :, :1])).mean(axis=1)
    profile = activity.mean(axis=0)
    if profile.sum() < 25:
        return None
    mass = np.convolve(profile, np.ones(window), mode="valid")
    centers = np.arange(len(mass)) + window / 2
    target = np.average(np.arange(width), weights=profile)
    options = np.flatnonzero(mass >= mass.max() * 0.99)
    left = int(options[np.argmin(np.abs(centers[options] - target))])
    inside = slice(left, left + window)
    strong = activity.sum(axis=1) > 25
    if (
        not strong.any()
        or (activity[strong, inside].sum(axis=1) / activity[strong].sum(axis=1)).min() < 0.83
    ):
        return None
    if edges[:, inside].sum() < 0.83 * edges.sum():
        return None
    return (left + window * 0.5) / width


# Normalized (left, top, right, bottom) rectangles, independent of source resolution.
FULL = (0.0, 0.0, 1.0, 1.0)
FPS = 4


def sample_at(source, times):
    capture = cv2.VideoCapture(str(source))
    frames = []
    try:
        for t in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, t)
            ok, frame = capture.read()
            if not ok:
                return []
            h, w = frame.shape[:2]
            size = min(1, 512 / max(w, h))
            frames.append(cv2.resize(frame, (max(1, round(w * size)), max(1, round(h * size)))))
    finally:
        capture.release()
    return frames


def active_box(gray):
    # A border must be dark across nearly every pixel and sampled frame.
    brightness = np.percentile(gray, 85, axis=0)
    rows = np.flatnonzero(np.percentile(brightness, 95, axis=1) > 24)
    cols = np.flatnonzero(np.percentile(brightness, 95, axis=0) > 24)
    h, w = brightness.shape
    if (
        not len(rows)
        or not len(cols)
        or rows[-1] - rows[0] < 0.45 * h
        or cols[-1] - cols[0] < 0.45 * w
    ):
        return FULL
    return (
        max(0, cols[0] - 1) / w,
        max(0, rows[0] - 1) / h,
        min(w, cols[-1] + 2) / w,
        min(h, rows[-1] + 2) / h,
    )


@lru_cache(maxsize=1)
def face_detector():
    return cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")


def tighten(box, gray):
    h, w = gray.shape[1:]
    x, y, r, b = [round(v * d) for v, d in zip(box, (w, h, w, h))]
    a, c, e, f = active_box(gray[:, y:b, x:r])
    return (
        (x + a * (r - x)) / w,
        (y + c * (b - y)) / h,
        (x + e * (r - x)) / w,
        (y + f * (b - y)) / h,
    )


def inset_layout(sample, faces):
    """Find persistent straight edges of an inset next to a recurring host face."""
    if sum(bool(len(row)) for row in faces) < max(2, len(faces) * 0.6):
        return None
    h, w = sample.shape[1:3]
    vertical = (
        np.median(np.max(np.abs(np.diff(sample.astype(np.int16), axis=2)), axis=3), axis=0) > 20
    )
    horizontal = (
        np.median(np.max(np.abs(np.diff(sample.astype(np.int16), axis=1)), axis=3), axis=0) > 20
    )
    xs = np.flatnonzero(vertical.sum(axis=0) > 0.16 * h) + 1
    ys = np.flatnonzero(horizontal.sum(axis=1) > 0.19 * w) + 1

    def edges(values, mask, limit):
        bands = np.split(values, np.flatnonzero(np.diff(values) > 1) + 1) if len(values) else []
        # Prefer straight, continuous panel boundaries over scattered edges in hair or text.
        kernel = np.ones((max(3, mask.shape[0] // 12), 1), np.uint8)
        straight = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel).sum(axis=0)
        peaks = [int(band[np.argmax(straight[band - 1])]) for band in bands]
        strongest = sorted(peaks, key=lambda p: straight[p - 1], reverse=True)[:14]
        return sorted({0, limit, *strongest})

    xs, ys = edges(xs, vertical, w), edges(ys, horizontal.T, h)
    best = None
    for x in xs:
        for r in xs:
            if not 0.25 * w <= r - x <= 0.79 * w:
                continue
            for y in ys:
                for b in ys:
                    if not 0.23 * h <= b - y <= 0.83 * h or (r - x) / (b - y) < 0.9:
                        continue
                    strengths = [
                        vertical[y:b, x - 1].mean() if x else 1,
                        vertical[y:b, r - 1].mean() if r < w else 1,
                        horizontal[y - 1, x:r].mean() if y else 1,
                        horizontal[b - 1, x:r].mean() if b < h else 1,
                    ]
                    if min(strengths) < 0.55 or sum(strengths) / 4 < 0.78:
                        continue
                    # A separate, recurring face above or beside the inset anchors the host.
                    outside = [
                        f
                        for row in faces
                        for f in row
                        if f[0] + f[2] < x or f[0] > r or f[1] + f[3] < y or f[1] > b
                    ]
                    if len(outside) < max(2, len(faces) * 0.6):
                        continue
                    fx, fy, fw, fh = np.median(outside, axis=0)
                    host = (
                        max(0.0, (fx - 0.75 * fw) / w),
                        max(0.0, (fy - 0.35 * fh) / h),
                        min(1.0, (fx + 1.75 * fw) / w),
                        min(1.0, (fy + 1.5 * fh) / h),
                    )
                    if fy + fh <= y:
                        host = (*host[:3], min(host[3], y / h))
                    score = sum(strengths) + (r - x) * (b - y) / (w * h)
                    if best is None or score > best[0]:
                        best = (score, ("stack", (x / w, y / h, r / w, b / h), host))
    return best[1] if best else None


def local_layout(frames, dimensions, height):
    sample = frames[np.linspace(0, len(frames) - 1, min(5, len(frames)), dtype=int)]
    gray = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in sample])
    faces = [face_detector().detectMultiScale(frame, 1.12, 5, minSize=(16, 16)) for frame in gray]
    active = active_box(gray)
    h, w = gray.shape[1:]
    x, y, r, b = [round(v * n) for v, n in zip(active, (w, h, w, h))]
    inside = gray[:, y:b, x:r]
    # Accept a separator only when it persists and both panels have detail.
    profile = (inside < 30).mean(axis=(0, 1))
    candidates = np.flatnonzero(
        (profile > 0.94)
        & (np.arange(len(profile)) > 0.22 * len(profile))
        & (np.arange(len(profile)) < 0.78 * len(profile))
    )
    if len(candidates):
        bands = np.split(candidates, np.flatnonzero(np.diff(candidates) > 1) + 1)
        for band in sorted(bands, key=lambda a: abs(a.mean() - len(profile) / 2)):
            at = round(band.mean())
            if (
                len(band) > 0.06 * len(profile)
                or min(inside[:, :, :at].std(), inside[:, :, at:].std()) < 23
            ):
                continue
            if (
                min(
                    inside[:, :, max(0, band[0] - 6) : band[0]].mean(),
                    inside[:, :, band[-1] + 1 : band[-1] + 7].mean(),
                )
                < 35
            ):
                continue
            cut = (x + at) / w
            panels = [
                tighten((active[0], active[1], cut, active[3]), gray),
                tighten((cut, active[1], active[2], active[3]), gray),
            ]
            left_hosts = sum(any(fx + fw / 2 < cut * w for fx, fy, fw, fh in row) for row in faces)
            right_hosts = sum(
                any(fx + fw / 2 >= cut * w for fx, fy, fw, fh in row) for row in faces
            )
            if left_hosts >= max(2, 0.6 * len(faces)) and not right_hosts:
                panels.reverse()
            return ("stack", *panels)
    fraction = (1080 / height) / (dimensions[0] / dimensions[1])
    inset = inset_layout(sample, faces)
    if inset:
        return ("stack", tighten(inset[1], gray), tighten(inset[2], gray))
    center = choose_crop(gray, fraction)
    if center is not None:
        return ("crop", window_at(center, fraction))
    # A consistent face is a useful anchor only when surrounding text or HUD detail is sparse.
    singles = [row[0] for row in faces if len(row) == 1]
    if len(singles) >= max(2, len(sample) * 0.7) and all(len(row) <= 1 for row in faces):
        centers = [(fx + fw / 2) / w for fx, fy, fw, fh in singles]
        box = window_at(float(np.median(centers)), fraction)
        edges = np.mean(np.abs(np.diff(gray.astype(np.float32), axis=2)), axis=(0, 1))
        if (
            max(centers) - min(centers) < 0.12
            and edges[round(box[0] * w) : round(box[2] * w)].sum() > 0.58 * edges.sum()
        ):
            return ("crop", box)
    return ("contain", active)


def window_at(center, fraction):
    fraction = min(1, fraction)
    left = min(max(0, center - fraction / 2), 1 - fraction)
    return (left, 0.0, left + fraction, 1.0)


def validate_box(value):
    if (
        not isinstance(value, list)
        or len(value) != 4
        or any(type(v) not in (int, float) or not np.isfinite(v) for v in value)
    ):
        return None
    x, y, r, b = value
    return (
        tuple(value)
        if 0 <= x < r <= 1 and 0 <= y < b <= 1 and r - x >= 0.12 and b - y >= 0.12
        else None
    )


def visual_layout(frames):
    schema = object_schema(
        {
            "layout": {"type": "string", "enum": ["contain", "stack", "crop"]},
            "regions": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
        }
    )
    result = review(
        "gpt-6.1-terra",
        "Choose a stable phone layout. Preserve readable text and HUDs. For "
        "reaction panels return stack with the reacted-to content first and hosts second. For "
        "a single safe subject return crop. For uncertainty return contain. Use normalized "
        "[left,top,right,bottom] rectangles.",
        {},
        [frames[len(frames) // 2]],
        schema,
    )
    if not isinstance(result, dict) or result.get("layout") not in ("crop", "stack"):
        return None
    boxes = result.get("regions")
    if not isinstance(boxes, list) or len(boxes) != (2 if result["layout"] == "stack" else 1):
        return None
    regions = [validate_box(v) for v in boxes]
    if not all(regions) or (len(regions) == 2 and regions[0] == regions[1]):
        return None
    return (result["layout"], *regions)


def shot_plan(source, start, end, dimensions, height, settings):
    override = settings.get("panels")
    if override in ("left", "right"):
        raw = settings.get("divider", 0.5)
        split = min(0.8, max(0.2, raw)) if type(raw) in (float, int) else 0.5
        sides = [(0.0, 0.0, split, 1.0), (split, 0.0, 1.0, 1.0)]
        return [(start, end, ("stack", *(sides if override == "left" else reversed(sides))))]
    if dimensions[0] / dimensions[1] <= 1080 / height * 1.02:
        return [(start, end, ("contain", FULL))]
    cmd = [
        os.getenv("FFMPEG", "ffmpeg"),
        "-v",
        "error",
        "-nostdin",
        "-ss",
        str(start / 1000),
        "-threads",
        "1",
        "-i",
        str(source),
        "-t",
        str((end - start) / 1000),
        "-an",
        "-map",
        "0:V:0",
        "-filter_threads",
        "1",
        "-vf",
        f"fps={FPS},scale=320:180,format=bgr24",
        "-threads",
        "1",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    frames = np.frombuffer(subprocess.check_output(cmd, timeout=100), np.uint8).reshape(
        -1, 180, 320, 3
    )
    if not len(frames):
        return [(start, end, ("contain", FULL))]
    gray = np.stack(
        [cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (64, 36)) for f in frames]
    ).astype(np.int16)
    change = np.abs(np.diff(gray, axis=0))
    boundaries = [0]
    for index in (
        np.flatnonzero((change.mean(axis=(1, 2)) > 26) & ((change > 30).mean(axis=(1, 2)) > 0.36))
        + 1
    ):
        if index - boundaries[-1] >= FPS and len(frames) - index >= FPS:
            boundaries.append(int(index))
    plan = []
    budget = 2 if enabled() else 0
    for first, last in zip(boundaries, boundaries[1:] + [len(frames)]):
        shot = frames[first:last]
        layout = local_layout(shot, dimensions, height)
        if budget and layout[0] == "contain":
            layout = visual_layout(shot) or layout
            budget -= 1
        finish = end if last == len(frames) else min(end, start + round(last * 1000 / FPS))
        begin = start + round(first * 1000 / FPS)
        if plan and plan[-1][2] == layout:
            plan[-1] = (plan[-1][0], finish, layout)
        elif finish > begin:
            plan.append((begin, finish, layout))
    return plan


def crop_box(box, dimensions):
    w, h = dimensions
    x, y, r, b = [int(v * d / 2) * 2 for v, d in zip(box, (w, h, w, h))]
    return f"crop={max(2, r - x)}:{max(2, b - y)}:{x}:{y}"


def ambient(height, prefix):
    # Keep every pixel of a wide shot in view. Fill spare space from that shot.
    return (
        f"split[{prefix}bg][{prefix}fg];[{prefix}bg]scale=96:{max(2, height // 12)},"
        f"gblur=sigma=9,eq=brightness=-0.08,scale=1080:{height},setsar=1[{prefix}base];"
        f"[{prefix}fg]scale=1080:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        f"setsar=1[{prefix}main];[{prefix}base][{prefix}main]overlay=(W-w)/2:(H-h)/2"
    )


def layout_filter(layout, dimensions, height):
    kind, *boxes = layout
    if kind == "stack":
        aspects = [(b - y) * dimensions[1] / ((r - x) * dimensions[0]) for x, y, r, b in boxes]
        top = 2 * round(height * min(0.68, max(0.38, aspects[0] / sum(aspects))) / 2)
        return (
            "split[panelA][panelB];[panelA]"
            + crop_box(boxes[0], dimensions)
            + ","
            + ambient(top, "a")
            + "[upper];[panelB]"
            + crop_box(boxes[1], dimensions)
            + ","
            + ambient(height - top, "b")
            + "[lower];[upper][lower]vstack=inputs=2,setsar=1"
        )
    crop = crop_box(boxes[0], dimensions)
    if (
        kind == "crop"
        and abs(
            (boxes[0][2] - boxes[0][0])
            * dimensions[0]
            / ((boxes[0][3] - boxes[0][1]) * dimensions[1])
            / (1080 / height)
            - 1
        )
        < 0.05
    ):
        return crop + f",scale=1080:{height},setsar=1"
    return crop + "," + ambient(height, "full") + ",setsar=1"


def prepare_shots(source, plan, dimensions, height, directory):
    # Encode sequentially to bound decoder memory on long, rapidly edited sources.
    directory = Path(directory)
    with (directory / "shots.ffconcat").open("w") as playlist:
        playlist.write("ffconcat version 1.0\n")
        for index, (start, end, layout) in enumerate(plan):
            name = f"shot-{index}.mp4"
            # Round cumulative boundaries to frames to avoid accumulating timestamp drift.
            first = round((start - plan[0][0]) * 30 / 1000)
            last = round((end - plan[0][0]) * 30 / 1000)
            if last <= first:
                continue
            command = [
                os.getenv("FFMPEG", "ffmpeg"),
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-ss",
                str(start / 1000),
                "-threads",
                "1",
                "-i",
                str(source),
                "-an",
                "-map",
                "0:V:0",
                "-filter_threads",
                "1",
                "-vf",
                layout_filter(layout, dimensions, height)
                + ",fps=30,tpad=stop_mode=clone:stop_duration=0.1",
                "-frames:v",
                str(last - first),
                "-c:v",
                "libx264",
                "-threads",
                "1",
                "-preset",
                "ultrafast",
                "-crf",
                "17",
                "-pix_fmt",
                "yuv420p",
                name,
            ]
            subprocess.run(command, cwd=directory, check=True, timeout=180)
            playlist.write(f"file '{name}'\nduration {(last - first) / 30:.9f}\n")
    return directory / "shots.ffconcat"
