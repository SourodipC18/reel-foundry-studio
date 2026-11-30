# Reel Foundry

Reel Foundry is an owner-only clipping studio for connected creator catalogs and eligible publicly licensed videos. Paste a YouTube watch or shortened URL to get a 15-second portrait excerpt, then scan the full source for ranked highlights. Each pick includes original timestamps, a transcript excerpt when speech is present, an editorial score, and a link to watch that moment. Phase 3 adds automatic captioned Reel exports.

[Production studio](https://reel-foundry-studio.vercel.app) · [Phase 0 source experiment](phase0/README.md) · [Excerpt verification](evidence/phase1-production.json) · [Highlight verification](evidence/phase2-production.json)

## Sign in and use the studio

The public homepage introduces the project. Open the owner workspace at `/owner` to sign in. The deployed project grants studio access to its single owner account. The password is stored in the project's Supabase Vault. Use **Account settings → Change password** after first login. For a self-hosted instance, provision your own owner in Supabase Auth and add the account to `studio_members`.

Paste a URL into **Source desk** and choose **Render excerpt**. You can close the browser and return to the same account to watch the completed export. Downloads are signed for five minutes. Press **Play excerpt** or **Download MP4** to get a fresh link. Repeating a successful submission reopens the existing result.

After the excerpt is ready, choose **Find highlights**. The worker scans the full timeline in overlapping two-minute windows and checkpoints each window. You can close the browser while it runs. Return to review eight picks by default, choose any count from five to ten, or select **Review more candidates**. Switching between 15–60 seconds and 8–90 seconds reuses the saved analysis. Short or repetitive footage may yield fewer picks. Open **Analysis coverage** to inspect the scanned ranges.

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
- The analysis worker runs a pinned Whisper tiny model locally on its CPU to obtain word timestamps. It uses transcript phrasing, pauses, audio and movement to rank passages, then samples the leading candidates at a higher frame rate. The editorial score estimates suitability for clipping. Full transcripts and resumable checkpoints are restricted to the backend.
- The shared public importer searches Wikimedia Commons by exact YouTube ID across channels. It checks the source credit, title, review status, reuse license, video format, file size, checksum, and archive duration. A match needs no channel setup. Credits and license information travel with the rendered excerpt. Highlight timestamps refer to the verified Commons copy. A YouTube listing on its own supplies no source file. [Commons file information](https://www.mediawiki.org/wiki/API:Imageinfo)
- The MIT source adapter is live for MIT's 18.06 publisher catalog. The generic reader accepts existing, publisher-generated indexes and can be scoped per workspace via `WORKSPACE_CATALOGS` on hosts with mounted archives. Production partner catalogs, including Vyro, still require a permitted full-source integration. An unconnected source receives an actionable status.
- This deployment uses Vercel Hobby and Supabase Free. The live test's estimated incremental provider charge is $0. One 1 GiB renderer remains active in production so it can receive new jobs. Idle time consumes Vercel's team-wide 420 GB-hour monthly daemon allocation. Its time to exhaustion depends on other team usage. The separate Supabase Free project has 1 GB of file storage. [Daemon quotas](https://vercel.com/docs/daemons/limits) · [Supabase pricing](https://supabase.com/pricing)

## Development and operations

The database migrations are under `supabase/migrations`. Connect a dedicated Supabase project and apply them in filename order before enabling the worker. Disable public and anonymous signup in the Supabase Auth settings. The production deployment also applies `supabase/ops/lock-owner-signups.sql` after provisioning the owner. This database lock blocks account creation, including administrator-created accounts, until an administrator removes the named trigger. Give invited accounts a row in `studio_members` using an administrator connection. The web app uses only the Supabase origin and publishable key. The worker uses the Supabase origin and server secret. The Marketplace integration provides these settings on the deployed project.

The repository defaults to zero daemon instances. Production has a one-instance override in `iad1`. To pause it after use, run `vercel daemons scale renderer iad1=0` from the linked project. To resume processing run `vercel daemons scale renderer iad1=1`. Queued jobs remain in PostgreSQL.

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
