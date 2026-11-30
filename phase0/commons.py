"""Resolve reviewed Wikimedia Commons originals associated with a YouTube video."""
from html.parser import HTMLParser
import json
import math
import re
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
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
    value = unicodedata.normalize("NFKC", value).casefold()
    # Commons filenames cannot preserve slashes. Some omit the publisher's platform list.
    value = re.sub(r"(?<!\w)pc/mac/linux(?!\w)|\[gnu/linux\]", "", value)
    value = re.sub(r"\b(\d+)\s*(?:/| of )\s*(\d+)\b", r"\1 of \2", value)
    return "".join(c for c in value if c.isalnum())


def full_video_credit(link, key):
    """Accept full watch links across YouTube hosts; time offsets identify excerpts."""
    parts = urlsplit(link)
    query = parse_qs(parts.query, keep_blank_values=True)
    if parts.scheme not in {"http", "https"} or parts.netloc != parts.hostname or parts.fragment:
        return False
    if set(query) - {"v", "si", "feature"}:
        return False
    if parts.hostname == "youtu.be":
        return parts.path == "/" + key and "v" not in query
    return (parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}
            and parts.path == "/watch" and query.get("v") == [key])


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
    sources = {u for u in credit.links if urlsplit(u).hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}}
    if not sources or not all(full_video_credit(link, key) for link in sources):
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


def search_files(search):
    params = dict(action="query", format="json", formatversion=2, generator="search",
                  gsrsearch=search, gsrnamespace=6, gsrlimit=8,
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
    return result.get("query", {}).get("pages", [])


def discover(key, title):
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
        return None
    for search in ("haswbstatement:P1651=" + key, f'filetype:video insource:"{key}"'):
        pages = search_files(search)
        if pages is None:
            return None
        matches = [match for page in pages if (match := candidate(page, key, title))]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None
