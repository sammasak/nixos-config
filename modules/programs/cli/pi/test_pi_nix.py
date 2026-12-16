"""Tests of pi-nix's pure parts: host detection, VERIFY parsing and judging, scope, secrets, parity.
Run: python3 test_pi_nix.py"""

import contextlib
import importlib.util
import io
import json
import pathlib

spec = importlib.util.spec_from_file_location("pi_nix", pathlib.Path(__file__).with_name("pi-nix.py"))
pi_nix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_nix)

HOSTS = ["acer-swift", "asus-b460m", "black-pi", "lenovo", "msi-ms7758", "naked-pi"]
DIR = "lenovo-21CB001PMX"
counts = {"pass": 0}


def check(cond: bool, name: str) -> None:
    assert cond, name
    counts["pass"] += 1


def raises(fn, name: str) -> None:
    try:
        fn()
    except (pi_nix.Refused, pi_nix.Unavailable, ValueError):
        counts["pass"] += 1
        return
    raise AssertionError(name)


def raw(status: str, *paths: str, mode: str = "100644") -> str:
    old = "000000" if status == "A" else "100644"
    return f":{old} {mode} {'0' * 40} {'1' * 40} {status}\t" + "\t".join(paths)


def scope(lines: list[str]) -> bool:
    return pi_nix.scope("\n".join(lines), DIR)[0]


def parity_lines(lenovo: str, acer: str = "same") -> str:
    return "\n".join(
        [
            f"{acer}   acer-swift  a",
            f"{lenovo}   lenovo  b",
            f"{acer}   node acer-swift  x",
            f"{lenovo}   node lenovo  y",
        ]
    )


check(pi_nix.host_in("install ripgrep on acer", HOSTS) == "acer-swift", "short host name")
check(pi_nix.host_in("make tailscale an exit node on lenovo", HOSTS) == "lenovo", "flake attribute")
check(pi_nix.host_in("enable adguard on black-pi please", HOSTS) == "black-pi", "dashed host")
raises(lambda: pi_nix.host_in("install ripgrep everywhere", HOSTS), "no host")
raises(lambda: pi_nix.host_in("copy acer's config to msi", HOSTS), "two hosts")

v = pi_nix.parse_verify('Set it. VERIFY: option services.tailscale.useRoutingFeatures = "both"; package ripgrep')
check([str(c) for c in v] == ['option services.tailscale.useRoutingFeatures = "both"', "package ripgrep"], "parse two")
v = pi_nix.parse_verify('VERIFY: option systemd.services."wol-eno1".enable = true; option homelab.x.enable absent.')
check(v[0].path == ["systemd", "services", "wol-eno1", "enable"] and v[1].kind == "absent", "quoted segment, absent")
check(pi_nix.parse_verify("I could not find such a service.") == [], "no VERIFY")
v = pi_nix.parse_verify('VERIFY: option a.script = "x; y \\"q;\\" z"; package rg')
check(len(v) == 2 and v[0].value == 'x; y "q;" z' and v[1].kind == "package", "a semicolon inside a JSON string")
v = pi_nix.parse_verify(
    'VERIFY: option systemd.services."x".enable = true; option environment.etc."foo.conf".source absent'
)
check(
    v[0].path == ["systemd", "services", "x", "enable"] and v[1].path == ["environment", "etc", "foo.conf", "source"],
    "names",
)
check(pi_nix.nix_list(v[1].path) == '[ "environment" "etc" "foo.conf" "source" ]', "a Nix list, not JSON")
check(str(v[1]) == 'option environment.etc."foo.conf".source absent', "quoted when shown")
sh = pi_nix.shown([pi_nix.Clause("option", ["a", "b"], 1), pi_nix.Clause("package", ["rg"])], [False, False], [2, None])
check("a.b evaluates to 2" in sh and "rg" not in sh, "the evaluated value of a failing option clause is shown")
check(pi_nix.same(pi_nix.parse_verify("VERIFY: option a.b = 1")[0].value, 1), "an integer value")
raises(lambda: pi_nix.parse_verify("VERIFY: services.x.enable is on"), "unreadable clause")
raises(lambda: pi_nix.parse_verify("VERIFY: option a.b = yes"), "value not JSON")
raises(lambda: pi_nix.parse_verify("VERIFY: option a.b = 1; package $(rm -rf /)"), "shell in a package")

