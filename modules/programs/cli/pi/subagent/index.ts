import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import subagent from "./bundled/index.ts";
import { interactiveOnly } from "./gate.ts";

export default function (pi: ExtensionAPI) {
  interactiveOnly(pi, subagent);
}
