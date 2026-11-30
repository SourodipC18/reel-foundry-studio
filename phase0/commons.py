"""Resolve reviewed Wikimedia Commons originals associated with a YouTube video."""
from html.parser import HTMLParser
import json
import math
import re
import unicodedata
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "ReelFoundry/1.0 (https://github.com/SourodipC18/reel-foundry-studio)"
REVIEW = {"Category:License reviewed by YouTubeReviewBot",
          "Category:Files from external sources with reviewed licenses"}
LICENSE = re.compile(r"https?://creativecommons\.org/(licenses/(by|by-sa)/(2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?")
DISPUTED = re.compile(r"deletion request|copyright violation|license review needed|disputed|copyvio|possibly unfree", re.I)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def open_url(url):
    return build_opener(NoRedirect()).open(Request(url, headers={"User-Agent": USER_AGENT}), timeout=35)


class Field(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.parts = []
        self.links = set()
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.add(dict(attrs).get("href", ""))

    def handle_data(self, data):
        self.parts.append(data)

    def plain(self):
        return " ".join(" ".join(self.parts).split())


def title_key(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def candidate(page, key, title):
    cats = {c["title"] for c in page.get("categories", [])}
    if not cats & REVIEW or any(DISPUTED.search(c) for c in cats):
        return None
    name = page["title"].removeprefix("File:").rsplit(".", 1)[0]
    if page.get("ns") != 6 or not title_key(title) or title_key(name) != title_key(title):
        return None
    info = next(iter(page.get("imageinfo", [])), {})
    fields = {k: v.get("value", "") for k, v in info.get("extmetadata", {}).items()}
    license = fields.get("LicenseUrl", "")
    if fields.get("Restrictions") or not LICENSE.fullmatch(license):
        return None
    credit = Field(fields.get("Credit", ""))
    watch = "https://www.youtube.com/watch?v=" + key
    sources = {u for u in credit.links if urlsplit(u).hostname in {"youtube.com", "www.youtube.com", "youtu.be"}}
    if sources != {watch}:
        return None
    author = Field(fields.get("Attribution") or fields.get("Artist", "")).plain()
    media = urlsplit(info.get("url", ""))
    duration = info.get("duration", 0)
    page_url = info.get("descriptionurl", "")
    if (not author or media.scheme != "https" or media.netloc != "upload.wikimedia.org"
            or not media.path.startswith("/wikipedia/commons/") or not page_url.startswith("https://commons.wikimedia.org/wiki/File:")
            or info.get("mime") not in {"video/webm", "video/ogg", "video/mp4"}
            or not 15 <= duration <= 7201 or not math.isfinite(duration)
            or not 0 < info.get("size", 0) <= 2_000_000_000
            or not re.fullmatch("[a-f0-9]{40}", info.get("sha1", ""))):
        return None
    return dict(catalog="Wikimedia Commons", method="Exact YouTube ID, source credit and title in a reviewed Commons video record",
                publisher_page=page_url, media_url=urlunsplit(media._replace(query="", fragment="")),
                license=license, attribution_author=author, archive_sha1=info["sha1"],
                archive_bytes=info["size"], archive_duration_seconds=duration)


def discover(key, title):
    params = dict(action="query", format="json", formatversion=2, generator="search",
                  gsrsearch="haswbstatement:P1651=" + key, gsrnamespace=6, gsrlimit=8,
                  prop="imageinfo|categories", cllimit=500, iiprop="url|size|mime|sha1|extmetadata",
                  iiextmetadatafilter="Artist|Credit|Attribution|LicenseUrl|Restrictions")
    with open_url(API + "?" + urlencode(params)) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Public catalog metadata exceeds size limit.")
    result = json.loads(body)
    if "error" in result or "batchcomplete" not in result and "continue" not in result:
        raise ValueError("Public catalog lookup failed.")
    if "continue" in result:
        return None
    matches = [m for p in result.get("query", {}).get("pages", []) if (m := candidate(p, key, title))]
    return matches[0] if len(matches) == 1 else None
