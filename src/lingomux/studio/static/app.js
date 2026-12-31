"use strict";

const API = "/api/v1";
const DRAFT_STORAGE_KEY = "lingomux-command-drafts-v1";
const ACTIVE_JOB_STATES = new Set(["queued", "running", "cancel_requested"]);
const BASIC_FIELD_NAMES = new Set([
  "media",
  "subtitle",
  "output",
  "language",
  "source_language",
  "target_language",
  "title",
  "model",
  "track",
  "source_track",
  "audio_track",
  "reference",
  "candidate",
  "candidate_id",
  "stream",
]);
const TRACK_FIELD_KINDS = {
  audio_track: "audio",
  source_track: "text-subtitle",
  stream: "bitmap-subtitle",
  track: "text-subtitle",
  video_track: "video",
};
const LONG_TEXT_FIELDS = new Set(["initial_prompt", "hotwords", "register"]);
const TERMINAL_JOB_STATES = new Set(["succeeded", "failed", "cancelled"]);
const CATEGORY_ORDER = [
  "Workflows",
  "Speech and OCR",
  "Translation",
  "Find subtitles",
  "Synchronization",
  "Package media",
  "Inspect and check",
  "Review",
  "Other",
];

const state = {
  csrfToken: "",
  status: null,
  commands: [],
  recipes: [],
  selectedCommand: null,
  preview: null,
  previewSequence: 0,
  previewTimer: null,
  jobs: [],
  jobsLoading: false,
  jobsTimer: null,
  jobPollFailures: 0,
  commandDrafts: new Map(),
  draftsLoaded: false,
  draftTimer: null,
  mediaInspections: new Map(),
  mediaInspectionSequence: 0,
  mediaInspectionTimer: null,
  pathField: null,
  pathListing: null,
  pathSequence: 0,
  lastDirectory: ".",
  pendingOperation: null,
  pendingRisks: [],
};

const elements = {
  sessionError: document.querySelector("#session-error"),
  sessionErrorMessage: document.querySelector("#session-error-message"),
  connectionDot: document.querySelector("#connection-dot"),
  connectionLabel: document.querySelector("#connection-label"),
  directionToggle: document.querySelector("#direction-toggle"),
  workspaceName: document.querySelector("#workspace-name"),
  workspacePath: document.querySelector("#workspace-path"),
  versionLabel: document.querySelector("#version-label"),
  readyCount: document.querySelector("#ready-count"),
  readyDetail: document.querySelector("#ready-detail"),
  capabilityList: document.querySelector("#capability-list"),
  workflowGrid: document.querySelector("#workflow-grid"),
  recentJobs: document.querySelector("#recent-jobs"),
  navJobCount: document.querySelector("#nav-job-count"),
  toolSearch: document.querySelector("#tool-search"),
  toolList: document.querySelector("#tool-list"),
  commandEmpty: document.querySelector("#command-empty"),
  commandEditor: document.querySelector("#command-editor"),
  commandCategory: document.querySelector("#command-category"),
  commandTitle: document.querySelector("#command-title"),
  commandSummary: document.querySelector("#command-summary"),
  commandForm: document.querySelector("#command-form"),
  basicFields: document.querySelector("#basic-fields"),
  advancedFields: document.querySelector("#advanced-fields"),
  advancedSection: document.querySelector("#advanced-section"),
  advancedCount: document.querySelector("#advanced-count"),
  shellKind: document.querySelector("#shell-kind"),
  previewText: document.querySelector("#command-preview-text"),
  previewMessage: document.querySelector("#preview-message"),
  commandReadiness: document.querySelector("#command-readiness"),
  copyCommand: document.querySelector("#copy-command"),
  runCommand: document.querySelector("#run-command"),
  runWorkspace: document.querySelector("#run-workspace"),
  jobList: document.querySelector("#job-list"),
  jobStatusFilter: document.querySelector("#job-status-filter"),
  jobStatusAnnouncer: document.querySelector("#job-status-announcer"),
  pathDialog: document.querySelector("#path-dialog"),
  pathDialogTitle: document.querySelector("#path-dialog-title"),
  pathCurrent: document.querySelector("#path-current"),
  pathActions: document.querySelector("#path-actions"),
  pathList: document.querySelector("#path-list"),
  pathMessage: document.querySelector("#path-message"),
  riskDialog: document.querySelector("#risk-dialog"),
  riskDialogSummary: document.querySelector("#risk-dialog-summary"),
  riskList: document.querySelector("#risk-list"),
  toastRegion: document.querySelector("#toast-region"),
  fieldTemplate: document.querySelector("#field-template"),
  jobTemplate: document.querySelector("#job-template"),
};

class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

function commandCategory(name) {
  if (["run", "speech"].includes(name)) return "Workflows";
  if (["transcribe", "transcribe-fast", "transcribe-whisperx", "ocr"].includes(name)) {
    return "Speech and OCR";
  }
  if (name === "translate") return "Translation";
  if (["search-subtitles", "fetch-subtitle"].includes(name)) return "Find subtitles";
  if (["sync", "sync-audio"].includes(name)) return "Synchronization";
  if (["extract", "style", "mux", "burn", "auto-burn"].includes(name)) return "Package media";
  if (["doctor", "inspect", "lint", "validate", "verify", "verify-manifest", "plan"].includes(name)) {
    return "Inspect and check";
  }
  if (name === "review") return "Review";
  return "Other";
}

function humanize(value) {
  return value
    .split(/[-_]/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function normalizedError(error, fallback) {
  if (error instanceof Error && error.message) return error.message;
  return fallback;
}

async function apiRequest(path, options = {}) {
  const response = await fetch(path, {
    cache: "no-store",
    credentials: "same-origin",
    ...options,
  });
  const contentType = response.headers.get("content-type") || "";
  let payload = null;
  if (contentType.includes("application/json")) {
    payload = await response.json();
  } else if (response.status !== 204) {
    payload = await response.text();
  }
  if (!response.ok) {
    const apiError = payload && typeof payload === "object" ? payload.error : null;
    throw new ApiError(
      apiError?.message || `Studio request failed with status ${response.status}`,
      response.status,
      apiError?.code || "request-failed",
    );
  }
  return payload;
}

async function postJson(path, payload) {
  return apiRequest(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-LingoMux-CSRF": state.csrfToken,
    },
    body: JSON.stringify(payload),
  });
}

async function postAction(path) {
  return apiRequest(path, {
    method: "POST",
    headers: { "X-LingoMux-CSRF": state.csrfToken },
  });
}

async function establishSession() {
  const url = new URL(window.location.href);
  try {
    const resumed = await apiRequest(`${API}/session`);
    state.csrfToken = resumed.csrf_token;
    clearLaunchToken(url);
    return;
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
  }
  const launchToken = url.searchParams.get("token");
  if (!launchToken) {
    throw new ApiError("The Studio launch token is missing. Start a new local session.", 401, "token-missing");
  }
  const bootstrapped = await apiRequest(
    `${API}/session?token=${encodeURIComponent(launchToken)}`,
    { method: "POST" },
  );
  state.csrfToken = bootstrapped.csrf_token;
  clearLaunchToken(url);
}

