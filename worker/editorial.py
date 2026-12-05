"""Choose complete, distinct reel cuts from the full-source evidence."""

from bisect import bisect_left

from gpt_review import enabled, object_schema, review
from ranking import features, similarity, terms, title_for


def speech_context(words, start, end):
    return [word for word in features(words, start, end) if word[1] <= end]


def describe(words, start, end):
    return " ".join(word[2] for word in speech_context(words, start, end))


def protect_speech(words, start, end, lower, upper, maximum):
    """Expand a cut inside a spoken phrase to its nearest short pause."""
    left = bisect_left(words, start, key=lambda word: word[0])
    right = bisect_left(words, end, key=lambda word: word[0])
    earliest = max(lower, start - 3000, end - maximum)
    for index in range(left - 1, -1, -1):
        begin, finish, text = words[index]
        if begin < earliest:
            break
        next_start = words[index + 1][0] if index + 1 < len(words) else start + 450
        if finish <= start and (text.endswith((".", "!", "?", "।")) or next_start - finish >= 450):
            break
        start = begin
    limit = min(upper, end + 3500, start + maximum)
    for index in range(right, len(words)):
        begin, finish, _ = words[index]
        previous = words[index - 1] if index else None
        if finish > limit or (
            previous
            and previous[1] <= end
            and (begin - previous[1] >= 450 or previous[2].endswith((".", "!", "?", "।")))
        ):
            break
        end = finish
    if right and words[right - 1][0] < end < words[right - 1][1] <= limit:
        end = words[right - 1][1]
    return start, end


def editorial_pool(duration, words, base, leads, *, wider=False):
    minimum, maximum = (8000, 90000) if wider else (15000, 60000)
    pool = [{**candidate, "score": round(candidate["score"] * 0.76)} for candidate in base]
    groups = []
    for lead in leads:
        if groups and lead["time_ms"] - groups[-1][0]["time_ms"] <= 8500:
            groups[-1].append(lead)
        else:
            groups.append([lead])
    for group in groups:
        first, last = group[0]["time_ms"], group[-1]["time_ms"]
        start, end = max(0, first - 12000), min(duration, last + 15000)
        if end - start < minimum:
            continue
        start, end = protect_speech(words, start, end, 0, duration, maximum)
        cue = group[0]["cue"]
        spoken = describe(words, start, end)
        nearby = speech_context(words, max(0, first - 4000), min(duration, last + 6000))
        overlapping = max(
            (p["score"] for p in base if p["start_ms"] <= first <= p["end_ms"]), default=0
        )
        # Multiple cues near each other matter more than an isolated scene transition.
        score = 45 + min(20, overlapping // 5) + min(12, len(nearby))
        score += 12 if len({lead["cue"] for lead in group}) > 1 else (8 if len(group) > 1 else 0)
        if any(
            lead["cue"] in {"laughter", "gasp", "cheering", "applause", "question and response"}
            for lead in group
        ):
            score += 10
        if len(group) == 1 and cue.startswith(("a visual", "visual reveal")):
            # A static change can be a reveal, a menu, or a title card. Keep it
            # eligible, but prefer a complete sequence if there is corroborating footage.
            if first < 15000:
                continue
            if not nearby and overlapping:
                score -= 20
        pool.append(
            {
                "start_ms": start,
                "end_ms": end,
                "payoff_ms": first,
                "score": min(100, score),
                "title": title_for(spoken, True),
                "reason": f"Keeps context before and after the detected cue ({cue}).",
                "excerpt": spoken[:360],
            }
        )
    return pool


def choose_distinct(pool):
    selected, vocabulary = [], []
    for candidate in sorted(pool, key=lambda item: (-item["score"], item["start_ms"])):
        start, end = candidate["start_ms"], candidate["end_ms"]
        words = terms(candidate["excerpt"])
        if any(start < prev["end_ms"] and end > prev["start_ms"] for prev in selected):
            continue
        if any(
            similarity(words, prior, dict.fromkeys(words | prior, 1)) >= 0.82
            for prior in vocabulary
        ):
            continue
        selected.append(candidate)
        vocabulary.append(words)
        if len(selected) == 20:
            break
    return selected


def apply_review(result, candidate, words, lower, upper):
    """Invalid or unverifiable responses leave the local pick usable."""
    if not isinstance(result, dict):
        return candidate
    if (
        result.get("verdict") == "reject"
        and isinstance(result.get("reason"), str)
        and result["reason"].strip()
    ):
        return None
    if result.get("verdict") != "keep":
        return candidate
    timing = [result.get(key) for key in ("start_ms", "payoff_ms", "end_ms", "score")]
    if any(type(value) is not int for value in timing):
        return candidate
    start, payoff, end, score = timing
    title, reason = result.get("title"), result.get("reason")
    if (
        not lower <= start < payoff < end <= upper
        or not 15000 <= end - start <= 60000
        or not 60 <= score <= 100
        or not all(isinstance(s, str) and s.strip() for s in (title, reason))
    ):
        return candidate
    start, end = protect_speech(words, start, end, lower, upper, 60000)
    return {
        **candidate,
        "start_ms": start,
        "end_ms": end,
        "payoff_ms": payoff,
        "score": score,
        "title": title.strip()[:100],
        "reason": reason.strip()[:280],
        "excerpt": describe(words, start, end)[:360],
        "reviewed_by": "gpt-6.2-sol",
    }


def review_shortlist(source, duration, words, pool, leads, advance):
    if not enabled():
        return choose_distinct(pool)
    from framing import sample_at

    shortlisted = choose_distinct(pool)[:6]
    schema = object_schema(
        {
            "verdict": {"type": "string", "enum": ["keep", "reject"]},
            **{key: {"type": "integer"} for key in ("start_ms", "payoff_ms", "end_ms", "score")},
            **{key: {"type": "string"} for key in ("title", "reason")},
        }
    )
    confirmed = []
    for index, candidate in enumerate(shortlisted):
        advance(
            "ranking",
            93 + 5 * index // len(shortlisted),
            None,
            f"Reviewing highlight {index + 1} of {len(shortlisted)} for setup and payoff.",
        )
        lower, upper = (
            max(0, candidate["start_ms"] - 7000),
            min(duration, candidate["end_ms"] + 7000),
        )
        times = [lower + (upper - lower) * i // 12 for i in range(1, 12, 2)]
        frames = sample_at(source, times)
        if len(frames) != len(times):
            continue
        result = review(
            "gpt-6.2-sol",
            "Select a standalone reel only if there is a specific hook and payoff. "
            "Keep the triggering event and complete response, outcome or conclusion. "
            "Reject ordinary conversation, menus, or missing context. Cite what is actually "
            "visible or said in the reason. Use absolute source milliseconds and 15–60 seconds. "
            "Frame timestamps are ordered to match the supplied images. Keep scores 60–100.",
            {
                "bounds_ms": [lower, upper],
                "frame_times_ms": times,
                "dialogue": speech_context(words, lower, upper),
                "cues": [lead for lead in leads if lower <= lead["time_ms"] < upper],
            },
            frames,
            schema,
        )
        picked = apply_review(result, candidate, words, lower, upper)
        if picked is not candidate:
            # Drop alternate cuts of a rejected moment. A confirmed cut also replaces
            # competing variants from that same part of the source.
            start, end = candidate["start_ms"], candidate["end_ms"]
            pool = [item for item in pool if item["end_ms"] <= start or end <= item["start_ms"]]
            if picked is not None:
                confirmed.append(picked)
    return choose_distinct(pool + confirmed)
