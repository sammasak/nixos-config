import { test } from "node:test";
import assert from "node:assert/strict";
import { interactiveOnly } from "./gate.ts";

const loop = await import(process.env.PI_AGENT_LOOP ?? "");

function registered(): Record<string, unknown> {
  const tools: Record<string, unknown>[] = [];
  const pi = { on: () => {}, registerTool: (t: Record<string, unknown>) => tools.push(t) };
  interactiveOnly(pi as never, (p) => {
    p.registerTool({ name: "subagent", parameters: { type: "object" } } as never);
    p.registerTool({ name: "other", parameters: { type: "object" } } as never);
  });
  assert.equal(tools[1].executionMode, undefined);
  return tools[0];
}

async function peak(executionMode: unknown): Promise<number> {
  let running = 0;
  let max = 0;
  const tool = {
    name: "subagent",
    label: "subagent",
    description: "",
    parameters: { type: "object", properties: {} },
    executionMode,
    execute: async () => {
      running += 1;
      max = Math.max(max, running);
      await new Promise((r) => setTimeout(r, 30));
      running -= 1;
      return { content: [{ type: "text", text: "ok" }], details: undefined };
    },
  };
  const model = { provider: "homelab", id: "local", api: "openai-completions" };
  const base = { role: "assistant", api: model.api, provider: model.provider, model: model.id, timestamp: 0,
    usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } } };
  const replies = [
    { ...base, stopReason: "toolUse", content: [
      { type: "toolCall", id: "a", name: "subagent", arguments: {} },
      { type: "toolCall", id: "b", name: "subagent", arguments: {} },
    ] },
    { ...base, stopReason: "stop", content: [{ type: "text", text: "done" }] },
  ];
  const streamFn = () => {
    const reply = replies.shift();
    return { async *[Symbol.asyncIterator]() {}, result: async () => reply };
  };
  await loop.runAgentLoop(
    [{ role: "user", content: "go", timestamp: 0 }],
    { systemPrompt: "", messages: [], tools: [tool] },
    { model, convertToLlm: (m: unknown) => m },
    async () => {},
    undefined,
    streamFn,
  );
  return max;
}

test("two subagent calls in one message run one at a time once registered through the gate", async () => {
  assert.equal(await peak(undefined), 2, "Pi's default runs a message's tool calls at once");
  assert.equal(await peak(registered().executionMode), 1);
});