function clearLaunchToken(url) {
  if (!url.searchParams.has("token")) return;
  url.searchParams.delete("token");
  window.history.replaceState({}, document.title, `${url.pathname}${url.search}${url.hash}`);
}

async function loadStudioData() {
  const [status, commands, recipes, jobs] = await Promise.all([
    apiRequest(`${API}/status`),
    apiRequest(`${API}/commands`),
    apiRequest(`${API}/recipes`),
    apiRequest(`${API}/jobs`),
  ]);
  state.status = status;
  state.commands = commands;
  state.recipes = recipes;
  state.jobs = jobs;
  if (!state.draftsLoaded) {
    restoreCommandDrafts();
    state.draftsLoaded = true;
  }
  renderStatus();
  renderRecipes();
  renderToolList();
  renderJobs();
  renderRecentJobs();
}

function renderRecipes() {
  elements.workflowGrid.replaceChildren();
  const recipes = state.recipes.filter((recipe) => recipe.featured);
  if (!recipes.length) {
    elements.workflowGrid.append(createEmptyNote("No guided workflows are available."));
    return;
  }
  const capabilities = new Map(
    (state.status?.capabilities || []).map((item) => [item.capability_id, item]),
  );
  recipes.forEach((recipe, index) => {
    const missing = recipe.capabilities.filter((name) => !capabilities.get(name)?.available);
    const button = document.createElement("button");
    button.type = "button";
    button.className = `workflow-card accent-${["blue", "violet", "cyan", "amber", "green", "red"][index % 6]}`;
    button.dataset.selectCommand = recipe.command;
    button.dataset.recipe = recipe.recipe_id;
    const number = document.createElement("span");
    number.className = "workflow-index";
    number.textContent = String(index + 1).padStart(2, "0");
    const title = document.createElement("strong");
    title.textContent = recipe.title;
    const summary = document.createElement("span");
    summary.textContent = recipe.summary;
    const meta = document.createElement("span");
    meta.className = "workflow-meta";
    const command = state.commands.find((item) => item.name === recipe.command);
    const riskKinds = new Set((command?.risks || []).map((risk) => risk.kind));
    if (recipe.network_access) meta.append(workflowBadge("Network confirmation"));
    if (riskKinds.has("model_download")) meta.append(workflowBadge("Optional model download"));
    if (missing.length) meta.append(workflowBadge(`${missing.length} missing local tool${missing.length === 1 ? "" : "s"}`));
    const action = document.createElement("span");
    action.className = "workflow-link";
    action.textContent = missing.length
      ? `Configure, ${missing.length} tool${missing.length === 1 ? " is" : "s are"} missing`
      : "Configure workflow";
    button.append(number, title, summary, meta, action);
    elements.workflowGrid.append(button);
  });
}

function workflowBadge(label) {
  const badge = document.createElement("small");
  badge.textContent = label;
  return badge;
}

function renderStatus() {
  const status = state.status;
  if (!status) return;
  const workspaceParts = status.workspace.split(/[\\/]/).filter(Boolean);
  elements.workspaceName.textContent = workspaceParts.at(-1) || status.workspace;
  elements.workspaceName.title = status.workspace;
  elements.workspacePath.textContent = status.workspace;
  elements.workspacePath.title = status.workspace;
  elements.versionLabel.textContent = `v${status.version}`;
  elements.runWorkspace.textContent = status.workspace;
  elements.connectionDot.className = "status-dot ready";
  elements.connectionLabel.textContent = "Local session ready";

  const capabilities = Array.isArray(status.capabilities) ? status.capabilities : [];
  const available = capabilities.filter((item) => item.available).length;
  const missingRequired = capabilities.filter((item) => item.required && !item.available);
  elements.readyCount.textContent = `${available} of ${capabilities.length} tools ready`;
  elements.readyDetail.textContent = missingRequired.length
    ? `${missingRequired.length} required tool${missingRequired.length === 1 ? " is" : "s are"} missing`
    : "Required media tools are available";
  renderCapabilities(capabilities);
  if (state.selectedCommand) renderCommandReadiness();
}

function renderCapabilities(capabilities) {
  elements.capabilityList.replaceChildren();
  if (!capabilities.length) {
    elements.capabilityList.append(createEmptyNote("No capability report is available."));
    return;
  }
  const ordered = [...capabilities].sort((left, right) => {
    if (left.required !== right.required) return left.required ? -1 : 1;
    if (left.available !== right.available) return left.available ? -1 : 1;
    return left.label.localeCompare(right.label);
  });
  ordered.forEach((capability) => {
    const row = document.createElement("div");
    row.className = "capability-row";

    const dot = document.createElement("span");
    dot.className = `status-dot ${capability.available ? "ready" : "error"}`;
    dot.setAttribute("aria-hidden", "true");

    const copy = document.createElement("span");
    copy.className = "capability-copy";
    const label = document.createElement("strong");
    label.textContent = capability.label;
    const detail = document.createElement("small");
    detail.textContent = capability.detail || (capability.available ? "Available" : "Not found");
    copy.append(label, detail);

    const kind = document.createElement("span");
    kind.className = "capability-kind";
    kind.textContent = capability.required ? "Required" : capability.kind;
    row.append(dot, copy, kind);
    elements.capabilityList.append(row);
  });
}

function createEmptyNote(message) {
  const note = document.createElement("p");
  note.className = "empty-note";
  note.textContent = message;
  return note;
}

