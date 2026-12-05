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


def complete_exchange(candidate, words, duration, leads):
    """Use a question, its answer, and a closing pause to bound a spoken scene."""
    start, end = candidate["start_ms"], candidate["end_ms"]
    pivot = candidate.get("payoff_ms", (start + end) // 2)
    nearby = features(words, max(0, pivot - 90000), min(duration, pivot + 90000) + 1)
    if len(speech_context(nearby, start, end)) < 5:
        return candidate
    turns = []
    for word in nearby:
        previous = turns[-1][-1] if turns else None
        if previous is None or word[0] - previous[1] >= 1000 or previous[2].endswith((".", "!", "?", "।", "？", "！", "؟")):
            turns.append([])
        turns[-1].append(word)
    # Anchor to the most recent setup question before the cue, or the start of
    # the phrase intersecting the proposed opening when no question is present.
    questions = [t for t in turns if pivot-65000 <= t[0][0] <= pivot and
                 t[-1][1] <= pivot + 4000 and t[-1][2].endswith(("?", "？", "؟"))]
    opening = questions[-1] if questions else next((t for t in turns if t[-1][1] >= start), None)
    if opening is None:
        return candidate
    opening_index = turns.index(opening)
    # A follow-up question can refer back to the exchange that prompted it.
    if questions and opening_index >= 2:
        setup, response = turns[opening_index-2:opening_index]
        if (setup[-1][2].endswith(("?", "？", "؟")) and
            opening[0][0] - setup[0][0] < 24000 and
            opening[0][0] - response[-1][1] < 2000 and pivot - setup[0][0] < 65000):
            opening = setup
    preceding = nearby[bisect_left(nearby, opening[0][0], key=lambda w: w[0])-1] if opening is not turns[0] else None
    start = max(0, opening[0][0] - 200, preceding[1] if preceding else 0)
    if start > pivot:
        return candidate
    latest = min(duration, start + 90000)
    reactions = [e["time_ms"] for e in leads if pivot <= e["time_ms"] <= min(end+5000, latest)
                 and e["cue"] in ("laughter", "cheering", "applause")]
    target = max(pivot + 1000, start + 15000, (reactions[-1]+800) if reactions else end)
    endings = []
    for i, t in enumerate(turns):
        finish, text = t[-1][1], t[-1][2]
        if questions and finish <= questions[-1][-1][1]:
            continue
        if text.endswith(("?", "？", "؟", ",", "…")) or text.lower().strip(".!") in {"and", "because", "but", "so", "then"}:
            continue
        if i+1 == len(turns) and nearby[-1] != words[-1] and not text.endswith((".", "!", "।", "！")):
            continue
        next_start = turns[i+1][0][0] if i+1 < len(turns) else duration
        cut = min(duration, finish + min(900, max(0, next_start-finish)//2))
        if start+15000 <= cut <= latest and finish >= pivot and (next_start-finish >= 550 or text.endswith((".", "!", "।", "！"))):
            if reactions and finish <= reactions[-1] <= min(next_start, latest):
                cut = min(next_start, latest, reactions[-1]+1200)
            endings.append((cut, next_start-finish))
    if not endings:
        return None
    # Prefer the end of the reply, allowing a later turn when the original
    # endpoint falls inside a sentence. A longer pause marks a natural exit.
    end, _ = min(endings, key=lambda e: abs(e[0]-target) + (10000 if e[0]<target-1500 else 0)
                 - min(2400, max(0,e[1])))
    excerpt = describe(words, start, end)
    return {**candidate, "start_ms": start, "end_ms": end,
            "title": title_for(excerpt, False), "excerpt": excerpt[:360]}


def editorial_pool(duration, words, base, leads, *, wider=False):
    minimum, maximum = (8000, 90000) if wider else (15000, 90000)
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
    return [cut for item in pool if (cut := complete_exchange(item, words, duration, leads)) is not None]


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
        or not 15000 <= end - start <= 90000
        or not 60 <= score <= 100
        or not all(isinstance(s, str) and s.strip() for s in (title, reason))
    ):
        return candidate
    start, end = protect_speech(words, start, end, lower, upper, 90000)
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
            max(0, candidate["start_ms"] - 20000),
            min(duration, candidate["end_ms"] + 20000),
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
            "visible or said in the reason. Use absolute source milliseconds and 15–90 seconds. "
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
