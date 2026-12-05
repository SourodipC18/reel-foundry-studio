"""Rank context-and-payoff windows from timed speech, pauses and measured action."""
from bisect import bisect_left
from collections import Counter
from math import log, sqrt
import re
from statistics import median

TERM = re.compile(r"[^\W\d_]+", re.UNICODE)
STOP = set("about after again and are been being but can could did does doing down for from get had has have how into just like more now one only other our out over said should she some than that the their them then there these they thing this those through too two very want was were what when where which who will with would yeah you your".split())
OPENING = re.compile(r"\b(?:why|what happens|what if|how do|here(?:'s| is) (?:how|why)|the problem|the question|can we|what is)\b", re.I)
PAYOFF = re.compile(r"\b(?:therefore|the answer|that(?:'s| is) (?:why|how|the reason)|it turns out|the result|which means|so we (?:get|have|can)|the (?:better|best) way|the point is|you (?:win|won)|we (?:win|won|did it)|got (?:it|him|them)|no way|let'?s go)\b", re.I)
REACTION = re.compile(r"\b(?:oh my|no way|what just happened|are you serious|wait a (?:second|minute)|no shot)\b", re.I)
TRAILING = {"and", "but", "because", "which", "if", "or", "so", "the", "a", "to", "of"}


def match_score(pattern, text):
    return bool(pattern.search(text))


def terms(text):
    return set(term for term in TERM.findall(text.casefold()) if len(term) > 2 and term not in STOP)


def choose_near(boundaries, point, tolerance, minimum, maximum):
    index = bisect_left(boundaries, point)
    valid = [edge for edge in boundaries[max(0, index-5):index+6]
             if abs(edge-point) <= tolerance and minimum <= edge <= maximum]
    return min(valid, key=lambda edge: abs(edge-point), default=point)


def features(points, start, end):
    return points[bisect_left(points, start, key=lambda p: p[0]):
                  bisect_left(points, end, key=lambda p: p[0])]


def similarity(left, right, rarity):
    common = left & right
    if not common or len(common) < 4:
        return 0
    return sum(rarity[t] for t in common) / sqrt(sum(rarity[t] for t in left) * sum(rarity[t] for t in right))


def title_for(text, visual):
    if not text:
        return "Visible action sequence" if visual else "Audio reaction"
    snippet = re.split(r"[.!?](?:\s|$)", text, maxsplit=1)[0]
    token = snippet.split()
    while token and token[0].lower().strip(",") in {"okay", "um", "uh", "well", "so", "and", "now"}:
        token.pop(0)
    short = " ".join(token[:9]).strip(" ,.;:-")
    return (short + ("…" if len(token) > 9 else "")) or "Spoken highlight"


def action_reactions(words, visual, threshold):
    """Pair a sustained motion burst with a spoken reaction immediately after it."""
    movement = [p[0] for p in visual if p[1] >= threshold and p[2] < .55]
    pairs = []
    for i, (start, _, _) in enumerate(words):
        phrase = " ".join(w[2] for w in words[i:i+5])
        match = REACTION.match(phrase)
        if not match:
            continue
        last = i + len(match.group().split()) - 1
        if words[last][1] - start > 4000:
            continue
        near = movement[bisect_left(movement, start-4000):bisect_left(movement, start+1)]
        if len(near) >= 2 and any(b-a <= 800 for a,b in zip(near, near[1:])):
            # Keep the rest of the short reaction sentence when the transcript provides it.
            end = words[last][1]
            for j in range(last+1, len(words)):
                if words[j-1][2].endswith((".", "!", "?", "।", "？", "！", "؟")) or words[j][0]-end > 650 or words[j][1]-start > 6000:
                    break
                end = words[j][1]
            pairs.append((near[0], end))
    return pairs


