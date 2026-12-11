import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export function interactiveOnly(pi: ExtensionAPI, register: (pi: ExtensionAPI) => void, tool = "subagent"): void {
  register(pi);
  pi.on("session_start", async (_event, ctx) => {
    if (ctx.mode !== "tui") pi.setActiveTools(pi.getActiveTools().filter((t) => t !== tool));
  });
}
