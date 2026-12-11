import fs from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", async () => {
    const tools = { all: pi.getAllTools().map((t) => t.name), active: pi.getActiveTools() };
    fs.writeFileSync(process.env.PI_PROBE_OUT ?? "probe.json", JSON.stringify(tools));
    process.exit(0);
  });
}