opt = pi_nix.Clause("option", ["a", "enable"], True)
gone = pi_nix.Clause("absent", ["b", "enable"])
check(not pi_nix.judge([], [], [], True)[0], "no clause")
check(not pi_nix.judge([opt], [False], [False], True)[0], "does not hold")
check(pi_nix.judge([opt], [False], [True], True)[0], "new and holds")
check(not pi_nix.judge([opt], [True], [True], True)[0], "already held while the host moved")
check(pi_nix.judge([opt], [True], [True], False)[0], "refactor: holds, host unchanged")
check(pi_nix.judge([gone, opt], [True, False], [True, True], True)[0], "absent may already hold")
check(
    not pi_nix.judge([opt, pi_nix.Clause("package", ["rg"])], [True, False], [True, True], True)[0],
    "one new clause beside one that already held",
)
check(not pi_nix.judge([gone], [True], [True], True)[0], "only an absent that already held")
check(pi_nix.judge([gone], [False], [True], True)[0], "absent cleanup that is new")

check(scope([raw("M", f"hosts/{DIR}/configuration.nix")]), "host file")
check(
    scope([raw("M", f"hosts/{DIR}/configuration.nix"), raw("A", "modules/homelab/new.nix")]), "host plus a new module"
)
check(not scope([]), "empty diff")
check(not scope([raw("M", "modules/programs/cli/pi/pi-nix.py")]), "pi-nix itself")
check(not scope([raw("M", "modules/programs/cli/pi/default.nix")]), "pi-nix's module")
check(not scope([raw("D", "modules/homelab/old.nix")]), "deleted file")
check(not scope([raw("R100", f"hosts/{DIR}/a.nix", f"hosts/{DIR}/b.nix")]), "renamed file")
check(not scope([raw("A", f"hosts/{DIR}/link.nix", mode="120000")]), "symlink")
check(not scope([raw("M", "modules/x.nix", mode="100755")]), "executable")
check(not scope([raw("M", "modules/core/test-host-negatives.py")]), "a test script")
check(not scope([raw("M", "modules/homelab/monitoring/rules/tests/a.nix")]), "a tests/ directory")
check(not scope([raw("A", "modules/core/test-x.nix")]), "a test- nix file")
check(not scope([raw("M", "modules/homelab/authentik/check-blueprints.nix")]), "a check- file")
check(not scope([raw("M", "modules/core/store-cache-check.nix")]), "a -check.nix file")
check(not scope([raw("M", "hosts/acer-swift/configuration.nix")]), "another host")
check(not scope([raw("M", f"hosts/{DIR}/ssh_known_hosts")]), "non-.nix host file")
check(not scope([raw("M", "secrets/homelab/x.yaml")]), "secrets")
check(not scope([raw("M", "docs/nix-modules.md")]), "the guide")
check(not scope([raw("M", "flake.nix")]), "flake")
check(not scope([raw("M", "devenv.nix")]), "devenv")
check(not scope([raw("T", "modules/a.nix")]), "type change")

check(pi_nix.same(True, True) and not pi_nix.same(True, 1) and not pi_nix.same(1, 1.0), "typed equality")
check(pi_nix.same({"a": [1, "x"]}, {"a": [1, "x"]}) and not pi_nix.same({"a": [1]}, {"a": [True]}), "nested equality")
check(not pi_nix.same(None, False) and not pi_nix.same("1", 1), "null and string")

