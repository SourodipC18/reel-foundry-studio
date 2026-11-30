import copy
import io
import tempfile
import unittest
from pathlib import Path

from acquire import save_media
from commons import candidate


class CommonsImportTests(unittest.TestCase):
    def setUp(self):
        self.key = "abcdefghijk"
        self.title = "Making a movie"
        self.fields = {
            "Artist": {"value": "<span>A Creator</span>"},
            "Credit": {"value": '<a href="https://www.youtube.com/watch?v=abcdefghijk">source</a>'},
            "LicenseUrl": {"value": "https://creativecommons.org/licenses/by/3.0"},
        }
        self.file = dict(extmetadata=self.fields, mime="video/webm", duration=100, size=999,
                         url="https://upload.wikimedia.org/wikipedia/commons/1/12/Making_a_movie.webm",
                         descriptionurl="https://commons.wikimedia.org/wiki/File:Making_a_movie.webm",
                         sha1="a"*40)
        self.page = dict(ns=6, title="File:Making a movie.webm", imageinfo=[self.file],
                         categories=[{"title": "Category:License reviewed by YouTubeReviewBot"}])

    def test_accepts_eligible_record_and_keeps_credit(self):
        result = candidate(self.page, self.key, self.title)
        self.assertEqual(result["attribution_author"], "A Creator")
        self.assertEqual(result["archive_sha1"], self.file["sha1"])

    def test_rejects_unreviewed_disputed_partial_and_mismatched_sources(self):
        for changes in (dict(categories=[]), dict(title="File:Making a movie - excerpt.webm"),
                        dict(categories=self.page["categories"] + [{"title": "Category:Disputed licensing"}])):
            self.assertIsNone(candidate(dict(self.page, **changes), self.key, self.title))
        for field, value in (("LicenseUrl", "https://creativecommons.org/licenses/by-nd/4.0"),
                             ("Credit", '<a href="https://www.youtube.com/watch?v=abcdefghijk&t=30">part</a>'),
                             ("Restrictions", "restricted")):
            page = copy.deepcopy(self.page)
            page["imageinfo"][0]["extmetadata"][field] = {"value": value}
            self.assertIsNone(candidate(page, self.key, self.title))
        self.file["url"] = "https://example.org/wikipedia/commons/1/12/recording.webm"
        self.assertIsNone(candidate(self.page, self.key, self.title))

    def test_publisher_platform_labels_and_alternate_full_links(self):
        self.page["title"] = "File:Deadcore Basics 2 of 3.webm"
        self.fields["Credit"]["value"] = '<a href="https://youtu.be/abcdefghijk?si=abc">source</a>'
        title = "Deadcore - PC/MAC/LINUX - Basics 2/3"
        self.assertIsNotNone(candidate(self.page, self.key, title))
        self.assertIsNone(candidate(self.page, self.key, title+" extended edition"))
        self.fields["Credit"]["value"] += '<a href="https://youtu.be/01234567890">second</a>'
        self.assertIsNone(candidate(self.page, self.key, title))

    def test_wrong_checksum_never_promotes_media(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "checksum"):
                save_media(io.BytesIO(b"bad"), 3, Path(folder), {}, expected_sha1="0"*40)
            self.assertFalse((Path(folder)/"source.mp4").exists())
