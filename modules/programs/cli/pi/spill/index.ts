import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { excerpt, spills } from "./core.ts";

const KEEP_MS = 2 * 24 * 3600 * 1000;
const safe = (id: string): string => id.replace(/[^A-Za-z0-9_.-]/g, "_");

function root(): string {
  const base = process.env.XDG_CACHE_HOME || path.join(os.homedir(), ".cache");
  return path.join(base, "pi-spill");
}

function prune(dir: string, keep: string): void {
  const now = Date.now();
  for (const name of fs.readdirSync(dir)) {
    const p = path.join(dir, name);
    if (name !== keep && now - fs.statSync(p).mtimeMs > KEEP_MS) fs.rmSync(p, { recursive: true, force: true });
  }
}

export default function (pi: ExtensionAPI) {
  pi.on("tool_result", async (event, ctx) => {
    if (event.isError || event.content.some((c) => c.type !== "text")) return;
    const text = event.content.map((c) => (c.type === "text" ? c.text : "")).join("");
    const model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : undefined;
    if (!spills(model, text)) return;
    try {
      const top = root();
      const session = safe(ctx.sessionManager.getSessionId());
      const dir = path.join(top, session);
      fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
      prune(top, session);
      const file = path.join(dir, `${safe(event.toolCallId)}.log`);
      fs.writeFileSync(file, text, { mode: 0o600, flag: "wx" });
      return { content: [{ type: "text", text: excerpt(text, file) }], structuredContent: undefined };
    } catch {
      return;
    }
  });
}
