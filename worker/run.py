"""Durable, single-job worker. Storage and job writes are fenced by the claim token."""
import argparse
import datetime as dt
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
from urllib.error import HTTPError

PHASE0 = Path(__file__).resolve().parents[1] / "phase0"
sys.path.insert(0, str(PHASE0))
from render import inspect

CHUNK = 16 * 1024 * 1024


class Backend:
    def __init__(self):
        self.origin = (os.getenv("SUPABASE_URL") or os.environ["NEXT_PUBLIC_SUPABASE_URL"]).rstrip("/")
        self.key = os.getenv("SUPABASE_SECRET_KEY") or os.environ["SUPABASE_SERVICE_ROLE_KEY"]

    def request(self, method, path, data=None, content=None, mime="application/json", extra=None):
        headers = {"apikey": self.key, "Content-Type": mime, **(extra or {})}
        if self.key.count(".") == 2:
            headers["Authorization"] = "Bearer " + self.key
        body = json.dumps(data).encode() if data is not None else content
        req = Request(self.origin + path, data=body, method=method, headers=headers)
        with urlopen(req, timeout=60) as res:
            payload = res.read()
            return json.loads(payload) if payload else None

    def update(self, job, **fields):
        query = urlencode({"id": "eq."+job["id"], "lease": "eq."+job["lease"], "select":"id"})
        now = dt.datetime.now(dt.timezone.utc)
        fields["updated_at"] = now.isoformat()
        fields["lease_until"] = (now + dt.timedelta(minutes=3)).isoformat() if fields.get("lease", True) else None
        rows = self.request("PATCH", "/rest/v1/render_jobs?"+query, fields, extra={"Prefer":"return=representation"})
        if not rows:
            raise RuntimeError("Claim no longer belongs to this worker.")

    def put(self, key, content, mime):
        self.request("POST", "/storage/v1/object/foundry-media/"+key, content=content, mime=mime,
                     extra={"x-upsert":"true"})


def process(db, job):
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
                db.update(job, **meta, status="unavailable", detail="No connected catalog has the approved full edit for this video.", lease=None)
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
            db.update(job, status="ready", source=manifest, export_key=export, lease=None)
    except Exception as exc:
        if isinstance(exc, ValueError):
            detail = str(exc) if str(exc).startswith(("Source acquisition", "The source must")) else "Invalid source or catalog response."
        else:
            detail = "The worker could not complete this render. Retry the source."
        print("Job failed", job["id"], type(exc).__name__, flush=True)
        db.update(job, status="failed", detail=detail, lease=None)
    finally:
        done.set()
        thread.join(2)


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
            if args.once:
                return
            time.sleep(1 if rows else 10)
        except (OSError, RuntimeError, ValueError) as exc:
            if args.once:
                raise
            print("Worker requests paused", type(exc).__name__, getattr(exc,"code",""), flush=True)
            time.sleep(15)


if __name__ == "__main__":
    main()
