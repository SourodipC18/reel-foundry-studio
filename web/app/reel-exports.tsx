import { useState } from "react";
import type { SupabaseClient } from "@supabase/supabase-js";
import Editor from "./editor";
import { downloadBatch } from "./editor-media";
import { analysisActivity, type Analysis } from "./highlights";

export type Reel = {
  reel_id: string;
  job_id: string;
  position: number;
  status: string;
  progress: number;
  candidate: {
    title: string;
    reason: string;
    start_ms: number;
    end_ms: number;
  };
  export_key: string | null;
  subtitle_key: string | null;
};

export function renderActivity(reel: Reel) {
  if (reel.progress >= 98) return "Saving Reel " + reel.position;
  if (!reel.progress) return "Preparing Reel " + reel.position;
  return "Rendering Reel " + reel.position + " · " + reel.progress + "%";
}

type Props = {
  db: SupabaseClient;
  requested: number;
  items: Reel[];
  analysis?: Analysis;
  videoId: string;
  player: { id: string; url: string } | null;
  openFile: (
    id: string,
    key: string | null,
    filename?: string,
  ) => Promise<void>;
};

export default function ReelExports({
  db,
  requested,
  items,
  analysis,
  videoId,
  player,
  openFile,
}: Props) {
  const [editing, setEditing] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [packing, setPacking] = useState(false);
  const [zipMessage, setZipMessage] = useState("");
  const zip = async (onlySelected: boolean) => {
    setPacking(true);
    const batch = items.filter(
      (r) =>
        r.status === "ready" && (!onlySelected || selected.includes(r.reel_id)),
    );
    setZipMessage("Opening private exports…");
    try {
      await downloadBatch(db, videoId, batch, (n) =>
        setZipMessage("Packing " + n + " of " + batch.length),
      );
      setZipMessage("ZIP ready.");
    } catch (e) {
      setZipMessage(e instanceof Error ? e.message : "ZIP download failed.");
    } finally {
      setPacking(false);
    }
  };
  const total =
    analysis?.status === "ready"
      ? Math.min(requested, analysis.candidates?.length ?? 0)
      : requested;
  const ready = items.filter((reel) => reel.status === "ready").length;
  return (
    <section className="highlight-list" aria-label="Reel exports">
      <h4>Your Reels</h4>
      <p role="status">
        {ready} of {total} ready.
        {analysis?.status === "cancelled" || items.some((r) => r.status === "cancelled")
          ? " Batch cancelled. Finished Reels are available below."
          : analysis?.status === "failed"
          ? " Analysis failed. Submit the link again to retry."
          : analysis?.status !== "ready" && " " + analysisActivity(analysis)}
        {total < requested && " This source yielded fewer distinct moments."}
      </p>
      {!!ready && (
        <div className="actions">
          <button
            className="quiet"
            disabled={packing}
            onClick={() => void zip(false)}
          >
            Download all as ZIP
          </button>
          <button
            className="quiet"
            disabled={packing || !selected.length}
            onClick={() => void zip(true)}
          >
            Download selected ZIP
          </button>
          {zipMessage && <span role="status">{zipMessage}</span>}
        </div>
      )}
      <ol>
        {items.map((reel) => {
          const name = videoId + "-" + reel.position;
          return (
            <li key={reel.reel_id}>
              <h5>
                {reel.position}. {reel.candidate.title}
              </h5>
              <p>
                {Math.round(
                  (reel.candidate.end_ms - reel.candidate.start_ms) / 1000,
                )}{" "}
                sec · Source {(reel.candidate.start_ms / 1000).toFixed(2)}–
                {(reel.candidate.end_ms / 1000).toFixed(2)}s ·{" "}
                {reel.candidate.reason}
              </p>
              {reel.status === "ready" ? (
                <div className="actions">
                  <label>
                    <input
                      type="checkbox"
                      aria-label={"Select Reel " + reel.position}
                      checked={selected.includes(reel.reel_id)}
                      onChange={(e) =>
                        setSelected((list) =>
                          e.target.checked
                            ? [...list, reel.reel_id]
                            : list.filter((id) => id !== reel.reel_id),
                        )
                      }
                    />{" "}
                    Select
                  </label>
                  <button
                    className="quiet"
                    disabled={editing !== null && editing !== reel.reel_id}
                    onClick={() => setEditing(reel.reel_id)}
                  >
                    Edit
                  </button>
                  <button
                    onClick={() => void openFile(reel.reel_id, reel.export_key)}
                  >
                    Play Reel
                  </button>
                  <button
                    className="quiet"
                    onClick={() =>
                      void openFile(
                        reel.reel_id,
                        reel.export_key,
                        name + ".mp4",
                      )
                    }
                  >
                    Download MP4
                  </button>
                  {reel.subtitle_key && (
                    <button
                      className="quiet"
                      onClick={() =>
                        void openFile(
                          reel.reel_id,
                          reel.subtitle_key,
                          name + ".srt",
                        )
                      }
                    >
                      Download captions
                    </button>
                  )}
                </div>
              ) : (
                <div>
                  <p>
                    {reel.status === "failed"
                      ? "Render failed."
                      : reel.status === "rendering"
                        ? renderActivity(reel)
                        : reel.status === "cancelled" ? "Cancelled" : "Queued"}
                  </p>
                  {reel.status === "rendering" && (
                    <progress
                      aria-label={"Reel " + reel.position + " render progress"}
                      value={reel.progress}
                      max={100}
                    />
                  )}
                  {reel.status === "failed" && (
                    <button
                      className="quiet"
                      onClick={async () => {
                        const r = await db.rpc("retry_reel", {
                          p_reel: reel.reel_id,
                        });
                        if (r.error) setZipMessage(r.error.message);
                      }}
                    >
                      Retry Reel
                    </button>
                  )}
                </div>
              )}
              {editing === reel.reel_id && (
                <Editor db={db} reel={reel} onClose={() => setEditing(null)} />
              )}
              {player?.id === reel.reel_id && (
                <video controls playsInline autoPlay src={player.url} />
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
