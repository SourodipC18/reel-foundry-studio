# Phase 0 · Fresh-link source experiment

The local CLI takes one YouTube watch or shortened URL per video. A new run directory holds the source and its acquisition record. Multiple creator connections can coexist. A link with no matching approved source returns `source_unavailable` (exit 2). Network, malformed catalog, and media errors are recorded separately (exit 1).

## Results on 29 November 2026

| Check | Result |
| --- | --- |
| Requested partner link | YouTube identified `QQV-0OUGxGs` as “Whatever You Steal in GTA 6, You Keep!” by MrBeast Gaming. The user reported Vyro campaign access. A matching campaign source has yet to be connected. No source bytes or excerpt were obtained for this video. See [partner result](evidence/partner-result.json). |
| Independent live reference | One ordinary YouTube URL, `J7DzL2_Na80`, resolved through MIT OpenCourseWare’s public 18.06 lecture index. The publisher’s player referenced both that exact ID and the archive download. The run fetched 92,409,278 bytes. FFprobe measured 2,388.886 seconds. The public YouTube watch page reported 2,389 seconds. This checks identity and duration; frame-level alignment was not tested. |
| Export | Seconds 60–75 of the reference were fitted into a 1080 × 1920 portrait frame, preserving the blackboard. The H.264/AAC export ran at 30 fps. A full FFmpeg decode passed and a sample frame was inspected. [MP4](evidence/ocw-reference.mp4) · [FFprobe, checksum and timings](evidence/ocw-verification.json) |
| Time and cost | Acquisition took 160.88 seconds. Render and decode verification took 4.28 seconds. This local test incurred no paid API or cloud charges. Future private storage, transfer, and worker costs depend on the connected account and hosting. |
| Multiple creators | Local fixture tests covered two creator catalogs with two videos each, a new creator, the wrong creator, an unapproved edit, denied permission, duplicate matches and a file outside the archive. Live partner-catalog coverage remains unverified. |

## Source coverage and setup

The included reference adapter reads the publisher's live 35-entry lecture index. Only one lecture was fetched and decoded. Professor Gilbert Strang and MIT OpenCourseWare provided the original. This 15-second excerpt is trimmed and vertically padded, and is available under the same noncommercial share-alike license. [Original lecture](https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/resources/lecture-1-the-geometry-of-linear-equations/) · [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

For a creator whose publishing system already records approved masters, the generic adapter reads a mounted archive and its publisher-generated index. Configure `CREATOR_CATALOGS` with the path to an operator-owned registry. Each item in its `catalogs` list supplies a display `name`, an absolute archive `directory`, and the channel's `youtube_channel_url` as returned by YouTube oEmbed. Each archive's `published.json` has a `videos` list with `youtube_id`, `asset_id`, `file` relative to the mount, `edition` set to `published`, and `clip_allowed` set to true. The publishing integration supplies these entries automatically. This experiment includes the reader; generating the index from a specific partner system requires that system's integration. There is no per-video mapping screen.

Vyro directs creators to each campaign's **Content to use** section. A campaign can link to a Frame.io folder. Partner validation requires a campaign containing the full approved published edit, a supported way to read it, and a reliable association with its YouTube ID. If the campaign supplies only short assets, coverage is limited to those assets. The public listings examined did not establish a match for the requested video. [Vyro asset guide](https://vyro.com/help/getting-started/where-can-i-find-content-to-clip) · [Vyro getting started](https://vyro.com/help/getting-started)

YouTube's Data API documents video metadata; its developer policies set conditions on obtaining audiovisual content through the API. Vizard documents YouTube inputs and download URLs for generated clips. Its API pricing guide lists paid-plan inclusion and billing by input minutes; its pricing page advertises watermark-free exports on Creator. The reviewed documentation did not establish access to the full source for our own editor, campaign-specific permission, or independent rebranding rights. No vendor job was submitted. [YouTube video API](https://developers.google.com/youtube/v3/docs/videos/list) · [YouTube policies](https://developers.google.com/youtube/terms/developer-policies#e-handling-youtube-data-and-content) · [Vizard inputs](https://docs.vizard.ai/docs/basic) · [Outputs](https://docs.vizard.ai/docs/retrieve-video-clips) · [API pricing](https://docs.vizard.ai/docs/pricing) · [Plan features](https://vizard.ai/pricing)

## Reproduce locally

Use Python 3.9+ and FFmpeg/FFprobe on PATH, or set `FFMPEG` and `FFPROBE` to their executable paths. From this directory, use a fresh private working directory for each acquisition. The local experiment limits each download to 2 GB. No Vercel deployment or production workspace is part of this run.

```sh
python3 test_catalogs.py
python3 acquire.py 'https://youtu.be/J7DzL2_Na80' --run /tmp/reel-reference-001
python3 render.py /tmp/reel-reference-001
```
