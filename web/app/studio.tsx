"use client";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { createClient, type User } from "@supabase/supabase-js";

import Highlights, { type Analysis } from "./highlights";

type Job = {
  id: string;
  video_id: string;
  status: string;
  title: string | null;
  creator: string | null;
  detail: string | null;
  created_at: string;
  export_key: string | null;
};
const columns = "id,video_id,status,title,creator,detail,created_at,export_key";
const stages: Record<string, string> = {
  queued: "Queued",
  acquiring: "Finding full source",
  rendering: "Rendering excerpt",
  saving: "Saving private files",
  ready: "Ready",
  unavailable: "Source unavailable",
  failed: "Render failed",
};

function parseLink(value: string) {
  const url = new URL(value.trim());
  const valueList = url.searchParams.getAll("v");
  let id = "";
  if (url.hostname === "youtu.be") id = url.pathname.slice(1);
  if (
    ["youtube.com", "www.youtube.com", "m.youtube.com"].includes(
      url.hostname,
    ) &&
    url.pathname === "/watch" &&
    valueList.length === 1
  )
    id = valueList[0];
  if (
    !["https:", "http:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.port ||
    !/^[\w-]{11}$/.test(id)
  )
    throw Error("Enter a YouTube watch link or a youtu.be link.");
  return id;
}

export default function Studio({
  origin,
  publicKey,
}: {
  origin: string;
  publicKey: string;
}) {
  const db = useMemo(
    () => (origin && publicKey ? createClient(origin, publicKey) : null),
    [origin, publicKey],
  );
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(Boolean(db));
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);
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
        setUser(null);
        setLoading(false);
        setJobs([]);
        setAnalyses([]);
        setPlayer(null);
        return;
      }
      if (checkedUser.current !== session.user.id) {
        setUser(null);
        setJobs([]);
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
      const { data, error } = await db!
        .from("render_jobs")
        .select(columns)
        .order("created_at", { ascending: false })
        .limit(50);
      if (!alive) return;
      if (error)
        setNotice("Could not load your jobs. The studio will try again.");
      else {
        setJobs(data || []);
        const ready =
          data?.filter((job) => job.status === "ready").map((job) => job.id) ??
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
        } else setAnalyses([]);
      }
      timer = setTimeout(() => void poll(), 4000);
    }
    void poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [db, user?.id, version]);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!db || busy) return;
    const form = e.currentTarget;
    const data = new FormData(form);
    setNotice("");
    setBusy(true);
    try {
      if (!user) {
        const { error } = await db.auth.signInWithPassword({
          email: String(data.get("email")),
          password: String(data.get("password")),
        });
        if (error) throw error;
      } else {
        const id = parseLink(String(data.get("url")));
        const { error } = await db.rpc("queue_source", { p_video_id: id });
        if (error) throw error;
        refresh((v) => v + 1);
        form.reset();
      }
    } catch (error) {
      setNotice(
        error instanceof Error
          ? error.message
          : "Request failed. Please try again.",
      );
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
  async function open(job: Job, download = false) {
    if (!db || !job.export_key) return;
    const { data, error } = await db.storage
      .from("foundry-media")
      .createSignedUrl(
        job.export_key,
        300,
        download ? { download: job.video_id + ".mp4" } : undefined,
      );
    if (error || !data) {
      setNotice("Could not open this private export. Please try again.");
      return;
    }
    if (download) {
      const a = document.createElement("a");
      a.href = data.signedUrl;
      a.click();
    } else setPlayer({ id: job.id, url: data.signedUrl });
  }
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
            Source <em>desk.</em>
          </h1>
          <div className="panel">
            <h2>New source</h2>
            <p>
              Paste a YouTube link to render a 15-second excerpt. The studio checks
              connected catalogs and licensed videos on Wikimedia Commons.
            </p>
            <form className="source-form" onSubmit={submit}>
              <label>
                YouTube link
                <input
                  type="url"
                  name="url"
                  placeholder="https://youtu.be/…"
                  required
                />
              </label>
              <button disabled={busy}>
                {busy ? "Submitting…" : "Render excerpt"}
              </button>
            </form>
          </div>
          <h2 className="jobs-title">Your projects</h2>
          {jobs.length === 0 ? (
            <p>Submitted videos and finished exports appear here.</p>
          ) : (
            jobs.map((job) => (
              <article key={job.id}>
                <div className="row">
                  <div>
                    <span className="status">
                      {stages[job.status] || job.status}
                    </span>
                    <h3>{job.title || job.video_id}</h3>
                    <p>
                      {job.creator || "YouTube"} ·{" "}
                      {new Date(job.created_at).toLocaleDateString()}
                    </p>
                  </div>
                  {job.status === "ready" && (
                    <div className="actions">
                      <button onClick={() => void open(job)}>
                        Play excerpt
                      </button>
                      <button
                        className="quiet"
                        onClick={() => void open(job, true)}
                      >
                        Download MP4
                      </button>
                    </div>
                  )}
                </div>
                {job.detail && <p>{job.detail}</p>}
                {["failed", "unavailable"].includes(job.status) && (
                  <button
                    className="quiet"
                    onClick={async () => {
                      const { error } = await db!.rpc("queue_source", {
                        p_video_id: job.video_id,
                      });
                      if (error) setNotice(error.message);
                      else refresh((v) => v + 1);
                    }}
                  >
                    Retry source
                  </button>
                )}
                {player?.id === job.id && (
                  <video controls playsInline autoPlay src={player.url} />
                )}
                {job.status === "ready" && (
                  <Highlights
                    analysis={analyses.find((item) => item.job_id === job.id)}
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
                )}
              </article>
            ))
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