function showView(viewName, updateHash = true) {
  document.querySelectorAll("[data-view-panel]").forEach((panel) => {
    const active = panel.dataset.viewPanel === viewName;
    panel.hidden = !active;
    panel.classList.toggle("active", active);
  });
  document.querySelectorAll(".nav-item[data-view]").forEach((button) => {
    const active = button.dataset.view === viewName;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  if (updateHash && window.location.hash !== `#${viewName}`) {
    window.history.pushState({}, document.title, `#${viewName}`);
  }
  document.querySelector("#main-content").focus({ preventScroll: true });
}

function renderToolList() {
  const query = elements.toolSearch.value.trim().toLocaleLowerCase();
  const visible = state.commands
    .filter((command) => {
      if (!query) return true;
      return `${command.name} ${command.summary}`.toLocaleLowerCase().includes(query);
    })
    .sort((left, right) => {
      const categoryDifference = CATEGORY_ORDER.indexOf(commandCategory(left.name))
        - CATEGORY_ORDER.indexOf(commandCategory(right.name));
      return categoryDifference || left.name.localeCompare(right.name);
    });

  elements.toolList.replaceChildren();
  if (!visible.length) {
    elements.toolList.append(createEmptyNote("No command matches this search."));
    return;
  }
  visible.forEach((command) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "tool-item";
    button.dataset.command = command.name;
    const selected = state.selectedCommand?.name === command.name;
    button.classList.toggle("selected", selected);
    if (selected) button.setAttribute("aria-current", "true");
    const name = document.createElement("strong");
    name.textContent = humanize(command.name);
    const category = document.createElement("span");
    category.textContent = commandCategory(command.name);
    button.append(name, category);
    elements.toolList.append(button);
  });
}

function selectCommand(name, focusForm = true) {
  const command = state.commands.find((item) => item.name === name);
  if (!command) {
    showToast(`The ${humanize(name)} command is not available.`, true);
    return;
  }
  saveCurrentDraft();
  state.selectedCommand = command;
  state.preview = null;
  state.previewSequence += 1;
  showView("tools");
  renderToolList();
  renderCommandForm(command);
  if (focusForm) elements.commandTitle.focus({ preventScroll: false });
}

function isBasicField(field) {
  return field.required || BASIC_FIELD_NAMES.has(field.name);
}

function renderCommandForm(command) {
  elements.commandEmpty.hidden = true;
  elements.commandEditor.hidden = false;
  elements.commandCategory.textContent = commandCategory(command.name);
  elements.commandTitle.textContent = humanize(command.name);
  elements.commandTitle.tabIndex = -1;
  elements.commandSummary.textContent = command.summary;
  elements.basicFields.replaceChildren();
  elements.advancedFields.replaceChildren();
  elements.advancedSection.open = false;

  const advanced = [];
  command.fields.forEach((field) => {
    const rendered = createCommandField(field);
    if (isBasicField(field)) elements.basicFields.append(rendered);
    else {
      advanced.push(field);
      elements.advancedFields.append(rendered);
    }
  });
  elements.advancedSection.hidden = advanced.length === 0;
  elements.advancedCount.textContent = `${advanced.length} optional field${advanced.length === 1 ? "" : "s"}`;
  elements.previewText.textContent = "Complete the required fields to build a command.";
  elements.previewMessage.textContent = "";
  elements.previewMessage.className = "inline-message";
  elements.copyCommand.disabled = true;
  elements.runCommand.disabled = false;
  renderCommandReadiness();
  scheduleMediaInspection();
  schedulePreview();
}

function renderCommandReadiness() {
  const command = state.selectedCommand;
  const capabilities = new Map(
    (state.status?.capabilities || []).map((item) => [item.capability_id, item]),
  );
  const missing = (command?.capabilities || []).filter(
    (name) => !capabilities.get(name)?.available,
  );
  elements.commandReadiness.hidden = missing.length === 0;
  elements.commandReadiness.replaceChildren();
  if (!missing.length) {
    elements.runCommand.disabled = false;
    return true;
  }
  const title = document.createElement("strong");
  title.textContent = "Install or configure required tools before running";
  const detail = document.createElement("span");
  detail.textContent = `Missing: ${missing.map(humanize).join(", ")}`;
  elements.commandReadiness.append(title, detail);
  elements.runCommand.disabled = true;
  return false;
}

function createCommandField(field) {
  const fragment = elements.fieldTemplate.content.cloneNode(true);
  const wrapper = fragment.querySelector(".form-field");
  const label = fragment.querySelector("label");
  const required = fragment.querySelector(".required-mark");
  const controlHost = fragment.querySelector(".field-control");
  const help = fragment.querySelector(".field-help");
  const inputId = `field-${field.name}`;
  const helpId = `${inputId}-help`;

  label.textContent = field.label;
  label.htmlFor = inputId;
  required.hidden = !field.required;
  help.id = helpId;
  help.textContent = field.help || fieldHint(field);
  help.dataset.baseText = help.textContent;
  if (field.multiple || LONG_TEXT_FIELDS.has(field.name)) wrapper.classList.add("full-width");

  if (field.value_kind === "boolean") {
    wrapper.classList.add("boolean-field");
    const booleanControl = document.createElement("div");
    booleanControl.className = "boolean-control";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = inputId;
    input.name = field.name;
    input.checked = Boolean(draftFieldValue(field));
    input.dataset.valueKind = field.value_kind;
    input.setAttribute("aria-describedby", helpId);
    input.setAttribute("role", "switch");
    const stateLabel = document.createElement("span");
    const updateLabel = () => {
      stateLabel.textContent = input.checked ? "Enabled" : "Disabled";
    };
    input.addEventListener("change", updateLabel);
    updateLabel();
    booleanControl.append(input, stateLabel);
    controlHost.append(booleanControl);
    return fragment;
  }

  let input;
  const selectorKind = trackSelectorKind(field);
  if (field.multiple || LONG_TEXT_FIELDS.has(field.name)) {
    input = document.createElement("textarea");
    input.rows = field.multiple ? 4 : 3;
    input.dataset.multiple = String(field.multiple);
  } else if (selectorKind) {
    input = document.createElement("select");
    input.dataset.trackKind = selectorKind;
    appendTrackBaseOption(input, field);
  } else if (field.value_kind === "choice") {
    input = document.createElement("select");
    if (!field.required && field.default === null) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "Use automatic choice";
      input.append(empty);
    }
    field.choices.forEach((choice) => {
      const option = document.createElement("option");
      option.value = choice;
      option.textContent = choice;
      input.append(option);
    });
  } else {
    input = document.createElement("input");
    if (field.value_kind === "integer" || field.value_kind === "float") {
      input.type = "number";
      input.step = field.value_kind === "integer" ? "1" : "any";
      if (field.minimum !== null) input.min = String(field.minimum);
      if (field.maximum !== null) input.max = String(field.maximum);
    } else {
      input.type = "text";
    }
  }

  input.id = inputId;
  input.name = field.name;
  input.required = field.required;
  input.dataset.valueKind = field.value_kind;
  input.setAttribute("aria-describedby", helpId);
  input.dir = "auto";
  input.autocomplete = "off";
  if (field.value_kind === "text" && field.name.endsWith("language")) {
    input.setAttribute("list", "language-tags");
    input.autocapitalize = "none";
  }
  const initialValue = draftFieldValue(field);
  if (initialValue !== null && initialValue !== undefined) {
    if (selectorKind && String(initialValue).trim()) {
      const current = document.createElement("option");
      current.value = String(initialValue);
      current.textContent = `Stream #${initialValue}, inspect media to confirm`;
      input.append(current);
    }
    input.value = Array.isArray(initialValue) ? initialValue.join("\n") : String(initialValue);
  }
  if (field.value_kind === "path") {
    input.placeholder = field.path_exists ? "Choose a workspace path" : "Path under the workspace";
    input.spellcheck = false;
    const pathControl = document.createElement("div");
    pathControl.className = "path-control";
    const browse = document.createElement("button");
    browse.type = "button";
    browse.className = "browse-button";
    browse.dataset.browseField = field.name;
    browse.textContent = "Browse";
    browse.setAttribute("aria-label", `Browse for ${field.label}`);
    pathControl.append(input, browse);
    if (!field.path_exists && field.suffixes?.length) {
      const suggest = document.createElement("button");
      suggest.type = "button";
      suggest.className = "browse-button";
      suggest.dataset.suggestPath = field.name;
      suggest.textContent = "Suggest";
      suggest.setAttribute("aria-label", `Suggest ${field.label} path`);
      pathControl.append(suggest);
    }
    controlHost.append(pathControl);
  } else {
    controlHost.append(input);
  }
  return fragment;
}

function draftFieldValue(field) {
  const draft = state.commandDrafts.get(state.selectedCommand?.name);
  return draft && Object.hasOwn(draft, field.name) ? draft[field.name] : field.default;
}

