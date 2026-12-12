"""Loopback-only studio and durable single-worker queue."""
import argparse
import fcntl
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import traceback
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SQLITE_DEFAULT = Path.home() / "Library/Application Support/Reel Foundry"
MAX_UPLOAD = 256 * 1024 * 1024


def youtube_id(value):
    url = urlsplit(value.strip())
    if url.scheme != "https" or url.username or url.password or url.port is not None:
        raise ValueError("Paste an HTTPS YouTube video link.")
    if url.hostname == "youtu.be":
        key = url.path.strip("/")
    elif url.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if url.path == "/watch":
            values = parse_qs(url.query).get("v", [])
            key = values[0] if len(values) == 1 else ""
        else:
            match = re.fullmatch(r"/(?:shorts|live)/([^/]+)/?", url.path)
            key = match[1] if match else ""
    else:
        key = ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
        raise ValueError("Paste a YouTube video link.")
    return key


class Studio:
    def __init__(self, directory):
        self.directory = directory
        self.scratch = directory / "render-work"
        self.scratch.mkdir(mode=0o700, exist_ok=True)
        for abandoned in self.scratch.iterdir():
            if abandoned.is_dir() and not abandoned.is_symlink() and abandoned.name.startswith("reel-"):
                shutil.rmtree(abandoned)
        self.wake = threading.Event()
        with self.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, count INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued', progress INTEGER NOT NULL DEFAULT 0,
                detail TEXT NOT NULL DEFAULT 'Waiting for the local renderer.',
                checkpoint TEXT, result TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP
            )""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            if "video_id" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN video_id TEXT")
            db.execute("UPDATE jobs SET status='queued', detail='Resuming saved work.' WHERE status='running'")
            db.execute("""CREATE TABLE IF NOT EXISTS edits (
                job_id TEXT NOT NULL, position INTEGER NOT NULL, revision INTEGER NOT NULL,
                document TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (job_id,position,revision)
            )""")
            db.execute("UPDATE edits SET status='queued' WHERE status='running'")

    @contextmanager
    def database(self):
        db = sqlite3.connect(self.directory / "studio.sqlite3")
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def projects(self):
        with self.database() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, title, status, progress, detail, video_id FROM jobs ORDER BY rowid DESC"
            )]

    def exports(self, project_id):
        folder = self.directory / project_id
        for reel in sorted(folder.glob("[0-9][0-9]/reel.mp4")):
            metadata = reel.with_name("clip.json")
            if metadata.is_file():
                yield {
                    **json.loads(metadata.read_text()),
                    "number": int(reel.parent.name),
                    "versions": self.versions(project_id, int(reel.parent.name)),
                    "captions": bool(reel.with_name("captions.srt").stat().st_size),
                }

    def versions(self, job_id, position):
        with self.database() as db:
            rows = db.execute("SELECT revision,status,progress FROM edits WHERE job_id=? AND position=? "
                              "ORDER BY revision DESC", (job_id, position)).fetchall()
        folder = self.directory / job_id / f"{position:02d}"
        return [{**row, "captions": (folder / f'v{row["revision"]}' / "captions.srt").exists()
                 and (folder / f'v{row["revision"]}' / "captions.srt").stat().st_size > 0} for row in rows]

    def editor_context(self, job_id, position):
        if not (self.directory / job_id / f"{position:02d}" / "reel.mp4").is_file():
            raise ValueError("This reel is not ready.")
        with self.database() as db:
            job = db.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
            version = db.execute("SELECT document FROM edits WHERE job_id=? AND position=? ORDER BY revision DESC LIMIT 1",
                                 (job_id, position)).fetchone()
        result = json.loads(job["result"])
        candidate = result["candidates"][position - 1]
        default = {"sections": [[candidate["start_ms"], candidate["end_ms"]]], "changes": [],
                   "style": "bold", "frame": "auto", "caption_y": 40, "caption_auto": True, "volume": 1}
        return result, json.loads(version["document"]) if version else default

    def queue_edit(self, job_id, position, data):
        from edits import validate_edit
        result, _ = self.editor_context(job_id, position)
        document = validate_edit(data, result)
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT revision,status,document FROM edits WHERE job_id=? AND position=? "
                                "ORDER BY revision DESC LIMIT 1", (job_id, position)).fetchone()
            encoded = json.dumps(document)
            if latest and latest["status"] in ("queued", "running"):
                if latest["document"] == encoded:
                    return latest["revision"]
                raise ValueError("Wait for the current edit to finish.")
            revision = latest["revision"] + 1 if latest else 1
            db.execute("INSERT INTO edits (job_id,position,revision,document) VALUES (?,?,?,?)",
                       (job_id, position, revision, encoded))
        self.wake.set()
        return revision

    def update_edit(self, edit, status, progress):
        with self.database() as db:
            db.execute("UPDATE edits SET status=?, progress=? WHERE job_id=? AND position=? AND revision=?",
                       (status, progress, edit["job_id"], edit["position"], edit["revision"]))

    def submit(self, stream, length, title, count):
        project_id = uuid.uuid4().hex
        folder = self.directory / project_id
        folder.mkdir(mode=0o700)
        try:
            with (folder / "source.mp4").open("xb") as file:
                while length:
                    block = stream.read(min(length, 1024 * 1024))
                    if not block:
                        raise ValueError("The upload was interrupted.")
                    file.write(block)
                    length -= len(block)
            with self.database() as db:
                db.execute("INSERT INTO jobs (id,title,count) VALUES (?,?,?)", (project_id, title, count))
        except BaseException:
            shutil.rmtree(folder)
            raise
        self.wake.set()
        return project_id

    def submit_link(self, url, count):
        key = youtube_id(url)
        project_id = uuid.uuid4().hex
        folder = self.directory / project_id
        folder.mkdir(mode=0o700)
        try:
            with self.database() as db:
                db.execute("INSERT INTO jobs (id,title,count,video_id) VALUES (?,?,?,?)",
                           (project_id, f"YouTube video {key}", count, key))
        except BaseException:
            folder.rmdir()
            raise
        self.wake.set()
        return project_id

    def attach(self, project_id, stream, length):
        folder = self.directory / project_id
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as upload:
            temporary = Path(upload.name)
            try:
                while length:
                    block = stream.read(min(length, 1024 * 1024))
                    if not block:
                        raise ValueError("The upload was interrupted.")
                    upload.write(block)
                    length -= len(block)
                upload.flush()
                with self.database() as db:
                    changed = db.execute(
                        "UPDATE jobs SET status='queued', progress=0, detail='Video attached. Waiting for the renderer.' "
                        "WHERE id=? AND status='needs_source'", (project_id,)
                    ).rowcount
                    if not changed:
                        raise ValueError("This project no longer needs a source.")
                    temporary.replace(folder / "source.mp4")
            finally:
                temporary.unlink(missing_ok=True)
        self.wake.set()

    def update(self, job, status, progress, detail):
        with self.database() as db:
            db.execute("UPDATE jobs SET status=?, progress=?, detail=? WHERE id=?",
                       (status, progress, detail, job["id"]))

    def work(self):
        while True:
            self.wake.clear()
            with self.database() as db:
                job = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if job is None:
                with self.database() as db:
                    edit = db.execute("SELECT edits.*,jobs.result,jobs.title FROM edits JOIN jobs ON jobs.id=edits.job_id "
                                      "WHERE edits.status='queued' ORDER BY edits.rowid LIMIT 1").fetchone()
                if edit:
                    from edits import render_revision
                    self.update_edit(edit, "running", 0)
                    try:
                        render_revision(self, edit)
                        self.update_edit(edit, "ready", 100)
                    except Exception:
                        traceback.print_exc()
                        self.update_edit(edit, "failed", 0)
                else:
                    self.wake.wait(timeout=5)
                continue
            try:
                self.process(job)
            except Exception:
                traceback.print_exc()
                self.update(job, "failed", 0, "Processing failed. Check the video and use Retry.")

    def process(self, job):
        from analyze import scan
        from reels import render_reel
        from render import inspect
        from edits import source_details

        folder = self.directory / job["id"]
        source = folder / "source.mp4"
        self.update(job, "running", job["progress"], "Checking the stored video.")
        if not source.is_file() and job["video_id"]:
            from youtube_source import SourceUnavailable, download
            try:
                with tempfile.TemporaryDirectory(prefix="reel-", dir=self.scratch) as work:
                    media, _, metadata = download(job["video_id"], Path(work),
                                                  lambda detail: self.update(job, "running", 0, detail))
                    media.replace(source)
                with self.database() as db:
                    db.execute("UPDATE jobs SET title=? WHERE id=?", (metadata["title"], job["id"]))
            except SourceUnavailable as exc:
                self.update(job, "needs_source", 0, f"{exc} Attach an MP4 to continue.")
                return
        if not source.is_file() or source.stat().st_size < 12:
            raise ValueError("Missing or incomplete source.")
        with source.open("rb") as file:
            if file.read(12)[4:8] != b"ftyp":
                raise ValueError("Expected an MP4 file.")
        duration, has_audio, dimensions = source_details(source)

        def advance(stage, percent, checkpoint, detail):
            with self.database() as db:
                db.execute("""UPDATE jobs SET progress=?, detail=?, checkpoint=coalesce(?,checkpoint)
                              WHERE id=?""", (round(percent * .64), detail,
                                              json.dumps(checkpoint) if checkpoint else None, job["id"]))

        if job["result"]:
            result = json.loads(job["result"])
        else:
            with tempfile.TemporaryDirectory(prefix="reel-", dir=self.scratch) as work:
                previous = json.loads(job["checkpoint"]) if job["checkpoint"] else None
                result = scan(source, duration, has_audio, Path(work), advance, previous)
            with self.database() as db:
                db.execute("UPDATE jobs SET result=?, checkpoint=NULL WHERE id=?",
                           (json.dumps(result), job["id"]))
        candidates = result["candidates"][:job["count"]]
        for position, candidate in enumerate(candidates, 1):
            destination = folder / f"{position:02d}"
            if destination.is_dir():
                continue
            detail = f"Rendering reel {position} of {len(candidates)}."
            start_progress = 64 + round(35 * (position - 1) / len(candidates))
            self.update(job, "running", start_progress, detail)
            candidate = {**candidate, "render_settings": {"style": "bold", "frame": "auto"}}
            duration_s = (candidate["end_ms"] - candidate["start_ms"]) / 1000

            def report(milliseconds):
                progress = 64 + round(35 * (position - 1 + min(1, milliseconds / (1000 * duration_s))) / len(candidates))
                self.update(job, "running", progress, detail)

            with tempfile.TemporaryDirectory(prefix="reel-", dir=self.scratch) as work:
                work = Path(work)
                render_reel(source, work, candidate, result["transcript"]["words"], job["title"],
                            dimensions=dimensions, report=report, source_has_audio=has_audio)
                if abs(float(inspect(work / "reel.mp4")["format"]["duration"]) - duration_s) > .15:
                    raise ValueError("Unexpected export duration.")
                final = work / "export"
                final.mkdir()
                for name in ("reel.mp4", "captions.srt"):
                    (work / name).rename(final / name)
                (final / "clip.json").write_text(json.dumps({
                    "title": candidate["title"], "seconds": round(duration_s, 1)
                }))
                final.rename(destination)
        count = len(candidates)
        detail = f"{count} {'reel' if count == 1 else 'reels'} ready." if count else "No distinct highlights found."
        self.update(job, "ready", 100, detail)


