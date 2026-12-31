import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(
  new URL("../../src/lingomux/studio/static/drafts.js", import.meta.url),
  "utf8",
);

function draftStorage() {
  const window = {};
  vm.runInNewContext(source, {URL, window});
  return window.LingoMuxDraftStorage;
}

const commands = [
  {
    name: "run",
    fields: [
      {name: "media", default: null},
      {name: "title", default: null},
      {name: "overwrite", default: false},
      {name: "service_url", default: "http://127.0.0.1:11434"},
      {name: "launch_token", default: null},
      {name: "api_key", default: null},
      {name: "password", default: null},
    ],
  },
];

test("drafts round trip within one workspace", () => {
  const storage = draftStorage();
  const encoded = storage.encode("C:\\Private\\Films", commands, {
    run: {
      media: "episode-05.mkv",
      title: "Token story",
      overwrite: true,
      service_url: "http://localhost:11434",
    },
  });
  const decoded = storage.decode(encoded, "C:\\Private\\Films", commands);

  assert.equal(decoded.run.media, "episode-05.mkv");
  assert.equal(decoded.run.title, "Token story");
  assert.equal(decoded.run.overwrite, true);
  assert.equal(decoded.run.service_url, "http://localhost:11434");
  assert.equal(encoded.includes("C:\\Private\\Films"), false);
});

test("drafts omit credentials and launch tokens", () => {
  const storage = draftStorage();
  const encoded = storage.encode("C:\\Videos", commands, {
    run: {
      media: "film.mkv",
      launch_token: "launch-value",
      api_key: "provider-value",
      password: "password-value",
      service_url: "http://user:password@localhost:11434",
    },
  });
  const decoded = storage.decode(encoded, "C:\\Videos", commands);

  assert.equal(decoded.run.media, "film.mkv");
  assert.equal(Object.hasOwn(decoded.run, "launch_token"), false);
  assert.equal(Object.hasOwn(decoded.run, "api_key"), false);
  assert.equal(Object.hasOwn(decoded.run, "password"), false);
  assert.equal(Object.hasOwn(decoded.run, "service_url"), false);
  for (const secret of ["launch-value", "provider-value", "password-value", "user:password"]) {
    assert.equal(encoded.includes(secret), false);
  }
});

test("drafts reject credential query strings", () => {
  const storage = draftStorage();
  const encoded = storage.encode("C:\\Videos", commands, {
    run: {media: "film.mkv", service_url: "http://localhost:11434?token=private"},
  });
  const decoded = storage.decode(encoded, "C:\\Videos", commands);

  assert.equal(decoded.run.media, "film.mkv");
  assert.equal(Object.hasOwn(decoded.run, "service_url"), false);
  assert.equal(encoded.includes("private"), false);
});

test("drafts ignore other workspaces and damaged data", () => {
  const storage = draftStorage();
  const encoded = storage.encode("C:\\Videos", commands, {run: {media: "film.mkv"}});

  assert.deepEqual(Object.keys(storage.decode(encoded, "D:\\Media", commands)), []);
  assert.deepEqual(Object.keys(storage.decode("not json", "C:\\Videos", commands)), []);
});
