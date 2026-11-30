import type { Analysis } from "./highlights";

export type Reel = {
  reel_id: string;
  job_id: string;
  position: number;
  status: string;
  candidate: {
    title: string;
    reason: string;
    start_ms: number;
    end_ms: number;
  };
  export_key: string | null;
  subtitle_key: string | null;
};

type Props = {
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
  requested,
  items,
  analysis,
  videoId,
  player,
  openFile,
}: Props) {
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
        {analysis?.status === "failed"
          ? " Analysis failed. Submit the link again to retry."
          : analysis?.status !== "ready" && " Finding highlights…"}
        {total < requested && " This source yielded fewer distinct moments."}
      </p>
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
                sec · {reel.candidate.reason}
              </p>
              {reel.status === "ready" ? (
                <div className="actions">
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
                <p>
                  {reel.status === "failed"
                    ? "Render failed. Submit the same link to retry."
                    : reel.status === "rendering"
                      ? "Rendering…"
                      : "Queued"}
                </p>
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
