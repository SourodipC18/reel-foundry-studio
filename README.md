# Reel Foundry

Reel Foundry is an owner-only studio that turns supported YouTube links into downloadable, captioned vertical Reels. It can acquire footage from connected publisher catalogs, eligible openly licensed copies on Wikimedia Commons, and public YouTube media offered to the worker.

[Production studio](https://reel-foundry-studio.vercel.app) · [Phase 0 source experiment](phase0/README.md) · [Excerpt verification](evidence/phase1-production.json) · [Highlight verification](evidence/phase2-production.json)

## Run Reel Foundry on your Mac

Double-click **Open Reel Foundry.command** to start the local studio. Keep the launcher window open while it processes jobs. The first launch installs the Python dependencies and downloads the pinned Whisper and YAMNet models. It requires Python 3.12 and FFmpeg with libass support. To install the prerequisites with Homebrew, run `brew install python@3.12 ffmpeg`.

Choose an MP4 or paste a YouTube video link you have permission to clip, then select how many reels to generate. Link import needs internet access. If the import is unavailable, attach an MP4 directly to the same project. The local studio analyzes the file, renders vertical reels and offers English caption downloads when there is speech. This edition listens only on this Mac and works offline after setup. It stores projects under `~/Library/Application Support/Reel Foundry`. Reopen the launcher to recover unfinished work from saved analysis checkpoints and completed exports.

Open a finished reel and choose **Edit reel** to trim or join source ranges, adjust framing and caption height, correct caption words, and change the audio volume. An edited export appears as a separate version below the original. The local edition has its own project list.


## Run the standalone studio on a Linux server

On your own always-on Linux host with Docker, build the standalone target and start it with a named data volume. The first build downloads the pinned models. The container uses the host network so the app binds directly to the host's loopback interface. Keep port 8765 private.

```sh
docker build --target standalone -t reel-foundry-local .
docker run -d --name reel-foundry-local --restart unless-stopped \
  --network host --mount source=reel-foundry-data,target=/data reel-foundry-local
```

Connect from your computer through an authenticated SSH tunnel and open `http://127.0.0.1:8765`. Use the same local and remote ports so the studio can verify its browser origin. A mobile SSH client with local port forwarding can use the same setup.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 owner@your-server
```

The host continues processing when the tunnel closes. The named volume stores the database and project media across container restarts. On a server shared with other shell users, use a dedicated host or isolate the studio from those accounts, since processes on the same host can reach its loopback port.


## Sign in and use the studio

The public homepage introduces the project. Open the owner workspace at `/owner` to sign in. The deployed project grants studio access to its single owner account. The password is stored in the project's Supabase Vault. Use **Account settings → Change password** after first login. For a self-hosted instance, provision your own owner in Supabase Auth and add the account to `studio_members`.

Paste a YouTube watch link or shortened link, choose 5–10 Reels (default 8), and select **Generate Reels**. The worker retrieves the source, finds highlights and renders each one. Close the tab and return to the same account at any time. The project shows completed Reels and distinguishes layout preparation, rendering, checking, and saving. Each finished Reel has private MP4 playback and download. Spoken clips also have an SRT download. New scans translate speech into timed English captions while keeping the original audio. Bold uppercase captions appear over the upper picture by default. Spoken cuts can run up to 90 seconds to include a setup and its reply. In **Export settings**, choose clean subtitles or a bold style that highlights the word being spoken. Automatic framing chooses a layout per shot. It stacks detected split-screen or inset reaction panels, follows isolated subjects, and keeps wide scenes visible over a soft background. In the editor, two adjacent panels can be reordered and their source divider adjusted. Select **Keep full frame** for an unconditional fit.

Add an authorized MP4 or WebM once under **Add a gameplay preset**. Selecting it places the creator above muted gameplay. A short preset is used only when you allow looping. Without a suitable preset, the export uses fullscreen. Submitting a project with different export settings re-renders the requested Reels.

A short or repetitive video may yield fewer distinct Reels. Submit the same link to retry failed work or increase the count. Completed exports and the full-source analysis are reused. Open **Source highlights** to review the ranked passages and scan coverage. No Vyro account is required. A link still needs a matching accessible video file.

## Upload a video

Under **Generate Reels**, change **Source** to **Upload video**, select an MP4, MOV, M4V, WebM, MKV, AVI or MPEG video you have permission to clip, and generate. Uploads support files up to 256 MiB and source durations from 15 seconds to 120 minutes, subject to the workspace storage limit. The browser sends the file directly to private storage in 16 MiB parts. Keep the tab open while the upload completes. After the job is queued, analysis and rendering continue in the cloud. The worker converts videos that need it into a browser-playable MP4. Conversion needs storage for the uploaded file and its browser copy. The finished Reels use the same editor, captions, and downloads as YouTube projects.

## Cross-creator links and optional Vizard processing

The free route accepts YouTube links across creators and needs no YouTube API key. It checks connected original-footage catalogs, then searches reviewed Commons records by structured YouTube ID and source credit. If those routes do not provide footage, the worker tries a direct YouTube import using yt-dlp. It downloads public video and audio streams, checks the duration and size, and prepares the file for the same editor as uploads. Direct imports support 15 seconds to 120 minutes and up to 256 MiB. YouTube can decline access from the hosting provider or offer incompatible streams. Choose **Attach video file** on that project to continue with your own copy and existing export settings. Catalog matches retain their source attribution and license checks. The independent worker scans the full timeline for spoken exchanges, local visual reveals, and YAMNet audio events such as laughter and gasps. Open **Source highlights → Candidate moments from the full scan** to inspect the timestamp and surrounding context. The export ranker also considers complete speech and visual sequences. Scores estimate editorial appeal. The studio does not measure future views.

An optional managed route accepts YouTube watch links for Vizard. Set the server-only `VIZARD_API_KEY` and a positive integer `VIZARD_DAILY_MINUTES` on both the web service and renderer. The owner can then select **Use Vizard minutes** when generating a batch. The studio tries the free route first. A managed submission requires a verified public duration of 1–120 minutes and room in the daily budget for the rounded-up source minutes. Submitting the same project again reuses its reservation. An uncertain submission requires checking the Vizard project list before reconciling its receipt. No new charge is attempted automatically.

Vizard's API requires a paid account. It processes accepted work in the background. Opening a managed batch retrieves fresh provider MP4 links and its editor link, when available. The managed route returns up to the requested count of distinct 15–60 second clips in provider-score order and uses the provider editor. The native timeline, gameplay presets, private file storage and ZIP downloads apply to independently generated batches. [Vizard API pricing](https://docs.vizard.ai/docs/pricing) · [Output fields](https://docs.vizard.ai/docs/retrieve-video-clips)

## Optional GPT assistance

The default worker processes media locally. Setting both `FOUNDRY_GPT_ASSIST=1` and a server-only `OPENAI_API_KEY` opts the renderer into metered OpenAI requests. GPT-6 Luna receives sampled frames and timestamped dialogue once per two-minute section. GPT-6.1 Terra can review up to two ambiguous shots per generated reel or editor section. GPT-6.2 Sol reviews up to six shortlisted moments per standard batch using timestamped frames, the transcript, and local event cues. It can revise the cut or reject the moment. Each call uses the Responses API with storage disabled. Invalid or unavailable responses fall back to local analysis. The timestamp benchmark and its results are in [benchmarks](benchmarks/README.md).

## Cancel and resume a batch

Choose **Cancel batch** while the source, analysis, or Reels are processing. You can still play and download completed Reels. **Resume unfinished Reels** continues with the stored analysis checkpoint and existing exports. Individually requested editor exports run independently. After a worker interruption, a new worker can reclaim unfinished work when its three-minute lease expires. Each uninterrupted lease can publish only its own result. Three interrupted attempts mark the item for manual retry.

**Studio usage** shows today's worker starts and private storage usage including pending uploads. The owner studio allows two simultaneous source requests and one rendering worker, accepts sources up to 120 minutes, and budgets 900 MiB for both media buckets together. Each UTC day allows 100 starts across source retrieval, analysis, Reel rendering and editor rendering. Pending work waits for the next UTC day when the allowance runs out. A gameplay upload may reserve up to 48 MiB for an hour. The worker runs speech recognition locally. The count limit controls processing work; the hosting plan determines charges for the always-on worker.

In **Your projects**, use **Remove project** to free space from a finished or cancelled project. This removes its source, Reels, and edits from the workspace. Storage usage updates after the renderer completes the background cleanup.

## Edit and export a Reel

Choose **Edit** on a finished Reel. Seek in the original footage using the waveform or transcript. Under **Cut spoken footage**, trim either boundary or split, reorder, add, and remove sections. Under **Correct caption text**, select a word to change its spelling or timing. The editor also supports manual horizontal cropping, caption placement, gameplay presets, and audio levels. Drafts autosave to your owner workspace. Undo and redo are available during the editing session.

Use **Extend setup** and **Hold reaction longer** to add up to three seconds to the selected cut while staying within the source and the 90-second edit limit. **Place captions over the upper picture** positions subtitles inside the picture. Turn it off to place captions manually. Clean and bold caption styles use a Devanagari-capable font for Hindi text.

Choose **Render preview & export** to render the saved version. Its preview and download use the same private MP4. Previous renders and the generated original remain available. On the results screen, select **Download all as ZIP**, or select individual Reels and download a smaller ZIP. Batch ZIPs contain the generated MP4s and available SRTs. Edited versions have individual downloads in the editor.

## Production verification

On November 29, 2026, a signed-in Chromium session submitted an unseen YouTube URL for Professor Gilbert Strang's *Elimination with Matrices*. The worker obtained the 108,128,339-byte source from the MIT OpenCourseWare catalog, measured 47 minutes 41 seconds of footage, and stored the source in seven private objects. The job completed in 74.3 seconds on its first attempt while the browser was closed.

A new browser process restored the session, played the result at a phone viewport size, and downloaded the MP4. Independent FFprobe inspection and full decoding confirmed a 15-second, 1080 × 1920, 30 fps H.264/AAC file. A second signed-in account could neither list the first account's job nor sign its export. The isolated check account was removed afterward. The example excerpt is trimmed and vertically fitted, and retains the original noncommercial share-alike license. [Original lecture](https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/resources/lecture-2-elimination-with-matrices/) · [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

On November 30, the owner started **Find highlights** on the same lecture. The production worker scanned 47:41 in 3:30, covering 24 windows, 5,504 timed words, and 5,722 visual samples. It produced 20 candidates in each duration range on the first attempt. The complete check took 3:56, including reopening the workspace at a 390 × 844 viewport, reviewing 5, 8, and 10 picks, and switching duration ranges. Those changes reused the stored analysis. The estimated incremental cost of this run was $0 on the existing plans.

Three timestamps were marked from MIT's captions before the scan. Of the default top ten, one pick kept the complete question and answer at 5:27. Another reached the worked example at 23:49 but cut off part of the answer. The transition to inverse matrices at 43:20 appeared in the wider-duration top ten and in the full default list. This check used lecture footage. Live ranking quality on a partner gaming source still needs verification.

Additional local PostgreSQL tests exercised membership checks, duplicate submissions, the two-active-job limit, expired leases, stale worker writes, and storage access policies. The test suite also checks the catalog reader against multiple creators and videos.

## Cloud components

- Next.js and TypeScript serve the workspace. Supabase Auth authenticates users. Access to queue work requires membership in `studio_members`.
- PostgreSQL stores jobs and source manifests. The worker claims jobs atomically, renews its lease, and can reclaim an interrupted job. Ownership policies protect each workspace.
- A Vercel daemon runs the Python worker with FFmpeg and FFprobe. The worker streams approved source bytes to its temporary filesystem, splits originals into 16 MiB private storage objects, and publishes the output only after verification. Each workspace can have two active jobs, and this worker processes one at a time.
- The analysis worker runs a pinned multilingual Whisper small model locally on its CPU to obtain word timestamps. It uses transcript phrasing, pauses, audio and movement to rank passages, then samples the leading candidates at a higher frame rate. The editorial score estimates suitability for clipping. Full transcripts and resumable checkpoints are restricted to the backend.
- The shared public importer searches Wikimedia Commons by exact YouTube ID across channels. It checks the source credit, title, review status, reuse license, video format, file size, checksum, and archive duration. A match needs no channel setup. Credits and license information travel with the rendered excerpt. Highlight timestamps refer to the verified Commons copy. A YouTube listing on its own supplies no source file. [Commons file information](https://www.mediawiki.org/wiki/API:Imageinfo)
- The MIT source adapter is live for MIT's 18.06 publisher catalog. The generic reader accepts existing, publisher-generated indexes and can be scoped per workspace via `WORKSPACE_CATALOGS` on hosts with mounted archives. Production partner catalogs, including Vyro, still require a permitted full-source integration. An unconnected source receives an actionable status.
- This deployment uses Vercel Hobby and Supabase Free. The live test's estimated incremental provider charge is $0. One 1 GiB renderer remains active in production so it can receive new jobs. Idle time consumes Vercel's team-wide 420 GB-hour monthly daemon allocation. Its time to exhaustion depends on other team usage. The separate Supabase Free project has 1 GB of file storage. [Daemon quotas](https://vercel.com/docs/daemons/limits) · [Supabase pricing](https://supabase.com/pricing)

## Development and operations

The database migrations are under `supabase/migrations`. Connect a dedicated Supabase project and apply them in filename order before enabling the worker. Disable public and anonymous signup in the Supabase Auth settings. The production deployment also applies `supabase/ops/lock-owner-signups.sql` after provisioning the owner. This database lock blocks account creation, including administrator-created accounts, until an administrator removes the named trigger. Give invited accounts a row in `studio_members` using an administrator connection. The web app uses only the Supabase origin and publishable key. The worker uses the Supabase origin and server secret. The Marketplace integration provides these settings on the deployed project.

The deployment requests one renderer in `iad1` so the production queue has a worker after release. Verify readiness with `vercel daemons inspect renderer` and check that a submitted job leaves the queue. To pause it after use, run `vercel daemons scale renderer iad1=0` from the linked project. To resume processing run `vercel daemons scale renderer iad1=1`. Queued jobs remain in PostgreSQL.

```sh
npm ci --prefix web
npm run build --prefix web
npm ci --prefix tests
npm test --prefix tests
python3 -m unittest discover -s phase0
# In a Python 3.12 virtual environment
python3 -m pip install -r worker/requirements.txt
python3 -m unittest discover -s worker -v
```
