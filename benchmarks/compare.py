"""Compare saved full-source analysis results against timestamped reference moments."""

import argparse
import json
from pathlib import Path


def measure(analysis, reference):
    picks = analysis["candidates"]
    leads = analysis["coverage"].get("event_leads", [])

    def covers(candidate, start, end):
        return candidate["start_ms"] <= start * 1000 and candidate["end_ms"] >= end * 1000

    def hits(windows):
        return sum(
            any(covers(window, start, end) for window in windows)
            for start, _, end in reference["moments"]
        )

    negatives = sum(
        any(covers(p, a, b) for a, b in reference.get("ordinary", []))
        and not any(covers(p, a, b) for a, _, b in reference["moments"])
        for p in picks[:5]
    )
    return {
        "reference_moments": len(reference["moments"]),
        "complete_in_top_five": hits(picks[:5]),
        "complete_in_shortlist": hits(picks + leads),
        "top_five_with_only_marked_filler": negatives,
        "event_leads": len(leads),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Directory containing <source>-old.json and <source>-v2.json."
    )
    folder = parser.parse_args().directory
    references = json.loads(Path(__file__).with_name("reference.json").read_text())
    scores = {}
    for name, reference in references.items():
        scores[name] = {
            revision: measure(
                json.loads((folder / f"{name}-{revision}.json").read_text()), reference
            )
            for revision in ["old", "v2"]
        }
    print(json.dumps(scores, indent=2))
