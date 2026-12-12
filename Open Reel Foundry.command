#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
studio_data="${REEL_FOUNDRY_DATA:-$HOME/Library/Application Support/Reel Foundry}"
export PATH="$studio_data/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ ! -x "$studio_data/venv/bin/python" || ! -s "$studio_data/models/whisper-small/model.bin" || ! -s "$studio_data/models/yamnet.tflite" ]]; then
    bash local/setup-mac.sh "$studio_data"
fi
exec "$studio_data/venv/bin/python" local/studio.py --data "$studio_data" "$@"