def rank(duration, words, audio, visual, *, wider=False, events=()):
    minimum, maximum = (8_000, 90_000) if wider else (15_000, 90_000)
    lengths = (10_000, 24_000, 41_000, 65_000, 84_000) if wider else (21_000, 38_000, 55_000, 72_000, 86_000)
    if duration < minimum:
        return []
    starts = [w[0] for w in words]
    spoken_breaks = [
        (previous[1], following[0])
        for previous, following in zip(words, words[1:])
        if following[0] - previous[1] >= 350
        or previous[2].endswith((".", "!", "?", "।", "？", "！", "؟"))
    ]
    cuts = [v[0] for v in visual if v[2] >= .33]
    opening_edges = sorted(set([0] + [p[1] for p in spoken_breaks] + cuts))
    closing_edges = sorted(set([duration] + [p[0] for p in spoken_breaks] + cuts))
    floor = median([p[1] for p in audio]) if audio else -80
    background = median([p[1] for p in visual]) if visual else 0
    points = {duration//2, *range(minimum, duration, 7_500)}
    points.update(p[0] for p in visual if p[1] >= max(20, background * 5) or p[2] > .4)
    points.update(p[0] for p in audio if p[1] >= max(-19, floor + 11))
    points.update(w[1] for w in words if w[2].endswith(("?", "!")))
    # Round proposals to a one-second bucket before evaluating their natural boundaries.
    proposals = {(anchor // 1000 * 1000, length)
                 for anchor in points for length in lengths}
    arcs = action_reactions(words, visual, max(12, background*3, background+4))
    arc_ends = sorted(arcs, key=lambda a: a[1])
    windows = set()
    for t, _, _ in events:
        start = min(max(0, t - 12000), max(0, duration - 27000))
        windows.add((start, min(duration, start + 27000)))
    for motion, reaction_end in arcs:
        # Keep a lead-in and let the reaction finish even when the words are quiet.
        end = min(duration, reaction_end + 300)
        start = max(0, min(motion - 5000, end - minimum))
        if end - start <= maximum:
            windows.add((start, end))
    for anchor, length in proposals:
        start = min(max(0, anchor-length*2//3), max(0, duration-length))
        windows.add((start, min(duration, start+length)))
    candidates = {}
    for start, end in sorted(windows):
        start = choose_near(opening_edges, start, 3200, 0, end-minimum)
        end = choose_near(closing_edges, end, 3600, start+minimum, min(duration, start+maximum))
        if not minimum <= end-start <= maximum or (start, end) in candidates:
            continue
        first = bisect_left(starts, start)
        last = bisect_left(starts, end, lo=first)
        spoken = [word for word in words[first:last] if word[1] <= end]
        text = " ".join(word[2] for word in spoken)
        opening = " ".join(word[2] for word in spoken[:18])
        ending = " ".join(word[2] for word in spoken[len(spoken)//2:])
        opening_question = "?" in opening or match_score(OPENING, opening)
        conclusion = match_score(PAYOFF, ending)
        closes_sentence = bool(spoken and spoken[-1][2].endswith((".", "!", "?", "।", "？", "！", "؟")))
        reaction = match_score(REACTION, ending)
        starts_clean = start in opening_edges
        ends_clean = end in closing_edges
        unfinished = bool(spoken and spoken[-1][2].strip(",").lower() in TRAILING)
        spatial = features(visual, start, end)
        audio_slice = features(audio, start, end)
        action = [p for p in spatial if p[1] >= max(12, background*3, background+4)]
        payoff_motion = any(p[0] >= start + (end-start)*.45 for p in action)
        visual_strength = min(1, len(action)/max(4, len(spatial)*.16))
        first_motion, last_motion = (action[0][0], action[-1][0]) if action else (0, 0)
        visual_arc = payoff_motion and first_motion-start >= 1000 and end-last_motion >= 500
        audio_peaks = sum(p[1] > max(-32, floor + 8) for p in audio_slice)
        speech_terms = terms(text)
        local_events = features(events, start + min(2500, (end-start)//4), end-500)
        lead = max(local_events, key=lambda event: event[2], default=None)
        if not lead and len(spoken) < 12 and visual_strength < .35 and audio_peaks < 4:
            continue
        # A likely voice change needs both speech separated by a pause and a change in
        # broad frequency balance. It is an acoustic cue, not a speaker identity.
        voice_changes = 0
        for a, b in zip(audio_slice, audio_slice[2:]):
            if len(a) > 2 and len(b) > 2 and a[1] > -38 and b[1] > -38:
                mid = bisect_left(starts, a[0])
                if 0 < mid < len(words) and words[mid][0] - words[mid-1][1] > 380:
                    voice_changes += abs(a[2] - b[2]) > .40
        continuity = len(terms(opening) & terms(ending))
        score = (10*starts_clean + 9*ends_clean + 16*opening_question + 17*conclusion
                 + 11*closes_sentence + min(8, continuity*2) + 8*reaction
                 + min(13, len(speech_terms)//2) + 15*visual_strength + 8*visual_arc
                 + min(4, audio_peaks) + min(3, voice_changes) - 8*unfinished)
        if len(spoken) < 12:
            score = 16*starts_clean + 24*visual_strength + 18*visual_arc + min(9, audio_peaks)
        # A burst before the reaction, a visible lead-in, and little dead time after it.
        near_end = bisect_left(arc_ends, end - 5000, key=lambda a: a[1])
        sequence = any(start + 800 <= motion and finish <= end
                       for motion, finish in arc_ends[near_end:bisect_left(arc_ends, end+1, key=lambda a:a[1])])
        if sequence:
            score += 26 if first_motion - start <= 12000 else 8
        if lead:
            score += round(18 * lead[2])
            score = max(score, 35 + round(14 * lead[2]))
        if score < 35:
            continue
        reasons = []
        if sequence:
            reasons.append("keeps the lead-in, a burst of movement, and the spoken reaction together")
        elif opening_question and (conclusion or closes_sentence):
            reasons.append("opens with a question and ends on a complete spoken thought")
        elif conclusion:
            reasons.append("the explanation leads into a conclusion")
        elif closes_sentence and starts_clean:
            reasons.append("the spoken passage opens at a break and ends on a complete sentence")
        if visual_arc or visual_strength >= .55:
            reasons.append("visible action builds within the window" if visual_arc else "shows sustained on-screen movement")
        if reaction:
            reasons.append("the closing dialogue includes a reaction")
        if not reasons:
            reasons.append("includes a sustained spoken passage" if spoken else "includes a distinct burst of motion and sound")
        if lead:
            reasons.insert(0, f"includes a candidate event ({lead[1]})")
        reason = "This window " + " and ".join(reasons[:2]) + "."
        candidate = {"start_ms":start,"end_ms":end,"score":min(100, round(score)), "title":title_for(text, bool(action)),
                     "reason":reason,"excerpt":text[:360]}
        candidates[(start,end)] = (candidate,speech_terms)
    appearances = Counter(t for _, vocab in candidates.values() for t in vocab)
    rarity = {term: 1+log((1+len(candidates))/(1+n)) for term,n in appearances.items()}
    ranked = []
    pool = list(candidates.values())
    while pool and len(ranked) < 20:
        # Prefer a fresh part of the video when two picks have near-equal scores.
        used = Counter(window["start_ms"]//300_000 for window in ranked)
        best = max(pool, key=lambda entry: (
            entry[0]["score"] - min(9, 4*used[entry[0]["start_ms"]//300_000]),
            -entry[0]["start_ms"], -entry[0]["end_ms"],
        ))
        clip, vocabulary = best
        ranked.append(clip)
        pool = [(other, vocab) for other, vocab in pool
                if (other["end_ms"] <= clip["start_ms"] or other["start_ms"] >= clip["end_ms"])
                and similarity(vocab, vocabulary, rarity) < .72]
    return ranked
