import assert from "node:assert/strict";
import test from "node:test";
import { createWorker } from "./worker.mjs";

const event = { scheduledTime: Date.UTC(2026, 11, 22, 21, 15) };
const env = {
  GITHUB_REPOSITORY: "example/AM-Daily-Private",
  GITHUB_REF: "main",
  GITHUB_DISPATCH_TOKEN: "test-token",
};

test("Cron dispatches only the dedicated automatic workflow", async () => {
  const calls = [];
  const worker = createWorker(async (...args) => {
    calls.push(args);
    return new Response(null, { status: 204 });
  });
  assert.equal(worker.fetch, undefined);
  await worker.scheduled(event, env);
  assert.equal(calls.length, 1);
  const [[url, opts]] = calls;
  assert.equal(url, "https://api.github.com/repos/example/AM-Daily-Private/actions/workflows/external_schedule.yml/dispatches");
  assert.equal(opts.method, "POST");
  assert.equal(opts.headers.Authorization, "Bearer test-token");
  assert.equal(opts.redirect, undefined);
  assert.deepEqual(JSON.parse(opts.body), { ref: "main" });
});

test("Incomplete or invalid settings stop before calling GitHub", async () => {
  const worker = createWorker(async () => assert.fail("Unexpected GitHub request"));
  await assert.rejects(worker.scheduled(event, { ...env, GITHUB_DISPATCH_TOKEN: " " }), /Set GITHUB_REPOSITORY/);
  await assert.rejects(worker.scheduled(event, { ...env, GITHUB_REPOSITORY: "../foo" }), /Invalid GitHub repository/);
  await assert.rejects(worker.scheduled(event, { ...env, GITHUB_REPOSITORY: "another.tld/a/b" }), /Set GITHUB_REPOSITORY/);
});

test("Rejected dispatch fails without logging the remote body or token", async () => {
  const worker = createWorker(async () => new Response("response containing private details", { status: 403 }));
  await assert.rejects(worker.scheduled(event, env), { message: "GitHub workflow dispatch failed (HTTP 403)." });
});