function saveCurrentDraft() {
  const command = state.selectedCommand;
  if (!command || elements.commandEditor.hidden) return;
  const draft = {};
  command.fields.forEach((field) => {
    const input = document.querySelector(`#field-${CSS.escape(field.name)}`);
    if (!input) return;
    draft[field.name] = field.value_kind === "boolean" ? input.checked : input.value;
  });
  state.commandDrafts.set(command.name, draft);
  persistCommandDrafts();
}

function scheduleDraftSave() {
  window.clearTimeout(state.draftTimer);
  state.draftTimer = window.setTimeout(saveCurrentDraft, 250);
}

function persistCommandDrafts() {
  const storage = window.LingoMuxDraftStorage;
  const workspace = state.status?.workspace;
  if (!storage || !workspace) return;
  const drafts = Object.fromEntries(state.commandDrafts.entries());
  const serialized = storage.encode(workspace, state.commands, drafts);
  if (!serialized) return;
  try {
    window.localStorage.setItem(DRAFT_STORAGE_KEY, serialized);
  } catch {
    // Studio still works when browser storage is disabled or full.
  }
}

function restoreCommandDrafts() {
  const storage = window.LingoMuxDraftStorage;
  const workspace = state.status?.workspace;
  if (!storage || !workspace) return;
  try {
    const serialized = window.localStorage.getItem(DRAFT_STORAGE_KEY);
    const drafts = storage.decode(serialized, workspace, state.commands);
    state.commandDrafts = new Map(Object.entries(drafts));
  } catch {
    state.commandDrafts = new Map();
  }
}

function trackSelectorKind(field) {
  const kind = TRACK_FIELD_KINDS[field.name];
  if (!kind) return null;
  const hasMedia = state.selectedCommand?.fields.some((item) => item.name === "media");
  return hasMedia ? kind : null;
}

function appendTrackBaseOption(select, field) {
  const option = document.createElement("option");
  option.value = "";
  option.textContent = field.required ? "Choose media to list tracks" : "Use automatic selection";
  select.append(option);
}

function addTrackStatusOption(select, message) {
  if (!message) return;
  const option = document.createElement("option");
  option.disabled = true;
  option.textContent = message;
  select.append(option);
}

function scheduleMediaInspection() {
  window.clearTimeout(state.mediaInspectionTimer);
  const selectors = Array.from(elements.commandForm.querySelectorAll("select[data-track-kind]"));
  if (!selectors.length) {
    state.mediaInspectionSequence += 1;
    return;
  }
  const media = document.querySelector("#field-media");
  const path = media?.value.trim() || "";
  if (!path) {
    state.mediaInspectionSequence += 1;
    resetTrackSelectors(selectors, "", "Choose media to list tracks.", false);
    updateMediaHelp();
    return;
  }
  const cached = state.mediaInspections.get(path);
  if (cached) {
    renderTrackSelectors(selectors, cached);
    updateMediaHelp(mediaInspectionSummary(cached));
    return;
  }
  prepareTrackSelectors(selectors, path);
  updateMediaHelp("Reading stream details.");
  state.mediaInspectionTimer = window.setTimeout(() => loadMediaInspection(path), 320);
}

function prepareTrackSelectors(selectors, path) {
  selectors.forEach((select) => {
    const field = findCommandField(select.name);
    if (!field) return;
    const previousPath = select.dataset.mediaPath || "";
    const preserveCurrent = !previousPath || previousPath === path;
    const currentValue = preserveCurrent ? select.value : "";
    select.replaceChildren();
    appendTrackBaseOption(select, field);
    if (currentValue) {
      const current = document.createElement("option");
      current.value = currentValue;
      current.textContent = `Stream #${currentValue}, inspection pending`;
      select.append(current);
      select.value = currentValue;
    }
    addTrackStatusOption(select, "Reading media tracks");
    select.dataset.mediaPath = path;
  });
}

async function loadMediaInspection(path) {
  const sequence = ++state.mediaInspectionSequence;
  try {
    const inspection = await apiRequest(`${API}/media?path=${encodeURIComponent(path)}`);
    if (sequence !== state.mediaInspectionSequence || currentMediaPath() !== path) return;
    state.mediaInspections.set(path, inspection);
    const selectors = Array.from(elements.commandForm.querySelectorAll("select[data-track-kind]"));
    renderTrackSelectors(selectors, inspection);
    updateMediaHelp(mediaInspectionSummary(inspection));
  } catch (error) {
    if (sequence !== state.mediaInspectionSequence || currentMediaPath() !== path) return;
    const selectors = Array.from(elements.commandForm.querySelectorAll("select[data-track-kind]"));
    resetTrackSelectors(
      selectors,
      path,
      normalizedError(error, "Could not inspect this media file."),
      true,
    );
    updateMediaHelp(normalizedError(error, "Could not inspect this media file."), true);
  }
}

function currentMediaPath() {
  return document.querySelector("#field-media")?.value.trim() || "";
}

function resetTrackSelectors(selectors, path, message, preserveCurrent) {
  selectors.forEach((select) => {
    const field = findCommandField(select.name);
    if (!field) return;
    const currentValue = preserveCurrent ? select.value : "";
    select.replaceChildren();
    appendTrackBaseOption(select, field);
    if (currentValue) {
      const current = document.createElement("option");
      current.value = currentValue;
      current.textContent = `Stream #${currentValue}, inspection unavailable`;
      select.append(current);
      select.value = currentValue;
    }
    addTrackStatusOption(select, message);
    select.dataset.mediaPath = path;
  });
}

function renderTrackSelectors(selectors, inspection) {
  selectors.forEach((select) => {
    const field = findCommandField(select.name);
    if (!field) return;
    const currentValue = select.value;
    const matching = inspection.streams.filter((stream) => streamMatchesSelector(stream, select));
    select.replaceChildren();
    appendTrackBaseOption(select, field);
    matching.forEach((stream) => {
      const option = document.createElement("option");
      option.value = String(stream.index);
      option.textContent = streamOptionLabel(stream);
      select.append(option);
    });
    if (!matching.length) addTrackStatusOption(select, "No matching tracks found");
    if (matching.some((stream) => String(stream.index) === currentValue)) {
      select.value = currentValue;
    }
    select.dataset.mediaPath = inspection.path;
  });
}

function streamMatchesSelector(stream, select) {
  if (select.dataset.trackKind === "audio") return stream.kind === "audio";
  if (select.dataset.trackKind === "video") return stream.kind === "video";
  if (select.dataset.trackKind === "text-subtitle") {
    return stream.kind === "subtitle" && stream.subtitle_kind === "text";
  }
  if (select.dataset.trackKind === "bitmap-subtitle") {
    return stream.kind === "subtitle" && stream.subtitle_kind === "bitmap";
  }
  return false;
}

function streamOptionLabel(stream) {
  const parts = [`#${stream.index}`, humanize(stream.kind), stream.codec.replaceAll("_", " ").toUpperCase()];
  if (stream.language && stream.language !== "und") parts.push(stream.language);
  if (stream.width && stream.height) parts.push(`${stream.width}x${stream.height}`);
  if (stream.channels) parts.push(`${stream.channels} ch`);
  if (stream.channel_layout) parts.push(stream.channel_layout);
  if (stream.title) parts.push(stream.title);
  if (stream.is_default) parts.push("default");
  if (stream.is_forced) parts.push("forced");
  return parts.join(" | ");
}

