"use client";
import { useEffect, useState, type FormEvent } from "react";
import type { SupabaseClient } from "@supabase/supabase-js";

type Preset = { id: string; name: string; allow_loop: boolean };
export default function ExportSettings({
  db,
  userId,
}: {
  db: SupabaseClient;
  userId: string;
}) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [selected, select] = useState("");
  const [message, setMessage] = useState("");
  const [uploading, setUploading] = useState(false);
  useEffect(() => {
    let active = true;
    void db
      .from("gameplay_presets")
      .select("id,name,allow_loop")
      .order("name")
      .then(({ data, error }) => {
        if (active) {
          if (error) setMessage("Could not load gameplay presets.");
          else setPresets(data ?? []);
        }
      });
    return () => {
      active = false;
    };
  }, [db, userId]);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (uploading) return;
    const form = event.currentTarget,
      values = new FormData(form),
      file = values.get("gameplay");
    if (!(file instanceof File)) return;
    const ext = file.name.split(".").pop()?.toLowerCase();
    if (
      !ext ||
      !["mp4", "webm"].includes(ext) ||
      !file.size ||
      file.size > 48 * 1024 * 1024
    ) {
      setMessage("Choose an MP4 or WebM up to 48 MiB.");
      return;
    }
    setUploading(true);
    setMessage("");
    try {
      const key = userId + "/" + crypto.randomUUID() + "." + ext;
      const reservation = await db.rpc("reserve_gameplay", {p_key: key});
      if (reservation.error) throw Error(reservation.error.message);
      const upload = await db.storage
        .from("foundry-gameplay")
        .upload(key, file, {
          contentType: ext === "mp4" ? "video/mp4" : "video/webm",
        });
      if (upload.error) throw upload.error;
      const name =
        String(values.get("preset")).trim() || file.name.slice(0, 100);
      const allow_loop = values.get("loop") === "on";
      const saved = await db.rpc("save_gameplay", {
        p_key: key,
        p_name: name,
        p_loop: allow_loop,
      });
      if (saved.error) throw saved.error;
      setPresets((list) => [...list, { id: saved.data, name, allow_loop }]);
      select(saved.data);
      form.reset();
      setMessage("Gameplay saved and selected.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Could not save gameplay.");
    } finally {
      setUploading(false);
    }
  }
  return (
    <details className="coverage export-settings">
      <summary>Export settings</summary>
      <div className="settings-grid">
        <label className="highlight-count">
          Caption style
          <select form="render-form" name="style" defaultValue="bold">
            <option value="clean">Clean subtitles</option>
            <option value="bold">Bold English captions</option>
          </select>
        </label>
        <label className="highlight-count">
          Framing
          <select form="render-form" name="frame" defaultValue="auto">
            <option value="auto">Automatic shot layout</option>
            <option value="fit">Keep full frame</option>
          </select>
        </label>
        <label className="highlight-count">
          Layout
          <select
            form="render-form"
            name="game"
            value={selected}
            onChange={(e) => select(e.target.value)}
          >
            <option value="">Fullscreen</option>
            {presets.map((p) => (
              <option value={p.id} key={p.id}>
                Split · {p.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <details>
        <summary>Add a gameplay preset</summary>
        <form onSubmit={save} className="gameplay-form">
          <label>
            Gameplay footage you can use
            <input
              name="gameplay"
              type="file"
              accept="video/mp4,video/webm"
              required
            />
          </label>
          <label>
            Preset name
            <input name="preset" maxLength={100} />
          </label>
          <label>
            <input name="loop" type="checkbox" /> Allow looping this footage
          </label>
          <p>
            Gameplay plays muted beneath the creator. Short footage uses
            fullscreen unless looping is allowed.
          </p>
          <button disabled={uploading}>
            {uploading ? "Saving…" : "Save gameplay"}
          </button>
        </form>
      </details>
      {message && <p role="status">{message}</p>}
    </details>
  );
}
