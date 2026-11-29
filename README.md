# Reel Foundry

A private, multi-creator clipping studio. Phase 1 accepts a YouTube watch or shortened URL, queues a job, acquires a matching full source from a connected publisher, and renders a 15-second portrait excerpt. The authenticated workspace shows progress, playback, and MP4 downloads. Automatic highlight selection and captioned batches are later phases.

[Production studio](https://reel-foundry-studio.vercel.app) · [Phase 0 source experiment](phase0/README.md) · [Production acceptance record](evidence/phase1-production.json)

## Sign in and use the studio

The public homepage introduces the project. Open the owner workspace at `/owner` to sign in. The deployed project grants studio access to its single owner account. The password is stored in the project's Supabase Vault. Use **Account settings → Change password** after first login. For a self-hosted instance, provision your own owner in Supabase Auth and add the account to `studio_members`.

Paste a URL into **Source desk** and choose **Render excerpt**. You can close the browser and return to the same account to watch the completed export. Downloads are signed for five minutes. Press **Play excerpt** or **Download MP4** to get a fresh link. Repeating a successful submission reopens the existing result.

## Production verification

On November 29, 2026, a signed-in Chromium session submitted an unseen YouTube URL for Professor Gilbert Strang's *Elimination with Matrices*. The worker obtained the 108,128,339-byte source from the MIT OpenCourseWare catalog, measured 47 minutes 41 seconds of footage, and stored the source in seven private objects. The job completed in 74.3 seconds on its first attempt while the browser was closed.

A new browser process restored the session, played the result at a phone viewport size, and downloaded the MP4. Independent FFprobe inspection and full decoding confirmed a 15-second, 1080 × 1920, 30 fps H.264/AAC file. A second signed-in account could neither list the first account's job nor sign its export. The isolated check account was removed afterward. The example excerpt is trimmed and vertically fitted, and retains the original noncommercial share-alike license. [Original lecture](https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/resources/lecture-2-elimination-with-matrices/) · [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)

Additional local PostgreSQL tests exercised membership checks, duplicate submissions, the two-active-job limit, expired leases, stale worker writes, and storage access policies. The test suite also checks the catalog reader against multiple creators and videos.

## Cloud components

- Next.js and TypeScript serve the workspace. Supabase Auth authenticates users. Access to queue work requires membership in `studio_members`.
- PostgreSQL stores jobs and source manifests. The worker claims jobs atomically, renews its lease, and can reclaim an interrupted job. Ownership policies protect each workspace.
- A Vercel daemon runs the Python worker with FFmpeg and FFprobe. The worker streams approved source bytes to its temporary filesystem, splits originals into 16 MiB private storage objects, and publishes the output only after verification. Each workspace can have two active jobs, and this worker processes one at a time.
- The production source adapter is live for MIT's 18.06 publisher catalog. The generic reader accepts existing, publisher-generated indexes and can be scoped per workspace via `WORKSPACE_CATALOGS` on hosts with mounted archives. Production partner catalogs, including Vyro, still require a permitted full-source integration. An unconnected source receives an actionable status.
- This deployment uses Vercel Hobby and Supabase Free. The live test's estimated incremental provider charge is $0. One 1 GiB renderer remains active in production so it can receive new jobs. Idle time consumes Vercel's team-wide 420 GB-hour monthly daemon allocation. Its time to exhaustion depends on other team usage. The separate Supabase Free project has 1 GB of file storage. [Daemon quotas](https://vercel.com/docs/daemons/limits) · [Supabase pricing](https://supabase.com/pricing)

## Development and operations

The database migrations are under `supabase/migrations`. Connect a dedicated Supabase project and apply them in filename order before enabling the worker. Disable public and anonymous signup in the Supabase Auth settings. The production deployment also applies `supabase/ops/lock-owner-signups.sql` after provisioning the owner. This database lock blocks account creation, including administrator-created accounts, until an administrator removes the named trigger. Give invited accounts a row in `studio_members` using an administrator connection. The web app uses only the Supabase origin and publishable key. The worker uses the Supabase origin and server secret. The Marketplace integration provides these settings on the deployed project.

The repository defaults to zero daemon instances. Production has a one-instance override in `iad1`. To pause it after use, run `vercel daemons scale renderer iad1=0` from the linked project. To resume processing run `vercel daemons scale renderer iad1=1`. Queued jobs remain in PostgreSQL.

```sh
npm ci --prefix web
npm run build --prefix web
npm ci --prefix tests
npm test --prefix tests
python3 phase0/test_catalogs.py
```