function mediaInspectionSummary(inspection) {
  const count = (kind) => inspection.streams.filter((stream) => stream.kind === kind).length;
  const item = (value, label) => `${value} ${label}${value === 1 ? "" : "s"}`;
  return `Found ${item(count("video"), "video track")}, ${item(count("audio"), "audio track")}, and ${item(count("subtitle"), "subtitle track")}.`;
}

function updateMediaHelp(message = "", isError = false) {
  const help = document.querySelector("#field-media-help");
  if (!help) return;
  const base = help.dataset.baseText || "Select a media file inside the Studio workspace.";
  help.textContent = message ? `${base} ${message}` : base;
  help.classList.toggle("error", isError);
}

function fieldHint(field) {
  if (field.name.endsWith("language")) {
    return "Enter a BCP 47 language tag, such as en, fa, or pt-BR.";
  }
  if (field.value_kind === "path") {
    const location = field.path_exists
      ? "Select an existing path inside the Studio workspace."
      : "Enter a destination inside the Studio workspace.";
    return field.suffixes?.length
      ? `${location} Accepted file types: ${field.suffixes.join(", ")}.`
      : location;
  }
  if (field.value_kind === "choice" && field.choices.length) {
    return `Accepted values: ${field.choices.join(", ")}`;
  }
  if (field.minimum !== null || field.maximum !== null) {
    const lower = field.minimum !== null ? field.minimum : "no minimum";
    const upper = field.maximum !== null ? field.maximum : "no maximum";
    return `Accepted range: ${lower} to ${upper}`;
  }
  return field.required ? "This value is required." : "Optional setting.";
}

function collectCommandRequest(reportErrors = false) {
  if (!state.selectedCommand) return null;
  validateLanguagePair();
  const valid = reportErrors
    ? elements.commandForm.reportValidity()
    : elements.commandForm.checkValidity();
  if (!valid) return null;
  const values = {};
  state.selectedCommand.fields.forEach((field) => {
    const input = document.querySelector(`#field-${CSS.escape(field.name)}`);
    if (!input) return;
    if (field.value_kind === "boolean") {
      values[field.name] = input.checked;
      return;
    }
    const raw = input.value;
    if (!raw.trim()) return;
    if (field.multiple) {
      values[field.name] = raw
        .split(/\r?\n/)
        .map((item) => item.trim())
        .filter(Boolean);
    } else if (field.value_kind === "integer" || field.value_kind === "float") {
      values[field.name] = Number(raw);
    } else {
      values[field.name] = raw;
    }
  });
  return {
    command: state.selectedCommand.name,
    values,
    shell: elements.shellKind.value,
  };
}

function validateLanguagePair() {
  const source = document.querySelector("#field-source_language");
  const target = document.querySelector("#field-target_language");
  if (!target) return true;
  target.setCustomValidity("");
  const sourceTag = source?.value.trim().replaceAll("_", "-").toLowerCase();
  const targetTag = target.value.trim().replaceAll("_", "-").toLowerCase();
  if (sourceTag && sourceTag === targetTag) {
    target.setCustomValidity("Choose a target language that differs from the source language.");
    return false;
  }
  return true;
}

function schedulePreview() {
  window.clearTimeout(state.previewTimer);
  state.previewTimer = window.setTimeout(refreshPreview, 260);
}

async function refreshPreview() {
  const request = collectCommandRequest(false);
  state.preview = null;
  elements.copyCommand.disabled = true;
  if (!request) {
    elements.previewText.textContent = "Complete the required fields to build a command.";
    elements.previewMessage.textContent = "";
    elements.previewMessage.className = "inline-message";
    return;
  }
  const sequence = ++state.previewSequence;
  elements.previewText.textContent = "Building command preview";
  elements.previewMessage.textContent = "";
  try {
    const preview = await postJson(`${API}/preview`, request);
    if (sequence !== state.previewSequence) return;
    state.preview = preview;
    elements.previewText.textContent = preview.rendered;
    elements.copyCommand.disabled = false;
    elements.previewMessage.textContent = `${preview.arguments.length} command part${preview.arguments.length === 1 ? "" : "s"}`;
    elements.previewMessage.className = "inline-message";
  } catch (error) {
    if (sequence !== state.previewSequence) return;
    elements.previewText.textContent = "Command preview is not ready.";
    elements.previewMessage.textContent = normalizedError(error, "Could not build the command.");
    elements.previewMessage.className = "inline-message error";
  }
}

async function copyPreview() {
  if (!state.preview?.rendered) return;
  try {
    await navigator.clipboard.writeText(state.preview.rendered);
    showToast("Command copied to the clipboard.");
  } catch (error) {
    showToast(normalizedError(error, "Could not copy the command."), true);
  }
}

async function submitSelectedCommand() {
  if (!renderCommandReadiness()) {
    showToast("This command needs a missing local tool or credential.", true);
    return;
  }
  const operation = collectCommandRequest(true);
  if (!operation) {
    showToast("Complete the required fields before starting the job.", true);
    return;
  }
  const risks = activeCommandRisks(operation);
  if (risks.length) {
    showRiskDialog(operation, risks);
    return;
  }
  await startOperation(operation, []);
}

function activeCommandRisks(operation) {
  const command = state.selectedCommand;
  if (!command || !Array.isArray(command.risks)) return [];
  const fields = new Map(command.fields.map((field) => [field.name, field]));
  return command.risks.filter((risk) => {
    if (!risk.trigger_field) return true;
    const field = fields.get(risk.trigger_field);
    if (!field) return false;
    const value = Object.hasOwn(operation.values, field.name)
      ? operation.values[field.name]
      : field.default;
    return value === risk.trigger_value;
  });
}

function showRiskDialog(operation, risks) {
  state.pendingOperation = operation;
  state.pendingRisks = risks;
  elements.riskDialogSummary.textContent = `${humanize(operation.command)} requests ${risks.length} action${risks.length === 1 ? "" : "s"} that need confirmation.`;
  elements.riskList.replaceChildren();
  risks.forEach((risk) => {
    const item = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = risk.title;
    const detail = document.createElement("span");
    detail.textContent = risk.detail;
    item.append(title, detail);
    elements.riskList.append(item);
  });
  elements.riskDialog.showModal();
}

function closeRiskDialog() {
  state.pendingOperation = null;
  state.pendingRisks = [];
  elements.riskDialog.close();
}

async function confirmRiskCommand() {
  const operation = state.pendingOperation;
  const acknowledgements = state.pendingRisks.map((risk) => risk.kind);
  closeRiskDialog();
  if (operation) await startOperation(operation, acknowledgements);
}

