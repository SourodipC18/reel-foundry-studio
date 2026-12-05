"""Durable, single-job worker. Storage and job writes are fenced by the claim token."""
import argparse
import datetime as dt
import hashlib
from contextlib import contextmanager
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen


PHASE0 = Path(__file__).resolve().parents[1] / "phase0"
sys.path.insert(0, str(PHASE0))
from render import inspect

CHUNK = 16 * 1024 * 1024


class Backend:
    def __init__(self):
        self.origin = (os.getenv("SUPABASE_URL") or os.environ["NEXT_PUBLIC_SUPABASE_URL"]).rstrip("/")
        self.key = os.getenv("SUPABASE_SECRET_KEY") or os.environ["SUPABASE_SERVICE_ROLE_KEY"]

    def request(self, method, path, data=None, content=None, mime="application/json", extra=None, raw=False):
        headers = {"apikey": self.key, "Content-Type": mime, **(extra or {})}
        if self.key.count(".") == 2:
            headers["Authorization"] = "Bearer " + self.key
        body = json.dumps(data).encode() if data is not None else content
        req = Request(self.origin + path, data=body, method=method, headers=headers)
        with urlopen(req, timeout=60) as res:
            payload = res.read()
            return payload if raw else json.loads(payload) if payload else None

    def update(self, job, **fields):
        table, identifier = ("source_analyses", "job_id") if "job_id" in job else ("render_jobs", "id")
        if "reel_id" in job:
            table, identifier = "reels", "reel_id"
        if "edit_id" in job:
            table, identifier = "edit_renders", "edit_id"
        query = urlencode({identifier: "eq."+job[identifier], "lease": "eq."+job["lease"], "select": identifier})
        now = dt.datetime.now(dt.timezone.utc)
        fields["updated_at"] = now.isoformat()
        fields["lease_until"] = (now + dt.timedelta(minutes=3)).isoformat() if fields.get("lease", True) else None
        rows = self.request("PATCH", f"/rest/v1/{table}?"+query, fields, extra={"Prefer":"return=representation"})
        if not rows:
            raise RuntimeError("Claim no longer belongs to this worker.")

    def reserve(self, objects):
        try:
            self.request("POST", "/rest/v1/rpc/reserve_outputs", {"p_objects": objects})
        except HTTPError as exc:
            if b"900 MiB" in exc.read():
                raise ValueError("The 900 MiB studio storage limit has been reached.") from exc
            raise

    def put(self, key, content, mime):
        self.request("POST", "/storage/v1/object/foundry-media/"+key, content=content, mime=mime,
                     extra={"x-upsert":"true"})


@contextmanager
def hold_lease(db, job):
    lost = threading.Event()
    done = threading.Event()
    def heartbeat():
        while not done.wait(30):
            try:
                db.update(job)
            except Exception:
                lost.set()
                return
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    def check():
        if lost.is_set():
            raise RuntimeError("Worker lease could not be renewed.")

    try:
        yield check
    finally:
        done.set()
        thread.join(2)


def process(db, job):
    with hold_lease(db, job) as check:
        process_render(db, job, check)


def process_upload(db, job, target, check):
    attachment = job.get("source") or {}
    size = job.get("upload_bytes") or attachment["attachment_bytes"]
    prefix = attachment.get("attachment_prefix") or f"{job['user_id']}/{job['id']}/upload/"
    keys = [f"{prefix}source-{i:04d}" for i, _ in enumerate(range(0, size, CHUNK))]
    digest = hashlib.sha256()
    remaining = size
    with target.open("wb") as file:
        for key in keys:
            check()
            chunk = db.request("GET", "/storage/v1/object/foundry-media/"+key, raw=True)
            if len(chunk) != min(remaining, CHUNK):
                raise ValueError("The uploaded video is incomplete.")
            remaining -= len(chunk)
            digest.update(chunk)
            file.write(chunk)
    from upload_video import normalize, probe_upload, validate_duration

    probe, browser_compatible = probe_upload(target)
    duration = validate_duration(probe)
    checksum = digest.hexdigest()
    if not browser_compatible:
        db.update(job, status="rendering", detail="Preparing the video for browser playback.")
        converted = target.with_name("normalized.mp4")
        probe = normalize(target, converted, duration)
        keys, size, checksum = store_source(db, job, converted, check)
    check()
    creator = job.get("creator") if job.get("video_id") else None
    db.update(job, status="ready", creator=creator or "Video upload", detail=None,
              source={**attachment, "parts": keys, "bytes": size, "sha256": checksum,
                      "source_probe": probe, "attribution": "Owner-provided video"}, lease=None)


