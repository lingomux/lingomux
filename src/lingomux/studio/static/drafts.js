"use strict";

(function exposeDraftStorage(global) {
  const VERSION = 1;
  const MAX_COMMANDS = 100;
  const MAX_FIELDS = 200;
  const MAX_VALUE_LENGTH = 32_768;
  const MAX_PAYLOAD_LENGTH = 1_000_000;
  const SENSITIVE_FIELD_NAME =
    /(^|_)(api_?key|access_?key|private_?key|authorization|cookie|credential|csrf|password|secret|session|token)($|_)/i;
  const URL_FIELD_NAME = /(^|_)(endpoint|url)$/i;

  function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function workspaceFingerprint(workspace) {
    let first = 2166136261;
    let second = 3335557771;
    for (let index = 0; index < workspace.length; index += 1) {
      const code = workspace.charCodeAt(index);
      first ^= code;
      first = Math.imul(first, 16777619);
      second ^= code + index;
      second = Math.imul(second, 2246822519);
    }
    const part = (value) => (value >>> 0).toString(16).padStart(8, "0");
    return `${part(first)}${part(second)}`;
  }

  function isSafeUrlValue(fieldName, value) {
    if (!URL_FIELD_NAME.test(fieldName) || value === "") return true;
    let parsed;
    try {
      parsed = new URL(value);
    } catch {
      return false;
    }
    return !(parsed.username || parsed.password || parsed.search || parsed.hash);
  }

  function normalizedValue(value) {
    if (typeof value === "boolean") return value;
    if (typeof value === "number") return Number.isFinite(value) ? value : undefined;
    if (typeof value === "string") {
      return value.length <= MAX_VALUE_LENGTH ? value : undefined;
    }
    if (
      Array.isArray(value) &&
      value.length <= MAX_FIELDS &&
      value.every((item) => typeof item === "string" && item.length <= MAX_VALUE_LENGTH)
    ) {
      return [...value];
    }
    return undefined;
  }

  function matchesDefault(field, value) {
    const fallback = field.default;
    if (fallback === null && value === "") return true;
    if (typeof fallback === "number" && typeof value === "string") {
      return value.trim() !== "" && Number(value) === fallback;
    }
    if (Array.isArray(fallback) && fallback.length === 0 && value === "") return true;
    return JSON.stringify(value) === JSON.stringify(fallback);
  }

  function sanitizedDrafts(commands, drafts) {
    const clean = Object.create(null);
    if (!Array.isArray(commands) || !isRecord(drafts)) return clean;
    commands.slice(0, MAX_COMMANDS).forEach((command) => {
      if (!isRecord(command) || typeof command.name !== "string") return;
      const source = drafts[command.name];
      if (!isRecord(source) || !Array.isArray(command.fields)) return;
      const draft = Object.create(null);
      command.fields.slice(0, MAX_FIELDS).forEach((field) => {
        if (!isRecord(field) || typeof field.name !== "string") return;
        if (SENSITIVE_FIELD_NAME.test(field.name) || !Object.hasOwn(source, field.name)) return;
        const value = normalizedValue(source[field.name]);
        if (value === undefined || matchesDefault(field, value)) return;
        if (typeof value === "string" && !isSafeUrlValue(field.name, value)) return;
        draft[field.name] = value;
      });
      if (Object.keys(draft).length) clean[command.name] = draft;
    });
    return clean;
  }

  function encode(workspace, commands, drafts) {
    if (typeof workspace !== "string" || !workspace) return null;
    const payload = {
      version: VERSION,
      workspace: workspaceFingerprint(workspace),
      drafts: sanitizedDrafts(commands, drafts),
    };
    const serialized = JSON.stringify(payload);
    return serialized.length <= MAX_PAYLOAD_LENGTH ? serialized : null;
  }

  function decode(serialized, workspace, commands) {
    if (typeof serialized !== "string" || typeof workspace !== "string" || !workspace) return {};
    try {
      const payload = JSON.parse(serialized);
      if (
        !isRecord(payload) ||
        payload.version !== VERSION ||
        payload.workspace !== workspaceFingerprint(workspace)
      ) {
        return {};
      }
      return sanitizedDrafts(commands, payload.drafts);
    } catch {
      return {};
    }
  }

  global.LingoMuxDraftStorage = Object.freeze({decode, encode});
})(window);
