#!/bin/bash
set -euo pipefail
studio_data="$1"

for dependency in python3.12 ffmpeg ffprobe; do
    if ! command -v "$dependency" >/dev/null; then
        printf 'Install Python 3.12 and FFmpeg first. With Homebrew, run brew install python@3.12 ffmpeg.\n'
        exit 1
    fi
done
mkdir -p "$studio_data/models"
python3.12 -m venv "$studio_data/venv"
studio_python="$studio_data/venv/bin/python"
"$studio_python" -m pip install -r worker/requirements.txt
HF_HUB_DISABLE_XET=1 "$studio_python" - "$studio_data/models" <<'PY'
import hashlib
import sys
from pathlib import Path
from urllib.request import urlretrieve

from huggingface_hub import snapshot_download

models = Path(sys.argv[1])
snapshot_download("Systran/faster-whisper-small",
                  revision="536b0662742c02347bc0e980a01041f333bce120",
                  local_dir=models / "whisper-small",
                  allow_patterns=["*.json", "vocabulary.txt", "model.bin"])
target = models / "yamnet.tflite"
temporary = target.with_suffix(".partial")
urlretrieve("https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite",
            temporary)
if hashlib.sha256(temporary.read_bytes()).hexdigest() != "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf":
    raise ValueError("The audio event model failed verification.")
temporary.replace(target)
PY
