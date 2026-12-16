"""sam.claude.telemetry on lenovo (nativeOtel): Claude exports to the local relay, which adds the token, with session and
repository attributes, no content, and the HARNESS_ copies its emit-work-ref.sh hook reads; the hook runs on Stop after
check-git-state.sh and on SessionStart only while the skills pin carries it. Off, none of it. Its argument is the JSON
flake-modules/claude-hooks-check.nix writes: lenovo's settings from the pin and from a copy without the hooks."""
import json
import pathlib
import sys

from gate_probe import check, finish

HOOK = "emit-work-ref.sh"
SKILL_HOOK = "emit-skill-use.sh"
RELAY = "http://127.0.0.1:4319"


def commands(s):
    return [h["command"] for entries in s["hooks"].values() for e in entries for h in e["hooks"]]


def env_checks(P):
    on, off = P["on"]["env"], P["off"]["env"]
    check(on.get("OTEL_EXPORTER_OTLP_ENDPOINT") == RELAY and on.get("OTEL_EXPORTER_OTLP_PROTOCOL") == "http/protobuf"
          and on.get("OTEL_METRICS_EXPORTER") == on.get("OTEL_LOGS_EXPORTER") == "otlp" and "OTEL_EXPORTER_OTLP_HEADERS" not in on,
          f"on: metrics and logs go to the loopback relay over http/protobuf, with no header of Claude's own ({on.get('OTEL_EXPORTER_OTLP_ENDPOINT')})")
    check(on.get("OTEL_METRICS_INCLUDE_SESSION_ID") == "true" and on.get("OTEL_METRICS_INCLUDE_REPOSITORY") == "true",
          "on: events carry session.id, events and metrics the repository")
    check(all(on.get(k) == "0" for k in ("OTEL_LOG_USER_PROMPTS", "OTEL_LOG_TOOL_CONTENT", "OTEL_LOG_TOOL_DETAILS", "OTEL_LOG_RAW_API_BODIES")),
          "on: every content flag is 0")
    check(on.get("HARNESS_OTLP_ENDPOINT") == RELAY and on.get("HARNESS_RESOURCE_ATTRIBUTES") == on.get("OTEL_RESOURCE_ATTRIBUTES") == "host.name=lenovo-21cb001pmx",
          f"on: HARNESS_OTLP_ENDPOINT is the relay and HARNESS_RESOURCE_ATTRIBUTES equals OTEL_RESOURCE_ATTRIBUTES ({on.get('HARNESS_RESOURCE_ATTRIBUTES')})")
    left = sorted(k for k in off if k.startswith(("OTEL_", "HARNESS_")) or k == "CLAUDE_CODE_ENABLE_TELEMETRY")
    check(not left and off.get("DISABLE_TELEMETRY") == "1", f"off: no telemetry or HARNESS_ variable ({left})")


def with_hook(P, src):
    on, off = P["on"], P["off"]
    stop = [[h["command"] for h in e["hooks"]] for e in on["hooks"]["Stop"]]
    check(len(stop) == 1 and len(stop[0]) == 2 and stop[0][0].endswith("/hooks/check-git-state.sh") and stop[0][1].endswith(f"{src}/hooks/{HOOK}"),
          f"on: Stop runs check-git-state.sh, then {HOOK} ({stop})")
    starts = [e for e in on["hooks"]["SessionStart"] if any(h["command"].endswith(HOOK) for h in e["hooks"])]
    hook = starts[0]["hooks"][0] if len(starts) == 1 and len(starts[0]["hooks"]) == 1 else {}
    path = hook.get("command", "").split(" ", 1)[0]
    check(hook.get("timeout") == 5 and all(f"-{t}-" in path for t in ("jq", "coreutils", "curl", "git")),
          f"on: one SessionStart entry runs {HOOK} with jq, coreutils, curl and git on PATH, timeout 5 ({starts})")
    rest = lambda s: {k: [e for e in v if not any(h["command"].endswith(HOOK) for h in e["hooks"])] for k, v in s["hooks"].items()}
    check(rest(on).get("SessionStart", []) == off["hooks"].get("SessionStart", []), "on: the other SessionStart entries are unchanged")
    check(not any(c.endswith((HOOK, SKILL_HOOK)) for c in commands(off)), f"off: no {HOOK} or {SKILL_HOOK} even with the pin carrying them")
    skill = {k: [e for e in on["hooks"].get(k, []) if any(h["command"].endswith(SKILL_HOOK) for h in e["hooks"])] for k in on["hooks"]}
    where = {k: [(e.get("matcher"), len(e["hooks"]), e["hooks"][0].get("timeout")) for e in v] for k, v in skill.items() if v}
    path = next((e["hooks"][0]["command"].split(" ", 1)[0] for v in skill.values() for e in v), "")
    check(where == {"PreToolUse": [("Skill", 1, 5)], "UserPromptSubmit": [(None, 1, 5)]} and all(f"-{t}-" in path for t in ("jq", "coreutils", "curl")),
          f"on: {SKILL_HOOK} runs alone on PreToolUse(Skill) and UserPromptSubmit with jq, coreutils and curl on PATH, timeout 5 ({where})")


def without_hook(P):
    check(not any(c.endswith((HOOK, SKILL_HOOK)) for c in commands(P["on"])) and P["on"]["hooks"] == P["off"]["hooks"],
          f"on with a pin lacking {HOOK} and {SKILL_HOOK}: the hooks are the off ones")


def main():
    with open(sys.argv[1]) as f:
        P = json.load(f)
    skills = P["skills"]
    has = all(pathlib.Path(skills, "hooks", h).exists() for h in (HOOK, SKILL_HOOK))
    check(has, f"the pinned skills {skills} carries {HOOK} and {SKILL_HOOK}")
    env_checks(P)
    if has:
        with_hook(P, skills)
    without_hook(P["lacking"])
    finish()


if __name__ == "__main__":
    main()
