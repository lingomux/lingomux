"use strict";

const accessToken = new URLSearchParams(window.location.search).get("token") || "";
const state = {
  revision: "",
  document: null,
  cards: [],
  saveTracker: window.LingoMuxReviewSaveState.create(),
  direction: "ltr",
  activeCueIndex: null,
  mediaUnavailable: false,
};
const elements = {
  video: document.querySelector("#video"),
  mediaFallback: document.querySelector("#media-fallback"),
  copyActiveTime: document.querySelector("#copy-active-time"),
  mediaFallbackStatus: document.querySelector("#media-fallback-status"),
  list: document.querySelector("#cue-list"),
  template: document.querySelector("#cue-template"),
  fileName: document.querySelector("#file-name"),
  cueCount: document.querySelector("#cue-count"),
  issueCount: document.querySelector("#issue-count"),
  activeTime: document.querySelector("#active-time"),
  activeText: document.querySelector("#active-text"),
  message: document.querySelector("#message"),
  search: document.querySelector("#search"),
  direction: document.querySelector("#direction"),
  save: document.querySelector("#save"),
};

function localUrl(path) {
  const separator = path.includes("?") ? "&" : "?";
  return `${path}${separator}token=${encodeURIComponent(accessToken)}`;
}

function formatTime(microseconds) {
  const totalMilliseconds = Math.max(0, Math.round(microseconds / 1000));
  const milliseconds = totalMilliseconds % 1000;
  const totalSeconds = Math.floor(totalMilliseconds / 1000);
  const seconds = totalSeconds % 60;
  const totalMinutes = Math.floor(totalSeconds / 60);
  const minutes = totalMinutes % 60;
  const hours = Math.floor(totalMinutes / 60);
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${String(milliseconds).padStart(3, "0")}`;
}

function parseTime(value) {
  const match = /^(\d{1,3}):(\d{2}):(\d{2})[.,](\d{3})$/.exec(value.trim());
  if (!match) return null;
  const [, hours, minutes, seconds, milliseconds] = match.map(Number);
  if (minutes > 59 || seconds > 59) return null;
  return (((hours * 60 + minutes) * 60 + seconds) * 1000 + milliseconds) * 1000;
}

function cueIssue(cue, prior) {
  if (!cue.text.trim()) return "Text is empty";
  if (cue.end_us <= cue.start_us) return "End time must follow start time";
  if (prior && cue.start_us < prior.end_us) return "Cue overlaps the prior cue";
  const seconds = (cue.end_us - cue.start_us) / 1_000_000;
  const charactersPerSecond = cue.text.replace(/\s/g, "").length / seconds;
  if (charactersPerSecond > 25) return "Reading speed is above 25 characters per second";
  return "";
}

function updateMetrics() {
  const cues = state.document?.cues || [];
  let issues = 0;
  state.cards.forEach((card, index) => {
    const cue = cues[index];
    const problem = cueIssue(cue, cues[index - 1]);
    card.classList.toggle("issue", Boolean(problem));
    card.title = problem;
    if (problem) issues += 1;
    card.querySelector(".duration").textContent = `${((cue.end_us - cue.start_us) / 1_000_000).toFixed(2)} s`;
    card.querySelector(".characters").textContent = `${cue.text.length} chars`;
  });
  elements.cueCount.textContent = String(cues.length);
  elements.issueCount.textContent = String(issues);
}

function markDirty() {
  window.LingoMuxReviewSaveState.markDirty(state.saveTracker);
  elements.save.textContent = "Save changes";
  setMessage("Unsaved changes", "");
  updateMetrics();
}

function updateCue(index, card) {
  const cue = state.document.cues[index];
  const start = parseTime(card.querySelector(".cue-start").value);
  const end = parseTime(card.querySelector(".cue-end").value);
  cue.start_us = start === null ? -1 : start;
  cue.end_us = end === null ? -1 : end;
  cue.text = card.querySelector(".cue-text").value;
  if (state.activeCueIndex === index) updateActiveCueDetails(cue);
  markDirty();
}

function playCue(index) {
  const cue = state.document.cues[index];
  setActiveCue(index);
  if (state.mediaUnavailable) return;
  elements.video.currentTime = cue.start_us / 1_000_000;
  elements.video.play().catch(() => {});
}

function setActiveCue(index) {
  state.cards.forEach((card, position) => card.classList.toggle("active", position === index));
  const cue = state.document.cues[index];
  if (!cue) return;
  state.activeCueIndex = index;
  updateActiveCueDetails(cue);
}

function updateActiveCueDetails(cue) {
  elements.activeTime.textContent = cue.start_us < 0 ? "Invalid start time" : formatTime(cue.start_us);
  elements.activeText.textContent = cue.text;
  elements.copyActiveTime.disabled = cue.start_us < 0;
  elements.mediaFallbackStatus.textContent = "";
}

function cueActionTitle() {
  return state.mediaUnavailable ? "Select this cue and show its timestamp" : "Play this cue";
}

function showMediaFallback() {
  if (state.mediaUnavailable) return;
  state.mediaUnavailable = true;
  elements.video.hidden = true;
  elements.mediaFallback.hidden = false;
  state.cards.forEach((card) => {
    card.querySelector(".cue-index").title = cueActionTitle();
  });
}

async function copyActiveTime() {
  if (elements.copyActiveTime.disabled) return;
  try {
    await navigator.clipboard.writeText(elements.activeTime.textContent);
    elements.mediaFallbackStatus.textContent = "Cue time copied";
  } catch {
    elements.mediaFallbackStatus.textContent = "Could not copy the cue time";
  }
}

function renderDocument(payload) {
  state.revision = payload.revision;
  state.document = structuredClone(payload.document);
  state.cards = [];
  state.activeCueIndex = null;
  elements.copyActiveTime.disabled = true;
  state.direction = payload.direction;
  window.LingoMuxReviewSaveState.reset(state.saveTracker);
  elements.fileName.textContent = payload.path.split(/[\\/]/).pop();
  elements.list.replaceChildren();
  state.document.cues.forEach((cue, index) => {
    const fragment = elements.template.content.cloneNode(true);
    const card = fragment.querySelector(".cue-card");
    card.dataset.index = String(index);
    const cueButton = card.querySelector(".cue-index");
    cueButton.textContent = String(index + 1);
    cueButton.title = cueActionTitle();
    card.querySelector(".cue-start").value = formatTime(cue.start_us);
    card.querySelector(".cue-end").value = formatTime(cue.end_us);
    card.querySelector(".cue-text").value = cue.text;
    cueButton.addEventListener("click", () => playCue(index));
    card.querySelectorAll("input, textarea").forEach((field) => {
      field.addEventListener("input", () => updateCue(index, card));
    });
    card.addEventListener("focusin", () => setActiveCue(index));
    state.cards.push(card);
    elements.list.appendChild(fragment);
  });
  applyDirection();
  updateMetrics();
  setMessage("Ready", "success");
}

function filterCues() {
  const query = elements.search.value.trim().toLocaleLowerCase();
  state.cards.forEach((card, index) => {
    const text = state.document.cues[index].text.toLocaleLowerCase();
    card.classList.toggle("filtered", Boolean(query) && !text.includes(query));
  });
}

function applyDirection() {
  state.cards.forEach((card) => {
    card.querySelector(".cue-text").dir = state.direction;
  });
  elements.activeText.dir = state.direction;
  elements.direction.textContent = state.direction === "rtl" ? "LTR" : "RTL";
}

function setMessage(text, kind) {
  elements.message.textContent = text;
  elements.message.className = `message ${kind}`.trim();
}

function followPlayback() {
  if (!state.document) return;
  const now = elements.video.currentTime * 1_000_000;
  const index = state.document.cues.findIndex((cue) => cue.start_us <= now && now < cue.end_us);
  if (index >= 0) setActiveCue(index);
}

async function loadDocument() {
  elements.save.disabled = true;
  try {
    const response = await fetch(localUrl("/api/document"), { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(await response.text());
    renderDocument(await response.json());
  } catch (error) {
    setMessage(error.message || "Could not load subtitle", "error");
  } finally {
    elements.save.disabled = false;
  }
}

async function saveDocument() {
  if (!state.document || !window.LingoMuxReviewSaveState.isDirty(state.saveTracker)) return;
  const invalid = state.document.cues.find((cue, index) => cueIssue(cue, state.document.cues[index - 1]));
  if (invalid && (invalid.start_us < 0 || invalid.end_us <= invalid.start_us || !invalid.text.trim())) {
    setMessage("Fix invalid cue fields before saving", "error");
    return;
  }
  elements.save.disabled = true;
  elements.save.textContent = "Saving";
  const saveGeneration = window.LingoMuxReviewSaveState.beginSave(state.saveTracker);
  try {
    const response = await fetch(localUrl("/api/document"), {
      method: "PUT",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ revision: state.revision, document: state.document }),
    });
    if (!response.ok) throw new Error(await response.text());
    const saved = await response.json();
    state.revision = saved.revision;
    window.LingoMuxReviewSaveState.finishSave(state.saveTracker, saveGeneration);
    if (window.LingoMuxReviewSaveState.isDirty(state.saveTracker)) {
      elements.save.textContent = "Save changes";
      setMessage("Newer changes are not saved", "");
    } else {
      elements.save.textContent = "Saved";
      setMessage(`Saved ${saved.cue_count} cues`, "success");
    }
  } catch (error) {
    elements.save.textContent = "Save changes";
    setMessage(error.message || "Could not save subtitle", "error");
  } finally {
    elements.save.disabled = false;
  }
}

elements.search.addEventListener("input", filterCues);
elements.save.addEventListener("click", saveDocument);
elements.direction.addEventListener("click", () => {
  state.direction = state.direction === "rtl" ? "ltr" : "rtl";
  applyDirection();
});
elements.video.addEventListener("timeupdate", followPlayback);
elements.video.addEventListener("error", showMediaFallback);
elements.copyActiveTime.addEventListener("click", copyActiveTime);
elements.video.src = localUrl("/media");
window.addEventListener("beforeunload", (event) => {
  if (!window.LingoMuxReviewSaveState.isDirty(state.saveTracker)) return;
  event.preventDefault();
});
window.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLocaleLowerCase() === "s") {
    event.preventDefault();
    saveDocument();
  }
});

loadDocument();