async function startOperation(operation, acknowledgedRisks) {
  elements.runCommand.disabled = true;
  elements.runCommand.textContent = "Starting job";
  try {
    const job = await postJson(`${API}/jobs`, {
      operation,
      acknowledged_risks: acknowledgedRisks,
    });
    state.jobs = [job, ...state.jobs.filter((item) => item.job_id !== job.job_id)];
    renderJobs();
    renderRecentJobs();
    showView("jobs");
    showToast(`${humanize(operation.command)} started.`);
    scheduleJobPoll(200);
  } catch (error) {
    showToast(normalizedError(error, "Could not start the job."), true);
  } finally {
    elements.runCommand.textContent = "Run command";
    renderCommandReadiness();
  }
}

async function refreshJobs(showErrors = false) {
  if (state.jobsLoading || !state.csrfToken) return;
  state.jobsLoading = true;
  try {
    const previousStatuses = new Map(state.jobs.map((job) => [job.job_id, job.status]));
    const refreshedJobs = await apiRequest(`${API}/jobs`);
    const changedJobs = refreshedJobs.filter((job) => (
      previousStatuses.has(job.job_id) && previousStatuses.get(job.job_id) !== job.status
    ));
    const jobsChanged = JSON.stringify(state.jobs) !== JSON.stringify(refreshedJobs);
    state.jobs = refreshedJobs;
    state.jobPollFailures = 0;
    if (jobsChanged) {
      renderJobs();
      renderRecentJobs();
    }
    announceJobChanges(changedJobs);
  } catch (error) {
    state.jobPollFailures += 1;
    if (showErrors) showToast(normalizedError(error, "Could not refresh jobs."), true);
  } finally {
    state.jobsLoading = false;
    const baseDelay = state.jobs.some((job) => ACTIVE_JOB_STATES.has(job.status)) ? 1200 : 5000;
    scheduleJobPoll(Math.min(baseDelay * (2 ** state.jobPollFailures), 30000));
  }
}

function announceJobChanges(jobs) {
  if (!jobs.length) return;
  elements.jobStatusAnnouncer.textContent = jobs
    .map((job) => `${humanize(job.preview.command)} is ${job.status.replaceAll("_", " ")}.`)
    .join(" ");
}

function scheduleJobPoll(delay) {
  window.clearTimeout(state.jobsTimer);
  if (document.hidden) return;
  state.jobsTimer = window.setTimeout(() => refreshJobs(false), delay);
}

function renderJobs() {
  const viewState = captureJobViewState();
  elements.jobList.replaceChildren();
  const activeCount = state.jobs.filter((job) => ACTIVE_JOB_STATES.has(job.status)).length;
  elements.navJobCount.hidden = activeCount === 0;
  elements.navJobCount.textContent = String(activeCount);
  if (!state.jobs.length) {
    elements.jobList.append(createEmptyNote("No jobs have been started in this Studio session."));
    return;
  }
  const filter = elements.jobStatusFilter.value;
  const visible = state.jobs.filter((job) => {
    if (filter === "all") return true;
    if (filter === "active") return ACTIVE_JOB_STATES.has(job.status);
    return job.status === filter;
  });
  if (!visible.length) {
    elements.jobList.append(createEmptyNote("No jobs match this filter."));
    return;
  }
  visible.forEach((job) => elements.jobList.append(createJobCard(job)));
  restoreJobViewState(viewState);
}

function captureJobViewState() {
  const openOutputs = new Set();
  elements.jobList.querySelectorAll(".job-card[data-job-id]").forEach((card) => {
    if (card.querySelector(".job-output[open]")) openOutputs.add(card.dataset.jobId);
  });
  const active = document.activeElement;
  const activeCard = active?.closest?.(".job-card[data-job-id]");
  return {
    openOutputs,
    focusJobId: activeCard?.dataset.jobId || null,
    focusKey: active?.dataset?.jobFocus || null,
  };
}

function restoreJobViewState(viewState) {
  elements.jobList.querySelectorAll(".job-card[data-job-id]").forEach((card) => {
    if (viewState.openOutputs.has(card.dataset.jobId)) {
      const output = card.querySelector(".job-output:not([hidden])");
      if (output) output.open = true;
    }
  });
  if (!viewState.focusJobId || !viewState.focusKey) return;
  const card = [...elements.jobList.querySelectorAll(".job-card[data-job-id]")]
    .find((item) => item.dataset.jobId === viewState.focusJobId);
  const control = [...(card?.querySelectorAll("[data-job-focus]") || [])]
    .find((item) => item.dataset.jobFocus === viewState.focusKey);
  if (control && !control.disabled) control.focus({preventScroll: true});
}

function createJobCard(job) {
  const fragment = elements.jobTemplate.content.cloneNode(true);
  const card = fragment.querySelector(".job-card");
  card.classList.add(job.status);
  card.dataset.jobId = job.job_id;
  fragment.querySelector(".job-status").textContent = job.status.replaceAll("_", " ");
  fragment.querySelector(".job-name").textContent = humanize(job.preview.command);
  const time = fragment.querySelector(".job-time");
  const stamp = job.finished_at || job.started_at || job.created_at;
  time.dateTime = stamp;
  time.textContent = formatDate(stamp);
  fragment.querySelector(".job-command").textContent = job.preview.rendered;

  const failure = fragment.querySelector(".job-failure");
  if (job.failure) {
    failure.hidden = false;
    failure.textContent = job.failure;
  }
  const output = fragment.querySelector(".job-output");
  const stdoutPanel = fragment.querySelector(".stdout-panel");
  const stderrPanel = fragment.querySelector(".stderr-panel");
  if (job.stdout) {
    output.hidden = false;
    stdoutPanel.hidden = false;
    fragment.querySelector(".job-stdout").textContent = job.stdout;
  }
  if (job.stderr) {
    output.hidden = false;
    stderrPanel.hidden = false;
    fragment.querySelector(".job-stderr").textContent = job.stderr;
  }
  if (job.output_truncated) {
    const warning = document.createElement("p");
    warning.className = "inline-message";
    warning.textContent = "Command output was shortened to the Studio log limit.";
    output.after(warning);
  }

  const artifacts = Array.isArray(job.artifacts) ? job.artifacts : [];
  const artifactSection = fragment.querySelector(".job-artifacts");
  if (artifacts.length) {
    artifactSection.hidden = false;
    const artifactList = fragment.querySelector(".artifact-list");
    artifacts.forEach((artifact, index) => {
      const link = document.createElement("a");
      link.className = "artifact-link";
      link.dataset.jobFocus = `artifact-${index}`;
      link.href = `${API}/jobs/${encodeURIComponent(job.job_id)}/artifacts/${index}`;
      link.download = artifact.name;
      const name = document.createElement("strong");
      name.textContent = artifact.name;
      name.dir = "auto";
      const detail = document.createElement("span");
      detail.textContent = `${formatBytes(artifact.size_bytes)} · Download`;
      link.append(name, detail);
      artifactList.append(link);
    });
  }

  const actions = fragment.querySelector(".job-actions");
  const edit = document.createElement("button");
  edit.type = "button";
  edit.className = "secondary-button";
  edit.dataset.editJob = job.job_id;
  edit.dataset.jobFocus = "edit";
  edit.textContent = "Edit settings";
  actions.append(edit);
  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "secondary-button";
  copy.dataset.copyJob = job.job_id;
  copy.dataset.jobFocus = "copy";
  copy.textContent = "Copy command";
  actions.append(copy);
  if (ACTIVE_JOB_STATES.has(job.status)) {
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "danger-button";
    cancel.dataset.cancelJob = job.job_id;
    cancel.dataset.jobFocus = "cancel";
    cancel.textContent = job.status === "cancel_requested" ? "Stopping" : "Cancel job";
    cancel.disabled = job.status === "cancel_requested";
    actions.append(cancel);
  }
  return fragment;
}

