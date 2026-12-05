"""Preserve every translated token when the speech aligner assigns shared timestamps."""


def segment_words(start_ms, end_ms, tokens):
    tokens = [(a, b, text.strip()) for a, b, text in tokens if text.strip()]
    if not tokens or end_ms <= start_ms:
        return []
    # Collapse coincident starts into one span, then distribute its words.
    # This matters for translation, where several English words can correspond
    # to one short sound in the original language.
    groups = []
    for a, b, text in tokens:
        at = min(end_ms-1, max(start_ms, a))
        if groups and at <= groups[-1][0]:
            groups[-1][1].append((b, text))
        else:
            groups.append((at, [(b, text)]))
    result = []
    for i, (at, group) in enumerate(groups):
        limit = groups[i+1][0] if i+1 < len(groups) else end_ms
        finish = max(b for b, _ in group)
        stop = min(limit, finish) if finish-at >= len(group) else limit
        if stop-at < len(group):
            result.append([at, limit, " ".join(text for _, text in group)])
            continue
        for j, (_, text) in enumerate(group):
            result.append([at+(stop-at)*j//len(group), at+(stop-at)*(j+1)//len(group), text])
    return result
