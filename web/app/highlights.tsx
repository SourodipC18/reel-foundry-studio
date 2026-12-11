"use client";

import { useState } from "react";
import ProgressIndicator from "./progress-indicator";

type Candidate = {
  start_ms: number;
  end_ms: number;
  title: string;
  score: number;
  reason: string;
  excerpt: string;
};

export type Analysis = {
  job_id: string;
  status: string;
  progress: number;
  detail: string | null;
  duration_ms: number | null;
  coverage: {
    ranges: [number, number][];
    word_count: number;
    visual_samples: number;
    audio_samples: number;
    elapsed_scan_seconds: number;
    event_leads?: { time_ms: number; cue: string; start_ms: number; end_ms: number }[];
    public_source_url?: string;
  } | null;
  candidates: Candidate[] | null;
  wider_candidates: Candidate[] | null;
};

const stages: Record<string, string> = {
  queued: "Queued for analysis",
  cancelled: "Analysis cancelled",
  restoring: "Checking and loading full source",
  scanning: "Scanning audio and video",
  transcribing: "Transcribing with word timestamps",
  ranking: "Ranking distinct moments",
};

export function analysisActivity(analysis?: Analysis) {
  if (!analysis) return "Waiting for highlight analysis";
  return analysis.detail || stages[analysis.status] || "Checking analysis status";
}

function clock(ms: number) {
  const second = Math.floor(ms / 1000);
  return [Math.floor(second / 60), second % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}

export default function Highlights({
  analysis,
  videoId,
  queue,
}: {
  analysis?: Analysis;
  videoId: string | null;
  queue: () => Promise<void>;
}) {
  const [count, setCount] = useState(8);
  const [more, setMore] = useState(false);
  const [wider, setWider] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  async function start() {
    setStarting(true);
    setError("");
    try {
      await queue();
    } catch (error) {
      setError(
        error instanceof Error ? error.message : "Could not start analysis.",
      );
    } finally {
      setStarting(false);
    }
  }

  if (!analysis || analysis.status === "failed")
    return (
      <div className="highlight-list">
        <button
          className="quiet"
          disabled={starting}
          onClick={() => void start()}
        >
          {starting
            ? "Queuing…"
            : analysis
              ? "Retry analysis"
              : "Find highlights"}
        </button>
        {(error || analysis?.detail) && (
          <p role="alert">{error || analysis?.detail}</p>
        )}
      </div>
    );

  if (analysis.status !== "ready")
    return (
      <div className="highlight-list">
        {analysis.status === "cancelled" ? (
          <span role="status">{analysisActivity(analysis)}</span>
        ) : (
          <ProgressIndicator
            label={analysisActivity(analysis)}
            value={analysis.status === "queued" ? null : analysis.progress}
          />
        )}
      </div>
    );

  const candidates =
    (wider ? analysis.wider_candidates : analysis.candidates) ?? [];
  const coverage = analysis.coverage;
  return (
    <section className="highlight-list" aria-label="Highlights">
      <div className="row">
        <div>
          <h4>Highlights</h4>
          <p>
            Showing{" "}
            {Math.min(more ? candidates.length : count, candidates.length)} of{" "}
            {candidates.length} distinct picks.
          </p>
        </div>
        <label className="highlight-count">
          Picks
          <select
            value={count}
            onChange={(event) => {
              setCount(Number(event.target.value));
              setMore(false);
            }}
          >
            {[5, 6, 7, 8, 9, 10].map((size) => (
              <option key={size}>{size}</option>
            ))}
          </select>
        </label>
      </div>
      <label className="highlight-count">
        Duration range
        <select
          value={wider ? "wider" : "default"}
          onChange={(event) => {
            setWider(event.target.value === "wider");
            setMore(false);
          }}
        >
          <option value="default">15–90 seconds</option>
          <option value="wider">8–90 seconds</option>
        </select>
      </label>
      {candidates.length < count && (
        <p>
          Only {candidates.length} distinct moments met the selection threshold
          in this duration range.
        </p>
      )}
      <ol>
        {candidates
          .slice(0, more ? candidates.length : count)
          .map((candidate) => (
            <li key={candidate.start_ms}>
              <div className="highlight-meta">
                <time>
                  {clock(candidate.start_ms)}–{clock(candidate.end_ms)}
                </time>
                <span>Editorial score {candidate.score}/100</span>
              </div>
              <h5>{candidate.title}</h5>
              <p>{candidate.reason}</p>
              {candidate.excerpt && (
                <p className="highlight-quote">{candidate.excerpt}</p>
              )}
              {(videoId || coverage?.public_source_url) && <a
                className="source-link"
                href={coverage?.public_source_url?.startsWith("https://upload.wikimedia.org/")
                  ? `${coverage.public_source_url}#t=${candidate.start_ms / 1000}`
                  : `https://www.youtube.com/watch?v=${videoId}&t=${Math.floor(candidate.start_ms / 1000)}s`}
                target="_blank"
                rel="noreferrer"
              >
                Watch at {clock(candidate.start_ms)}
              </a>}
            </li>
          ))}
      </ol>
      {candidates.length > count && (
        <button className="quiet" onClick={() => setMore(!more)}>
          {more ? "Show selected count" : "Review more candidates"}
        </button>
      )}
      {!!coverage?.event_leads?.length && <details className="coverage">
        <summary>Candidate moments from the full scan ({coverage.event_leads.length})</summary>
        <ol>{coverage.event_leads.map((lead, index) => <li key={index}>
          <time>{clock(lead.time_ms)}</time> · {lead.cue}
          <p>Source context {clock(lead.start_ms)}–{clock(lead.end_ms)}</p>
        </li>)}</ol>
      </details>}
      {coverage && (
        <details className="coverage">
          <summary>Analysis coverage</summary>
          <p>
            {coverage.ranges.length} windows across{" "}
            {clock(analysis.duration_ms ?? 0)}.{" "}
            {coverage.word_count.toLocaleString()} timed words and{" "}
            {coverage.visual_samples.toLocaleString()} visual samples.
          </p>
          <p>
            {coverage.ranges
              .map(([start, end]) => `${clock(start)}–${clock(end)}`)
              .join(" · ")}
          </p>
        </details>
      )}
    </section>
  );
}
