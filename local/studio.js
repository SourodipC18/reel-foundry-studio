const form = document.querySelector("form");
const connection = document.querySelector("#connection");
const statusLine = document.querySelector("#upload");
const cards = new Map();
const localHeader = { "X-Reel-Foundry": "local" };

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const file = form.querySelector("#source").files[0];
  const button = form.querySelector("button");
  const upload = new XMLHttpRequest();
  upload.open("POST", "/api/projects");
  upload.responseType = "json";
  upload.setRequestHeader("X-Reel-Foundry", "local");
  upload.setRequestHeader("X-Video-Name", encodeURIComponent(file.name));
  upload.setRequestHeader("X-Reel-Count", form.querySelector("#count").value);
  button.disabled = true;
  statusLine.hidden = false;
  statusLine.textContent = "Uploading to this Mac…";
  upload.upload.onprogress = (progress) => {
    if (progress.lengthComputable) {
      statusLine.textContent = `Uploading to this Mac · ${Math.round(100 * progress.loaded / progress.total)}%`;
    }
  };
  upload.onloadend = () => {
    button.disabled = false;
    if (upload.status === 201) {
      form.reset();
      statusLine.textContent = "Video saved. Follow its progress below.";
    } else {
      statusLine.textContent = upload.response?.error || "The upload did not finish. Check that the studio is running.";
    }
  };
  upload.send(file);
});

function addProject(job) {
  const card = document.createElement("article");
  const title = document.createElement("h3");
  const detail = document.createElement("p");
  const progress = document.createElement("progress");
  const retry = document.createElement("button");
  const reels = document.createElement("div");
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
  card.append(title, detail, progress, retry, reels);
  document.querySelector("#projects").prepend(card);
  return { detail, progress, retry, reels, numbers: new Set() };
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
