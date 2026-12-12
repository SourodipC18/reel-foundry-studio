"""Generate and reopen a synthetic project in the standalone Linux container."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ORIGIN = "http://127.0.0.1:8765"


def request(path, data=None, headers=None):
    with urlopen(Request(ORIGIN + path, data=data, headers=headers or {}), timeout=10) as response:
        return response.status, response.read()


def projects():
    for _ in range(20):
        try:
            return json.loads(request("/api/projects")[1])
        except URLError:
            time.sleep(.5)
    raise RuntimeError("The Linux studio did not start.")


def verify(project):
    assert len(project["reels"]) == 1, project["detail"]
    reel = project["reels"][0]
    prefix = f'/exports/{project["id"]}/{reel["number"]:02d}'
    status, payload = request(prefix + "/reel.mp4", headers={"Range": "bytes=0-31"})
    assert status == 206 and payload[4:8] == b"ftyp"
    assert b"-->" in request(prefix + "/captions.srt")[1]


def generate():
    assert not projects()
    speech = ("Why does a paper bridge collapse before it can hold a book? "
              "At the beginning we make a flat bridge between two boxes. "
              "We gently put down one book and the middle immediately bends. "
              "That is the problem we need to solve today. "
              "Now we fold the same sheet into a series of small ridges and try the experiment again. "
              "The ridges spread the load across the sheet instead of putting all the weight in one spot. "
              "We add a second book and then a third one. No way! "
              "It turns out the folded bridge can hold all three books using the exact same amount of paper. "
              "That is why the shape matters more than adding more paper.")
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "fixture.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=15",
                        "-f", "lavfi", "-i", f"flite=text='{speech}':voice=slt",
                        "-af", "apad", "-t", "52", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
        status, _ = request("/api/projects", source.read_bytes(), {
            "X-Reel-Foundry": "local", "X-Video-Name": source.name, "X-Reel-Count": "1",
        })
    assert status == 201
    until = time.monotonic() + 480
    while time.monotonic() < until:
        project, = projects()
        if project["status"] == "failed":
            raise RuntimeError(project["detail"])
        if project["status"] == "ready":
            verify(project)
            return
        time.sleep(2)
    raise RuntimeError("The standalone renderer did not finish.")


if __name__ == "__main__":
    if sys.argv[1] == "generate":
        generate()
    else:
        saved, = projects()
        assert saved["status"] == "ready"
        verify(saved)
