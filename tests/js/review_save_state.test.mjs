import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(
  new URL("../../src/lingomux/review/static/save-state.js", import.meta.url),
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