check(pi_nix.outcome(True, False) == "ready", "host changed: ready")
check(pi_nix.outcome(False, False) == "draft", "nothing changed, no refactor asked: draft")
check(pi_nix.outcome(False, True) == "ready", "refactor, host unchanged: ready")
check(pi_nix.outcome(True, True) == "fail", "refactor that moved the host: fail")
check(pi_nix.wants_refactor("Refactor: drop the unused import on asus"), "refactor asked")
check(not pi_nix.wants_refactor("enable adguard on black-pi, no refactor"), "no refactor")
check(not pi_nix.wants_refactor("do not refactor anything, install ripgrep on acer"), "do not refactor")
check(not pi_nix.wants_refactor("install ripgrep on acer"), "no mention")

G = {"assertions": 10, "checks": {"a": "/nix/store/a.drv", "b": "/nix/store/b.drv"}}


def head(assertions: int = 10, **checks: str) -> dict:
    return {"assertions": assertions, "checks": checks or G["checks"]}


check(pi_nix.guards({"lenovo": G}, {"lenovo": G}, "lenovo") == [], "guards kept")
check(pi_nix.guards({"lenovo": G}, {"lenovo": head(11)}, "lenovo") == [], "an assertion added")
check(pi_nix.guards({"lenovo": G}, {"lenovo": head(9)}, "lenovo") != [], "an assertion dropped")
check(pi_nix.guards({"lenovo": G}, {"lenovo": head(a="/nix/store/a.drv")}, "lenovo") != [], "a sam.check gone")
weak = head(a="/nix/store/a.drv", b="/nix/store/weak.drv")
check(pi_nix.guards({"acer-swift": G}, {"acer-swift": weak}, "lenovo") != [], "a check weakened on another host")
check(pi_nix.guards({"lenovo": G}, {"lenovo": weak}, "lenovo") != [], "a check weakened on the target")
more = head(a="/nix/store/a.drv", b="/nix/store/b.drv", c="/nix/store/c.drv")
check(pi_nix.guards({"lenovo": G}, {"lenovo": more}, "lenovo") == [], "a check added on the target")
check(pi_nix.guards({"acer-swift": G}, {"acer-swift": more}, "lenovo") != [], "a check added elsewhere")
check(pi_nix.guards({"lenovo": G}, {}, "lenovo") != [], "a host gone")

A = {"prio": 100, "files": {"modules/core/a.nix": 3, "nixos/modules/x.nix": 2}}


def full(a: dict = A, w: dict = A) -> dict:
    return {"assertions": 10, "checks": G["checks"], "asserts": a, "warns": w}


def table(prio: int = 100, **files: int) -> dict:
    return {"prio": prio, "files": {NAMES[k]: v for k, v in files.items()}}


NAMES = {"a": "modules/core/a.nix", "x": "nixos/modules/x.nix", "new": "modules/homelab/new.nix"}
BASE = {"naked-pi": full()}


def guard(**head: dict) -> list[str]:
    return pi_nix.guards(BASE, {"naked-pi": full(**head)}, "naked-pi")


check(guard() == [], "definitions kept")
check(guard(a=table(a=3, x=2, new=5)) == [], "a new module adds assertions")
check(guard(a=table(50, new=4000)) != [], "mkForce replaces every assertion")
check(guard(a=table(50, a=3, x=2)) != [], "only the priority changed (assertions)")
check(guard(w=table(50, a=3, x=2)) != [], "only the priority changed (warnings)")
check(guard(a=table(100, x=2, new=9)) != [], "an assertion file gone")
check(guard(a=table(100, a=2, x=2)) != [], "a file's assertions drop")
check(guard(w=table(50, new=4000)) != [], "mkForce replaces every warning")
check(guard(w=table(100, a=3)) != [], "a warnings file gone")
check(guard(w=table(100, a=1, x=2)) != [], "a file's warnings drop")

check(not scope([raw("M", "modules/core/checks.nix")]), "the checks plumbing")
D = "diff --git a/modules/x.nix b/modules/x.nix\n--- a/modules/x.nix\n+++ b/modules/x.nix\n"
H = "@@ -1,8 +1,8 @@\n"
for line in (
    "-    assertions = [ ];",
    "+  sam.checks.x = null;",
    "-  sam.checks = lib.mkForce { };",
    "+ assert false;",
    "-    factsCheck pkgs",
    "+  failedAssertions = [ ];",
):
    check(pi_nix.tripwire(D + H + line) != [], f"tripwire: {line}")
