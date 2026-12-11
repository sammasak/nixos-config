import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const SERIAL_MODELS = new Set(["homelab/local"]);

export const PARALLEL_BLOCKED =
  "Parallel subagents are off on homelab/local: Paddock serves one request at a time, so they would only queue and " +
  "re-prefill each other's context. Run them one at a time (agent and task), or as a chain.";

export function interactiveOnly(pi: ExtensionAPI, register: (pi: ExtensionAPI) => void, tool = "subagent"): void {
  const sequential = new Proxy(pi, {
    get(target, key) {
      if (key === "registerTool") {
        return (def: { name: string }) =>
          target.registerTool((def.name === tool ? { ...def, executionMode: "sequential" } : def) as never);
      }
      const value = Reflect.get(target, key);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  register(sequential);
  pi.on("session_start", async (_event, ctx) => {
    if (ctx.mode !== "tui") pi.setActiveTools(pi.getActiveTools().filter((t) => t !== tool));
  });
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== tool) return;
    const input = event.input as Record<string, unknown>;
    input.agentScope = "user";
    input.confirmProjectAgents = true;
    const model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : "";
    if (SERIAL_MODELS.has(model) && Array.isArray(input.tasks) && input.tasks.length > 0) {
      return { block: true, reason: PARALLEL_BLOCKED };
    }
  });
}
