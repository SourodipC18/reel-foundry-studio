import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import run
import youtube_source as yt


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.video = {"vcodec": "avc1", "acodec": "none", "protocol": "https", "height": 720,
                      "url": "https://r1.googlevideo.com/video", "filesize": 100}
        self.audio = dict(self.video, vcodec="none", acodec="aac")

    def test_select_streams(self):
        self.assertEqual(yt.select_streams([self.audio, self.video]), [self.video, self.audio])
        for overrides in [{"url": "http://r1.googlevideo.com/video"}, {"has_drm": True},
                          {"url": "https://googlevideo.com.example.org/video"}, {"filesize": yt.MAX_BYTES}]:
            with self.assertRaises(yt.SourceUnavailable):
                yt.select_streams([self.audio, dict(self.video, **overrides)])

    @patch("youtube_source.YoutubeDL")
    @patch("youtube_source.probe_upload")
    def test_download_to_private_manifest(self, probe, downloader):
        track = dict(self.video, acodec="aac")
        downloader.return_value.__enter__.return_value.extract_info.return_value = {
            "id": "abcdefghijk", "extractor_key": "Youtube", "formats": [track], "duration": 30,
            "title": "Title", "uploader": "A creator"}
        probe.return_value = ({"format": {"duration": "30"}, "streams": [{"codec_type": "audio"}]}, True)
        db = Mock()
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "media.mp4").write_bytes(b"media")
            run.import_youtube(db, {"id":"job", "user_id":"user", "video_id":"abcdefghijk"},
                               Path(folder), {}, lambda: None)
        saved = db.update.call_args.kwargs
        self.assertEqual(saved["status"], "ready")
        self.assertEqual(saved["source"]["bytes"], 5)
        self.assertEqual(saved["source"]["catalog"], "YouTube")
        self.assertEqual(db.put.call_args.args[1], b"media")

    @patch("youtube_source.download", side_effect=yt.SourceUnavailable("YouTube declined public access from the studio."))
    def test_blocked_download_offers_attachment(self, download):
        db = Mock()
        run.import_youtube(db, {"video_id":"abcdefghijk"}, None, {}, lambda: None)
        self.assertEqual(db.update.call_args.kwargs["status"], "unavailable")
        self.assertIn("Attach", db.update.call_args.kwargs["detail"])
        db.request.assert_not_called()
