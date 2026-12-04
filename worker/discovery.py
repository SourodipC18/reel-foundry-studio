"""Discover source events separately from the editorial ranking of final clips."""

import os
import wave
import zipfile
from pathlib import Path

import numpy as np
from gpt_review import enabled, object_schema, review


class AudioEvents:
    def __init__(self):
        path = Path(os.getenv("FOUNDRY_YAMNET_MODEL", "/models/yamnet.tflite"))
        self.interpreter = None
        if not path.is_file():
            return
        from ai_edge_litert.interpreter import Interpreter

        with zipfile.ZipFile(path) as archive:
            labels = archive.read("yamnet_label_list.txt").decode().splitlines()
        names = {
            "Laughter",
            "Giggle",
            "Belly laugh",
            "Chuckle, chortle",
            "Gasp",
            "Cheering",
            "Applause",
        }
        self.classes = [(i, name) for i, name in enumerate(labels) if name in names]
        self.interpreter = Interpreter(model_path=str(path), num_threads=1)
        self.interpreter.allocate_tensors()
        self.input = self.interpreter.get_input_details()[0]
        self.output = self.interpreter.get_output_details()[0]["index"]

    def detect(self, path, start, core_start, core_end):
        found = []
        if self.interpreter is None:
            return found
        size = int(self.input["shape"][-1])
        with wave.open(str(path)) as audio:
            while audio.tell() < audio.getnframes():
                timestamp = start + audio.tell() * 1000 // 16000 + size * 500 // 16000
                samples = np.frombuffer(audio.readframes(size), dtype="<i2")
                if not core_start <= timestamp < core_end or len(samples) != size:
                    continue
                pcm = samples.astype(np.float32) / 32768
                if np.max(np.abs(pcm)) < 0.008:
                    continue
                self.interpreter.set_tensor(self.input["index"], pcm)
                self.interpreter.invoke()
                scores = self.interpreter.get_tensor(self.output)[0]
                value, label = max((float(scores[i]), name) for i, name in self.classes)
                if value >= 0.30:
                    found.append((timestamp, label.lower(), round(value, 3)))
        return found


def proposals(words, visual, sounds, start, end):
    """Keep distinct leads from each part of the timeline, including silent reveals."""
    events = [(t, label, strength) for t, label, strength in sounds]
    for index, point in enumerate(visual):
        t, _, changed = point[:3]
        if len(point) > 3 and point[3] >= 12:
            events.append(
                (t, "a visual change that stays on screen", min(0.95, 0.60 + point[3] / 220))
            )
        if changed >= 0.22:
            after = visual[index + 1 : index + 5]
            if len(after) == 4 and max(p[1] for p in after) < 10:
                events.append(
                    (t, "visual reveal followed by a hold", min(0.95, 0.48 + changed / 2))
                )
    # An exchange can be entirely spoken. Keep a turn after a question in any script.
    for i, (_, t, word) in enumerate(words[:-1]):
        if word.endswith(("?", "？", "؟")) and words[i + 1][0] - t < 3500:
            finish = next(
                (w[1] for w in words[i + 1 : i + 36] if w[2].endswith((".", "!", "।", "?", "！"))),
                None,
            )
            if finish and finish - t < 18000:
                events.append((finish, "question and response", 0.46))
    chosen = []
    for t, label, strength in sorted(events, key=lambda e: -e[2]):
        if start <= t < end and all(abs(t - other[0]) >= 6000 for other in chosen):
            chosen.append((t, label, strength))
            if len(chosen) == 8:
                break
    return sorted(chosen)


def semantic_proposals(source, words, start, end):
    if not enabled():
        return []
    from framing import sample_at

    times = list(range(start + min(2000, (end - start) // 2), end, 15000))
    frames = sample_at(source, times)
    if len(frames) != len(times):
        return []
    transcript = [[w[0], w[2]] for w in words]
    schema = object_schema(
        {
            "events": {
                "type": "array",
                "items": object_schema(
                    {"timestamp_ms": {"type": "integer"}, "description": {"type": "string"}}
                ),
            }
        }
    )
    result = review(
        "gpt-6-luna",
        "Propose up to three distinct moments worth inspecting. Look for "
        "quiet visual reveals, surprising dialogue or action. Return the source timestamp "
        "of each event and a short literal description. Return an empty list for filler.",
        {"frame_times_ms": times, "words": transcript, "end_ms": end},
        frames,
        schema,
    )
    if not isinstance(result, dict) or not isinstance(result.get("events"), list):
        return []
    return [
        (e["timestamp_ms"], e["description"][:90], 0.80)
        for e in result["events"][:3]
        if isinstance(e, dict)
        and type(e.get("timestamp_ms")) is int
        and start <= e["timestamp_ms"] < end
        and isinstance(e.get("description"), str)
        and e["description"].strip()
    ]
