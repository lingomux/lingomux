import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(
  new URL("../../src/lingomux/review/static/save-state.js", import.meta.url),
  "utf8",
);
const appSource = await readFile(
  new URL("../../src/lingomux/review/static/app.js", import.meta.url),
  "utf8",
);

function saveState() {
  const window = {};
  vm.runInNewContext(source, {window});
  return window.LingoMuxReviewSaveState;
}

test("edits made during a save remain dirty", () => {
  const trackerApi = saveState();
  const tracker = trackerApi.create();
  trackerApi.markDirty(tracker);
  const savingGeneration = trackerApi.beginSave(tracker);

  trackerApi.markDirty(tracker);
  trackerApi.finishSave(tracker, savingGeneration);

  assert.equal(trackerApi.isDirty(tracker), true);
});

test("saving the current generation marks it clean", () => {
  const trackerApi = saveState();
  const tracker = trackerApi.create();
  trackerApi.markDirty(tracker);
  const savingGeneration = trackerApi.beginSave(tracker);

  trackerApi.finishSave(tracker, savingGeneration);

  assert.equal(trackerApi.isDirty(tracker), false);
  trackerApi.markDirty(tracker);
  trackerApi.reset(tracker);
  assert.equal(trackerApi.isDirty(tracker), false);
});

class FakeElement {
  constructor() {
    this.disabled = false;
    this.hidden = false;
    this.listeners = new Map();
    this.textContent = "";
  }

  addEventListener(name, listener) {
    const listeners = this.listeners.get(name) || [];
    listeners.push(listener);
    this.listeners.set(name, listeners);
  }

  async dispatch(name) {
    await Promise.all((this.listeners.get(name) || []).map((listener) => listener({})));
  }
}

test("media errors keep cue timing available for an external player", async () => {
  const selectors = [
    "#video",
    "#media-fallback",
    "#copy-active-time",
    "#media-fallback-status",
    "#cue-list",
    "#cue-template",
    "#file-name",
    "#cue-count",
    "#issue-count",
    "#active-time",
    "#active-text",
    "#message",
    "#search",
    "#direction",
    "#save",
  ];
  const nodes = new Map(selectors.map((selector) => [selector, new FakeElement()]));
  nodes.get("#media-fallback").hidden = true;
  nodes.get("#copy-active-time").disabled = true;
  const copied = [];
  const context = vm.createContext({
    URLSearchParams,
    document: {querySelector: (selector) => nodes.get(selector)},
    fetch: () => new Promise(() => {}),
    navigator: {clipboard: {writeText: async (value) => copied.push(value)}},
    structuredClone,
    window: {
      LingoMuxReviewSaveState: saveState(),
      addEventListener: () => {},
      location: {search: "?token=test-token"},
    },
  });
  vm.runInContext(appSource, context);

  await nodes.get("#video").dispatch("error");

  assert.equal(nodes.get("#video").hidden, true);
  assert.equal(nodes.get("#media-fallback").hidden, false);

  vm.runInContext(
    `state.document = {cues: [{start_us: 1000000, end_us: 2000000, text: "First"}]};
     setActiveCue(0);
     const edited = {".cue-start": "00:17:42.250", ".cue-end": "00:17:44.250", ".cue-text": "Edited"};
     const card = {querySelector: (selector) => ({value: edited[selector]})};
     updateCue(0, card);`,
    context,
  );
  await nodes.get("#copy-active-time").dispatch("click");

  assert.deepEqual(copied, ["00:17:42.250"]);
  assert.equal(nodes.get("#media-fallback-status").textContent, "Cue time copied");

  vm.runInContext('edited[".cue-start"] = "?"; updateCue(0, card);', context);
  assert.equal(nodes.get("#copy-active-time").disabled, true);
  await nodes.get("#copy-active-time").dispatch("click");
  assert.equal(copied.length, 1);
});
