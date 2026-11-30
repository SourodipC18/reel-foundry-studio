import type { SupabaseClient } from "@supabase/supabase-js";
import { Zip, ZipPassThrough } from "fflate";
import type { Reel } from "./reel-exports";

export async function loadSource(
  db: SupabaseClient,
  parts: string[],
  signal: AbortSignal,
  onProgress: (n: number) => void,
) {
  const temporary = "foundry-source-" + crypto.randomUUID();
  const root = await navigator.storage?.getDirectory?.().catch(() => undefined);
  const disk = root
    ? await root.getFileHandle(temporary, { create: true })
    : null;
  const writer = disk ? await disk.createWritable() : null;
  const blobs: Blob[] = [];
  let url = "";
  const release = async () => {
    if (url) URL.revokeObjectURL(url);
    if (root) await root.removeEntry(temporary).catch(() => {});
  };
  try {
    for (const [i, key] of parts.entries()) {
      signal.throwIfAborted();
      const { data, error } = await db.storage
        .from("foundry-media")
        .createSignedUrl(key, 300);
      if (error || !data) throw Error("The source could not be opened.");
      const response = await fetch(data.signedUrl, { signal });
      if (!response.ok) throw Error("A source segment could not be loaded.");
      const block = await response.blob();
      if (writer) await writer.write(block);
      else blobs.push(block);
      onProgress(Math.round((100 * (i + 1)) / parts.length));
    }
    if (writer) await writer.close();
    const file = disk ? await disk.getFile() : new Blob(blobs);
    const magic = new Uint8Array(await file.slice(0, 12).arrayBuffer());
    url = URL.createObjectURL(
      file.slice(
        0,
        file.size,
        magic[0] === 0x1a
          ? "video/webm"
          : magic[0] === 0x4f
            ? "video/ogg"
            : "video/mp4",
      ),
    );
    signal.throwIfAborted();
    return { url, release };
  } catch (e) {
    await writer?.abort().catch(() => {});
    await release();
    throw e;
  }
}

export async function downloadBatch(
  db: SupabaseClient,
  videoId: string,
  reels: Reel[],
  progress: (n: number) => void,
) {
  const blobs: BlobPart[] = [];
  const zip = new Zip((err, chunk) => {
    if (err) throw err;
    blobs.push(new Uint8Array(chunk).buffer);
  });
  for (const [i, reel] of reels.entries()) {
    for (const [ext, key] of [
      ["mp4", reel.export_key],
      ["srt", reel.subtitle_key],
    ]) {
      if (!key) continue;
      const { data, error } = await db.storage
        .from("foundry-media")
        .createSignedUrl(key, 300);
      if (error || !data) throw Error("Could not open an export.");
      const response = await fetch(data.signedUrl);
      if (!response.ok || !response.body)
        throw Error("An export download was interrupted.");
      const entry = new ZipPassThrough(
        videoId + "-" + reel.position + "." + ext,
      );
      zip.add(entry);
      const reader = response.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        entry.push(value);
      }
      entry.push(new Uint8Array(), true);
    }
    progress(i + 1);
  }
  zip.end();
  const url = URL.createObjectURL(new Blob(blobs, { type: "application/zip" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = videoId + "-reels.zip";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