def store_source(db, job, path, check):
    size = path.stat().st_size
    with path.open("rb") as file:
        checksum = hashlib.file_digest(file, "sha256").hexdigest()
    prefix = f"{job['user_id']}/{job['id']}/normalized-{checksum}"
    objects = {f"{prefix}/source-{i:04d}": min(CHUNK, size-offset)
               for i, offset in enumerate(range(0, size, CHUNK))}
    check()
    db.update(job, status="saving", detail="Saving the playable source.")
    db.reserve(objects)
    with path.open("rb") as file:
        for key, length in objects.items():
            check()
            db.put(key, file.read(length), "application/octet-stream")
    return list(objects), size, checksum


def import_youtube(db, job, folder, meta, check):
    from youtube_source import SourceUnavailable, download
    from managed import submit_if_enabled

    def report(message):
        check()
        db.update(job, detail=message)

    try:
        path, probe, meta = download(job["video_id"], folder, report)
    except SourceUnavailable as exc:
        check()
        detail = submit_if_enabled(db, job) or (str(exc) + " Attach a video file to this project to continue.")
        db.update(job, **meta, status="unavailable", detail=detail, lease=None)
        return
    keys, size, checksum = store_source(db, job, path, check)
    check()
    watch = "https://www.youtube.com/watch?v=" + job["video_id"]
    db.update(job, **meta, status="ready", detail=None, lease=None,
              source={"parts": keys, "bytes": size, "sha256": checksum, "source_probe": probe,
                      "catalog": "YouTube", "watch_url": watch, "attribution": meta["creator"] + " | " + watch})


def process_render(db, job, check):
    try:
        with tempfile.TemporaryDirectory() as temp:
            if job.get("upload_bytes") or (job.get("source") or {}).get("attachment_bytes"):
                process_upload(db, job, Path(temp) / "source.mp4", check)
                return
            folder = Path(temp) / "source"
            env = dict(os.environ)
            # Only this workspace's operator-configured private catalog may be used.
            env.pop("CREATOR_CATALOGS", None)
            connection = json.loads(env.get("WORKSPACE_CATALOGS", "{}")).get(job["user_id"])
            if connection:
                env["CREATOR_CATALOGS"] = connection
            try:
                result = subprocess.run([sys.executable, str(PHASE0/"acquire.py"),
                    "https://youtu.be/"+job["video_id"], "--run", str(folder)], env=env,
                    stdout=subprocess.DEVNULL, timeout=1800)
                receipt = json.loads((folder/"acquisition.json").read_text())
                acquired = result.returncode == 0
            except subprocess.TimeoutExpired:
                receipt, acquired = {}, False
            check()
            meta = {"title":receipt.get("title"), "creator":receipt.get("creator")}
            if not acquired:
                import_youtube(db, job, Path(temp), meta, check)
                return
            source = folder/"source.mp4"
            duration = float(inspect(source)["format"]["duration"])
            if not 15 <= duration <= 7201:
                raise ValueError("The source must run between 15 seconds and 120 minutes.")
            db.update(job, **meta, status="rendering")
            subprocess.run([sys.executable, str(PHASE0/"render.py"), str(folder)], check=True, timeout=600)
            db.update(job, status="saving")
            prefix = f"{job['user_id']}/{job['id']}/{receipt['sha256']}"
            export = f"{prefix}/excerpt.mp4"
            size = source.stat().st_size
            objects = {f"{prefix}/source-{i:04d}": min(CHUNK, size-offset)
                       for i, offset in enumerate(range(0, size, CHUNK))}
            objects[export] = (folder/"excerpt.mp4").stat().st_size
            db.reserve(objects)
            keys = []
            with source.open("rb") as reader:
                for index, chunk in enumerate(iter(lambda:reader.read(CHUNK), b"")):
                    check()
                    key = f"{prefix}/source-{index:04d}"
                    db.put(key, chunk, "application/octet-stream")
                    keys.append(key)
            check()
            db.put(export,(folder/"excerpt.mp4").read_bytes(),"video/mp4")
            manifest = json.loads((folder/"verification.json").read_text())
            manifest.update(parts=keys)
            detail = None
            if receipt.get("catalog") == "Wikimedia Commons":
                detail = f"Source: Wikimedia Commons. Credit: {receipt['attribution_author']}. License: {receipt['license']}."
            db.update(job, status="ready", detail=detail, source=manifest, export_key=export, lease=None)
    except Exception as exc:
        if isinstance(exc, ValueError):
            detail = str(exc) if str(exc).startswith(("Source acquisition", "The source must", "The 900 MiB", "The uploaded video")) else "Invalid source or catalog response."
        else:
            detail = "The worker could not complete this render. Retry the source."
        print("Job failed", job["id"], type(exc).__name__, flush=True)
        db.update(job, status="failed", detail=detail, lease=None)


