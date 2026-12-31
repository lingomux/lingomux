"use strict";

(function exposeReviewSaveState(global) {
  function create() {
    return {generation: 0, savedGeneration: 0};
  }

  function reset(tracker) {
    tracker.generation = 0;
    tracker.savedGeneration = 0;
  }

  function markDirty(tracker) {
    tracker.generation += 1;
  }

  function beginSave(tracker) {
    return tracker.generation;
  }

  function finishSave(tracker, generation) {
    tracker.savedGeneration = Math.max(tracker.savedGeneration, generation);
  }

  function isDirty(tracker) {
    return tracker.generation !== tracker.savedGeneration;
  }

  global.LingoMuxReviewSaveState = Object.freeze({
    beginSave,
    create,
    finishSave,
    isDirty,
    markDirty,
    reset,
  });
})(window);