multi = (
    D
    + H
    + '   assertions = [\n     {\n       assertion =\n-        cfg.window != null;\n+        true;\n       message = "x";\n'
)
check(pi_nix.tripwire(multi) != [], "tripwire: only the condition line of a multi-line assertion changed")
for line in (
    '+  x = lib.throwIf c "m" v;',
    '+  x = lib.assertMsg c "m";',
    '-  abort "m"',
    '+  y = builtins.throw "m";',
    "+  sam = { checks.x = null; };",
    "-    throwIfNot c",
):
    check(pi_nix.tripwire(D + H + line) != [], f"tripwire: {line}")
far = D + H + "+  services.fwupd.enable = true;\n" + D + "@@ -40,3 +40,3 @@\n   assertions = [ ];\n"
check(pi_nix.tripwire(far) == [], "tripwire: an assertion in an unchanged hunk")

f = pi_nix.fence("Fixes #12, closes #3 for @owner ```x```")
check("#12" not in f and "#3" not in f and "@" not in f and f.count("```") == 2, "fenced model text")

check(pi_nix.secrets('+  key = "-----BEGIN OPENSSH PRIVATE KEY-----";') != [], "private key")
check(pi_nix.secrets('+ token = "ghp_' + "a" * 36 + '";') != [], "github token")
check(pi_nix.secrets("+ AGE-SECRET-KEY-1" + "Q" * 50) != [], "age key")
check(pi_nix.secrets('-  key = "-----BEGIN OPENSSH PRIVATE KEY-----";') == [], "removed line")
check(pi_nix.secrets("+  services.fwupd.enable = true;") == [], "plain line")

hosts = ["acer-swift", "lenovo"]
check(pi_nix.parity(parity_lines("MOVED"), "lenovo", hosts)[:3:2] == (True, True), "only the host moved")
check(pi_nix.parity(parity_lines("same"), "lenovo", hosts)[:3:2] == (True, False), "nothing moved")
check(not pi_nix.parity(parity_lines("MOVED", acer="MOVED"), "lenovo", hosts)[0], "another host moved")
check(not pi_nix.parity(parity_lines("same"), "lenovo", hosts + ["msi-ms7758"])[0], "a host missing")
check(not pi_nix.parity("error: evaluation failed", "lenovo", hosts)[0], "parity failed")

import os
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory() as repo:
    os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    env = dict(os.environ)

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", repo, *args], env=env, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    pathlib.Path(repo, "a.nix").write_text("{ }\n")
    git("add", "a.nix")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    check(pi_nix.snapshot_commit(repo, base) == base, "snapshot of an unchanged worktree is the base")
    pathlib.Path(repo, "a.nix").write_text("{ x = 1; }\n")
    pathlib.Path(repo, "new.nix").write_text("{ }\n")
    before = git("status", "--porcelain")
    snap = pi_nix.snapshot_commit(repo, base)
    check(snap != base and git("rev-parse", f"{snap}^") == base, "snapshot on top of base")
    check(
        git("show", f"{snap}:new.nix") == "{ }" and git("show", f"{snap}:a.nix") == "{ x = 1; }",
        "tracked and untracked",
    )
    check(
        git("status", "--porcelain") == before and git("rev-parse", "HEAD") == base, "worktree, index, branch untouched"
    )

for args, code in (
    (["find", "lenovo"], 2),
    (["find", "a", "b", "c", "d"], 2),
    (["find", "x; touch /tmp/PWNED #", "options", "q"], 2),
    (["find", "lenovo", "options; touch /tmp/PWNED", "q"], 2),
):
    sys.argv = ["pi-nix", *args]
    check(pi_nix.main() == code, f"pi-nix {' '.join(args)} exits {code}")
