import json
import tempfile
import unittest
from pathlib import Path

from catalogs import resolve


class CreatorCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = self.root / "registry.json"
        connections = []
        self.channels = {}
        for creator in ("alpha", "beta"):
            folder = self.root / creator
            folder.mkdir()
            channel = f"https://www.youtube.com/@{creator}"
            self.channels[creator] = channel
            videos = []
            for n in range(2):
                key = f"{creator}{n}".ljust(11, "_")
                file = f"{n}.mp4"
                (folder / file).write_bytes(key.encode())
                videos.append(dict(youtube_id=key, asset_id=f"{creator}-{n}", edition="published", file=file, clip_allowed=True))
            (folder / "published.json").write_text(json.dumps({"videos": videos}))
            connections.append(dict(name=creator, directory=str(folder), youtube_channel_url=channel))
        self.registry.write_text(json.dumps({"catalogs":connections}))

    def test_multiple_channels_and_multiple_videos(self):
        for name, url in self.channels.items():
            for n in range(2):
                key = f"{name}{n}".ljust(11, "_")
                file, evidence = resolve(self.registry, url, key)
                self.assertEqual(file.read_bytes(), key.encode())
                self.assertEqual(evidence["publisher_asset_id"], f"{name}-{n}")

    def test_new_creator_and_wrong_creator(self):
        for url in [self.channels["beta"], "https://www.youtube.com/@new"]:
            self.assertIsNone(resolve(self.registry, url, "alpha0_____"))

    def test_edition_permission_conflict_and_path_checks(self):
        index = self.root / "alpha" / "published.json"
        entry = json.loads(index.read_text())["videos"][0]
        def lookup(rows):
            index.write_text(json.dumps({"videos":rows}))
            return resolve(self.registry, self.channels["alpha"], entry["youtube_id"])
        self.assertIsNone(lookup([dict(entry, edition="rough cut")]))
        self.assertIsNone(lookup([dict(entry, clip_allowed=False)]))
        with self.assertRaises(ValueError):
            lookup([entry, entry])
        with self.assertRaises(ValueError):
            lookup([dict(entry, file="../beta/0.mp4")])


if __name__ == "__main__":
    unittest.main()
