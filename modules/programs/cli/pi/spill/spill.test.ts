import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { excerpt, MIN_CHARS, spills } from "./core.ts";
import spill from "./index.ts";

const big = Array.from({ length: 500 }, (_, i) => `line ${i} ${"x".repeat(30)}`).join("\n");

test("only homelab/local spills, and only over the threshold", () => {
  assert.equal(spills("homelab/local", "a".repeat(MIN_CHARS + 1)), true);
  assert.equal(spills("homelab/local", "a".repeat(MIN_CHARS)), false);
  assert.equal(spills("homelab/auto", "a".repeat(MIN_CHARS + 1)), false);
  assert.equal(spills(undefined, "a".repeat(MIN_CHARS + 1)), false);
});

test("the excerpt names the file, keeps head and tail, counts the omitted lines", () => {
  const out = excerpt(big, "/tmp/x.log");
  assert.match(out, /^\[shunt\] the tool output was \d+ chars, 500 lines, saved in full to \/tmp\/x\.log\./);
  assert.match(out, /Do not re-run the command just to see more\./);
  assert.match(out, /\nline 0 /);
  assert.match(out, /\nline 499 /);
  assert.match(out, /\[\.\.\. \d+ lines omitted \.\.\.\]/);
  assert.ok(out.length < 4500, `excerpt is ${out.length} chars`);
});

test("a long line is cut", () => {
  const out = excerpt(`${"y".repeat(1000)}\n${"z".repeat(MIN_CHARS)}`, "/tmp/y.log");
  assert.match(out, /y{240}…\[cut\]/);
});

function run(model: string, text: string, isError = false) {
  let handler: ((e: unknown, c: unknown) => Promise<unknown>) | undefined;
  spill({ on: (_: string, h: typeof handler) => (handler = h) } as never);
  const ctx = { model: { provider: model.split("/")[0], id: model.split("/")[1] }, sessionManager: { getSessionId: () => "s1" } };
  const event = { toolCallId: "call/1", isError, content: [{ type: "text", text }] };
  return handler!(event, ctx) as Promise<{ content: { text: string }[] } | undefined>;
}

test("the extension saves the full output and returns the excerpt", async () => {
  const cache = fs.mkdtempSync(path.join(os.tmpdir(), "pi-spill-test-"));
  process.env.XDG_CACHE_HOME = cache;
  const r = await run("homelab/local", big);
  const file = path.join(cache, "pi-spill", "s1", "call_1.log");
  assert.equal(fs.readFileSync(file, "utf8"), big);
  assert.ok(r!.content[0].text.includes(file));
  assert.equal(await run("homelab/auto", big), undefined);
  assert.equal(await run("homelab/local", big, true), undefined);
  assert.equal(await run("homelab/local", "short"), undefined);
});
