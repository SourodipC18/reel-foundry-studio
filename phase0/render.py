"""Probe both streams, render 15 seconds vertically, and verify a complete decode."""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")


def inspect(path, input_formats=None):
    fields = "format=duration,size:stream=codec_type,codec_name,pix_fmt,width,height,avg_frame_rate,duration:stream_disposition=attached_pic:stream_side_data_list:stream_tags=rotate"
    options = ["-protocol_whitelist", "file,pipe", "-format_whitelist", input_formats] if input_formats else []
    result = subprocess.check_output([FFPROBE, "-v", "error", "-of", "json",
                                      "-show_entries", fields, *options, str(path)], timeout=30)
    return json.loads(result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    started = time.monotonic()
    folder = args.run
    receipt = json.loads((folder / "acquisition.json").read_text())
    if receipt["status"] != "source_downloaded":
        raise SystemExit("A successful acquisition is required.")
    source = folder / "source.mp4"
    info = inspect(source)
    if not {"video", "audio"}.issubset({s["codec_type"] for s in info["streams"]}):
        raise SystemExit("Full source needs video and audio.")
    duration = float(info["format"]["duration"])
    if duration < 15:
        raise SystemExit("Source is shorter than the 15-second experiment excerpt.")
    if "archive_duration_seconds" in receipt and abs(receipt["archive_duration_seconds"] - duration) > 1:
        raise ValueError("Source duration differs from the catalog record.")
    start = min(60, duration - 15)
    excerpt = folder / "excerpt.mp4"
    video_filter = "scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30"
    credit = f"Excerpted and fitted vertically from {receipt['title']} by {receipt.get('attribution_author') or receipt['creator']}. {receipt['watch_url']}"
    if receipt.get("license"):
        credit += f" | {receipt['publisher_page']} | {receipt['license']}"
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-n", "-ss", str(start), "-i", str(source),
                    "-t", "15", "-map", "0:v:0", "-map", "0:a:0", "-vf", video_filter,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                    "-metadata", "comment=" + credit, str(excerpt)], check=True)
    output = inspect(excerpt)
    v, = [s for s in output["streams"] if s["codec_type"] == "video"]
    a, = [s for s in output["streams"] if s["codec_type"] == "audio"]
    if (v["width"], v["height"], v["codec_name"], v["avg_frame_rate"], a["codec_name"]) != (1080, 1920, "h264", "30/1", "aac"):
        raise SystemExit("Unexpected export format.")
    if abs(float(output["format"]["duration"]) - 15) > 0.10:
        raise SystemExit("Unexpected export duration.")
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-xerror", "-i", str(excerpt),
                    "-map", "0:v", "-map", "0:a", "-f", "null", "-"], check=True)
    receipt.update(source_probe=info, export_probe=output, excerpt_start_seconds=start,
                   excerpt_seconds=15, full_excerpt_decoded=True, attribution=credit,
                   render_and_verify_seconds=round(time.monotonic() - started, 2))
    (folder / "verification.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
