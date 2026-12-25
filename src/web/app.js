"use strict";

const FORMAT_LABELS = {
  best: "Best quality",
  "1080": "1080p",
  "720": "720p",
  audio: "Audio only",
};

const CODEC_LABELS = {
  mp3: "MP3 · 192 kbps",
  m4a: "M4A · 256 kbps",
  opus: "Opus · 160 kbps",
  original: "Original audio",
};

const AUDIO_TILE_SUBS = {
  mp3: "MP3 · 192 kbps (FFmpeg)",
  m4a: "M4A · 256 kbps (FFmpeg)",
  opus: "Opus · 160 kbps (FFmpeg)",
  original: "Original audio stream",
};

const TOAST_LEVELS = new Set(["success", "warning", "danger", "info"]);
const FINISHED_STATUSES = new Set(["completed", "error", "cancelled"]);
const CONTAINER_HINTS = {
  auto: "Auto keeps the best streams.",
  mp4: "Prefers MP4 (H.264/AAC); remuxes if needed.",
  mkv: "Best streams, remuxed to MKV.",
  webm: "WebM streams only; no embedded thumbnail.",
};

const state = {
  settings: null,
  defaults: null,
  limits: { minParallelFragments: 1, maxParallelFragments: 16 },
  info: null,
  queue: { jobs: [], active_id: null },
  preview: null,
  previewRequest: 0,
  previewBusy: false,
  adding: false,
  initialized: false,
  initializing: false,
  initAttempts: 0,
  saveTimer: null,
};

function byId(id) {
  return document.getElementById(id);
}

function api() {
  if (window.pywebview && window.pywebview.api) {
    return window.pywebview.api;
  }
  return null;
}

async function callApi(method, ...args) {
  const bridge = api();
  if (!bridge || typeof bridge[method] !== "function") {
    throw new Error("The desktop bridge is not ready yet.");
  }
  return await bridge[method](...args);
}

function errorMessage(error) {
  const text = String((error && error.message) || error || "Something went wrong.").trim();
  return text.replace(/^Error:\s*/i, "");
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => {
    switch (character) {
      case "&":
        return "&amp;";
      case "<":
        return "&lt;";
      case ">":
        return "&gt;";
      case '"':
        return "&quot;";
      default:
        return "&#39;";
    }
  });
}

let toastTimer = null;

