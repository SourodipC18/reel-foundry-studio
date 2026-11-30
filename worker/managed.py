"""Optional, metered YouTube clipping. A project reservation is never posted twice."""
from html.parser import HTMLParser
import json
import math
import os
import re
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from acquire import read_document


class DurationMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.video_ids = set()
        self.durations = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "link" and values.get("rel") == "canonical":
            canonical = urlsplit(values.get("href") or "")
            if canonical.netloc == "www.youtube.com" and canonical.path == "/watch":
                self.video_ids.update(parse_qs(canonical.query).get("v", []))
        if tag != "meta":
            return
        if values.get("itemprop") == "videoId":
            self.video_ids.add(values.get("content"))
        if values.get("itemprop") == "duration":
            self.durations.add(values.get("content") or "")

    def minutes(self, key):
        if self.video_ids != {key} or len(self.durations) != 1:
            return 0
        match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", next(iter(self.durations)))
        if not match:
            return 0
        h, m, s = (int(value or 0) for value in match.groups())
        seconds = h*3600 + m*60 + s
        return math.ceil(seconds/60) if 60 <= seconds <= 7200 else 0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def create_project(key, api_key, bold):
    payload = {"videoType": 2, "videoUrl": "https://www.youtube.com/watch?v="+key,
               "lang": "auto", "preferLength": [1, 2], "ratioOfClip": 1, "subtitleSwitch": 1,
               "highlightSwitch": int(bold), "maxClipNumber": 10}
    request = Request("https://elb-api.vizard.ai/hvizard-server-front/open-api/v1/project/create",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "VIZARDAI_API_KEY": api_key})
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        return json.loads(response.read(65536))


def submit_if_enabled(db, job):
    api_key = os.getenv("VIZARD_API_KEY")
    limit = os.getenv("VIZARD_DAILY_MINUTES", "0")
    if not job.get("allow_vizard") or not api_key or not limit.isdecimal() or int(limit) <= 0:
        return "Found the YouTube video, but no matching full-length file in the connected libraries. Reels need access to the footage."
    key = job["video_id"]
    parser = DurationMetadata()
    try:
        parser.feed(read_document("https://www.youtube.com/watch?v="+key))
        minutes = parser.minutes(key)
    except (OSError, ValueError):
        minutes = 0
    if not minutes:
        return "Could not verify a source duration between 1 and 120 minutes for the paid fallback."
    reserved = db.request("POST","/rest/v1/rpc/reserve_managed_batch",{
        "p_job":job["id"], "p_lease":job["lease"], "p_minutes":minutes, "p_daily_limit":int(limit)})
    if not reserved:
        return "Check the managed batch or the daily Vizard minute allowance."
    fields = {}
    try:
        result = create_project(key, api_key, job.get("export_settings", {}).get("style") == "bold")
        if result.get("code") == 2000 and re.fullmatch(r"[0-9]{1,24}", str(result.get("projectId"))):
            fields["project_id"] = str(result["projectId"])
        elif result.get("code") == 4007:
            fields["detail"] = "The Vizard account has insufficient minutes."
        else:
            fields["detail"] = "Vizard declined the submission. Check the provider workspace."
    except (OSError, ValueError):
        fields["detail"] = "Submission receipt unavailable. Check the Vizard workspace before retrying."
    db.request("PATCH", "/rest/v1/managed_batches?job_id=eq."+job["id"], fields)
    return "Using the optional Vizard fallback."
