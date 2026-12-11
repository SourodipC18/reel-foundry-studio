"use client";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { createClient, type User } from "@supabase/supabase-js";

import Highlights, { analysisActivity, type Analysis } from "./highlights";

import ManagedResults from "./managed-results";
import ExportSettings from "./export-settings";
import ProgressIndicator from "./progress-indicator";
import ReelExports, { renderActivity, type Reel } from "./reel-exports";

type Job = {
  managed_batches: {project_id:string|null; detail:string|null} | null;
  reel_count: number | null;
  id: string;
  video_id: string | null;
  status: string;
  title: string | null;
  creator: string | null;
  detail: string | null;
  created_at: string;
  updated_at: string;
  export_key: string | null;
};
const columns =
  "id,video_id,status,title,creator,detail,created_at,updated_at,export_key,reel_count,managed_batches(project_id,detail)";
const stages: Record<string, string> = {
  uploading: "Waiting for video upload",
  queued: "Queued",
  acquiring: "Finding full source",
  rendering: "Rendering excerpt",
  saving: "Saving private files",
  ready: "Ready",
  unavailable: "Source unavailable",
  failed: "Render failed",
  cancelled: "Batch cancelled",
};

function parseLink(value: string) {
  const message = "Paste a YouTube video link, such as https://youtu.be/VIDEO_ID.";
  const input = value.trim();
  let url: URL;
  try {
    url = new URL(/^https?:\/\//i.test(input) ? input : "https://" + input);
  } catch {
    throw Error(message);
  }
  let id = "";
  if (url.hostname === "youtu.be") id = url.pathname.slice(1);
  if (["youtube.com", "www.youtube.com", "m.youtube.com"].includes(url.hostname)) {
    if (url.pathname === "/watch" && url.searchParams.getAll("v").length === 1)
      id = url.searchParams.get("v") || "";
    else id = /^\/(?:shorts|live)\/([\w-]{11})\/?$/.exec(url.pathname)?.[1] || "";
  }
  if (url.username || url.password || url.port || !/^[\w-]{11}$/.test(id))
    throw Error(message);
  return id;
}

function waitingForRenderer(job: Job) {
  return job.status === "queued" && Date.now() - Date.parse(job.updated_at) >= 60_000;
}

function generationStatus(job: Job, analysis: Analysis | undefined, batch: Reel[]) {
  if (job.managed_batches) return job.managed_batches.detail || "Your managed batch is available in this project.";
  if (waitingForRenderer(job)) return "Still queued. The renderer hasn’t picked up this video yet.";
  if (job.status === "unavailable") return job.detail || "No matching footage was found for this link.";
  if (job.status === "failed") return job.detail || "Source processing failed. You can retry from the project.";
  if (job.status === "acquiring" && !job.video_id) return "Reading the uploaded video";
  if (job.status !== "ready") return job.detail || stages[job.status] || job.status;
  if (analysis?.status === "failed" || analysis?.status === "cancelled")
    return analysis.detail || ("Highlight analysis " + analysis.status + ".");
  if (analysis?.status !== "ready")
    return analysisActivity(analysis);
  const count = job.reel_count ?? 0;
  const total = Math.min(count, analysis.candidates?.length ?? 0);
  const ready = batch.filter(r => r.status === "ready").length;
  if (!total) return "The scan finished without finding a distinct highlight. Open the project to review the source.";
  if (ready === total) return ready + (ready === 1 ? " Reel is" : " Reels are") + " ready to play and download.";
  const rendering = batch.find(r => r.status === "rendering");
  if (rendering) return renderActivity(rendering) + " · " + ready + " of " + total + " ready.";
  if (batch.some(r => r.status === "queued")) return "Queued for rendering · " + ready + " of " + total + " ready.";
  if (batch.some(r => r.status === "cancelled")) return "Batch cancelled. " + ready + " of " + total + " Reels ready.";
  if (batch.some(r => r.status === "failed")) return ready + " of " + total + " ready. Open the project to retry failed Reels.";
  return "Queued for rendering · " + ready + " of " + total + " ready.";
}

// null marks active work without a percentage. undefined marks an inactive display.
function generationProgress(job: Job, analysis: Analysis | undefined, batch: Reel[]) {
  if (job.managed_batches || waitingForRenderer(job)) return undefined;
  if (["queued", "acquiring", "rendering", "saving"].includes(job.status)) return null;
  if (job.status !== "ready" || !job.reel_count) return undefined;
  if (!analysis) return null;
  if (["failed", "cancelled"].includes(analysis.status)) return undefined;
  if (analysis.status === "queued") return null;
  if (analysis.status !== "ready") return analysis.progress;
  const rendering = batch.find((reel) => reel.status === "rendering");
  if (rendering) return rendering.progress;
  if (batch.some((reel) => reel.status === "queued")) return null;
  if (!batch.length && analysis.candidates?.length) return null;
  return undefined;
}

export default function Studio({
  origin,
  publicKey,
  managedEnabled = false,
}: {
  origin: string;
  publicKey: string;
  managedEnabled?: boolean;
}) {
  const db = useMemo(
    () => (origin && publicKey ? createClient(origin, publicKey) : null),
    [origin, publicKey],
  );
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(Boolean(db));
  const [notice, setNotice] = useState("");
  const [submission, setSubmission] = useState<{id: string} | null>(null);
  const [observed, setObserved] = useState<typeof submission>(null);
  const [statusError, setStatusError] = useState("");
  const [generateError, setGenerateError] = useState("");
  const [sourceMode, setSourceMode] = useState<"youtube" | "upload">("youtube");
  const [attachment, setAttachment] = useState<Job | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [usage, setUsage] = useState<{starts:number;limit:number;reserved_bytes:number;limit_bytes:number} | null>(null);
  const [reels, setReels] = useState<Reel[]>([]);
  const [analyses, setAnalyses] = useState<Analysis[]>([]);
  const [version, refresh] = useState(0);
  const [player, setPlayer] = useState<{ id: string; url: string } | null>(
    null,
  );
  const checkedUser = useRef<string | null>(null);
  useEffect(() => {
    if (!db) return;
    let active = true;
    let authRevision = 0;
    let timer: ReturnType<typeof setTimeout>;
    const { data } = db.auth.onAuthStateChange((_event, session) => {
      clearTimeout(timer);
      const revision = ++authRevision;
      if (!session) {
        checkedUser.current = null;
        setSubmission(null);
        setGenerateError("");
        setUser(null);
        setLoading(false);
        setJobs([]);
        setReels([]);
        setAnalyses([]);
        setPlayer(null);
        return;
      }
      if (checkedUser.current !== session.user.id) {
        setUser(null);
        setJobs([]);
        setReels([]);
        setAnalyses([]);
        setPlayer(null);
        setLoading(true);
      }
      // Supabase Auth callbacks run under its session lock.
      timer = setTimeout(async () => {
        const { data: allowed, error } = await db.rpc("has_studio_access");
        if (!active || revision !== authRevision) return;
        if (!allowed || error) {
          setNotice(
            error
              ? "Could not verify workspace access. Sign in again."
              : "This account does not have access to the studio.",
          );
          await db.auth.signOut({ scope: "local" });
          return;
        }
        if (checkedUser.current !== session.user.id) {
          try {
            const saved = sessionStorage.getItem("reel-foundry:last-job:" + session.user.id);
            setSubmission(saved ? {id: saved} : null);
          } catch { setSubmission(null); }
        }
        checkedUser.current = session.user.id;
        setUser(session.user);
        setLoading(false);
      }, 0);
    });
    return () => {
      active = false;
      clearTimeout(timer);
      data.subscription.unsubscribe();
    };
  }, [db]);
  useEffect(() => {
    if (!db || !user) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const [{ data, error }, usageResult] = await Promise.all([db!
        .from("render_jobs")
        .select(columns)
        .order("updated_at", { ascending: false })
        .limit(50), db!.rpc("studio_usage")]);
      if (!alive) return;
      if (error) {
        setStatusError("Could not refresh project status. The studio will retry automatically.");
        if (!submission) setNotice("Could not load your jobs. The studio will try again.");
      } else {
        setStatusError("");
        const rows = [...(data || [])];
        if (submission && !rows.some(row => row.id === submission.id)) {
          const selected = await db!.from("render_jobs").select(columns).eq("id", submission.id).maybeSingle();
          if (!alive) return;
          if (selected.data) rows.unshift(selected.data);
          else if (!selected.error) {
            setSubmission(null);
            try { sessionStorage.removeItem("reel-foundry:last-job:" + user!.id); } catch {}
          }
        }
        setObserved(submission);
        setJobs(rows.map((job) => ({...job, managed_batches: Array.isArray(job.managed_batches)
          ? job.managed_batches[0] ?? null : job.managed_batches})));
        if (!usageResult.error) setUsage(usageResult.data);
        const ready =
          rows.filter((job) => job.status === "ready").map((job) => job.id) ??
          [];
        if (ready.length) {
          const { data: loaded, error: analysisError } = await db!
            .from("source_analyses")
            .select(
              "job_id,status,progress,detail,duration_ms,coverage,candidates,wider_candidates",
            )
            .in("job_id", ready);
          if (!alive) return;
          if (analysisError)
            setNotice("Could not load highlights. The studio will try again.");
          else setAnalyses(loaded ?? []);
          const result = await db!
            .from("reels")
            .select(
              "reel_id,job_id,position,status,progress,candidate,export_key,subtitle_key",
            )
            .in("job_id", ready)
            .order("position");
          if (!alive) return;
          if (result.error)
            setNotice("Could not load your Reels. The studio will try again.");
          else setReels(result.data ?? []);
        } else setAnalyses([]);
      }
      timer = setTimeout(() => void poll(), 4000);
    }
    void poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [db, user?.id, version, submission]);
  function attachVideo(job: Job) {
    setAttachment(job);
    setSourceMode("upload");
    setGenerateError("");
    document.getElementById("render-form")?.scrollIntoView({block: "center"});
  }
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!db || busy) return;
    const form = e.currentTarget;
    const data = new FormData(form);
    setNotice("");
    setGenerateError("");
    setBusy(true);
    try {
      if (!user) {
        const { error } = await db.auth.signInWithPassword({
          email: String(data.get("email")),
          password: String(data.get("password")),
        });
        if (error) throw error;
      } else {
        const count = Number(data.get("count"));
        const settings = {
          p_style: data.get("style") || "bold",
          p_frame: data.get("frame") || "auto",
          p_game: data.get("game") || null,
        };
        let jobId: string;
        if (sourceMode === "upload") {
          const file = data.get("source-file");
          if (!(file instanceof File) || !/\.(mp4|mov|m4v|webm|mkv|avi|mts|m2ts|ts|mpg|mpeg)$/i.test(file.name) || !file.size || file.size > 256 * 1024 * 1024)
            throw Error("Choose an MP4, MOV, WebM, MKV, AVI or MPEG video up to 256 MiB.");
          if (data.get("source-permission") !== "on") throw Error("Confirm you have permission to clip this video.");
          jobId = attachment?.id ?? crypto.randomUUID();
          setUploadProgress(0);
          const start = attachment
            ? await db.rpc("begin_source_attachment", {p_job: jobId, p_bytes: file.size})
            : await db.rpc("begin_source_upload", {
                p_id: jobId, p_title: file.name.slice(0, 150), p_bytes: file.size, p_count: count,
              });
          if (start.error) throw Error(start.error.message);
          const prefix = attachment ? `attachments/${start.data}` : "upload";
          const chunkSize = 16 * 1024 * 1024;
          for (let offset = 0; offset < file.size; offset += chunkSize) {
            const index = String(offset / chunkSize).padStart(4, "0");
            const part = file.slice(offset, offset + chunkSize);
            const uploaded = await db.storage.from("foundry-media").upload(
              `${user.id}/${jobId}/${prefix}/source-${index}`, part,
              {contentType: "application/octet-stream"},
            );
            if (uploaded.error) {
              if (!attachment) await db.rpc("abandon_source_upload", {p_id: jobId});
              throw Error("Video upload interrupted. " + uploaded.error.message + " Select the file and try again.");
            }
            setUploadProgress(Math.floor((offset + part.size) * 100 / file.size));
          }
          const queued = attachment
            ? await db.rpc("finish_source_attachment", {p_job: jobId, p_attempt: start.data})
            : await db.rpc("finish_source_upload", {p_id: jobId, ...settings});
          if (queued.error) {
            if (!attachment) await db.rpc("abandon_source_upload", {p_id: jobId});
            throw Error(queued.error.message);
          }
        } else {
          const id = parseLink(String(data.get("url")));
          const {data: queued, error} = await db.rpc("generate_with_fallback", {
            p_allow: managedEnabled && data.get("fallback") === "on",
            p_video_id: id,
            p_count: count,
            ...settings,
          });
          if (error) throw Error(error.message);
          if (typeof queued !== "string") throw Error("The studio did not return a project. Please try again.");
          jobId = queued;
        }
        setAttachment(null);
        setSubmission({id: jobId});
        try { sessionStorage.setItem("reel-foundry:last-job:" + user.id, jobId); } catch {}
      }
    } catch (error) {
      (user ? setGenerateError : setNotice)(
        error instanceof Error
          ? error.message
          : "Request failed. Please try again.",
      );
    } finally {
      setUploadProgress(null);
      setBusy(false);
    }
  }
  async function controlBatch(job: Job, resume: boolean) {
    if (!db || busy) return;
    setBusy(true);
    try {
      const { error } = await db.rpc("control_batch", { p_job: job.id, p_resume: resume });
      if (error) throw Error(error.message);
      refresh((v) => v + 1);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not update the batch.");
    } finally {
      setBusy(false);
    }
  }
  async function removeProject(job: Job) {
    if (!db || busy || !window.confirm("Remove this project and its private source, Reels, and edits?")) return;
    setBusy(true);
    try {
      const {error} = await db.rpc("remove_project", {p_job: job.id});
      if (error) throw Error(error.message);
      if (submission?.id === job.id) {
        setSubmission(null);
        try { sessionStorage.removeItem("reel-foundry:last-job:" + user?.id); } catch {}
      }
      setJobs(previous => previous.filter(project => project.id !== job.id));
      setNotice("Project removed. The renderer will reclaim its storage in the background.");
      refresh(v => v + 1);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Could not remove the project.");
    } finally {
      setBusy(false);
    }
  }
  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!db || busy) return;
    const form = event.currentTarget;
    const password = String(new FormData(form).get("new-password"));
    setBusy(true);
    try {
      const { error } = await db.auth.updateUser({ password });
      if (error) throw error;
      form.reset();
      setNotice("Your studio password has been updated.");
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Password change failed.",
      );
    } finally {
      setBusy(false);
    }
  }
  async function openFile(id: string, key: string | null, filename?: string) {
    if (!db || !key) return;
    const { data, error } = await db.storage
      .from("foundry-media")
      .createSignedUrl(key, 300, filename ? { download: filename } : undefined);
    if (error || !data) {
      setNotice("Could not open this private export. Please try again.");
      return;
    }
    if (filename) {
      const a = document.createElement("a");
      a.href = data.signedUrl;
      a.click();
    } else setPlayer({ id, url: data.signedUrl });
  }
  const submittedJob = submission && observed === submission ? jobs.find(job => job.id === submission.id) : null;
  const submittedAnalysis = analyses.find((item) => item.job_id === submittedJob?.id);
  const submittedBatch = submittedJob ? reels.filter(
    (reel) => reel.job_id === submittedJob.id && reel.position <= (submittedJob.reel_count ?? 0),
  ) : [];
  const submittedProgress = submittedJob
    ? generationProgress(submittedJob, submittedAnalysis, submittedBatch)
    : null;
  const availableProject = submittedJob?.status === "unavailable" && jobs.find(job => job.status === "ready" &&
    reels.some(reel => reel.job_id === job.id && reel.status === "ready" && reel.position <= (job.reel_count ?? 0)));
  return (
    <main>
      <header>
        <span className="wordmark">
          <i aria-hidden="true">▥</i> REEL FOUNDRY
        </span>
        <span>
          {user ? (
            <button className="quiet" onClick={() => void db?.auth.signOut()}>
              Sign out
            </button>
          ) : (
            "CLIPPING STUDIO"
          )}
        </span>
      </header>
      {!user ? (
        <section className="entry">
          <div className="intro">
            <div className="film" aria-hidden="true">
              <span />
              <span />
              <span />
              <span />
              <b />
            </div>
            <h1>
              Reel
              <br />
              <em>Foundry.</em>
            </h1>
            <p>A private cutting room for your creators’ footage.</p>
          </div>
          <div className="auth">
            <h2>Studio sign-in</h2>
            <p>Open your workspace to submit a source and review its export.</p>
            {loading ? (
              <p role="status">Opening workspace…</p>
            ) : db ? (
              <form onSubmit={submit}>
                <label>
                  Email
                  <input
                    type="email"
                    name="email"
                    autoComplete="username"
                    required
                  />
                </label>
                <label>
                  Password
                  <input
                    type="password"
                    name="password"
                    autoComplete="current-password"
                    required
                  />
                </label>
                <button disabled={busy}>
                  {busy ? "Signing in…" : "Sign in"}
                </button>
              </form>
            ) : (
              <p className="message" role="status">
                Studio setup is in progress. Sign-in opens when the private
                database is connected.
              </p>
            )}
          </div>
        </section>
      ) : (
        <section className="workspace">
          <h1>
            Reel <em>studio.</em>
          </h1>
          <div className="panel">
            <h2>Generate Reels</h2>
            <p>
              Paste a supported YouTube link or upload a video. Reels appear as they finish.
            </p>
            <form id="render-form" className="source-form" onSubmit={submit}>
              <label>
                Source
                <select value={sourceMode} disabled={busy} onChange={(event) => {
                  setAttachment(null);
                  setSourceMode(event.target.value === "upload" ? "upload" : "youtube");
                  setGenerateError("");
                }}>
                  <option value="youtube">YouTube link</option>
                  <option value="upload">Upload video</option>
                </select>
              </label>
              {sourceMode === "youtube" ? <label>
                YouTube link
                <input type="text" inputMode="url" autoCapitalize="none" spellCheck={false}
                  name="url" placeholder="https://youtu.be/…" required />
              </label> : <>
                {attachment && <p>Attach footage to <strong>{attachment.title || attachment.video_id}</strong>. Your Reel count and export settings are saved.{" "}
                  <button type="button" className="quiet" disabled={busy} onClick={() => setAttachment(null)}>Use a new project instead</button></p>}
                <label>Video file (up to 256 MiB)
                  <input type="file" name="source-file" accept=".mp4,.mov,.m4v,.webm,.mkv,.avi,.mts,.m2ts,.ts,.mpg,.mpeg" required disabled={busy} />
                </label>
                <label><input type="checkbox" name="source-permission" required /> I have permission to clip this video.</label>
              </>}
              {!attachment && <label className="highlight-count">
                Reels
                <select name="count" defaultValue="8">
                  {[5, 6, 7, 8, 9, 10].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>}
              {managedEnabled && sourceMode === "youtube" && <label><input type="checkbox" name="fallback"/> Use Vizard minutes if the free source search finds no footage. Managed clips use Vizard’s editor.</label>}
              <button disabled={busy}>
                {busy ? "Submitting…" : attachment ? "Attach and generate Reels" : "Generate Reels"}
              </button>
            </form>
            {uploadProgress !== null ? (
              <ProgressIndicator label="Uploading video" value={uploadProgress} />
            ) : generateError ? <p className="message" role="alert">{generateError}</p> : submission && (
              <div className="message generation-feedback">
                {submittedJob && <p><strong>{submittedJob.title || submittedJob.video_id}</strong></p>}
                {submittedProgress !== undefined ? (
                  <ProgressIndicator value={submittedProgress} label={submittedJob
                    ? generationStatus(submittedJob, submittedAnalysis, submittedBatch)
                    : "Request received. Checking your project…"} />
                ) : submittedJob && (
                  <p role="status">{generationStatus(submittedJob, submittedAnalysis, submittedBatch)}</p>
                )}
                {statusError && <p role="status">{statusError}</p>}
                {submittedJob && <a href={"#project-"+submittedJob.id}>Open this project</a>}
                {submittedJob?.status === "unavailable" && !submittedJob.managed_batches && sourceMode === "youtube" &&
                  <button type="button" className="quiet" disabled={busy} onClick={() => attachVideo(submittedJob)}>Attach video to this project</button>}
                {availableProject && <a href={"#project-"+availableProject.id}>Open a project with finished Reels</a>}
              </div>
            )}
            {db && !attachment && <ExportSettings key={user.id} db={db} userId={user.id} />}
          </div>
          {usage && <details className="coverage">
            <summary>Studio usage</summary>
            <p>{usage.starts} of {usage.limit} worker starts used today. Resets at midnight UTC.</p>
            <p>{Math.ceil(usage.reserved_bytes / 1048576)} of {usage.limit_bytes / 1048576} MiB used or reserved for media.</p>
          </details>}
          {usage && usage.starts >= usage.limit && <p role="status">Daily processing limit reached. Queued work resumes at midnight UTC.</p>}
          <h2 className="jobs-title">Your projects</h2>
          {jobs.length === 0 ? (
            <p>Submitted videos and finished exports appear here.</p>
          ) : (
            jobs.map((job) => {
              const analysis = analyses.find((item) => item.job_id === job.id);
              const batch = reels.filter((r) => r.job_id === job.id && r.position <= (job.reel_count ?? 0));
              const progress = generationProgress(job, analysis, batch);
              const cancelled = (job.status === "cancelled" && !job.detail?.startsWith("MP4 upload expired")) || analysis?.status === "cancelled" || batch.some((r) => r.status === "cancelled");
              const active = ["queued","acquiring","rendering","saving"].includes(job.status) ||
                (job.status === "ready" && ((!analysis || !["ready","failed","cancelled"].includes(analysis.status)) ||
                batch.some((r) => ["queued","rendering"].includes(r.status))));
              return (
              <article key={job.id} id={"project-"+job.id}>
                <div className="row">
                  <div>
                    {progress === undefined && <span className="status">
                      {job.reel_count ? generationStatus(job, analysis, batch) : stages[job.status] || job.status}
                    </span>}
                    <h3>{job.title || job.video_id}</h3>
                    <p>
                      {job.creator || (job.video_id ? "YouTube" : "Video upload")} ·{" "}
                      {new Date(job.created_at).toLocaleDateString()}
                    </p>
                  </div>
                  {job.status === "ready" && !job.reel_count && (
                    <div className="actions">
                      <button
                        onClick={() => void openFile(job.id, job.export_key)}
                      >
                        Play excerpt
                      </button>
                      <button
                        className="quiet"
                        onClick={() =>
                          void openFile(
                            job.id,
                            job.export_key,
                            job.video_id + ".mp4",
                          )
                        }
                      >
                        Download MP4
                      </button>
                    </div>
                  )}
                </div>
                {progress !== undefined && (
                  <ProgressIndicator value={progress} label={job.reel_count
                    ? generationStatus(job, analysis, batch)
                    : stages[job.status] || job.status} />
                )}
                {job.reel_count && (cancelled || active) ? <button className="quiet" disabled={busy} onClick={() => void controlBatch(job,cancelled)}>
                  {cancelled ? "Resume unfinished Reels" : "Cancel batch"}
                </button> : null}
                {job.managed_batches ? (job.managed_batches.project_id ?
                  <ManagedResults db={db!} job={job.id} count={job.reel_count ?? 8}/> :
                  <p role="status">{job.managed_batches.detail || "Waiting for a Vizard receipt. Check the provider workspace if this persists."}</p>)
                  : job.detail && <p>{job.detail}</p>}
                {!job.managed_batches && ["failed", "unavailable"].includes(job.status) && (
                  <button
                    className="quiet"
                    onClick={async () => {
                      const { error } = job.video_id
                        ? await db!.rpc("queue_source", {p_video_id: job.video_id})
                        : await db!.rpc("finish_source_upload", {p_id: job.id, p_style: "clean", p_frame: "auto", p_game: null});
                      if (error) setNotice(error.message);
                      else refresh((v) => v + 1);
                    }}
                  >
                    Retry source
                  </button>
                )}
                {job.video_id && !job.managed_batches && ["failed", "unavailable"].includes(job.status) &&
                  <button className="quiet" disabled={busy} onClick={() => attachVideo(job)}>Attach video file</button>}
                {!active && job.status !== "uploading" && !job.managed_batches &&
                  <button className="quiet" type="button" disabled={busy} onClick={() => void removeProject(job)}>Remove project</button>}
                {player?.id === job.id && (
                  <video controls playsInline autoPlay src={player.url} />
                )}
                {job.status === "ready" && (
                  <div>
                    {job.reel_count && (
                      <ReelExports
                        db={db!}
                        requested={job.reel_count}
                        items={reels.filter(
                          (r) =>
                            r.job_id === job.id &&
                            r.position <= job.reel_count!,
                        )}
                        analysis={analyses.find((a) => a.job_id === job.id)}
                        videoId={job.video_id || "upload-" + job.id.slice(0,8)}
                        player={player}
                        openFile={openFile}
                      />
                    )}
                    <details open={!job.reel_count || undefined}>
                      <summary>Source highlights</summary>
                      <Highlights
                        analysis={analyses.find(
                          (item) => item.job_id === job.id,
                        )}
                        videoId={job.video_id}
                        queue={async () => {
                          const { error } = await db!.rpc("queue_analysis", {
                            p_job_id: job.id,
                          });
                          if (error) throw error;
                          setAnalyses((items) => [
                            ...items.filter((item) => item.job_id !== job.id),
                            {
                              job_id: job.id,
                              status: "queued",
                              progress: 0,
                              detail: null,
                              duration_ms: null,
                              coverage: null,
                              candidates: null,
                              wider_candidates: null,
                            },
                          ]);
                          refresh((version) => version + 1);
                        }}
                      />
                    </details>
                  </div>
                )}
              </article>
            );})
          )}
          <details className="account">
            <summary>Account settings</summary>
            <form onSubmit={changePassword}>
              <label>
                New password
                <input
                  name="new-password"
                  type="password"
                  autoComplete="new-password"
                  minLength={12}
                  required
                />
              </label>
              <button disabled={busy}>Change password</button>
            </form>
          </details>
        </section>
      )}
      {notice && (
        <p role="alert" className="message">
          {notice}
        </p>
      )}
    </main>
  );
}
