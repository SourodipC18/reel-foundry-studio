const form = document.querySelector("form");
const connection = document.querySelector("#connection");
const statusLine = document.querySelector("#upload");
const cards = new Map();
const localHeader = { "X-Reel-Foundry": "local" };

const mode = document.querySelector("#mode");
const source = document.querySelector("#source");
const youtube = document.querySelector("#youtube");
function changeMode() {
  const link = mode.value === "youtube";
  document.querySelector("#youtube-fields").hidden = !link;
  document.querySelector("#upload-fields").hidden = link;
  youtube.required = link;
  source.required = !link;
}
mode.addEventListener("change", changeMode);

function uploadVideo(file, count, endpoint, update) {
  return new Promise((resolve, reject) => {
    const upload = new XMLHttpRequest();
    upload.open("POST", endpoint);
    upload.responseType = "json";
    upload.setRequestHeader("X-Reel-Foundry", "local");
    upload.setRequestHeader("X-Video-Name", encodeURIComponent(file.name));
    upload.setRequestHeader("X-Reel-Count", count);
    upload.upload.onprogress = (progress) => {
      if (progress.lengthComputable) {
        update(`Uploading to this Mac · ${Math.round(100 * progress.loaded / progress.total)}%`);
      }
    };
    upload.onloadend = () => {
      if (upload.status === 201) resolve();
      else reject(new Error(upload.response?.error || "The upload did not finish."));
    };
    upload.send(file);
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  const count = Number(form.querySelector("#count").value);
  button.disabled = true;
  statusLine.hidden = false;
  statusLine.textContent = "Saving your project…";
  try {
    if (mode.value === "youtube") {
      const response = await fetch("/api/links", {
        method: "POST",
        headers: { ...localHeader, "Content-Type": "application/json" },
        body: JSON.stringify({ url: youtube.value, count }),
      });
      if (!response.ok) throw new Error((await response.json()).error);
    } else {
      await uploadVideo(source.files[0], count, "/api/projects", (message) => { statusLine.textContent = message; });
    }
    form.reset();
    changeMode();
    statusLine.textContent = "Project saved. Follow its progress below.";
  } catch (error) {
    statusLine.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function addProject(job) {
  const card = document.createElement("article");
  const title = document.createElement("h3");
  const detail = document.createElement("p");
  const progress = document.createElement("progress");
  const retry = document.createElement("button");
  const reels = document.createElement("div");
  const attachment = document.createElement("label");
  const attachmentStatus = document.createElement("span");
  const file = document.createElement("input");
  file.type = "file";
  file.accept = ".mp4,video/mp4";
  attachment.append("Attach MP4", file, attachmentStatus);
  file.onchange = async () => {
    if (!file.files[0]) return;
    file.disabled = true;
    try {
      await uploadVideo(file.files[0], 1, `/api/projects/${job.id}/source`,
                        (message) => { attachmentStatus.textContent = message; });
      attachmentStatus.textContent = "Video attached.";
    } catch (error) {
      attachmentStatus.textContent = error.message;
    } finally {
      file.disabled = false;
      file.value = "";
    }
  };
  title.textContent = job.title;
  detail.setAttribute("role", "status");
  progress.max = 100;
  progress.setAttribute("aria-label", "Reel generation progress");
  retry.textContent = "Retry";
  retry.onclick = async () => {
    try {
      const result = await fetch(`/api/projects/${job.id}/retry`, { method: "POST", headers: localHeader });
      if (!result.ok) throw new Error();
    } catch {
      connection.textContent = "Could not retry this project.";
    }
  };
  card.append(title, detail, progress, retry, attachment, reels);
  document.querySelector("#projects").prepend(card);
  return { title, detail, progress, retry, attachment, reels, numbers: new Set() };
}

function addReel(card, job, reel) {
  const detail = document.createElement("details");
  const title = document.createElement("summary");
  title.textContent = `${reel.title} · ${reel.seconds}s`;
  detail.append(title);
  const base = `/exports/${job.id}/${String(reel.number).padStart(2, "0")}`;
  detail.addEventListener("toggle", () => {
    if (!detail.open) return;
    if (detail.querySelector("video")) return;
    const video = document.createElement("video");
    video.controls = true;
    video.preload = "metadata";
    video.src = base + "/reel.mp4";
    title.after(video);
  });
  const downloads = [["Download video", "reel.mp4"]];
  if (reel.captions) downloads.push(["Download English captions", "captions.srt"]);
  for (const [label, file] of downloads) {
    const link = document.createElement("a");
    link.textContent = label;
    link.href = `${base}/${file}?download`;
    detail.append(link);
  }
  card.reels.append(detail);
  card.numbers.add(reel.number);
}

async function refresh() {
  try {
    const response = await fetch("/api/projects", { signal: AbortSignal.timeout(6000) });
    if (!response.ok) throw new Error();
    const jobs = await response.json();
    connection.textContent = jobs.length ? "" : "Your uploaded videos and finished reels appear here.";
    for (const job of jobs.reverse()) {
      if (!cards.has(job.id)) cards.set(job.id, addProject(job));
      const card = cards.get(job.id);
      if (card.detail.textContent !== job.detail) card.detail.textContent = job.detail;
      if (card.title.textContent !== job.title) card.title.textContent = job.title;
      card.attachment.hidden = job.status !== "needs_source";
      card.progress.hidden = job.status !== "running";
      card.progress.value = job.progress;
      card.retry.hidden = job.status !== "failed";
      for (const reel of job.reels) {
        if (!card.numbers.has(reel.number)) addReel(card, job, reel);
      }
    }
  } catch {
    connection.textContent = "The local studio is disconnected. Open Reel Foundry again to resume.";
  } finally {
    setTimeout(refresh, 1500);
  }
}
refresh();
