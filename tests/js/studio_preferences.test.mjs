import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(
  new URL("../../src/lingomux/studio/static/preferences.js", import.meta.url),
  "utf8",
);

function preferences() {
  const window = {};
  vm.runInNewContext(source, {window});
  return window.LingoMuxPreferences;
}

test("direction preference round trips", () => {
  let saved = null;
  const browser = {
    localStorage: {
      getItem: () => saved,
      setItem: (_key, value) => {
        saved = value;
      },
    },
  };
  const store = preferences();

  assert.equal(store.readDirection(browser), "ltr");
  assert.equal(store.writeDirection(browser, "rtl"), true);
  assert.equal(store.readDirection(browser), "rtl");
});

test("blocked storage falls back without stopping startup", () => {
  const browser = {};
  Object.defineProperty(browser, "localStorage", {
    get() {
      throw new Error("storage blocked");
    },
  });
  const store = preferences();

  assert.equal(store.readDirection(browser), "ltr");
  assert.equal(store.writeDirection(browser, "rtl"), false);
});

test("storage method failures are contained", () => {
  const browser = {
    localStorage: {
      getItem() {
        throw new Error("read blocked");
      },
      setItem() {
        throw new Error("write blocked");
      },
    },
  };
  const store = preferences();

  assert.equal(store.readDirection(browser), "ltr");
  assert.equal(store.writeDirection(browser, "rtl"), false);
  assert.equal(store.writeDirection(browser, "sideways"), false);
});