function toast(message, level = "info", duration = 3500) {
  const node = byId("toast");
  if (!node) return;
  const safeLevel = TOAST_LEVELS.has(level) ? level : "info";
  node.textContent = String(message || "");
  node.className = `toast show ${safeLevel}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.className = "toast";
  }, duration);
}

function trimFixed(value) {
  return String(Number(value.toFixed(1)));
}

function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = bytes;
  let unitIndex = 0;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex += 1;
  }
  const decimals = unitIndex >= 2 && size < 10 ? 1 : 0;
  return `${size.toFixed(decimals)} ${units[unitIndex]}`;
}

function formatSpeed(speed) {
  if (speed === null || speed === undefined || speed === "") return "—";
  const value = Number(speed);
  if (!Number.isFinite(value) || value <= 0) return "—";
  return `${formatBytes(value)}/s`;
}

function formatEta(seconds) {
  if (seconds === null || seconds === undefined || seconds === "") return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value) || value < 0) return "—";
  const total = Math.round(value);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  const pad = (number) => String(number).padStart(2, "0");
  return hours > 0
    ? `${hours}:${pad(minutes)}:${pad(remainder)}`
    : `${pad(minutes)}:${pad(remainder)}`;
}

function formatCompact(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) return "";
  if (number >= 1e9) return `${trimFixed(number / 1e9)}B`;
  if (number >= 1e6) return `${trimFixed(number / 1e6)}M`;
  if (number >= 1e3) return `${trimFixed(number / 1e3)}K`;
  return String(Math.round(number));
}

// ---------------------------------------------------------------------------
// Settings, controls and persistence
// ---------------------------------------------------------------------------

function setActiveByData(selector, dataKey, value) {
  document.querySelectorAll(selector).forEach((element) => {
    const active = element.dataset[dataKey] === String(value);
    element.classList.toggle("active", active);
    if (element.tagName === "BUTTON") {
      element.setAttribute("aria-pressed", String(active));
    }
  });
}

function setSwitch(button, on) {
  button.classList.toggle("on", Boolean(on));
  button.setAttribute("aria-checked", String(Boolean(on)));
}

function updateFolderDisplay() {
  const path = (state.settings && state.settings.output_directory) || "";
  const node = byId("folderPath");
  node.textContent = path || "Choose a folder…";
  node.title = path;
}

function updateCookiesFileDisplay() {
  const path = (state.settings && state.settings.cookies_file) || "";
  const input = byId("cookiesFileInput");
  input.value = path;
  input.title = path || "No cookies file selected";
  byId("clearCookiesBtn").disabled = !path;
}

function syncSubControls() {
  const enabled = Boolean(state.settings && state.settings.subtitles);
  const audio = Boolean(state.settings && state.settings.format_key === "audio");
  const controls = byId("subControls");
  controls.classList.toggle("off", !enabled);
  const subtitleAuto = byId("subtitleAuto");
  const subtitleEmbed = byId("subtitleEmbed");
  subtitleAuto.disabled = !enabled;
  subtitleEmbed.disabled = !enabled || audio;
  const embedLabel = subtitleEmbed.closest(".mini-check");
  if (embedLabel) {
    embedLabel.title = audio
      ? "Embedding subtitles requires video output; subtitles are saved as sidecar files."
      : "";
  }
}

function syncThumbnailControl() {
  const current = state.settings || {};
  const button = document.querySelector('.switch[data-setting="embed_thumbnail"]');
  if (!button) return;
  const audioOriginal =
    current.format_key === "audio" && current.audio_codec === "original";
  const webm = current.format_key !== "audio" && current.container === "webm";
  const blocked = audioOriginal || webm;
  button.disabled = blocked;
  button.title = blocked
    ? webm
      ? "WebM cannot embed thumbnails. Choose Auto, MP4, or MKV."
      : "Original audio cannot embed cover art."
    : "";
  setSwitch(button, blocked ? false : Boolean(current.embed_thumbnail));
}

function syncOptionAvailability() {
  syncSubControls();
  syncThumbnailControl();
}

function updateAudioTileSub() {
  const codec = (state.settings && state.settings.audio_codec) || "mp3";
  byId("audioTileSub").textContent = AUDIO_TILE_SUBS[codec] || AUDIO_TILE_SUBS.mp3;
}

function renderFragments() {
  const value = Number(state.settings.parallel_fragments) || 4;
  byId("fragValue").textContent = String(value);
}

function updateContainerControls() {
  const formatKey = state.settings.format_key || "best";
  byId("containerRow").hidden = formatKey === "audio";
  const container = state.settings.container || "auto";
  setActiveByData(".container-chip", "container", container);
  byId("containerHint").textContent = CONTAINER_HINTS[container] || CONTAINER_HINTS.auto;
}

function applySettings(settings) {
  state.settings = { ...(state.defaults || {}), ...(settings || {}) };
  const current = state.settings;

  setActiveByData("#formatGrid .format-tile", "format", current.format_key);
  byId("audioRow").hidden = current.format_key !== "audio";
  updateContainerControls();
  setActiveByData(".codec-chip", "codec", current.audio_codec);
  updateAudioTileSub();

  setActiveByData("#scopeSeg .seg", "scope", current.playlist_scope);
  const itemsInput = byId("itemsInput");
  itemsInput.value = current.playlist_items || "";
  itemsInput.disabled = current.playlist_scope !== "items";

  document.querySelectorAll(".switch[data-setting]").forEach((button) => {
    setSwitch(button, current[button.dataset.setting]);
  });
  byId("subtitleAuto").checked = Boolean(current.subtitle_auto);
  byId("subtitleEmbed").checked = Boolean(current.subtitle_embed);
  syncOptionAvailability();

  byId("cookiesSelect").value = current.cookies_browser || "none";
  updateCookiesFileDisplay();
  byId("speedLimitInput").value = current.speed_limit || "";
  byId("clipRangeInput").value = current.clip_range || "";
  byId("filenameTemplateInput").value = current.filename_template || "";
  renderFragments();
  updateFolderDisplay();
  updatePreviewEstimate();
}

function collectSettings() {
  const current = state.settings || {};
  return {
    output_directory: current.output_directory || "",
    format_key: current.format_key || "best",
    container: current.container || "auto",
    audio_codec: current.audio_codec || "mp3",
    playlist_scope: current.playlist_scope || "all",
    playlist_items: current.playlist_items || "",
    subtitles: Boolean(current.subtitles),
    subtitle_auto: Boolean(current.subtitle_auto),
    subtitle_embed: Boolean(current.subtitle_embed),
    embed_thumbnail: Boolean(current.embed_thumbnail),
    embed_metadata: Boolean(current.embed_metadata),
    sponsorblock: Boolean(current.sponsorblock),
    skip_downloaded: Boolean(current.skip_downloaded),
    cookies_browser: current.cookies_browser || "none",
    cookies_file: current.cookies_file || "",
    speed_limit: current.speed_limit || "",
    parallel_fragments: Number(current.parallel_fragments) || 4,
    clip_range: current.clip_range || "",
    filename_template: current.filename_template || "",
  };
}

function saveSettingsNow() {
  clearTimeout(state.saveTimer);
  state.saveTimer = null;
  const bridge = api();
  if (!bridge || typeof bridge.save_settings !== "function" || !state.settings) {
    return Promise.resolve();
  }
  return bridge.save_settings(collectSettings()).catch(() => {
    // Saving is best-effort; a download should still be possible.
  });
}

function scheduleSave() {
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(saveSettingsNow, 250);
}

function flushPendingSave() {
  if (state.saveTimer === null) return;
  saveSettingsNow();
}

// ---------------------------------------------------------------------------
// Preview
// ---------------------------------------------------------------------------

function setPreviewBusy(busy) {
  state.previewBusy = busy;
  byId("previewBtn").disabled = busy;
  byId("previewBtnLabel").textContent = busy ? "Previewing…" : "Preview";
}

function makeChip(label, extraClass = "", withDot = extraClass === "chip-red") {
  const chip = document.createElement("span");
  chip.className = `chip ${extraClass}`.trim();
  if (withDot) {
    const dot = document.createElement("i");
    chip.append(dot);
  }
  chip.append(document.createTextNode(label));
  return chip;
}

function resetPlaylistHints() {
  const badge = byId("playlistCountBadge");
  badge.hidden = true;
  badge.textContent = "";
  const singleButton = document.querySelector('#scopeSeg .seg[data-scope="single"]');
  singleButton.disabled = false;
  singleButton.removeAttribute("title");
}

function resetPreviewDisplay() {
  byId("thumbImage").hidden = true;
  byId("thumbImage").removeAttribute("src");
  byId("thumbDuration").hidden = true;
  byId("previewTitle").textContent =
    "Paste a link and press Preview to see what will be downloaded.";
  byId("previewTitle").classList.add("placeholder");
  byId("previewMeta").textContent =
    "Title, channel, duration and size appear here before anything is saved.";
  byId("previewMeta").classList.add("placeholder");
  const chips = byId("previewChips");
  chips.replaceChildren(makeChip("Waiting for a link", "", true));
  resetPlaylistHints();
  updatePreviewEstimate();
}

function renderPreview(preview) {
  const titleNode = byId("previewTitle");
  titleNode.textContent = preview.title || preview.url || "Untitled";
  titleNode.classList.remove("placeholder");

  const metaParts = [];
  if (preview.uploader) metaParts.push(preview.uploader);
  if (Number.isFinite(Number(preview.view_count)) && Number(preview.view_count) > 0) {
    metaParts.push(`${formatCompact(preview.view_count)} views`);
  }
  if (preview.is_playlist && preview.playlist_title) {
    metaParts.push(preview.playlist_title);
  }
  const metaNode = byId("previewMeta");
  metaNode.textContent = metaParts.join(" · ") || "No extra metadata available.";
  metaNode.classList.remove("placeholder");

  const chips = byId("previewChips");
  const extractor = String(preview.extractor || "Media");
  const isYouTube = extractor.toLowerCase().includes("youtube");
  const secondChip = preview.is_playlist
    ? preview.playlist_count
      ? `Playlist · ${preview.playlist_count} videos`
      : "Playlist"
    : "Single video";
  chips.replaceChildren(
    makeChip(extractor, isYouTube ? "chip-red" : ""),
    makeChip(secondChip),
    makeChip("Live preview", "chip-new"),
  );

  const image = byId("thumbImage");
  const thumbnailUrl =
    typeof preview.thumbnail === "string" ? preview.thumbnail : "";
  if (/^https?:\/\//i.test(thumbnailUrl)) {
    image.onerror = () => {
      image.hidden = true;
    };
    image.src = thumbnailUrl;
    image.hidden = false;
  } else {
    image.hidden = true;
    image.removeAttribute("src");
  }
  const duration = byId("thumbDuration");
  if (preview.duration_text) {
    duration.textContent = preview.duration_text;
    duration.hidden = false;
  } else {
    duration.hidden = true;
  }
}

function applyPlaylistHints(preview) {
  const badge = byId("playlistCountBadge");
  if (preview.playlist_count) {
    badge.textContent = String(preview.playlist_count);
    badge.hidden = false;
  } else {
    badge.textContent = "";
    badge.hidden = true;
  }

  const singleButton = document.querySelector('#scopeSeg .seg[data-scope="single"]');
  if (preview.url_is_bare_playlist) {
    singleButton.disabled = true;
    singleButton.title = "This link is a whole playlist, not one video.";
    if (state.settings.playlist_scope === "single") {
      state.settings.playlist_scope = "all";
      setActiveByData("#scopeSeg .seg", "scope", "all");
      byId("itemsInput").disabled = true;
      scheduleSave();
    }
  } else {
    singleButton.disabled = false;
    singleButton.removeAttribute("title");
  }
}

function updatePreviewEstimate() {
  const node = byId("previewEstText");
  if (!state.preview || !state.settings) {
    node.textContent = "No download started";
    return;
  }
  const preview = state.preview;
  const formatKey = state.settings.format_key;
  let label = FORMAT_LABELS[formatKey] || FORMAT_LABELS.best;
  if (formatKey === "audio") {
    label = CODEC_LABELS[state.settings.audio_codec] || CODEC_LABELS.mp3;
  }

  const parts = [`<strong>${escapeHtml(label)}</strong>`];
  if (formatKey !== "audio") {
    const container = state.settings.container || "auto";
    if (container !== "auto") {
      parts.push(`${escapeHtml(container.toUpperCase())} container`);
    }
  }
  if (formatKey === "best" && Number(preview.approx_filesize) > 0) {
    parts.push(`<strong>~${escapeHtml(formatBytes(preview.approx_filesize))}</strong>`);
  }
  if (preview.is_playlist && preview.playlist_count) {
    parts.push(`${escapeHtml(preview.playlist_count)}-video playlist`);
  } else if (preview.is_playlist) {
    parts.push("Playlist detected");
  }
  node.innerHTML = parts.join('<span class="dot"> · </span>');
}

function collectPreviewOptions() {
  const current = state.settings || {};
  return {
    cookies_browser: current.cookies_browser || "none",
    cookies_file: current.cookies_file || "",
  };
}

async function requestPreview() {
  const input = byId("urlInput");
  const url = input.value.trim();
  if (!url) {
    toast("Paste a video or playlist link first.", "warning");
    input.focus();
    return;
  }
  const requestId = ++state.previewRequest;
  state.preview = null;
  setPreviewBusy(true);
  let result = null;
  try {
    result = await callApi("preview", url, collectPreviewOptions());
  } catch (error) {
    result = { ok: false, error: errorMessage(error) };
  }
  if (requestId !== state.previewRequest) return;
  setPreviewBusy(false);
  if (!result || !result.ok) {
    resetPreviewDisplay();
    toast((result && result.error) || "Could not read that link.", "danger", 5500);
    return;
  }
  state.preview = result.preview;
  renderPreview(result.preview);
  applyPlaylistHints(result.preview);
  updatePreviewEstimate();
}

async function pasteFromClipboard() {
  try {
    const result = await callApi("read_clipboard");
    if (!result || result.ok === false) {
      toast((result && result.error) || "Could not read the clipboard.", "danger");
      return;
    }
    const text = String(result.text || "").trim();
    if (!text) {
      toast("Clipboard has no text.", "warning");
      return;
    }
    const input = byId("urlInput");
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await requestPreview();
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

// ---------------------------------------------------------------------------
// Queue rendering and actions
// ---------------------------------------------------------------------------

function activeJob() {
  if (!state.queue.active_id) return null;
  return state.queue.jobs.find((job) => job.id === state.queue.active_id) || null;
}

function waitingCount() {
  return state.queue.jobs.filter((job) => job.status === "queued").length;
}

function updateButtons() {
  const active = activeJob();
  const waiting = waitingCount();
  let stopDisabled = true;
  if (active) {
    stopDisabled = active.status === "cancelling" && waiting === 0;
  } else if (waiting > 0) {
    stopDisabled = false;
  }
  byId("stopBtn").disabled = stopDisabled;
  byId("startBtn").disabled = !state.initialized || state.adding;
}

function renderQueueSummary() {
  const active = activeJob();
  const waiting = waitingCount();
  const dot = document.querySelector("#queueSummary .live-dot");
  const text = byId("queueSummaryText");
  if (active) {
    dot.classList.remove("idle");
    text.textContent = `1 active${waiting ? ` · ${waiting} waiting` : ""}`;
    return;
  }
  if (waiting) {
    dot.classList.remove("idle");
    text.textContent = `${waiting} waiting`;
    return;
  }
  dot.classList.add("idle");
  const finished = state.queue.jobs.filter((job) => FINISHED_STATUSES.has(job.status)).length;
  text.textContent = finished ? `Idle · ${finished} finished` : "Idle";
}

function renderRunStatus() {
  const active = activeJob();
  const waiting = waitingCount();
  const finished = state.queue.jobs.filter((job) => FINISHED_STATUSES.has(job.status)).length;
  const dot = byId("runStatusDot");
  const text = byId("runStatusText");
  if (active) {
    const label =
      active.status === "cancelling"
        ? "Cancelling"
        : active.phase === "processing"
          ? "Processing"
          : "Downloading";
    text.textContent = waiting ? `${label} · ${waiting} waiting` : label;
    dot.className = "status-dot busy";
    return;
  }
  if (waiting) {
    text.textContent = `Ready · ${waiting} queued`;
  } else if (finished) {
    text.textContent = `Ready · ${finished} finished`;
  } else {
    text.textContent = "Ready · 0 queued";
  }
  dot.className = "status-dot";
}

function renderActiveJob() {
  const container = byId("activeJob");
  const job = activeJob();
  if (!job) {
    container.className = "active-job idle";
    container.innerHTML =
      '<div class="idle-title">Queue is idle</div>' +
      '<div class="idle-sub">Add a link, then press Start download.</div>';
    return;
  }

  container.className = "active-job";
  const percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
  const detail = job.detail || "Preparing download…";
  const fileLabel = job.filename || detail;
  const fileTitle = job.filename ? `${detail} — ${job.filename}` : detail;
  const stateLabel =
    job.status === "cancelling"
      ? "Cancelling…"
      : job.phase === "processing"
        ? "Processing…"
        : "Downloading";
  const indexLabel =
    job.playlist_index && job.playlist_count
      ? `${job.playlist_index} of ${job.playlist_count}`
      : "Active download";

  let bytesText = "Starting…";
  if (job.phase === "processing") {
    bytesText = "Processing…";
  } else if (Number(job.total_bytes) > 0) {
    bytesText = `${formatBytes(job.downloaded_bytes)} / ${formatBytes(job.total_bytes)}`;
  } else if (Number(job.downloaded_bytes) > 0) {
    bytesText = `${formatBytes(job.downloaded_bytes)} downloaded`;
  }
  const speedText = job.phase === "processing" ? "—" : formatSpeed(job.speed);
  const etaText = job.phase === "processing" ? "—" : formatEta(job.eta);

  let playlistHtml = "";
  if (Number(job.playlist_count) > 1) {
    const count = Number(job.playlist_count);
    const completed = Math.max(0, Math.min(count, (Number(job.playlist_index) || 0) - 1));
    const playlistPercent = (completed / count) * 100;
    playlistHtml =
      '<div class="playlist-progress">' +
      '<div class="pl-head"><span>Playlist progress</span>' +
      `<span>${completed} of ${count} complete</span></div>` +
      `<div class="mini-bar"><span style="width: ${playlistPercent}%"></span></div>` +
      "</div>";
  }

  container.innerHTML =
    '<div class="job-top">' +
    `<span class="job-index">${escapeHtml(indexLabel)}</span>` +
    `<span class="state-pill"><span class="spinner"></span>${escapeHtml(stateLabel)}</span>` +
    "</div>" +
    `<div class="job-title">${escapeHtml(job.title || job.url || "Download")}</div>` +
    `<div class="job-file" title="${escapeHtml(fileTitle)}">` +
    `<span>${escapeHtml(fileLabel)}</span>` +
    `<span class="pct">${Math.round(percent)}%</span>` +
    "</div>" +
    `<div class="bar"><span style="width: ${percent}%"></span></div>` +
    '<div class="job-stats">' +
    `<span><svg class="icon"><use href="#i-bolt"/></svg>${escapeHtml(speedText)}</span>` +
    `<span><svg class="icon"><use href="#i-clock"/></svg>ETA ${escapeHtml(etaText)}</span>` +
    `<span class="align-right">${escapeHtml(bytesText)}</span>` +
    "</div>" +
    playlistHtml;
}

function queueItemHtml(job) {
  const isQueued = job.status === "queued";
  let marker = "";
  if (isQueued) {
    const waitingJobs = state.queue.jobs.filter((candidate) => candidate.status === "queued");
    const waitingIndex = waitingJobs.findIndex((candidate) => candidate.id === job.id) + 1;
    marker = `<span class="q-num">${waitingIndex}</span>`;
  } else if (job.status === "completed") {
    marker = '<span class="q-check"><svg class="icon"><use href="#i-check"/></svg></span>';
  } else if (job.status === "error") {
    marker = '<span class="q-fail">!</span>';
  } else if (job.status === "cancelled") {
    marker = '<span class="q-cancel">×</span>';
  } else {
    marker = '<span class="q-num">·</span>';
  }

  const detail = job.detail || "";
  let sub = "";
  let hoverText = detail;
  if (job.status === "queued") {
    sub = `Waiting · ${detail}`;
  } else if (job.status === "completed") {
    sub = `Completed · ${detail}`;
  } else if (job.status === "error") {
    const errors = Array.isArray(job.errors) ? job.errors : [];
    const firstError = errors[0] || "yt-dlp reported an error";
    sub = `Failed · ${firstError}`;
    hoverText = [detail, ...errors].filter(Boolean).join("\n");
  } else if (job.status === "cancelled") {
    sub = `Cancelled · ${detail}`;
  } else {
    sub = `${job.status} · ${detail}`;
  }

  return (
    `<div class="queue-item ${escapeHtml(job.status || "")}">` +
    marker +
    '<div class="q-text">' +
    `<div class="q-title" title="${escapeHtml(job.title || job.url || "")}">${escapeHtml(job.title || job.url || "Download")}</div>` +
    `<div class="q-sub" title="${escapeHtml(hoverText)}">${escapeHtml(sub)}</div>` +
    "</div>" +
    `<button class="q-remove" type="button" data-job-id="${escapeHtml(job.id)}" aria-label="Remove from queue" title="Remove from queue">` +
    '<svg class="icon"><use href="#i-x"/></svg></button>' +
    "</div>"
  );
}

function renderQueueList() {
  const list = byId("queueList");
  const active = state.queue.active_id;
  const inactiveJobs = state.queue.jobs.filter((job) => job.id !== active);
  if (!inactiveJobs.length) {
    list.innerHTML =
      state.queue.jobs.length === 0
        ? '<div class="queue-empty">Queued downloads will appear here.</div>'
        : "";
    return;
  }
  list.innerHTML = inactiveJobs.map(queueItemHtml).join("");
}

function renderQueue() {
  renderQueueSummary();
  renderActiveJob();
  renderQueueList();
  renderRunStatus();
  updateButtons();
}

function applyProgressEvent(event) {
  const job = state.queue.jobs.find((candidate) => candidate.id === event.job_id);
  if (job) {
    if (typeof event.percent === "number") job.percent = event.percent;
    if (event.speed !== undefined) job.speed = event.speed;
    if (event.eta !== undefined) job.eta = event.eta;
    if (event.downloaded_bytes !== undefined) job.downloaded_bytes = event.downloaded_bytes;
    if (event.total_bytes !== undefined) job.total_bytes = event.total_bytes;
    if (event.filename) job.filename = event.filename;
    if (event.playlist_index !== undefined) job.playlist_index = event.playlist_index;
    if (event.playlist_count !== undefined) job.playlist_count = event.playlist_count;
    if (event.title) job.title = event.title;
    if (event.phase) job.phase = event.phase;
  }
  renderActiveJob();
  renderRunStatus();
}

function handleEvent(event) {
  if (!event || typeof event !== "object") return;
  if (event.type === "queue") {
    state.queue = {
      jobs: Array.isArray(event.jobs) ? event.jobs : [],
      active_id: event.active_id ?? null,
    };
    renderQueue();
    return;
  }
  if (event.type === "progress") {
    applyProgressEvent(event);
    return;
  }
  if (event.type === "notice") {
    const level = TOAST_LEVELS.has(event.level) ? event.level : "info";
    toast(event.message || "Download update", level, level === "danger" ? 6500 : 3500);
  }
}

function collectRequest() {
  const url = byId("urlInput").value.trim();
  const preview = state.preview && state.preview.url === url ? state.preview : null;
  return {
    ...collectSettings(),
    url,
    title: preview ? preview.title : "",
    thumbnail: preview ? preview.thumbnail : "",
  };
}

async function startDownload() {
  if (!state.initialized || state.adding) return;
  const input = byId("urlInput");
  if (!input.value.trim()) {
    toast("Paste a video or playlist link first.", "warning");
    input.focus();
    return;
  }
  state.adding = true;
  updateButtons();
  try {
    const result = await callApi("add_job", collectRequest());
    if (!result || !result.ok) {
      toast((result && result.error) || "Could not add that download.", "danger", 6000);
      return;
    }
    toast("Added to download queue", "success", 1800);
  } catch (error) {
    toast(errorMessage(error), "danger", 6000);
  } finally {
    state.adding = false;
    updateButtons();
  }
}

async function stopDownloads() {
  try {
    const result = await callApi("cancel_all");
    if (result && result.ok === false) {
      toast(result.error || "Could not stop the queue.", "warning");
      return;
    }
    toast("Stopping after the current fragment…", "info", 2400);
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

async function removeJob(jobId) {
  if (!jobId) return;
  try {
    const result = await callApi("remove_job", jobId);
    if (result && result.ok === false) {
      toast(result.error || "That item cannot be removed right now.", "warning");
    }
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

async function chooseFolder() {
  try {
    const result = await callApi("choose_folder");
    if (!result || result.cancelled) return;
    if (!result.ok) {
      toast(result.error || "Could not use that folder.", "danger");
      return;
    }
    if (state.settings) {
      state.settings.output_directory = result.path;
      updateFolderDisplay();
    }
    toast("Output folder updated", "success", 2000);
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

async function openOutputFolder() {
  try {
    const result = await callApi("open_folder");
    if (!result || !result.ok) {
      toast((result && result.error) || "Could not open the output folder.", "danger");
    }
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

async function chooseCookiesFile() {
  try {
    const result = await callApi("choose_cookies_file");
    if (!result || result.cancelled) return;
    if (!result.ok) {
      toast(result.error || "Could not use that cookies file.", "danger", 6000);
      return;
    }
    if (state.settings) {
      state.settings.cookies_file = result.path;
      state.settings.cookies_browser = "none";
      byId("cookiesSelect").value = "none";
      updateCookiesFileDisplay();
    }
    scheduleSave();
    toast("Cookies file selected", "success", 2000);
  } catch (error) {
    toast(errorMessage(error), "danger", 6000);
  }
}

function clearCookiesFile() {
  if (!state.settings || !state.settings.cookies_file) return;
  state.settings.cookies_file = "";
  updateCookiesFileDisplay();
  scheduleSave();
  toast("Cookies file cleared", "info", 1800);
}

// ---------------------------------------------------------------------------
// About / info dialog
// ---------------------------------------------------------------------------

function buildInfoGrid() {
  const info = state.info || {};
  const ffmpegText = info.ffmpeg_available
    ? info.ffmpeg_bundled
      ? "Bundled with application"
      : "Found on PATH"
    : "Not found — run setup_ffmpeg.py";
  const rows = [
    ["Application", `v${info.app_version || "unknown"}`],
    ["yt-dlp", info.yt_dlp_version || "unknown"],
    ["FFmpeg", ffmpegText],
    ["Output folder", (state.settings && state.settings.output_directory) || ""],
    ["Settings file", info.settings_path || ""],
    ["Download archive", info.archive_path || ""],
  ];
  const grid = byId("infoGrid");
  const nodes = [];
  for (const [key, value] of rows) {
    const keyNode = document.createElement("div");
    keyNode.className = "info-key";
    keyNode.textContent = key;
    const valueNode = document.createElement("div");
    valueNode.className = "info-value";
    valueNode.textContent = String(value);
    nodes.push(keyNode, valueNode);
  }
  grid.replaceChildren(...nodes);
}

function openInfoDialog() {
  if (!state.info) {
    toast("Still connecting to the engine…", "warning");
    return;
  }
  buildInfoGrid();
  const dialog = byId("infoDialog");
  if (typeof dialog.showModal === "function") {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.setAttribute("open", "");
  }
}

function closeInfoDialog() {
  const dialog = byId("infoDialog");
  if (typeof dialog.close === "function") {
    dialog.close();
  } else {
    dialog.removeAttribute("open");
  }
}

async function resetSettings() {
  clearTimeout(state.saveTimer);
  state.saveTimer = null;
  try {
    const result = await callApi("reset_settings");
    if (!result || !result.ok) {
      toast((result && result.error) || "Could not reset preferences.", "danger");
      return;
    }
    applySettings(result.settings);
    closeInfoDialog();
    toast("Preferences reset", "success");
  } catch (error) {
    toast(errorMessage(error), "danger");
  }
}

// ---------------------------------------------------------------------------
// Initialisation
// ---------------------------------------------------------------------------

function bindEvents() {
  const urlInput = byId("urlInput");
  urlInput.addEventListener("keydown", (event) => {
    if (
      event.key === "Enter" &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.altKey &&
      !event.shiftKey
    ) {
      event.preventDefault();
      requestPreview();
    }
  });
  urlInput.addEventListener("input", () => {
    if (state.previewBusy) {
      state.previewRequest += 1;
      setPreviewBusy(false);
    }
    if (state.preview && state.preview.url !== urlInput.value.trim()) {
      state.preview = null;
      resetPreviewDisplay();
    }
  });

  byId("previewBtn").addEventListener("click", requestPreview);
  byId("pasteBtn").addEventListener("click", pasteFromClipboard);
  byId("startBtn").addEventListener("click", startDownload);
  byId("stopBtn").addEventListener("click", stopDownloads);
  byId("browseBtn").addEventListener("click", chooseFolder);
  byId("openFolderBtn").addEventListener("click", openOutputFolder);
  byId("settingsBtn").addEventListener("click", openInfoDialog);
  byId("infoCloseBtn").addEventListener("click", closeInfoDialog);
  byId("infoDoneBtn").addEventListener("click", closeInfoDialog);
  byId("resetSettingsBtn").addEventListener("click", resetSettings);

  document.querySelectorAll("#scopeSeg .seg").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.disabled) return;
      state.settings.playlist_scope = button.dataset.scope;
      setActiveByData("#scopeSeg .seg", "scope", button.dataset.scope);
      const itemsInput = byId("itemsInput");
      itemsInput.disabled = button.dataset.scope !== "items";
      if (!itemsInput.disabled) itemsInput.focus();
      scheduleSave();
    });
  });

  byId("itemsInput").addEventListener("input", (event) => {
    state.settings.playlist_items = event.target.value;
    scheduleSave();
  });

  document.querySelectorAll("#formatGrid .format-tile").forEach((tile) => {
    tile.addEventListener("click", () => {
      state.settings.format_key = tile.dataset.format;
      setActiveByData("#formatGrid .format-tile", "format", tile.dataset.format);
      byId("audioRow").hidden = tile.dataset.format !== "audio";
      updateContainerControls();
      syncOptionAvailability();
      updatePreviewEstimate();
      scheduleSave();
    });
  });

  document.querySelectorAll(".container-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.settings.container = chip.dataset.container;
      updateContainerControls();
      syncOptionAvailability();
      updatePreviewEstimate();
      scheduleSave();
    });
  });

  document.querySelectorAll(".codec-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.settings.audio_codec = chip.dataset.codec;
      setActiveByData(".codec-chip", "codec", chip.dataset.codec);
      updateAudioTileSub();
      syncOptionAvailability();
      updatePreviewEstimate();
      scheduleSave();
    });
  });

  document.querySelectorAll(".switch[data-setting]").forEach((button) => {
    button.addEventListener("click", () => {
      const key = button.dataset.setting;
      state.settings[key] = !state.settings[key];
      setSwitch(button, state.settings[key]);
      if (key === "subtitles") syncSubControls();
      if (key === "embed_thumbnail") syncThumbnailControl();
      scheduleSave();
    });
  });

  byId("subtitleAuto").addEventListener("change", (event) => {
    state.settings.subtitle_auto = event.target.checked;
    scheduleSave();
  });
  byId("subtitleEmbed").addEventListener("change", (event) => {
    state.settings.subtitle_embed = event.target.checked;
    scheduleSave();
  });

  byId("cookiesSelect").addEventListener("change", (event) => {
    state.settings.cookies_browser = event.target.value;
    if (state.settings.cookies_browser !== "none" && state.settings.cookies_file) {
      state.settings.cookies_file = "";
      updateCookiesFileDisplay();
    }
    scheduleSave();
  });
  byId("browseCookiesBtn").addEventListener("click", chooseCookiesFile);
  byId("clearCookiesBtn").addEventListener("click", clearCookiesFile);
  byId("speedLimitInput").addEventListener("input", (event) => {
    state.settings.speed_limit = event.target.value;
    scheduleSave();
  });
  byId("clipRangeInput").addEventListener("input", (event) => {
    state.settings.clip_range = event.target.value;
    scheduleSave();
  });
  byId("filenameTemplateInput").addEventListener("input", (event) => {
    state.settings.filename_template = event.target.value;
    scheduleSave();
  });

  const changeFragments = (delta) => {
    const min = Number(state.limits.minParallelFragments) || 1;
    const max = Number(state.limits.maxParallelFragments) || 16;
    const current = Number(state.settings.parallel_fragments) || 4;
    const next = Math.max(min, Math.min(max, current + delta));
    state.settings.parallel_fragments = next;
    renderFragments();
    scheduleSave();
  };
  byId("fragMinus").addEventListener("click", () => changeFragments(-1));
  byId("fragPlus").addEventListener("click", () => changeFragments(1));

  byId("advToggle").addEventListener("click", () => {
    const grid = byId("advGrid");
    const note = byId("advNote");
    const collapsed = !grid.hidden;
    grid.hidden = collapsed;
    note.hidden = collapsed;
    byId("advToggle").classList.toggle("closed", collapsed);
    byId("advToggle").setAttribute(
      "aria-label",
      collapsed ? "Expand advanced options" : "Collapse advanced options",
    );
  });

  byId("queueList").addEventListener("click", (event) => {
    const button = event.target.closest(".q-remove");
    if (!button) return;
    removeJob(button.dataset.jobId);
  });

  document.addEventListener("keydown", (event) => {
    if (!event.ctrlKey || event.key !== "Enter") return;
    const dialog = byId("infoDialog");
    if (dialog && dialog.open) return;
    event.preventDefault();
    if (!byId("startBtn").disabled) startDownload();
  });
}

function applyInfoHeader() {
  const info = state.info || {};
  byId("versionPill").textContent = `v${info.app_version || "dev"}`;
  byId("engineVersion").textContent = `yt-dlp ${info.yt_dlp_version || "unknown"}`;
  const ffmpegLabel = byId("engineFfmpeg");
  const engineDot = byId("engineDot");
  if (info.ffmpeg_available) {
    ffmpegLabel.textContent = info.ffmpeg_bundled ? "Bundled" : "System";
    ffmpegLabel.classList.remove("missing");
    engineDot.classList.remove("missing");
    byId("engineBadge").title = info.ffmpeg_bundled
      ? "yt-dlp engine with bundled FFmpeg"
      : "yt-dlp engine with FFmpeg found on PATH";
  } else {
    ffmpegLabel.textContent = "FFmpeg missing";
    ffmpegLabel.classList.add("missing");
    engineDot.classList.add("missing");
    byId("engineBadge").title = "FFmpeg was not found; run setup_ffmpeg.py for post-processing";
  }
}

async function init() {
  if (state.initialized || state.initializing || !api()) return;
  state.initializing = true;
  try {
    const result = await callApi("bootstrap");
    if (!result || !result.ok) {
      throw new Error((result && result.error) || "Could not load application settings.");
    }
    state.defaults = result.defaults || {};
    state.limits = result.limits || state.limits;
    state.info = result;
    state.queue = result.queue || { jobs: [], active_id: null };
    applyInfoHeader();
    applySettings(result.settings || {});
    bindEvents();
    resetPreviewDisplay();
    renderQueue();
    state.initialized = true;
    state.initAttempts = 0;
    updateButtons();
  } catch (error) {
    state.initAttempts += 1;
    if (state.initAttempts < 3) {
      toast("Could not connect to the engine; retrying…", "warning", 1800);
      setTimeout(init, 1000);
    } else {
      toast(errorMessage(error), "danger", 6500);
      byId("runStatusText").textContent = "Bridge unavailable";
    }
  } finally {
    state.initializing = false;
  }
}

window.mitch = {
  handleEvent,
  getState: () => state,
};

window.addEventListener("pywebviewready", init);

function waitForBridge(attemptsLeft = 100) {
  if (state.initialized || state.initializing) return;
  if (api()) {
    init();
    return;
  }
  if (attemptsLeft > 0) {
    setTimeout(() => waitForBridge(attemptsLeft - 1), 100);
  } else {
    toast("Could not connect to the desktop bridge.", "danger", 6500);
    byId("runStatusText").textContent = "Bridge unavailable";
  }
}

window.addEventListener("DOMContentLoaded", () => waitForBridge());
window.addEventListener("pagehide", flushPendingSave);
window.addEventListener("beforeunload", flushPendingSave);