class Handler(BaseHTTPRequestHandler):
    def trusted(self):
        expected = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == expected and self.headers.get("Origin") in (None, "http://" + expected)

    def json_response(self, value, status=200):
        self.respond(json.dumps(value).encode(), "application/json", status)

    def respond(self, value, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(value)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(value)

    def do_GET(self):
        if not self.trusted():
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        studio = self.server.studio
        if path in ("/", "/studio.js", "/studio.css"):
            name, mime = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/studio.js": ("studio.js", "text/javascript"),
                "/studio.css": ("studio.css", "text/css"),
            }[path]
            self.respond((ROOT / "local" / name).read_bytes(), mime)
        elif path == "/api/projects":
            self.json_response([{**job, "reels": list(studio.exports(job["id"]))} for job in studio.projects()])
        elif match := re.fullmatch(r"/api/editor/([0-9a-f]{32})/([0-9]{2})", path):
            try:
                result, doc = studio.editor_context(match[1], int(match[2]))
                indexed = [(i, start, end, text) for i, (start, end, text) in enumerate(result["transcript"]["words"])
                           if any(start < high and end > low for low, high in doc["sections"])]
                self.json_response({"duration": result["duration_ms"], "document": doc, "words": indexed})
            except ValueError as exc:
                self.json_response({"error": str(exc)}, 404)
        elif re.fullmatch(r"/exports/[0-9a-f]{32}/(?:source\.mp4|[0-9]{2}/(?:v[0-9]+/)?(?:reel\.mp4|captions\.srt))", path):
            file = studio.directory / path.removeprefix("/exports/")
            if file.is_file():
                self.serve_media(file, urlsplit(self.path).query == "download")
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def serve_media(self, file, download):
        size = file.stat().st_size
        if not size:
            self.send_error(404)
            return
        byte_range = self.headers.get("Range")
        start, end = 0, size - 1
        if byte_range:
            match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", byte_range)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            first, last = match.groups()
            start = int(first) if first else max(0, size - int(last))
            end = min(end, int(last)) if first and last else end
            if start > end:
                self.send_error(416)
                return
        self.send_response(206 if byte_range else 200)
        self.send_header("Accept-Ranges", "bytes")
        if byte_range:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Type", "video/mp4" if file.suffix == ".mp4" else "text/plain; charset=utf-8")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{file.name}"')
        remaining = end - start + 1
        self.send_header("Content-Length", str(remaining))
        self.end_headers()
        try:
            with file.open("rb") as handle:
                handle.seek(start)
                while remaining:
                    block = handle.read(min(remaining, 1024 * 1024))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            return  # Browsers close old range requests when seeking.

    def do_POST(self):
        if not self.trusted() or self.headers.get("X-Reel-Foundry") != "local":
            self.send_error(403)
            return
        studio = self.server.studio
        retry = re.fullmatch(r"/api/projects/([0-9a-f]{32})/retry", self.path)
        if retry:
            with studio.database() as db:
                changed = db.execute("UPDATE jobs SET status='queued', detail='Resuming saved work.' "
                                     "WHERE id=? AND status='failed'", (retry[1],)).rowcount
            studio.wake.set()
            self.json_response({"queued": bool(changed)}, 200 if changed else 409)
            return
        edit = re.fullmatch(r"/api/editor/([0-9a-f]{32})/([0-9]{2})", self.path)
        if edit:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 128 * 1024:
                    raise ValueError("Invalid edit request.")
                revision = studio.queue_edit(edit[1], int(edit[2]), json.loads(self.rfile.read(length)))
                self.json_response({"revision": revision}, 201)
            except ValueError as exc:
                self.json_response({"error": str(exc)}, 400)
            return
        attachment = re.fullmatch(r"/api/projects/([0-9a-f]{32})/source", self.path)
        if self.path == "/api/links":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 2048:
                    raise ValueError("Paste a YouTube video link.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict) or not isinstance(data.get("url"), str):
                    raise ValueError("Paste a YouTube video link.")
                count = data.get("count")
                if type(count) is not int or not 1 <= count <= 10:
                    raise ValueError("Request 1 to 10 reels.")
                self.json_response({"id": studio.submit_link(data["url"], count)}, 201)
            except ValueError as exc:
                self.json_response({"error": str(exc)}, 400)
            return
        if self.path != "/api/projects" and not attachment:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            count = int(self.headers.get("X-Reel-Count", "5"))
            title = unquote(self.headers.get("X-Video-Name", ""))[:180]
            if not 0 < length <= MAX_UPLOAD or not 1 <= count <= 10 or not title.lower().endswith(".mp4"):
                raise ValueError("Choose an MP4 up to 256 MiB and request 1 to 10 reels.")
            if attachment:
                project_id = attachment[1]
                studio.attach(project_id, self.rfile, length)
            else:
                project_id = studio.submit(self.rfile, length, title, count)
        except (ValueError, OSError) as exc:
            self.json_response({"error": str(exc)}, 400)
            return
        self.json_response({"id": project_id}, 201)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=SQLITE_DEFAULT)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    args.data.mkdir(parents=True, mode=0o700, exist_ok=True)
    for name in ("FFMPEG", "FFPROBE"):
        if not shutil.which(os.environ.get(name, name.lower())):
            parser.error(f"{name} is missing. Run the Mac setup script first.")
    models = args.data / "models"
    os.environ.setdefault("FOUNDRY_WHISPER_MODEL", str(models / "whisper-small"))
    os.environ.setdefault("FOUNDRY_YAMNET_MODEL", str(models / "yamnet.tflite"))
    if not (Path(os.environ["FOUNDRY_WHISPER_MODEL"]) / "model.bin").is_file():
        parser.error("The Whisper model is missing. Run the Mac setup script first.")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["FOUNDRY_GPT_ASSIST"] = "0"
    sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "phase0")]
    with (args.data / "studio.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("This studio is already running. Use the existing browser tab.")
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.studio = Studio(args.data)
            threading.Thread(target=server.studio.work, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}"
            print(f"Reel Foundry is open at {url}. Keep this window open while rendering.", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
