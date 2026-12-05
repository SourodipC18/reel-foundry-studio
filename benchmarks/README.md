# Highlight discovery and portrait framing

The reference file contains eight annotated moments across six inputs. Five use independent source footage, and one is a scripted Hinglish timing control. The intervals record setup, event, and end in seconds. The benchmarks use editor-selected or scripted references. Owner preference and audience retention require separate measurements.

Run the old and new analysis workers on identical inputs. Save their JSON results as `<source>-old.json` and `<source>-v2.json`. Run `python3 benchmarks/compare.py DIRECTORY`. The reference file links each original and records the offset for the cartoon excerpt. The Hinglish fixture is 65 seconds with a card appearing at 23 seconds and the spoken response at 28–35 seconds. The stored comparison uses Whisper tiny on both sides to isolate the discovery change. The earlier saved lecture analysis supplies its baseline. GPT assistance was off.

| Measure | Previous engine | New discovery engine |
| --- | ---: | ---: |
| Complete reference moments in candidate pool | 3/8 | 7/8 |
| Complete reference moments in top five exports per source | 3/8 | 4/8 |
| Top-five clips containing a marked ordinary interval and no complete marked moment | 0 | 1 |

A hit requires a single window to cover the full reference interval. The pool includes the existing ranked windows and the new event leads with surrounding context. A larger pool can increase recall and include extra filler. The score does not measure popularity. See [per-source results](comparison.json).

A second [release-model comparison](release-comparison.json) ran the same six inputs with Whisper small and the deployed discovery settings. The pool contained 6/8 complete moments, with 3/8 in the top five. There were 1 top-five clips matching a marked ordinary interval without a complete reference moment. The full 47:41 lecture completed all 24 analysis sections. The exact-source framing comparison also tests an inset surrounded by textured clothing, hair, and text.

Local render checks covered a side-by-side fixture, an inset cartoon next to its host, wide gameplay, an editor panel override, a stacked gameplay preset, and a silent two-shot source that switches layouts. The multi-shot result retained both video and audio streams and matched the selected duration within 0.15 s.

A separate CPU comparison used two short synthesized Hindi and Hinglish passages with the same decoding settings. Tiny used 5.8 s and peaked at 418 MiB. Small used 14.0 s and peaked at 725 MiB on the same Mac. Small preserved more of the original Hindi and rendered it in Devanagari, with several transcription errors still present. These are local sample measurements. The production image uses multilingual small. Live GPT inference requires separately configured API access.

## Phase 3 editorial replay

The saved Phase 2 release-model analysis was replayed through the local Phase 3 editor using the same timed words, ranked windows and event cues. Complete moments in the standard top five increased from 3/8 to 5/8. One marked ordinary interval still appeared in a top-five export. This comparison checks the eight timing annotations. Human preference, generalization to additional uploads, and live GPT review need separate tests. See [per-source editorial results](editorial-comparison.json).

## Final export checks

The same final editor code rendered and fully decoded three local 1080 × 1920 exports. The two-cut Hindi reaction sample rendered in 3.46 s for an 8.52 s output. A 7 s gameplay cut rendered in 5.51 s and an 8 s lecture cut in 2.09 s. Each run reported layout preparation before encoding and produced editable captions. These are local short-export timings and do not estimate cloud cost. The release runs the existing CPU worker and GPT assistance requires separate API configuration.
