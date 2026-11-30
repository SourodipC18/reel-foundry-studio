"""Durable, single-job worker. Storage and job writes are fenced by the claim token."""
import argparse
import datetime as dt
import hashlib
from contextlib import contextmanager
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode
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
        query = urlencode({identifier: "eq."+job[identifier], "lease": "eq."+job["lease"], "select": identifier})
        now = dt.datetime.now(dt.timezone.utc)
        fields["updated_at"] = now.isoformat()
        fields["lease_until"] = (now + dt.timedelta(minutes=3)).isoformat() if fields.get("lease", True) else None
        rows = self.request("PATCH", f"/rest/v1/{table}?"+query, fields, extra={"Prefer":"return=representation"})
        if not rows:
            raise RuntimeError("Claim no longer belongs to this worker.")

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


def process_render(db, job, check):
    try:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "source"
            env = dict(os.environ)
            # Only this workspace's operator-configured private catalog may be used.
            env.pop("CREATOR_CATALOGS", None)
            connection = json.loads(env.get("WORKSPACE_CATALOGS", "{}")).get(job["user_id"])
            if connection:
                env["CREATOR_CATALOGS"] = connection
            result = subprocess.run([sys.executable, str(PHASE0/"acquire.py"),
                "https://youtu.be/"+job["video_id"], "--run", str(folder)], env=env,
                stdout=subprocess.DEVNULL, timeout=1800)
            check()
            receipt = json.loads((folder/"acquisition.json").read_text())
            meta = {"title":receipt.get("title"), "creator":receipt.get("creator")}
            if result.returncode == 2:
                db.update(job, **meta, status="unavailable", detail="No matching licensed public video or approved catalog source was found.", lease=None)
                return
            if result.returncode:
                raise ValueError("Source acquisition failed. Verify the publisher is available, then retry.")
            source = folder/"source.mp4"
            duration = float(inspect(source)["format"]["duration"])
            if not 15 <= duration <= 7201:
                raise ValueError("The source must run between 15 seconds and 120 minutes.")
            db.update(job, **meta, status="rendering")
            subprocess.run([sys.executable, str(PHASE0/"render.py"), str(folder)], check=True, timeout=600)
            db.update(job, status="saving")
            prefix = f"{job['user_id']}/{job['id']}/{receipt['sha256']}"
            keys = []
            with source.open("rb") as reader:
                for index, chunk in enumerate(iter(lambda:reader.read(CHUNK), b"")):
                    check()
                    key = f"{prefix}/source-{index:04d}"
                    db.put(key, chunk, "application/octet-stream")
                    keys.append(key)
            check()
            export = f"{prefix}/excerpt.mp4"
            db.put(export,(folder/"excerpt.mp4").read_bytes(),"video/mp4")
            manifest = json.loads((folder/"verification.json").read_text())
            manifest.update(parts=keys)
            detail = None
            if receipt.get("catalog") == "Wikimedia Commons":
                detail = f"Source: Wikimedia Commons. Credit: {receipt['attribution_author']}. License: {receipt['license']}."
            db.update(job, status="ready", detail=detail, source=manifest, export_key=export, lease=None)
    except Exception as exc:
        if isinstance(exc, ValueError):
            detail = str(exc) if str(exc).startswith(("Source acquisition", "The source must")) else "Invalid source or catalog response."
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

            def advance(stage, progress, checkpoint):
                check()
                snapshot = {"checkpoint": checkpoint} if checkpoint is not None else {}
                db.update(job, status=stage, progress=progress, **snapshot)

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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    db = Backend()
    while True:
        try:
            rows = db.request("POST","/rest/v1/rpc/claim_render",{})
            if rows:
                process(db, rows[0])
            else:
                analysis = db.request("POST", "/rest/v1/rpc/claim_analysis", {})
                if analysis:
                    process_analysis(db, analysis[0])
            if args.once:
                return
            time.sleep(1 if rows else 8)
        except (OSError, RuntimeError, ValueError) as exc:
            if args.once:
                raise
            print("Worker requests paused", type(exc).__name__, getattr(exc,"code",""), flush=True)
            time.sleep(15)


if __name__ == "__main__":
    main()
