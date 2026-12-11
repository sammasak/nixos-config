import { test } from "node:test";
import assert from "node:assert/strict";
import { interactiveOnly } from "./gate.ts";

async function session(mode: string): Promise<string[]> {
  let active = ["read", "bash"];
  let start: ((e: unknown, c: unknown) => Promise<void>) | undefined;
  const pi = {
    on: (event: string, h: typeof start) => {
      if (event === "session_start") start = h;
    },
    getActiveTools: () => active,
    setActiveTools: (t: string[]) => {
      active = t;
    },
  };
  interactiveOnly(pi as never, () => {
    active = [...active, "subagent"];
  });
  await start!({}, { mode });
  return active;
}

test("the subagent tool stays in an interactive session", async () => {
  assert.deepEqual(await session("tui"), ["read", "bash", "subagent"]);
});

for (const mode of ["print", "json", "rpc"]) {
  test(`the subagent tool is off in ${mode} mode, so pi -p runs and the subagents themselves cannot spawn more`, async () => {
    assert.deepEqual(await session(mode), ["read", "bash"]);
  });
}
