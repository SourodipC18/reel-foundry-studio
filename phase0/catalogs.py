"""Resolve originals from creator-owned, read-only mounted publication catalogs."""
import json
from pathlib import Path


def resolve(registry, creator_url, video_id):
    """Trust an operator-configured registry and the publishers' existing ID indexes."""
    connections = json.loads(Path(registry).read_text())["catalogs"]
    matches = []
    for connection in connections:
        if connection["youtube_channel_url"].rstrip("/") != creator_url.rstrip("/"):
            continue
        root = Path(connection["directory"]).resolve(strict=True)
        index = root / "published.json"
        for asset in json.loads(index.read_text())["videos"]:
            if asset["youtube_id"] == video_id and asset.get("edition") == "published" and asset.get("clip_allowed") is True:
                matches.append((connection, root, asset))
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Multiple approved entries matched this ID. Reconcile the publisher catalogs.")
    connection, root, asset = matches[0]
    path = (root / asset["file"]).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("The asset must be a file inside this creator's mounted archive.")
    return path, {"method": "creator-published ID index on a mounted archive",
                  "catalog": connection["name"], "publisher_asset_id": asset["asset_id"]}