def restore_source(db, manifest, target, check):
    digest = hashlib.sha256()
    written = 0
    with target.open("wb") as output:
        for key in manifest["parts"]:
            check()
            chunk = db.request("GET", "/storage/v1/object/foundry-media/"+key, raw=True)
            written += len(chunk)
            if written > manifest["bytes"] or len(chunk) > CHUNK:
                raise ValueError("Stored source has an unexpected size.")
            digest.update(chunk)
            output.write(chunk)
    if written != manifest["bytes"] or digest.hexdigest() != manifest["sha256"]:
        raise ValueError("Stored source did not pass integrity verification.")


def process_analysis(db, job):
    from analyze import scan

    with hold_lease(db, job) as check, tempfile.TemporaryDirectory() as temp:
        try:
            directory = Path(temp)
            source = directory / "source.mp4"
            restore_source(db, job["source"], source, check)
            info = inspect(source)
            duration = round(float(info["format"]["duration"]) * 1000)
            has_audio = any(stream["codec_type"] == "audio" for stream in info["streams"])
            started = time.monotonic()

            def advance(stage, progress, checkpoint, detail):
                check()
                snapshot = {"checkpoint": checkpoint} if checkpoint is not None else {}
                db.update(job, status=stage, progress=progress, detail=detail, **snapshot)

            result = scan(source, duration, has_audio, directory, advance, job["checkpoint"])
            check()
            result["coverage"]["elapsed_scan_seconds"] = round(time.monotonic() - started, 1)
            if job["source"].get("catalog") == "Wikimedia Commons":
                result["coverage"]["public_source_url"] = job["source"]["media_url"]
            detail = None
            if len(result["candidates"]) < 10:
                detail = "This source yielded fewer than ten distinct passages with enough dialogue or action."
            db.update(job, **result, detail=detail, status="ready", progress=100, checkpoint=None, lease=None)
        except Exception as exc:
            print("Source analysis failed", job["job_id"], type(exc).__name__, str(exc)[:180], flush=True)
            db.update(job, status="failed", detail="Analysis was interrupted. Retry to resume saved coverage.", lease=None)


def process_reel(db, job, folder):
    from reels import render_reel
    with hold_lease(db, job) as check:
        try:
            manifest = job["source"]
            source = folder / manifest["sha256"]
            if not source.exists():
                for old in folder.iterdir():
                    if old.is_file():
                        old.unlink()
                partial = folder / "restoring"
                restore_source(db, manifest, partial, check)
                partial.rename(source)
            with tempfile.TemporaryDirectory(dir=folder) as output:
                dest = Path(output)
                doc = job.get("document")
                stream_info = manifest["source_probe"]["streams"]
                source_has_audio = any(stream["codec_type"] == "audio" for stream in stream_info)
                if "edit_id" in job:
                    from edit_render import waveform, render_edit
                    if job["needs_wave"]:
                        db.request("POST","/rest/v1/editor_waves",{"job_id":job["job_id"],"peaks":waveform(source) if source_has_audio else [0]},
                                   extra={"Prefer":"resolution=ignore-duplicates"})
                    if doc is None:
                        db.update(job,status="ready",lease=None)
                        return
                settings = doc or job["candidate"].get("render_settings", {})
                duration = (sum(b-a for a,b in doc["sections"]) if doc else job["candidate"]["end_ms"]-job["candidate"]["start_ms"])/1000
                game = None
                if settings.get("game_key"):
                    game = dest/"gameplay"
                    game.write_bytes(db.request("GET","/storage/v1/object/foundry-gameplay/"+settings["game_key"],raw=True))
                    with game.open("rb") as header:
                        signature = header.read(12)
                    if signature[4:8] != b"ftyp" and not signature.startswith(bytes.fromhex("1a45dfa3")):
                        raise ValueError("Gameplay must be an MP4 or WebM.")
                    game_info = inspect(game)
                    if not any(stream["codec_type"]=="video" for stream in game_info["streams"]):
                        raise ValueError("Gameplay must contain a video stream.")
                    settings["game_has_audio"]=any(s["codec_type"]=="audio" for s in game_info["streams"])
                    if not settings.get("loop") and float(game_info["format"]["duration"])<duration:
                        game = None
                video = next(stream for stream in inspect(source)["streams"] if stream["codec_type"]=="video"
                             and not stream.get("disposition", {}).get("attached_pic"))
                dimensions = (video["width"],video["height"])
                rotation = next((side["rotation"] for side in video.get("side_data_list", []) if "rotation" in side),
                                video.get("tags", {}).get("rotate", 0))
                if round(float(rotation)) % 180 == 90:
                    dimensions = dimensions[::-1]
                credit = manifest.get("attribution", "") + " | Reel with timed captions"
                previous_progress = 0

                def publish(progress):
                    nonlocal previous_progress
                    if progress > previous_progress:
                        check()
                        db.update(job, progress=progress)
                        previous_progress = progress

                def stage(name):
                    publish({"layouts": 5, "encoding": 10}[name])

                def report(ms):
                    progress = min(95, 10 + round(85 * ms / (duration * 1000)))
                    if progress >= previous_progress + 3:
                        publish(progress)

                if doc:
                    captions = render_edit(source, dest, doc, job["words"], credit, game, dimensions, report,
                                           source_has_audio=source_has_audio, stage=stage)
                else:
                    captions = render_reel(source, dest, job["candidate"], job["words"], credit, game,
                                           dimensions, report, source_has_audio=source_has_audio, stage=stage)
                publish(96)
                info = inspect(dest/"reel.mp4")
                if abs(float(info["format"]["duration"])-duration) > .15:
                    raise ValueError("Reel duration does not match the selected passage.")
                check()
                prefix = manifest["parts"][0].rsplit("/",1)[0] + "/reels/" + job["reel_id"] + "/" + job["lease"]
                mp4, srt = prefix+".mp4", prefix+".srt" if captions else None
                objects = {mp4: (dest/"reel.mp4").stat().st_size}
                if srt:
                    objects[srt] = (dest/"captions.srt").stat().st_size
                db.reserve(objects)
                publish(98)
                db.put(mp4,(dest/"reel.mp4").read_bytes(),"video/mp4")
                if srt:
                    db.put(srt,(dest/"captions.srt").read_bytes(),"text/plain")
                db.update(job,status="ready",export_key=mp4,subtitle_key=srt,lease=None)
        except Exception as exc:
            print("Reel render failed", job["reel_id"], type(exc).__name__, flush=True)
            db.update(job,status="failed",lease=None)


