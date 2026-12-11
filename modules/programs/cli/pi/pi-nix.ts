import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const self = process.env.PI_NIX_SELF ?? "pi-nix";
const GATE_MS = 60 * 60 * 1000;

function messageText(ctx: ExtensionContext, role: "user" | "assistant", needle = ""): string {
	const entries = ctx.sessionManager.getEntries();
	const order = role === "user" ? entries : [...entries].reverse();
	for (const entry of order) {
		if (entry.type !== "message" || entry.message.role !== role) continue;
		const content = entry.message.content;
		const text =
			typeof content === "string"
				? content
				: content
						.filter((c): c is { type: "text"; text: string } => c.type === "text")
						.map((c) => c.text)
						.join("\n");
		if (text.includes(needle)) return text;
	}
	return "";
}

function firstRequest(ctx: ExtensionContext): string {
	return messageText(ctx, "user");
}

function verifyOf(text: string): string {
	const at = text.lastIndexOf("VERIFY:");
	return at < 0 ? "" : text.slice(at).split("\n")[0];
}

export default function piNix(pi: ExtensionAPI) {
	const call = async (args: string[], ctx: ExtensionContext) => {
		const r = await pi.exec(self, args, { cwd: ctx.cwd, timeout: GATE_MS });
		return `${r.stdout}${r.stderr}`.trim() || `pi-nix exited ${r.code}`;
	};

	pi.registerTool({
		name: "nix_find",
		label: "nix-find",
		description:
			"Search one host's NixOS options (kind options: regex over names and descriptions; kind option: one exact name) or the pinned nixpkgs packages (kind packages: regex). Read-only.",
		parameters: Type.Object({
			host: Type.String({ description: "flake host attribute, for example lenovo or acer-swift" }),
			kind: Type.Union([Type.Literal("options"), Type.Literal("option"), Type.Literal("packages")]),
			query: Type.String({ description: "a regex, or an exact option name for kind option" }),
		}),
		async execute(_id, params, _signal, _update, ctx) {
			const text = await call(["find", params.host, params.kind, params.query], ctx);
			return { content: [{ type: "text", text }], details: undefined };
		},
	});

	pi.registerTool({
		name: "nix_gate",
		label: "pi-nix gate",
		description:
			"Run the deterministic gate on acer over this worktree's change for one host, with your VERIFY clauses. Takes several minutes. Never opens a PR.",
		parameters: Type.Object({
			host: Type.String({ description: "flake host attribute" }),
			verify: Type.String({ description: "VERIFY clauses separated by ;" }),
		}),
		async execute(_id, params, _signal, _update, ctx) {
			const text = await call(["gate", params.host, `--verify=${params.verify}`, `--request=${firstRequest(ctx)}`], ctx);
			return { content: [{ type: "text", text }], details: undefined };
		},
	});

	const command = (name: "gate" | "pr", description: string) =>
		pi.registerCommand(name, {
			description,
			handler: async (args, ctx) => {
				const [host, ...rest] = args.trim().split(/\s+/);
				if (!host) {
					ctx.ui.notify(`usage: /${name} <host> [VERIFY: ...]`, "warning");
					return;
				}
				const verify = rest.length ? rest.join(" ") : verifyOf(messageText(ctx, "assistant", "VERIFY:"));
				ctx.ui.notify(`pi-nix ${name} ${host}: running on acer, this takes several minutes`, "info");
				const text = await call([name, host, `--verify=${verify}`, `--request=${firstRequest(ctx)}`], ctx);
				await pi.sendMessage({ customType: `pi-nix-${name}`, content: `/${name} ${host}\n${text}`, display: true });
			},
		});
	command("gate", "Gate this worktree's change for a host on acer: /gate <host> [VERIFY: ...]");
	command("pr", "Gate, then open the pull request (never merged): /pr <host> [VERIFY: ...]");
}
