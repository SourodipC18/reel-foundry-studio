"""Full-source scan and timestamped speech analysis on the render worker."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from english_captions import segment_words
from ranking import rank
from editorial import choose_distinct, editorial_pool, review_shortlist
from discovery import AudioEvents, proposals, semantic_proposals
from gpt_review import enabled

MODEL = os.environ.get("FOUNDRY_WHISPER_MODEL", "/models/foundry-small")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
WINDOW_MS = 120_000
OVERLAP_MS = 6_000
WORDS_VERSION = 3


def spans(duration):
    """Use overlapping context, with disjoint core ranges for merging results."""
    return [(max(0, start - OVERLAP_MS), min(duration, start + WINDOW_MS + OVERLAP_MS),
             start, min(duration, start + WINDOW_MS))
            for start in range(0, duration, WINDOW_MS)]


def ffmpeg(source, start, end, options, output):
    subprocess.run(
        [FFMPEG, "-nostdin", "-v", "error", "-threads", "1", "-ss", str(start / 1000),
         "-i", str(source), "-t", str((end - start) / 1000), *options, "-y", str(output)],
        check=True, timeout=180,
    )


def visual_signal(source, target, start, end, fps=2, width=96):
    height = width * 9 // 16
    ffmpeg(source, start, end, ["-map", "0:V:0", "-an", "-filter_threads", "1",
                              "-vf", f"fps={fps},scale={width}:{height},format=gray",
                              "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo"], target)
    pixels = np.fromfile(target, dtype=np.uint8).reshape(-1, height, width)
    if len(pixels) == 0:
        raise ValueError("Visual scan found no frames")
    motion = np.abs(np.diff(pixels.astype(np.int16), axis=0))
    if not len(motion):
        return []
    tiles = motion.reshape(-1, 3, height // 3, 4, width // 4).mean(axis=(2, 4))
    scene = (motion > 40).mean(axis=(1, 2))
    # Detect a new image that stays still in one region while people elsewhere move.
    # Comparing the same tile before and after the change also catches silent slides.
    holds = np.zeros(len(tiles))
    for i in range(2, len(tiles)-4):
        before = tiles[i-2:i].mean(axis=0)
        after = tiles[i+1:i+5].max(axis=0)
        step = tiles[i]
        stable = (step > 12) & (after < step*.22) & (before < step*.30)
        if stable.any():
            holds[i] = step[stable].max()
    return [[round(start + (i+1)*1000/fps), round(float(level), 2), round(float(cut), 3),
             round(float(holds[i]), 2)]
            for i, (level, cut) in enumerate(zip(tiles.max(axis=(1, 2)), scene))]


def audio_signal(path, start):
    features = []
    with wave.open(str(path), "rb") as audio:
        for index in range(math.ceil(audio.getnframes() / 8000)):
            pcm = np.frombuffer(audio.readframes(8000), dtype="<i2").astype(np.float32)
            rms = np.sqrt(np.mean(pcm**2)) / 32768
            balance = None
            if rms > .012 and len(pcm) >= 100:
                power = np.abs(np.fft.rfft(pcm))**2
                high = power[len(power)//8:len(power)//2].sum()
                balance = round(float(high / max(1.0, power[3:].sum())), 3)
            feature = [start + index * 500 + 250, round(20 * math.log10(max(rms, .0001)), 1)]
            if balance is not None:
                feature.append(balance)
            features.append(feature)
    return features


def timed_words(model, path, start, core_start, core_end, duration, language):
    # Bound Whisper's spectrogram and alignment memory independently of the scan
    # window. Context overlaps, but each word belongs to exactly one core range.
    words = []
    detected = language
    with wave.open(str(path), "rb") as source:
        rate = source.getframerate()
        count = source.getnframes()
        for first in range(0, count, 24 * rate):
            last = min(count, first + 24 * rate)
            left, right = max(0, first - 2 * rate), min(count, last + 2 * rate)
            source.setpos(left)
            pcm = np.frombuffer(source.readframes(right-left), dtype="<i2")
            samples = pcm.astype(np.float32) / 32768
            segments, info = model.transcribe(samples, language=language, task="translate",
                                              word_timestamps=True, vad_filter=True, beam_size=1,
                                              condition_on_previous_text=False)
            offset = start + round(left * 1000 / rate)
            low = max(core_start, start + round(first * 1000 / rate))
            high = min(core_end, start + round(last * 1000 / rate))
            for segment in segments:
                tokens = [(offset+round(w.start*1000), offset+round(w.end*1000), w.word)
                          for w in segment.words or ()]
                left_ms = max(0, offset+round(segment.start*1000))
                right_ms = min(duration, offset+round(segment.end*1000))
                if not tokens:
                    tokens = [(left_ms, right_ms, t) for t in segment.text.split()]
                for item in segment_words(left_ms, right_ms, tokens):
                    if low <= (item[0]+item[1])//2 < high:
                        words.append(item)
                        detected = info.language
    return words, detected


def obtain_model():
    from faster_whisper import WhisperModel
    return WhisperModel(MODEL, device="cpu", compute_type="int8",
                        cpu_threads=int(os.environ.get("FOUNDRY_ANALYSIS_THREADS", "1")),
                        local_files_only=True)


def stamp(ms):
    minutes, seconds = divmod(ms // 1000, 60)
    return f"{minutes}:{seconds:02d}"


def scan(source, duration, has_audio, directory, advance, previous=None):
    windows = spans(duration)
    checkpoint = previous if previous and previous.get("version") == WORDS_VERSION else {
        "version": WORDS_VERSION, "windows": [], "language": None,
    }
    model = None
    detector = AudioEvents() if has_audio else None
    for index in range(len(checkpoint["windows"]), len(windows)):
        start, end, core_start, core_end = windows[index]
        visuals = directory / "scan.raw"
        section = f"section {index + 1} of {len(windows)} ({stamp(core_start)}–{stamp(core_end)} of {stamp(duration)})"
        advance("scanning", 10 + 80 * index // len(windows), None, f"Scanning {section}.")
        motion = [p for p in visual_signal(source, visuals, start, end)
                  if core_start <= p[0] < core_end]
        words, energy, sounds = [], [], []
        if has_audio:
            audio = directory / "scan.wav"
            ffmpeg(source, start, end, ["-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                                        "-c:a", "pcm_s16le"], audio)
            energy = [p for p in audio_signal(audio, start) if core_start <= p[0] < core_end]
            sounds = detector.detect(audio, start, core_start, core_end)
            if any(p[1] > -54 for p in energy):
                advance("transcribing", 10 + 80 * index // len(windows), None, f"Transcribing {section}.")
                if model is None:
                    model = obtain_model()
                words, language = timed_words(model, audio, start, core_start, core_end,
                                              duration, None)
                if len(words) >= 10:
                    checkpoint["language"] = language
        events = proposals(words, motion, sounds, core_start, core_end)
        if enabled():
            advance("scanning", 10 + 80 * index // len(windows), None, f"Reviewing frames and dialogue in {section}.")
            events.extend(semantic_proposals(source, words, core_start, core_end))
        checkpoint["windows"].append({
            "context_ms": [start, end], "covered_ms": [core_start, core_end],
            "words": words, "audio": energy, "visual": motion, "events": sorted(events),
        })
        advance("scanning", 10 + 80 * (index + 1) // len(windows), checkpoint, f"Scanned through {stamp(core_end)} of {stamp(duration)}.")

    advance("ranking", 92, None, "Comparing highlight candidates across the full video.")
    indexed = checkpoint["windows"]
    words = []
    for window in indexed:
        for word in window["words"]:
            if words and words[-1][2].casefold() == word[2].casefold() and word[0] < words[-1][1]:
                continue
            words.append(word)
    words.sort(key=lambda word: (word[0], word[1]))
    audio = [point for window in indexed for point in window["audio"]]
    visual = [point for window in indexed for point in window["visual"]]
    events = sorted(event for window in indexed for event in window["events"])
    leads = [{"time_ms": t, "cue": cue, "start_ms": max(0,t-12000), "end_ms": min(duration,t+15000)}
             for t,cue,_ in events]
    candidates = review_shortlist(source, duration, words,
                                  editorial_pool(duration, words, rank(duration, words, audio, visual, events=events), leads),
                                  leads, advance)
    advance("ranking", 98, None, f"Selected {len(candidates)} distinct moments. Checking alternate durations.")
    wider = choose_distinct(editorial_pool(duration, words,
                            rank(duration, words, audio, visual, wider=True, events=events), leads, wider=True))
    return {
        "duration_ms": duration, "candidates": candidates, "wider_candidates": wider,
        "coverage": {
            "ranges": [window["covered_ms"] for window in indexed], "window_count": len(indexed),
            "caption_language": "en", "overlap_ms": OVERLAP_MS * 2, "word_count": len(words), "language": checkpoint["language"],
            "event_leads": leads,
            "visual_samples": len(visual), "audio_samples": len(audio),
        },
        "transcript": {"format": "start_ms,end_ms,text", "words": words},
    }


def main():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase0"))
    from render import inspect

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    info = inspect(args.input)
    duration = round(float(info["format"]["duration"]) * 1000)
    with tempfile.TemporaryDirectory() as directory:
        result = scan(args.input, duration, any(s["codec_type"] == "audio" for s in info["streams"]),
                      Path(directory), lambda stage, progress, _, detail: print(stage, detail, flush=True))
    args.output.write_text(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