function renderRecentJobs() {
  elements.recentJobs.replaceChildren();
  if (!state.jobs.length) {
    elements.recentJobs.append(createEmptyNote("Your latest jobs will appear here."));
    return;
  }
  state.jobs.slice(0, 5).forEach((job) => {
    const row = document.createElement("div");
    row.className = "recent-job-row";
    const copy = document.createElement("span");
    copy.className = "recent-job-copy";
    const name = document.createElement("strong");
    name.textContent = humanize(job.preview.command);
    const command = document.createElement("small");
    command.textContent = job.preview.rendered;
    copy.append(name, command);
    const status = document.createElement("span");
    status.className = "mini-status";
    status.textContent = job.status.replaceAll("_", " ");
    row.append(copy, status);
    elements.recentJobs.append(row);
  });
}

function formatDate(value) {
  if (!value) return "Pending";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unknown time";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

async function cancelJob(jobId) {
  const job = state.jobs.find((item) => item.job_id === jobId);
  if (!job || TERMINAL_JOB_STATES.has(job.status)) return;
  try {
    const updated = await postAction(`${API}/jobs/${encodeURIComponent(jobId)}/cancel`);
    state.jobs = state.jobs.map((item) => (item.job_id === jobId ? updated : item));
    renderJobs();
    renderRecentJobs();
    showToast(`${humanize(job.preview.command)} is stopping.`);
    scheduleJobPoll(250);
  } catch (error) {
    showToast(normalizedError(error, "Could not cancel the job."), true);
  }
}

async function copyJobCommand(jobId) {
  const job = state.jobs.find((item) => item.job_id === jobId);
  if (!job) return;
  try {
    await navigator.clipboard.writeText(job.preview.rendered);
    showToast("Job command copied to the clipboard.");
  } catch (error) {
    showToast(normalizedError(error, "Could not copy the job command."), true);
  }
}

function editJobSettings(jobId) {
  const job = state.jobs.find((item) => item.job_id === jobId);
  if (!job?.operation) return;
  selectCommand(job.operation.command);
  state.commandDrafts.set(job.operation.command, {...job.operation.values});
  persistCommandDrafts();
  renderCommandForm(state.selectedCommand);
  elements.shellKind.value = job.operation.shell || "powershell";
  schedulePreview();
}

function findCommandField(name) {
  return state.selectedCommand?.fields.find((field) => field.name === name) || null;
}

async function openPathPicker(fieldName) {
  const field = findCommandField(fieldName);
  if (!field) return;
  state.pathField = field;
  elements.pathDialogTitle.textContent = `Choose ${field.label}`;
  elements.pathMessage.textContent = "";
  if (!elements.pathDialog.open) elements.pathDialog.showModal();
  await loadPathListing(state.lastDirectory);
}

async function loadPathListing(relativePath) {
  const sequence = ++state.pathSequence;
  elements.pathList.replaceChildren(createEmptyNote("Reading workspace folder"));
  elements.pathActions.replaceChildren();
  elements.pathMessage.textContent = "";
  try {
    const listing = await apiRequest(`${API}/files?path=${encodeURIComponent(relativePath || ".")}`);
    if (sequence !== state.pathSequence) return;
    state.pathListing = listing;
    state.lastDirectory = listing.path;
    renderPathListing(listing);
  } catch (error) {
    if (sequence !== state.pathSequence) return;
    elements.pathList.replaceChildren();
    elements.pathMessage.textContent = normalizedError(error, "Could not read this workspace folder.");
    elements.pathMessage.className = "inline-message error";
  }
}

function renderPathListing(listing) {
  elements.pathCurrent.textContent = listing.path;
  elements.pathCurrent.title = listing.path;
  elements.pathActions.replaceChildren();
  elements.pathList.replaceChildren();
  elements.pathMessage.className = "inline-message";
  if (listing.parent !== null) {
    const parent = document.createElement("button");
    parent.type = "button";
    parent.className = "secondary-button";
    parent.dataset.openDirectory = listing.parent;
    parent.textContent = "Parent folder";
    elements.pathActions.append(parent);
  }
  if (state.pathField?.directory_okay) {
    const chooseFolder = document.createElement("button");
    chooseFolder.type = "button";
    chooseFolder.className = "primary-button";
    chooseFolder.dataset.choosePath = listing.path;
    chooseFolder.textContent = "Use this folder";
    elements.pathActions.append(chooseFolder);
  }
  if (!listing.entries.length) {
    elements.pathList.append(createEmptyNote("This folder is empty."));
  }
  listing.entries.forEach((entry) => {
    const row = document.createElement("li");
    row.className = "path-entry";
    const kind = document.createElement("span");
    kind.className = "entry-kind";
    kind.textContent = entry.kind === "directory" ? "DIR" : "FILE";
    const copy = document.createElement("span");
    copy.className = "path-entry-copy";
    const name = document.createElement("strong");
    name.textContent = entry.name;
    name.dir = "auto";
    const detail = document.createElement("small");
    const accepted = matchesFieldSuffix(entry, state.pathField);
    detail.textContent =
      entry.kind === "directory"
        ? "Folder"
        : accepted
          ? formatBytes(entry.size_bytes)
          : `Not accepted, use ${state.pathField.suffixes.join(", ")}`;
    copy.append(name, detail);
    const action = document.createElement("button");
    action.type = "button";
    action.className = "secondary-button";
    if (entry.kind === "directory") {
      action.dataset.openDirectory = entry.path;
      action.textContent = "Open";
    } else {
      action.dataset.choosePath = entry.path;
      action.textContent = "Choose";
      action.disabled = !state.pathField?.file_okay || !accepted;
    }
    row.append(kind, copy, action);
    elements.pathList.append(row);
  });
  if (listing.truncated) {
    elements.pathMessage.textContent = "This folder has more entries than Studio can show at once.";
  } else {
    elements.pathMessage.textContent = `${listing.entries.length} item${listing.entries.length === 1 ? "" : "s"}`;
  }
}

function matchesFieldSuffix(entry, field) {
  if (entry.kind !== "file" || !field?.suffixes?.length) return true;
  return field.suffixes.includes(String(entry.suffix || "").toLowerCase());
}

function choosePath(path) {
  if (!state.pathField) return;
  const input = document.querySelector(`#field-${CSS.escape(state.pathField.name)}`);
  if (!input) return;
  if (state.pathField.multiple) {
    const existing = input.value.trim();
    input.value = existing ? `${existing}\n${path}` : path;
  } else {
    input.value = path;
  }
  input.dispatchEvent(new Event("input", { bubbles: true }));
  elements.pathDialog.close();
  input.focus();
}

function suggestOutputPath(fieldName) {
  const field = findCommandField(fieldName);
  const input = document.querySelector(`#field-${CSS.escape(fieldName)}`);
  if (!field?.suffixes?.length || !input) return;
  const sourceNames = ["media", "subtitle", "candidate", "reference"];
  const source = sourceNames
    .map((name) => document.querySelector(`#field-${CSS.escape(name)}`)?.value.trim())
    .find(Boolean);
  if (!source) {
    showToast("Choose an input file before asking for an output name.", true);
    return;
  }
  const normalized = source.replaceAll("\\", "/");
  const separator = normalized.lastIndexOf("/");
  const directory = separator >= 0 ? normalized.slice(0, separator + 1) : "";
  const filename = normalized.slice(separator + 1);
  const stem = filename.includes(".") ? filename.slice(0, filename.lastIndexOf(".")) : filename;
  const target = document.querySelector("#field-target_language")?.value.trim();
  const labels = {manifest_output: "lingomux", transcription_output: "transcript"};
  const label = labels[fieldName] || target || (fieldName === "output" ? "output" : "subtitle");
  input.value = `${directory}${stem}.${label}${field.suffixes[0]}`;
  input.dispatchEvent(new Event("input", {bubbles: true}));
  input.focus();
}

function formatBytes(value) {
  if (!Number.isFinite(value)) return "File";
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = value;
  let unit = -1;
  do {
    size /= 1024;
    unit += 1;
  } while (size >= 1024 && unit < units.length - 1);
  return `${size.toFixed(size >= 10 ? 0 : 1)} ${units[unit]}`;
}

function showToast(message, isError = false) {
  const toast = document.createElement("div");
  toast.className = `toast${isError ? " error" : ""}`;
  toast.textContent = message;
  elements.toastRegion.replaceChildren(toast);
  window.setTimeout(() => {
    if (toast.isConnected) toast.remove();
  }, 4200);
}

async function refreshAllData() {
  try {
    if (!state.csrfToken) await establishSession();
    state.mediaInspections.clear();
    state.mediaInspectionSequence += 1;
    await loadStudioData();
    elements.sessionError.hidden = true;
    const requestedView = window.location.hash.slice(1);
    showView(["home", "tools", "jobs"].includes(requestedView) ? requestedView : "home", false);
    showToast("Studio data refreshed.");
  } catch (error) {
    showToast(normalizedError(error, "Could not refresh Studio."), true);
  }
}

function toggleDirection() {
  const rtl = document.documentElement.dir !== "rtl";
  document.documentElement.dir = rtl ? "rtl" : "ltr";
  window.localStorage.setItem("lingomux-direction", document.documentElement.dir);
  updateDirectionToggle();
}

function restoreDirection() {
  const saved = window.localStorage.getItem("lingomux-direction");
  document.documentElement.dir = ["ltr", "rtl"].includes(saved) ? saved : "ltr";
  updateDirectionToggle();
}

function updateDirectionToggle() {
  const rtl = document.documentElement.dir === "rtl";
  const nextDirection = rtl ? "LTR" : "RTL";
  elements.directionToggle.textContent = nextDirection;
  elements.directionToggle.setAttribute("aria-label", `Use ${nextDirection} layout`);
}

function bindEvents() {
  document.addEventListener("click", (event) => {
    const viewButton = event.target.closest("[data-view]");
    if (viewButton) {
      showView(viewButton.dataset.view);
      return;
    }
    const quickCommand = event.target.closest("[data-select-command]");
    if (quickCommand) {
      selectCommand(quickCommand.dataset.selectCommand);
      return;
    }
    const tool = event.target.closest(".tool-item[data-command]");
    if (tool) {
      selectCommand(tool.dataset.command);
      return;
    }
    const browse = event.target.closest("[data-browse-field]");
    if (browse) {
      openPathPicker(browse.dataset.browseField);
      return;
    }
    const suggest = event.target.closest("[data-suggest-path]");
    if (suggest) {
      suggestOutputPath(suggest.dataset.suggestPath);
      return;
    }
    const directory = event.target.closest("[data-open-directory]");
    if (directory) {
      loadPathListing(directory.dataset.openDirectory);
      return;
    }
    const path = event.target.closest("[data-choose-path]");
    if (path) {
      choosePath(path.dataset.choosePath);
      return;
    }
    const cancel = event.target.closest("[data-cancel-job]");
    if (cancel) {
      cancelJob(cancel.dataset.cancelJob);
      return;
    }
    const copy = event.target.closest("[data-copy-job]");
    if (copy) {
      copyJobCommand(copy.dataset.copyJob);
      return;
    }
    const edit = event.target.closest("[data-edit-job]");
    if (edit) editJobSettings(edit.dataset.editJob);
  });

  elements.toolSearch.addEventListener("input", renderToolList);
  elements.commandForm.addEventListener("input", (event) => {
    validateLanguagePair();
    if (event.target?.id === "field-media") scheduleMediaInspection();
    scheduleDraftSave();
    schedulePreview();
  });
  elements.commandForm.addEventListener("change", () => {
    validateLanguagePair();
    scheduleDraftSave();
    schedulePreview();
  });
  elements.shellKind.addEventListener("change", schedulePreview);
  elements.copyCommand.addEventListener("click", copyPreview);
  elements.commandForm.addEventListener("submit", (event) => {
    event.preventDefault();
    submitSelectedCommand();
  });
  document.querySelector("#refresh-button").addEventListener("click", refreshAllData);
  document.querySelector("#refresh-jobs").addEventListener("click", () => refreshJobs(true));
  elements.jobStatusFilter.addEventListener("change", renderJobs);
  document.querySelector("#close-path-dialog").addEventListener("click", () => elements.pathDialog.close());
  document.querySelector("#close-risk-dialog").addEventListener("click", closeRiskDialog);
  document.querySelector("#cancel-risk-command").addEventListener("click", closeRiskDialog);
  document.querySelector("#confirm-risk-command").addEventListener("click", confirmRiskCommand);
  elements.directionToggle.addEventListener("click", toggleDirection);
  elements.pathDialog.addEventListener("click", (event) => {
    if (event.target === elements.pathDialog) elements.pathDialog.close();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) window.clearTimeout(state.jobsTimer);
    else scheduleJobPoll(100);
  });
  window.addEventListener("hashchange", () => {
    const requested = window.location.hash.slice(1);
    if (["home", "tools", "jobs"].includes(requested)) showView(requested, false);
  });
  window.addEventListener("beforeunload", saveCurrentDraft);
}

async function startStudio() {
  restoreDirection();
  bindEvents();
  try {
    await establishSession();
    await loadStudioData();
    const requestedView = window.location.hash.slice(1);
    showView(["home", "tools", "jobs"].includes(requestedView) ? requestedView : "home", false);
    scheduleJobPoll(state.jobs.some((job) => ACTIVE_JOB_STATES.has(job.status)) ? 500 : 4000);
  } catch (error) {
    elements.connectionDot.className = "status-dot error";
    elements.connectionLabel.textContent = "Session unavailable";
    elements.sessionError.hidden = false;
    elements.sessionErrorMessage.textContent = normalizedError(error, "Studio could not start.");
    document.querySelectorAll("[data-view-panel]").forEach((panel) => {
      panel.hidden = true;
    });
  }
}

startStudio();