check(not os.path.exists("/tmp/PWNED"), "the injected host never reached a shell")
for argv in (["-p", "--no-pr", "install ripgrep on acer"], ["-p", "install ripgrep on acer", "--no-pr"]):
    a = pi_nix.oneshot_args(argv, "/r")
    check(a.request == "install ripgrep on acer" and a.no_pr, f"one-shot parses {argv}")
a = pi_nix.oneshot_args(["-p", "make tailscale an exit node on lenovo"], "/r")
check(a.request.startswith("make") and not a.no_pr, "one-shot without --no-pr")
for flag in ("-h", "--help"):
    sys.argv = ["pi-nix", flag]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            pi_nix.main()
        except SystemExit as e:
            check(e.code == 0, f"pi-nix {flag} exits 0")
    for mode in (
        "pi-nix [chat",
        "/gate HOST",
        "/pr HOST",
        "pi-nix find HOST options|option|packages QUERY",
        "pi-nix gate HOST",
        "pi-nix pr HOST",
        "pi-nix -p [--no-pr]",
        "--no-pr",
        "Exit 0",
    ):
        check(mode in out.getvalue(), f"pi-nix {flag} names {mode}")
check(pi_nix.neutral("a | b `c` @x #12") == "a / b 'c' (at)x # 12", "table text made inert")

check(pi_nix.lane_of("agent1 (lane model auto): journalctl -M agent1 -u agent\n") == ("agent1", "auto"),
      "agent-run's line names the slot and the lane's model")
check(pi_nix.lane_of("agent2 (lane model local): journalctl -M agent2 -u agent") == ("agent2", "local"), "a local lane")
check(pi_nix.lane_of("agent1: journalctl -M agent1 -u agent") == ("agent1", None), "an agent-run without the lane note")
raises(lambda: pi_nix.lane_of("no slot here (oops"), "an unreadable agent-run line is refused")
raises(lambda: pi_nix.lane_of("agent1;touch /tmp/x (lane model auto): journalctl -M agent1 -u agent"),
       "an annotated line whose slot holds a shell metacharacter is refused")
raises(lambda: pi_nix.lane_of("agent1$(id) (lane model local): journalctl"), "a slot with a command substitution is refused")
READY = {"models": [{"model": "asus-paddock/qwen4", "health": {"state": "ready"}}, {"model": "gemini/x", "health": {"state": "ready"}}]}
DOWN = {"models": [{"model": "asus-paddock/qwen4", "health": {"state": "down"}}]}
check(pi_nix.paddock_reason(READY) is None, "Paddock ready on the gateway")
check("down" in (pi_nix.paddock_reason(DOWN) or ""), "Paddock down names its state")
check("not listed" in (pi_nix.paddock_reason({"models": []}) or ""), "Paddock not listed")
local = [f"paddock/{pi_nix.MODEL}-q4"]
check(pi_nix.lane_models_ok(local, "local") is None, "a local run on Paddock's model passes")
check(pi_nix.lane_models_ok(["gemini/gemini-3.6-flash"], "local") is not None, "a local run on a cloud model fails")
check(pi_nix.lane_models_ok(["gemini/gemini-3.6-flash"], "auto") is None, "an auto run on a free cloud model passes")
check(pi_nix.lane_models_ok([], "auto") is not None, "a run that names no model fails")
check(pi_nix.lane_models_ok(["gemini/x"], None) is not None, "an unknown lane is held to local")
check(pi_nix.lane_model(READY, [pi_nix.MODEL]) == "local", "a chat with Paddock ready and serving Qwen runs local")
check(pi_nix.lane_model(DOWN, []) == "auto", "a chat with Paddock off runs on auto")
raises(lambda: pi_nix.lane_model(READY, ["other-model"]), "a chat with Paddock serving another model is refused")
check(pi_nix.lane_model(READY, []) == "auto", "Paddock the gateway still calls ready but serving nothing runs on auto")


