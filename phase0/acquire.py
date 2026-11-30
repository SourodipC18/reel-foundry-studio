"""Research CLI: resolve a YouTube URL against an independent publisher catalog."""
import argparse
import os
import commons
from catalogs import resolve
import hashlib
import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

COURSE = "https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/"
CATALOG = COURSE + "video_galleries/video-lectures/"
ID = r"[A-Za-z0-9_-]{11}"


def video_id(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or parts.port or parts.username or parts.password:
        raise ValueError("Expected an ordinary YouTube watch or shortened link.")
    if parts.hostname in ("www.youtube.com", "youtube.com", "m.youtube.com") and parts.path == "/watch":
        values = parse_qs(parts.query).get("v", [])
        value = values[0] if len(values) == 1 else ""
    elif parts.hostname == "youtu.be":
        value = parts.path[1:]
    else:
        value = ""
    if not re.fullmatch(ID, value):
        raise ValueError("Expected an ordinary YouTube watch or shortened link.")
    return value


def check_url(url):
    p = urlsplit(url)
    host = p.hostname or ""
    if p.scheme != "https" or p.port or p.username or p.password:
        raise ValueError("Expected a trusted HTTPS source.")
    if host not in {"ocw.mit.edu", "www.youtube.com", "archive.org"} and not host.endswith(".archive.org"):
        raise ValueError("Unrecognized publisher or archive host.")


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, url):
        check_url(url)
        return super().redirect_request(request, fp, code, msg, headers, url)


def fetch(url):
    check_url(url)
    return build_opener(Redirects()).open(url, timeout=45)


def read_document(url):
    with fetch(url) as response:
        data = response.read(4_000_001)
    if len(data) > 4_000_000:
        raise ValueError("Metadata exceeded size limit.")
    return data.decode()


class CourseIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.link = ""
        self.pages = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            self.link = a.get("href", "") if "video-link" in a.get("class", "").split() else ""
        if tag == "img" and self.link:
            match = re.fullmatch(r"https://img\.youtube\.com/vi/(" + ID + r")/default\.jpg", a.get("src", ""))
            page = urljoin(COURSE, self.link)
            if match and page.startswith(COURSE + "resources/"):
                self.pages[match[1]] = page

    def handle_endtag(self, tag):
        if tag == "a":
            self.link = ""


class Resource(HTMLParser):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.media = None

    def handle_starttag(self, tag, attrs):
        if tag != "video":
            return
        a = dict(attrs)
        sources = json.loads(a.get("data-setup", "{}")).get("sources", [])
        embed = "https://www.youtube.com/embed/" + self.key
        if any(s.get("type") == "video/youtube" and s.get("src") == embed for s in sources):
            p = urlsplit(a.get("data-downloadlink", ""))
            if p.netloc in {"www.archive.org", "archive.org"} and p.path.startswith("/download/") and p.path.endswith(".mp4"):
                self.media = "https://archive.org" + p.path


def acquire(url, directory, receipt):
    key = video_id(url)
    watch = "https://www.youtube.com/watch?v=" + key
    receipt.update(video_id=key, watch_url=watch)
    meta = json.loads(read_document("https://www.youtube.com/oembed?" + urlencode({"url": watch, "format": "json"})))
    receipt.update(title=meta["title"], creator=meta["author_name"], channel=meta["author_url"])
    registry = os.environ.get("CREATOR_CATALOGS")
    if registry:
        match = resolve(registry, meta["author_url"], key)
        if match:
            path, provenance = match
            receipt.update(provenance)
            with path.open("rb") as reader:
                save_media(reader, os.fstat(reader.fileno()).st_size, directory, receipt)
            return 0
    if meta["author_url"].rstrip("/").lower() in {"https://www.youtube.com/@mitocw", "https://www.youtube.com/user/mit"}:
        if acquire_mit(key, directory, receipt):
            return 0
    match = commons.discover(key, meta["title"])
    if not match:
        receipt.update(status="source_unavailable", reason="No matching licensed public video or approved catalog source was found.")
        return 2
    receipt.update(match)
    with commons.open_url(match["media_url"]) as response:
        if response.status != 200:
            raise ValueError("Expected full public media response.")
        save_media(response, match["archive_bytes"], directory, receipt, expected_sha1=match["archive_sha1"])
    return 0


def acquire_mit(key, directory, receipt):
    # Public noncommercial reference catalog; publisher metadata supplies all ID mappings.
    index = CourseIndex()
    index.feed(read_document(CATALOG))
    if not index.pages:
        raise ValueError("The reference catalog could not be parsed.")
    if key not in index.pages:
        return False
    receipt.update(catalog=CATALOG, catalog_entries=len(index.pages))
    page = index.pages[key]
    resource = Resource(key)
    resource.feed(read_document(page))
    if not resource.media:
        raise ValueError("Publisher page does not bind this video ID to an archive download.")
    receipt.update(publisher_page=page, media_url=resource.media, method="ID matched in course index and publisher player",
                   license="https://creativecommons.org/licenses/by-nc-sa/4.0/")
    with fetch(resource.media) as response:
        if response.status != 200:
            raise ValueError("Expected full media response.")
        save_media(response, response.headers.get("Content-Length"), directory, receipt)
    return True


def save_media(reader, expected, directory, receipt, expected_sha1=None):
    digest = hashlib.sha256()
    archive_hash = hashlib.sha1() if expected_sha1 else None
    size = 0
    with (directory / "source.partial").open("xb") as output:
        if expected and int(expected) > 2_000_000_000:
            raise ValueError("Source exceeds the local experiment limit.")
        for block in iter(lambda: reader.read(1024 * 1024), b""):
            size += len(block)
            if size > 2_000_000_000:
                raise ValueError("Source exceeds the local experiment limit.")
            if archive_hash:
                archive_hash.update(block)
            digest.update(block)
            output.write(block)
        if not size or (expected and size != int(expected)):
            raise ValueError("Incomplete media download.")
    if archive_hash and archive_hash.hexdigest() != expected_sha1:
        raise ValueError("Public media failed the archive checksum.")
    (directory / "source.partial").rename(directory / "source.mp4")
    receipt.update(status="source_downloaded", bytes=size, sha256=digest.hexdigest())
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--run", required=True, type=Path, help="New directory for this run")
    args = parser.parse_args()
    args.run.mkdir(mode=0o700, parents=True, exist_ok=False)
    started = time.monotonic()
    receipt = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        code = acquire(args.url, args.run, receipt)
    except (OSError, ValueError, KeyError) as error:
        receipt.update(status="failed", reason=str(error))
        code = 1
    finally:
        (args.run / "source.partial").unlink(missing_ok=True)
        receipt["elapsed_seconds"] = round(time.monotonic() - started, 2)
        (args.run / "acquisition.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
