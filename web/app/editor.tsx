"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { SupabaseClient } from "@supabase/supabase-js";
import type { Reel } from "./reel-exports";
import { exportActivity } from "./render-progress";
import ProgressIndicator from "./progress-indicator";
import { loadSource } from "./editor-media";
type Span = [number, number];
type Word = [number, number, string];
type Correction = [number, number, number, string];
type Draft = {
  sections: Span[];
  changes: Correction[];
  style: string;
  frame: string;
  crop: number;
  panels?: "auto" | "left" | "right";
  divider?: number;
  caption_y: number;
  caption_auto?: boolean;
  volume: number;
  game_volume: number;
  game: string | null;
};
type Context = {
  duration: number;
  words: Word[];
  parts: string[];
  public_media?: string;
  start_ms: number;
  end_ms: number;
  settings: { style?: string; frame?: string };
  game_id: string | null;
  revision: number;
  document: Draft | null;
  peaks: number[] | null;
};
type Render = {
  progress: number;
  revision: number;
  status: string;
  export_key: string | null;
  subtitle_key: string | null;
};
const labelTime = (ms: number) =>
  Math.floor(ms / 60000) +
  ":" +
  String(Math.floor(ms / 1000) % 60).padStart(2, "0");
const msg = (e: unknown) =>
  e instanceof Error ? e.message : "Please try again.";
