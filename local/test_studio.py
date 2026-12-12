"""Regression checks for local job and export recovery."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from edits import validate_edit
from studio import Studio, youtube_id


class StudioTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.studio = Studio(self.directory)

    def test_link_fallback_reuses_job(self):
        url = "https://youtu.be/0l84cgXqyIs"
        self.assertEqual(youtube_id(url), "0l84cgXqyIs")
        with self.assertRaises(ValueError):
            youtube_id("https://www.youtube.com.example/watch?v=0l84cgXqyIs")
        project = self.studio.submit_link(url, 4)
        self.studio.update({"id": project}, "needs_source", 0, "Import unavailable")
        self.studio.attach(project, io.BytesIO(b"video"), 5)
        self.assertEqual((self.directory / project / "source.mp4").read_bytes(), b"video")
        self.assertEqual(self.studio.projects()[0]["status"], "queued")
        with self.assertRaises(ValueError):
            self.studio.attach(project, io.BytesIO(b"other"), 5)
        self.assertEqual((self.directory / project / "source.mp4").read_bytes(), b"video")

    def test_restart_requeues_running_job_and_revision(self):
        project = self.studio.submit(io.BytesIO(b"video"), 5, "test.mp4", 2)
        published = self.directory / project / "01"
        published.mkdir()
        (published / "reel.mp4").write_bytes(b"finished")
        (published / "captions.srt").write_text("")
        (published / "clip.json").write_text(json.dumps({"title": "Original", "seconds": 2}))
        abandoned = self.studio.scratch / "reel-interrupted"
        abandoned.mkdir()
        (abandoned / "reel.mp4").write_bytes(b"partial")
        with self.studio.database() as db:
            db.execute("UPDATE jobs SET status='running', checkpoint=? WHERE id=?", ("saved-checkpoint", project))
            db.execute("INSERT INTO edits VALUES (?,?,?,?,'running',50)", (project, 1, 1, "{}"))
        restarted = Studio(self.directory)
        self.assertFalse(abandoned.exists())
        self.assertEqual(restarted.projects()[0]["status"], "queued")
        self.assertEqual((published / "reel.mp4").read_bytes(), b"finished")
        self.assertEqual(next(restarted.exports(project))["versions"][0]["status"], "queued")
        with restarted.database() as db:
            self.assertEqual(db.execute("SELECT checkpoint FROM jobs").fetchone()[0], "saved-checkpoint")

    def test_edit_validation(self):
        result = {"duration_ms": 12000, "transcript": {"words": [[500, 1000, "hi"]]}}
        edits = {"sections": [[0, 2000], [3000, 3800]], "style": "bold", "frame": "auto",
                 "caption_y": 40, "volume": 1, "words": {"0": "hello"}}
        self.assertEqual(validate_edit(edits, result)["changes"], [[0, 500, 1000, "hello"]])
        for bad in ({"sections": [[0, 12001]]}, {"volume": float("nan")}, {"words": {"1": "outside"}}):
            with self.assertRaises(ValueError):
                validate_edit({**edits, **bad}, result)


if __name__ == "__main__":
    unittest.main()