def supervise(db, queue, job, cache):
    table, primary = {
        "render": ("render_jobs", "id"), "analysis": ("source_analyses", "job_id"),
        "reel": ("reels", "reel_id"), "edit": ("edit_renders", "edit_id")
    }[queue]
    query = urlencode({primary: "eq."+job[primary], "lease": "eq."+job["lease"], "select": primary})
    with tempfile.TemporaryFile(mode="w+") as payload:
        json.dump(job, payload)
        payload.seek(0)
        child = subprocess.Popen([sys.executable, __file__, "--execute", queue, "--cache", str(cache)],
                                 stdin=payload, start_new_session=True)
        try:
            while True:
                try:
                    child.wait(timeout=5)
                    return
                except subprocess.TimeoutExpired:
                    if not db.request("GET", f"/rest/v1/{table}?"+query):
                        return
        finally:
            # Include FFmpeg, source downloads and model subprocesses in cancellation.
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--execute", choices=["render", "analysis", "reel", "edit"])
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    db = Backend()
    if args.execute:
        job = json.load(sys.stdin)
        if args.execute == "render":
            process(db, job)
        elif args.execute == "analysis":
            process_analysis(db, job)
        else:
            process_reel(db, job, args.cache)
        return
    with tempfile.TemporaryDirectory() as cache:
        run_worker(db, Path(cache), args.once)


def clean_uploads_and_projects(db):
    for upload in db.request("POST", "/rest/v1/rpc/expired_source_uploads", {}):
        db.request("DELETE", "/storage/v1/object/foundry-media", {"prefixes": upload["parts"]})
        db.request("PATCH", "/rest/v1/render_jobs?id=eq."+upload["id"],
                   {"detail": "MP4 upload expired. Select the file and upload it again."})
    for project in db.request("POST", "/rest/v1/rpc/next_project_cleanup", {}):
        if project["parts"]:
            db.request("DELETE", "/storage/v1/object/foundry-media", {"prefixes": project["parts"]})
        db.request("POST", "/rest/v1/rpc/complete_project_cleanup", {"p_job": project["id"]})


def run_worker(db, cache, once):
    next_cleanup = 0
    while True:
        try:
            if time.monotonic() >= next_cleanup:
                next_cleanup = time.monotonic() + 90
                try:
                    clean_uploads_and_projects(db)
                except (OSError, ValueError) as exc:
                    print("Storage cleanup deferred", type(exc).__name__, flush=True)
            for queue in ("render", "analysis", "reel", "edit"):
                rows = db.request("POST", "/rest/v1/rpc/claim_"+queue, {})
                if rows:
                    supervise(db, queue, rows[0], cache)
                    break
            if once:
                return
            time.sleep(1 if rows else 8)
        except (OSError, RuntimeError, ValueError) as exc:
            if once:
                raise
            print("Worker requests paused", type(exc).__name__, getattr(exc,"code",""), flush=True)
            time.sleep(15)


if __name__ == "__main__":
    main()