function initial(c: Context): Draft {
  return {
    sections: [[c.start_ms, c.end_ms]],
    changes: [],
    style: c.settings.style || "bold",
    frame: c.settings.frame || "fit",
    crop: 0.5,
    caption_y: 40,
    caption_auto: true,
    volume: 1,
    game_volume: 0,
    game: c.game_id,
  };
}
export default function Editor({
  db,
  reel,
  onClose,
}: {
  db: SupabaseClient;
  reel: Reel;
  onClose: () => void;
}) {
  const [context, setContext] = useState<Context | null>(null),
    [doc, setDoc] = useState<Draft | null>(null),
    [rev, setRev] = useState(0);
  const [selected, setSelected] = useState(0),
    [cursor, setCursor] = useState(0),
    [wordIndex, setWordIndex] = useState<number | null>(null);
  const [source, setSource] = useState(""),
    [loadRemote, setLoadRemote] = useState(false),
    [loadPercent, setLoadPercent] = useState(0);
  const [renders, setRenders] = useState<Render[]>([]),
    [player, setPlayer] = useState(""),
    [presets, setPresets] = useState<{ id: string; name: string }[]>([]);
  const [notice, setNotice] = useState(""),
    [saveState, setSaveState] = useState(""),
    [working, setWorking] = useState(false);
  const video = useRef<HTMLVideoElement>(null),
    revision = useRef(0),
    current = useRef<Draft | null>(null),
    saved = useRef<Draft | null>(null);
  const history = useRef<Draft[]>([]),
    future = useRef<Draft[]>([]),
    writes = useRef(Promise.resolve()),
    alive = useRef(true);
  async function readContext() {
    const { data, error } = await db.rpc("editor_context", {
      p_reel: reel.reel_id,
    });
    if (error) throw Error(error.message);
    return data as Context;
  }
  useEffect(() => {
    alive.current = true;
    let gone = false;
    async function init() {
      const c = await readContext();
      if (gone) return;
      const draft = c.document || initial(c);
      revision.current = c.revision;
      setRev(c.revision);
      current.current = saved.current = draft;
      setContext(c);
      setDoc(draft);
      setCursor(draft.sections[0][0]);
      const result = await db
        .from("gameplay_presets")
        .select("id,name")
        .order("name");
      if (!gone) setPresets(result.data || []);
    }
    void init().catch((e) => {
      if (!gone) setNotice(msg(e));
    });
    return () => {
      gone = true;
      alive.current = false;
    };
  }, [db, reel.reel_id]);
  useEffect(() => {
    if (!context) return;
    let gone = false;
    const controller = new AbortController();
    let release: (() => Promise<void>) | undefined;
    if (
      context.public_media?.startsWith("https://upload.wikimedia.org/") &&
      !loadRemote
    ) {
      setSource(context.public_media);
      return;
    }
    void loadSource(db, context.parts, controller.signal, (n) => {
      if (!gone) setLoadPercent(n);
    })
      .then((result) => {
        if (gone) void result.release();
        else {
          release = result.release;
          setSource(result.url);
        }
      })
      .catch((e) => {
        if (!gone) setNotice(msg(e));
      });
    return () => {
      gone = true;
      controller.abort();
      void release?.();
    };
  }, [db, context?.duration, loadRemote]);
  useEffect(() => {
    if (!context) return;
    let gone = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const r = await db
        .from("edit_renders")
        .select("revision,status,progress,export_key,subtitle_key")
        .eq("reel_id", reel.reel_id)
        .order("revision", { ascending: false })
        .limit(30);
      if (gone) return;
      if (!r.error) {
        setRenders((r.data || []).filter((v) => v.revision > 0));
        if (
          !context.peaks &&
          r.data?.some((v) => v.revision === 0 && v.status === "ready")
        ) {
          const next = await readContext();
          if (!gone) setContext(next);
        }
      }
      if (!gone)
        timer = setTimeout(
          () =>
            void poll().catch((e) => {
              if (!gone) setNotice(msg(e));
            }),
          2500,
        );
    };
    void poll().catch((e) => {
      if (!gone) setNotice(msg(e));
    });
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [db, reel.reel_id, !!context, !!context?.peaks]);
  const persist = useCallback(
    (force = false) => {
      const task = writes.current
        .catch(() => {})
        .then(async () => {
          const next = current.current;
          if (
            !next ||
            (next === saved.current && (!force || revision.current > 0))
          )
            return;
          const r = await db.rpc("save_reel_draft", {
            p_reel: reel.reel_id,
            p_expected: revision.current,
            p_doc: next,
          });
          if (r.error) throw Error(r.error.message);
          saved.current = next;
          revision.current = r.data;
          if (alive.current) {
            setRev(r.data);
            setSaveState(current.current === next ? "Saved" : "Saving…");
          }
        });
      writes.current = task;
      return task;
    },
    [db, reel.reel_id],
  );
  useEffect(() => {
    if (!doc || doc === saved.current) return;
    const timer = setTimeout(
      () => void persist().catch((e) => setSaveState(msg(e))),
      650,
    );
    return () => clearTimeout(timer);
  }, [doc, persist]);
  useEffect(() => {
    const flush = () => {
      if (document.visibilityState === "hidden")
        void persist().catch((e) => setSaveState(msg(e)));
    };
    const warn = (event: BeforeUnloadEvent) => {
      if (current.current !== saved.current) {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    document.addEventListener("visibilitychange", flush);
    window.addEventListener("beforeunload", warn);
    return () => {
      document.removeEventListener("visibilitychange", flush);
      window.removeEventListener("beforeunload", warn);
    };
  }, [persist]);
  function change(next: Draft, remember = true) {
    if (!current.current) return;
    if (remember) {
      history.current = [...history.current.slice(-39), current.current];
      future.current = [];
    }
    current.current = next;
    setDoc(next);
    setSelected((s) => Math.min(s, next.sections.length - 1));
    setSaveState(next === saved.current ? "Saved" : "Saving…");
    setPlayer("");
  }
  function undo(redo = false) {
    const from = redo ? future : history,
      to = redo ? history : future;
    const next = from.current.pop();
    if (next && doc) {
      to.current.push(doc);
      change(next, false);
    }
  }
  function seek(ms: number) {
    if (video.current) video.current.currentTime = ms / 1000;
    setCursor(ms);
  }
  function updateRange(sections: Span[]) {
    if (!doc || !context) return;
    if (
      sections.some(([a, b]) => a < 0 || b > context.duration || b - a < 250) ||
      sections.reduce((n, [a, b]) => n + b - a, 0) > 90000
    ) {
      setNotice(
        "Keep cuts inside the source, at least 0.25 seconds each and up to 90 seconds in total.",
      );
      return;
    }
    setNotice("");
    change({ ...doc, sections });
  }
  async function open(key: string, download = false) {
    const { data, error } = await db.storage
      .from("foundry-media")
      .createSignedUrl(
        key,
        300,
        download
          ? { download: "edited-reel." + key.split(".").pop() }
          : undefined,
      );
    if (error || !data) {
      setNotice("Could not open the private export.");
      return;
    }
    if (download) {
      const a = document.createElement("a");
      a.href = data.signedUrl;
      a.click();
    } else setPlayer(data.signedUrl);
  }
  async function render() {
    setWorking(true);
    try {
      await persist(true);
      const r = await db.rpc("queue_edit", {
        p_reel: reel.reel_id,
        p_revision: revision.current,
      });
      if (r.error) throw Error(r.error.message);
      setNotice("Saved version queued for rendering.");
    } catch (e) {
      setNotice(msg(e));
    } finally {
      setWorking(false);
    }
  }
  const close = async () => {
    try {
      await persist();
      onClose();
    } catch (e) {
      setNotice(msg(e));
    }
  };
  if (!context || !doc)
    return (
      <section aria-label="Reel editor">
        <button className="quiet" onClick={onClose}>
          Close editor
        </button>
        <p role="status">{notice || "Opening editor…"}</p>
      </section>
    );
  const active = doc.sections[selected] || doc.sections[0];
  const overrides = new Map(doc.changes.map((c) => [c[0], c]));
  const word = (i: number): Word => {
    const v = overrides.get(i);
    return v ? [v[1], v[2], v[3]] : context.words[i];
  };
  const setRange = (side: 0 | 1, value: number) =>
    updateRange(
      doc.sections.map((v, i) =>
        i === selected ? (side === 0 ? [value, v[1]] : [v[0], value]) : v,
      ),
    );
  const setField = (k: keyof Draft, v: string | number | boolean | null) =>
    change({ ...doc, [k]: v });
  const selectedRender = renders.find((r) => r.revision === rev);
  const cuts = doc.sections.reduce((s, [a, b]) => s + (b - a), 0);
  const extension = Math.max(0, Math.min(3000, 90000 - cuts));
  const setupStart = Math.max(0, active[0] - extension);
  const reactionEnd = Math.min(context.duration, active[1] + extension);
  const peaks = context.peaks || [];
  const peakPath = Array.from(
    { length: Math.min(peaks.length, 500) },
    (_, i) => {
      const a = Math.floor((i * peaks.length) / 500),
        b = Math.max(a + 1, Math.floor(((i + 1) * peaks.length) / 500));
      const loc = peaks.length < 500 ? i : a;
      const amp = Math.max(
        0.02,
        ...peaks.slice(loc, peaks.length < 500 ? loc + 1 : b),
      );
      return (
        "M" +
        (peaks.length < 500 ? (500 * i) / peaks.length : i) +
        " " +
        (24 - amp * 22) +
        "v" +
        amp * 44
      );
    },
  ).join(" ");
  return (
    <section className="edit-panel" aria-label="Reel editor">
      <div className="row">
        <h3>Edit Reel {reel.position}</h3>
        <button className="quiet" onClick={() => void close()}>
          Close editor
        </button>
      </div>
      <div className="edit-columns">
        <div>
          <h4>Source footage</h4>
          {source ? (
            <video
              ref={video}
              src={source}
              controls
              playsInline
              onLoadedMetadata={() => seek(cursor)}
              onTimeUpdate={(e) =>
                setCursor(Math.round(e.currentTarget.currentTime * 1000))
              }
              onError={() => {
                if (!loadRemote && context.public_media) {
                  setSource("");
                  setLoadRemote(true);
                } else
                  setNotice("Source playback is unavailable in this browser.");
              }}
            />
          ) : (
            <p>Loading source {loadPercent}%</p>
          )}
          <svg
            className="wave"
            viewBox="0 0 500 48"
            role="img"
            aria-label="Source audio waveform"
            preserveAspectRatio="none"
            onClick={(e) => {
              const box = e.currentTarget.getBoundingClientRect();
              seek(
                Math.round(
                  (context.duration * (e.clientX - box.left)) / box.width,
                ),
              );
            }}
          >
            {doc.sections.map(([a, b], i) => (
              <rect
                key={i}
                x={(500 * a) / context.duration}
                y="0"
                width={(500 * (b - a)) / context.duration}
                height="48"
                fill="#344333"
              />
            ))}
            <path d={peakPath} stroke="#b4c9aa" strokeWidth="1" />
            <path
              d={"M" + (500 * cursor) / context.duration + " 0v48"}
              stroke="#ffdf74"
              strokeWidth="2"
            />
          </svg>
          <label>
            Source playhead · {labelTime(cursor)} /{" "}
            {labelTime(context.duration)}
            <input
              type="range"
              min="0"
              max={context.duration}
              step="10"
              value={cursor}
              onChange={(e) => seek(+e.target.value)}
            />
          </label>
          <h4>Cut spoken footage</h4>
          <div className="actions">
            {doc.sections.map((section, i) => (
              <button
                className="quiet"
                aria-pressed={selected === i}
                key={i}
                onClick={() => {
                  setSelected(i);
                  seek(section[0]);
                }}
              >
                Cut {i + 1} · {labelTime(section[0])}–{labelTime(section[1])}
              </button>
            ))}
          </div>
          <div className="settings-grid">
            {(["Start", "End"] as const).map((name, i) => (
              <label key={name}>
                {name} seconds
                <input
                  type="number"
                  step=".01"
                  key={selected + "-" + active[i]}
                  defaultValue={active[i] / 1000}
                  onBlur={(e) =>
                    setRange(
                      i as 0 | 1,
                      Math.round(Number(e.target.value) * 1000),
                    )
                  }
                />
              </label>
            ))}
          </div>
          <div className="actions">
            <button className="quiet" disabled={setupStart === active[0]} onClick={() => {
              setRange(0, setupStart);
              seek(setupStart);
            }}>
              Extend setup
            </button>
            <button className="quiet" disabled={reactionEnd === active[1]} onClick={() => {
              setRange(1, reactionEnd);
              seek(Math.max(active[1], reactionEnd - 1000));
            }}>
              Hold reaction longer
            </button>
            <button className="quiet" onClick={() => setRange(0, cursor)}>
              Start at playhead
            </button>
            <button className="quiet" onClick={() => setRange(1, cursor)}>
              End at playhead
            </button>
            <button
              className="quiet"
              disabled={
                doc.sections.length >= 24 ||
                cursor <= active[0] + 249 ||
                cursor >= active[1] - 249
              }
              onClick={() =>
                updateRange(
                  doc.sections.flatMap((v, i): Span[] =>
                    i === selected
                      ? [
                          [v[0], cursor],
                          [cursor, v[1]],
                        ]
                      : [v],
                  ),
                )
              }
            >
              Split here
            </button>
            <button
              className="quiet"
              disabled={doc.sections.length >= 24}
              onClick={() => {
                updateRange([
                  ...doc.sections,
                  [cursor, Math.min(cursor + 5000, context.duration)],
                ]);
              }}
            >
              Add 5s at playhead
            </button>
            <button
              className="quiet"
              disabled={doc.sections.length < 2}
              onClick={() =>
                updateRange(doc.sections.filter((_, i) => i !== selected))
              }
            >
              Delete cut
            </button>
            <button
              className="quiet"
              disabled={!selected}
              onClick={() => {
                const next = [...doc.sections];
                [next[selected - 1], next[selected]] = [
                  next[selected],
                  next[selected - 1],
                ];
                updateRange(next);
                setSelected(selected - 1);
              }}
            >
              Move earlier
            </button>
          </div>
          <h4>Correct caption text</h4>
          <p>
            Choose a word near the playhead to change its caption or timing.
          </p>
          <div className="transcript">
            {context.words.map((_, i) => {
              const [a, b, t] = word(i);
              return Math.abs(a - cursor) < 12000 ? (
                <button
                  key={i}
                  data-word-index={i}
                  title={labelTime(a) + "–" + labelTime(b)}
                  aria-pressed={wordIndex === i}
                  className="quiet"
                  onClick={() => {
                    setWordIndex(i);
                    seek(a);
                  }}
                >
                  {t || "∅"}
                </button>
              ) : null;
            })}
          </div>
          {wordIndex !== null && (
            <form
              key={wordIndex + "-" + JSON.stringify(word(wordIndex))}
              onSubmit={(e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget),
                  a = Math.round(Number(form.get("from")) * 1000),
                  b = Math.round(Number(form.get("to")) * 1000);
                if (b <= a || a < 0 || b > context.duration) {
                  setNotice("Caption timing must fall inside the source.");
                  return;
                }
                change({
                  ...doc,
                  changes: [
                    ...doc.changes.filter((c) => c[0] !== wordIndex),
                    [wordIndex, a, b, String(form.get("text"))],
                  ],
                });
              }}
            >
              <label>
                Caption word
                <input
                  name="text"
                  maxLength={200}
                  defaultValue={word(wordIndex)[2]}
                />
              </label>
              <div className="settings-grid">
                <label>
                  Word start seconds
                  <input
                    type="number"
                    name="from"
                    step=".001"
                    defaultValue={word(wordIndex)[0] / 1000}
                  />
                </label>
                <label>
                  Word end seconds
                  <input
                    type="number"
                    name="to"
                    step=".001"
                    defaultValue={word(wordIndex)[1] / 1000}
                  />
                </label>
              </div>
              <button className="quiet">Apply caption correction</button>
            </form>
          )}
        </div>
        <div>
          <h4>Vertical preview</h4>
          {player ? (
            <video
              className="portrait-preview"
              src={player}
              controls
              autoPlay
              playsInline
            />
          ) : (
            <button
              className="quiet"
              onClick={() => reel.export_key && void open(reel.export_key)}
            >
              Play generated version
            </button>
          )}
          <div className="settings-grid">
            <label>
              Caption preset
              <select
                value={doc.style}
                onChange={(e) => setField("style", e.target.value)}
              >
                <option value="clean">Clean</option>
                <option value="bold">Bold word highlight</option>
              </select>
            </label>
            <label>
              Crop mode
              <select
                value={doc.frame}
                onChange={(e) => setField("frame", e.target.value)}
              >
                <option value="fit">Full frame</option>
                <option value="auto">Automatic</option>
                <option value="crop">Manual crop</option>
              </select>
            </label>
            {doc.frame === "auto" && <>
              <label>Panel layout
                <select value={doc.panels || "auto"} onChange={(e) => setField("panels", e.target.value)}>
                  <option value="auto">Detect each shot</option>
                  <option value="left">Stack left panel above right</option>
                  <option value="right">Stack right panel above left</option>
                </select>
              </label>
              {doc.panels && doc.panels !== "auto" && <label>Source panel divider · {Math.round((doc.divider ?? .5)*100)}%
                <input type="range" min="0.2" max="0.8" step="0.01" value={doc.divider ?? .5}
                  onChange={(e) => setField("divider", Number(e.target.value))}/>
              </label>}
            </>}
            <label>
              Gameplay layout
              <select
                value={doc.game || ""}
                onChange={(e) => setField("game", e.target.value || null)}
              >
                <option value="">Fullscreen</option>
                {presets.map((p) => (
                  <option value={p.id} key={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            <input type="checkbox" checked={doc.caption_auto ?? false}
              onChange={(e) => setField("caption_auto", e.target.checked)} />
            Place captions over the upper picture
          </label>
          {(
            [
              ["crop", "Horizontal crop", 0, 1, 0.01],
              ["caption_y", "Caption height (%)", 10, 90, 1],
              ["volume", "Dialogue volume", 0, 2, 0.05],
              ["game_volume", "Gameplay volume", 0, 2, 0.05],
            ] as const
          ).map(([key, label, min, max, step]) => (
            <label key={key}>
              {label} · {doc[key]}
              <input
                type="range"
                min={min}
                max={max}
                step={step}
                value={doc[key]}
                disabled={
                  (key === "crop" && doc.frame !== "crop") ||
                  (key === "caption_y" && doc.caption_auto === true) ||
                  (key === "game_volume" && !doc.game)
                }
                onChange={(e) => setField(key, Number(e.target.value))}
              />
            </label>
          ))}
          <div className="actions">
            <button
              className="quiet"
              disabled={!history.current.length}
              onClick={() => undo()}
            >
              Undo
            </button>
            <button
              className="quiet"
              disabled={!future.current.length}
              onClick={() => undo(true)}
            >
              Redo
            </button>
            <button className="quiet" onClick={() => change(initial(context))}>
              Reset to generated
            </button>
          </div>
          <p role="status">
            {saveState || "Draft open"} · {(cuts / 1000).toFixed(2)} seconds
          </p>
          <button
            disabled={
              working ||
              selectedRender?.status === "rendering" ||
              selectedRender?.status === "queued"
            }
            onClick={() => void render()}
          >
            Render preview &amp; export
          </button>
          {selectedRender?.status === "rendering" ? (
            <ProgressIndicator
              label={exportActivity(selectedRender.progress, "version " + rev)}
              value={selectedRender.progress}
            />
          ) : selectedRender?.status === "queued" ? (
            <ProgressIndicator label={"Version " + rev + " queued"} />
          ) : selectedRender ? (
            <p role="status">Version {rev} · {selectedRender.status}</p>
          ) : null}
          {renders
            .filter((r) => r.status === "ready")
            .slice(0, 3)
            .map((r) => (
              <div className="actions" key={r.revision}>
                <button
                  className="quiet"
                  onClick={() => r.export_key && void open(r.export_key)}
                >
                  Preview version {r.revision}
                </button>
                <button
                  className="quiet"
                  onClick={() => r.export_key && void open(r.export_key, true)}
                >
                  Download version {r.revision}
                </button>
                {r.subtitle_key && (
                  <button
                    className="quiet"
                    onClick={() => void open(r.subtitle_key!, true)}
                  >
                    Captions v{r.revision}
                  </button>
                )}
              </div>
            ))}
        </div>
      </div>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