class Canned:
    """acer's gateway /status, Paddock's /v1/models and agent-run, canned: agent-run picks local from a ready gateway
    unless told --auto, as modules/workers/agents.nix does; each run's journal line comes from `journals` in order."""

    def __init__(self, status: dict, models: dict, journals: list[dict]):
        self.status, self.models, self.journals, self.calls = status, models, journals, []

    def urlopen(self, url, timeout=None):
        assert url.endswith("/status"), url
        return contextlib.nullcontext(io.StringIO(json.dumps(self.status)))

    def acer(self, script, check=True):
        assert script.endswith("/v1/models"), script
        return subprocess.CompletedProcess([], 0, json.dumps(self.models), "")

    def run(self, argv, stdin=None, check=True):
        cmd = " ".join(argv)
        if "agent-run" in cmd:
            self.calls.append(cmd)
            lane = "auto" if "agent-run --auto " in cmd else "local"
            return subprocess.CompletedProcess(argv, 0, f"agent1 (lane model {lane}): journalctl -M agent1 -u agent\n", "")
        if "is-active" in cmd:
            return subprocess.CompletedProcess(argv, 0, "inactive\n", "")
        return subprocess.CompletedProcess(argv, 0, "agent-start: " + json.dumps(self.journals.pop(0)) + "\n", "")

    def __enter__(self):
        self.saved = (pi_nix.urllib.request.urlopen, pi_nix.acer, pi_nix.run, pi_nix.time.sleep, pi_nix.log)
        pi_nix.urllib.request.urlopen, pi_nix.acer, pi_nix.run = self.urlopen, self.acer, self.run
        pi_nix.time.sleep, pi_nix.log = (lambda s: None), (lambda m: None)
        return self

    def __exit__(self, *exc):
        pi_nix.urllib.request.urlopen, pi_nix.acer, pi_nix.run, pi_nix.time.sleep, pi_nix.log = self.saved


REV = "0" * 40
PASSED = {"status": "passed", "models": ["gemini/gemini-3.6-flash"]}
SHUTTING = {"status": "failed", "rounds": 1, "models": ["homelab/local"], "pi_tokens": 0,
            "summary": "the server is shutting down - retry the request"}
with Canned(READY, {"object": "list", "data": []}, [PASSED]) as c:
    result = pi_nix.agent_run(REV, "pi-nix-x-1", "task", "true")
check(c.calls[0].endswith(f"agent-run --auto {pi_nix.REPO} {REV} pi-nix-x-1 true") and result["lane"] == "auto",
      "gateway ready but Paddock's /v1/models empty: agent-run is told --auto, no exit 3")
with Canned(READY, {"data": [{"id": pi_nix.MODEL}]}, [SHUTTING, PASSED]) as c:
    run_id, result = pi_nix.lane_run(REV, "pi-nix-x-1", "task", "true")
check(len(c.calls) == 2 and "--auto" not in c.calls[0] and "agent-run --auto" in c.calls[1], "local first, then --auto")
check(run_id == "pi-nix-x-1a" and result["lane"] == "auto" and result["status"] == "passed",
      "a local run that hit 'server is shutting down' runs again on auto as its own pool branch")
for own, why in (
    ({"status": "failed", "models": local}, "a local run that failed on its own"),
    ({"status": "failed", "summary": "test failed: expected 'server is shutting down'", "models": local, "pi_tokens": 812},
     "a failed local run whose summary quotes the phrase"),
    ({"status": "passed", "summary": "fixed handling of 'server is shutting down'", "models": local, "pi_tokens": 1460},
     "a passed local run that mentions the phrase"),
):
    with Canned(READY, {"data": [{"id": pi_nix.MODEL}]}, [own]) as c:
        run_id, result = pi_nix.lane_run(REV, "pi-nix-x-1", "task", "true")
    check(len(c.calls) == 1 and run_id == "pi-nix-x-1" and result["lane"] == "local" and result["status"] == own["status"],
          f"{why} is kept, not rerun")
print(f"ok: {counts['pass']} cases")
