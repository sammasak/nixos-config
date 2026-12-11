import { test } from "node:test";
import assert from "node:assert/strict";
import { interactiveOnly, PARALLEL_BLOCKED } from "./gate.ts";

type Handler = (e: unknown, c: unknown) => Promise<unknown>;

function load() {
  let active = ["read", "bash"];
  const handlers: Record<string, Handler> = {};
  const pi = {
    on: (event: string, h: Handler) => {
      handlers[event] = h;
    },
    getActiveTools: () => active,
    setActiveTools: (t: string[]) => {
      active = t;
    },
  };
  interactiveOnly(pi as never, () => {
    active = [...active, "subagent"];
  });
  return { handlers, active: () => active };
}

async function session(mode: string): Promise<string[]> {
  const s = load();
  await s.handlers.session_start({}, { mode });
  return s.active();
}

async function call(model: string, input: Record<string, unknown>, toolName = "subagent") {
  const s = load();
  const [provider, id] = model.split("/");
  const result = await s.handlers.tool_call({ toolName, input }, { model: { provider, id } });
  return { result, input };
}

test("the subagent tool stays in an interactive session", async () => {
  assert.deepEqual(await session("tui"), ["read", "bash", "subagent"]);
});

for (const mode of ["print", "json", "rpc"]) {
  test(`the subagent tool is off in ${mode} mode, so pi -p runs and the subagents themselves cannot spawn more`, async () => {
    assert.deepEqual(await session(mode), ["read", "bash"]);
  });
}

const tasks = [
  { agent: "scout", task: "a" },
  { agent: "scout", task: "b" },
];

test("parallel subagents are blocked on homelab/local", async () => {
  const { result } = await call("homelab/local", { tasks });
  assert.deepEqual(result, { block: true, reason: PARALLEL_BLOCKED });
});

test("single and chain calls pass on homelab/local", async () => {
  assert.equal((await call("homelab/local", { agent: "scout", task: "a" })).result, undefined);
  assert.equal((await call("homelab/local", { chain: tasks })).result, undefined);
});

test("parallel subagents pass on a cloud model", async () => {
  assert.equal((await call("homelab/auto", { tasks })).result, undefined);
});

test("project-local agents are never used and never skip the prompt", async () => {
  const { input } = await call("homelab/auto", { agent: "scout", task: "a", agentScope: "both", confirmProjectAgents: false });
  assert.equal(input.agentScope, "user");
  assert.equal(input.confirmProjectAgents, true);
});

test("other tools are left alone", async () => {
  const { result, input } = await call("homelab/local", { tasks, agentScope: "both" }, "bash");
  assert.equal(result, undefined);
  assert.equal(input.agentScope, "both");
});
