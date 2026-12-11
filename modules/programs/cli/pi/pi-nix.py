"""pi-nix "enable <service> on <host>": the local Pi model makes the change, a gate derived from the request checks it,
and a pull request is opened when it passes. Exit 0 PR opened, 1 gate failed, 2 request refused, 3 Paddock or the
agent slot unavailable, 4 a tool or host failed (git, ssh, nix, gh)."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO = "sammasak/nixos-config"
ACER = "acer-swift"
GATEWAY_ADMIN = "@gatewayAdmin@"
PADDOCK = "@paddock@"
PADDOCK_WINDOW = "@paddockWindow@"
PADDOCK_PROVIDER = "asus-paddock/"
MODEL = "Qwen4"
REQUEST = re.compile(r"enable ([A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z][A-Za-z0-9_-]*)*) on ([a-z][a-z0-9-]*)")
ROOTS = ("homelab", "sam", "services")
LINTS = "nixos:lint-nix-ratchet nixos:lint-glue-ratchet nixos:fmt-check nixos:lint-comments nixos:lint-pointers"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
ATTRIBUTION = "🤖 Generated with Pi on the local Paddock model, through pi-nix"

SYSTEM = """You are the nixos-config module expert. You make the smallest clean change that does what the request
asks, in the style of the guide below, and nothing else: no refactors, no comments, no new files, no new options
unless the module truly lacks one. Prefer one line in the host file. Follow the host file's existing form."""


class Refused(Exception):
    pass


class Unavailable(Exception):
    pass


@dataclass
class Target:
    service: str
    host: str
    host_dir: str
    path: str
    module: str | None
    base: str
    base_drv: str
    tools: list[str]
    has_check: bool
    hosts: list[str]


@dataclass
class Gate:
    ok: bool
    rows: list[tuple[str, str]]
    failure: str
    head: str
    head_drv: str


def log(msg: str) -> None:
    print(f"pi-nix: {msg}", file=sys.stderr, flush=True)


def run(
    argv: list[str], stdin: str | None = None, check: bool = True, cwd: str | None = None
) -> subprocess.CompletedProcess:
    proc = subprocess.run(argv, input=stdin, capture_output=True, text=True, cwd=cwd, check=False)
    if check and proc.returncode:
        raise RuntimeError(f"{shlex.join(argv[:6])} exited {proc.returncode}: {(proc.stderr or proc.stdout)[-2000:]}")
    return proc


def acer(script: str, check: bool = True) -> subprocess.CompletedProcess:
    return run(SSH + [ACER, "bash", "-s"], stdin="set -euo pipefail\n" + script, check=check)


def tail(text: str, n: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-n:])


def scope(name_status: str, host_dir: str, module: str | None) -> tuple[bool, str]:
    """`git diff --name-status` output: only modified .nix files under hosts/<host_dir>/, plus the option's module."""
    entries = [line.split("\t") for line in name_status.splitlines() if line.strip()]
    if not entries:
        return False, "the diff is empty"
    outside = []
    for status, *paths in entries:
        path = paths[-1]
        if status != "M":
            return False, f"only modifications are allowed, not {status} {path}"
        if not path.endswith(".nix"):
            return False, f"only .nix files may change, not {path}"
        if not path.startswith(f"hosts/{host_dir}/"):
            outside.append(path)
    if outside and (module is None or outside != [module]):
        allowed = f"hosts/{host_dir}/" + (f" and {module}" if module else "")
        return False, f"only {allowed} may change, not {', '.join(outside)}"
    return True, ", ".join(p[-1] for _, *p in entries)


def parity(out: str, host: str, hosts: list[str]) -> tuple[bool, str]:
    seen: set[str] = set()
    moved: set[str] = set()
    for line in out.splitlines():
        f = line.split()
        if len(f) < 2 or f[0] not in ("same", "MOVED", "ADDED", "REMOVED", "none"):
            continue
        name = f[2] if f[1] == "node" and len(f) > 2 else f[1]
        if f[1] != "node":
            seen.add(name)
        if f[0] not in ("same", "none"):
            moved.add(name)
    missing = set(hosts) - seen
    if missing:
        return False, f"parity printed no line for {', '.join(sorted(missing))}:\n{tail(out)}"
    if moved != {host}:
        return False, f"parity: moved {sorted(moved) or 'nothing'}, expected only {host}:\n{tail(out)}"
    return True, f"only {host} moved"


def worktree(ref: str, sha: str) -> str:
    return acer(
        f"cd ~/nixos-config && git fetch -q origin {shlex.quote(ref)}\n"
        f'wt=$(mktemp -d /tmp/pi-nix.XXXXXX) && git worktree add -q --detach "$wt" {sha} && echo "$wt"\n'
    ).stdout.strip()


def drop(wt: str) -> None:
    acer(f"git -C ~/nixos-config worktree remove --force {shlex.quote(wt)}", check=False)


def evaluate(wt: str, host: str, service: str) -> dict:
    paths = " ".join(f'(["{r}"] ++ svc ++ ["enable"])' for r in ROOTS)
    expr = f"""c: let
  lib = c.pkgs.lib;
  svc = lib.splitString "." "{service}";
  opt = p: lib.attrByPath p {{ }} c.options;
in {{
  hostName = c.config.networking.hostName;
  options = map (p: {{
    path = lib.concatStringsSep "." p;
    declared = lib.hasAttrByPath p c.options;
    value = if lib.hasAttrByPath p c.options then lib.attrByPath p null c.config else null;
    declarations = map toString ((opt p).declarations or [ ]);
  }}) [ {paths} ];
  drvPath = c.config.system.build.toplevel.drvPath;
}}"""
    out = acer(
        f"cd {shlex.quote(wt)} && err=$(mktemp /tmp/pi-nix-eval.XXXXXX)\n"
        f'nix eval --json .#nixosConfigurations.{host} --apply {shlex.quote(expr)} 2>"$err" || {{ tail -30 "$err"; rm -f "$err"; exit 1; }}\n'
        'rm -f "$err"\n'
    )
    return json.loads(out.stdout)


def value(ev: dict, path: str) -> object:
    return next((o["value"] for o in ev["options"] if o["path"] == path), None)


def in_repo(repo: str, base: str, store_path: str) -> str | None:
    rel = store_path.split("-source/", 1)[-1]
    exists = not run(["git", "-C", repo, "cat-file", "-e", f"{base}:{rel}"], check=False).returncode
    return rel if exists and rel.startswith("modules/") else None


def prepare(repo: str, request: str) -> Target:
    m = REQUEST.fullmatch(request.strip())
    if not m:
        raise Refused('the request must read "enable <service> on <host>"')
    service, host = m.groups()
    base = run(["git", "-C", repo, "ls-remote", "origin", "refs/heads/main"]).stdout.split()[0]
    run(["git", "-C", repo, "fetch", "-q", "origin", "main"])
    log(f"origin/main is {base}; checking {host} on {ACER}")
    wt = worktree("main", base)
    try:
        hosts = json.loads(acer(f"cd {wt} && nix eval --json .#nixosConfigurations --apply builtins.attrNames").stdout)
        if host not in hosts:
            raise Refused(f"{host} is no nixosConfiguration; hosts: {', '.join(hosts)}")
        ev = evaluate(wt, host, service)
        has = shlex.quote(f"c: c ? {json.dumps(f'deploy-activate-{host}')}")
        has_check = json.loads(acer(f"cd {wt} && nix eval --json .#checks.x86_64-linux --apply {has}").stdout)
        tools = acer(
            f"cd {wt} && mkdir -p ~/.cache/pi-nix && nix build --inputs-from . --out-link ~/.cache/pi-nix/tools "
            "--print-out-paths nixpkgs#nixfmt nixpkgs#statix nixpkgs#deadnix"
        ).stdout.split()
    finally:
        drop(wt)
    declared = [o for o in ev["options"] if o["declared"]]
    if declared:
        opt = declared[0]
        if opt["value"] is True:
            raise Refused(f"{opt['path']} is already true on {host}")
        path = opt["path"]
        module = next(filter(None, (in_repo(repo, base, d) for d in opt["declarations"])), None)
    else:
        pattern = rf"options\.({'|'.join(ROOTS[:2])})\.{re.escape(service)}[ .=]"
        hits = run(["git", "-C", repo, "grep", "-l", "-E", pattern, base, "--", "modules"], check=False).stdout.split()
        if not hits:
            raise Refused(
                f"no option {'/'.join(ROOTS)}.{service}.enable exists on {host}, and no module under modules/ declares one"
            )
        module = hits[0].split(":", 1)[1]
        root = re.search(pattern, run(["git", "-C", repo, "show", f"{base}:{module}"]).stdout).group(1)
        path = f"{root}.{service}.enable"
    host_dir = ev["hostName"]
    if run(["git", "-C", repo, "cat-file", "-e", f"{base}:hosts/{host_dir}/configuration.nix"], check=False).returncode:
        raise Refused(f"hosts/{host_dir}/configuration.nix does not exist")
    return Target(service, host, host_dir, path, module, base, ev["drvPath"], tools, has_check, hosts)


def prompt(repo: str, t: Target, request: str) -> str:
    guide = run(["git", "-C", repo, "show", f"{t.base}:docs/nix-modules.md"]).stdout
    where = f"Set {t.path} = true for {t.host}."
    if t.module:
        where += f" The option is declared in {t.module}; if {t.host} does not import that module yet, import it in the host file."
    return f"""{SYSTEM}

Request: {request}

Facts pi-nix found at origin/main {t.base}:
- Host file: hosts/{t.host_dir}/configuration.nix
- {where}

Rules:
- Modify only existing .nix files under hosts/{t.host_dir}/{f", and {t.module} only if that option truly needs a change" if t.module else ""}.
- Do not create, delete or rename files, add comments or change anything the request does not need.
- You have no internet and no nix evaluation here; after your run pi-nix evaluates {t.host}, checks that {t.path} is true, and that no other host's configuration changed.
- You do not need to run git commit.

The guide (docs/nix-modules.md):

{guide}
The check is appended below. It must print `ok` and exit 0; run it from the repository root.
"""


def guest_check(t: Target) -> str:
    bins = ":".join(f"{p}/bin" for p in t.tools)
    allowed = f"^hosts/{t.host_dir}/.*\\.nix$" + (f"|^{re.escape(t.module)}$" if t.module else "")
    return (
        f"export PATH={bins}:$PATH; set -e; B={t.base}; "
        "s=$(git diff --name-status $B); test -n \"$s\" || { echo 'nothing changed yet'; exit 1; }; "
        'x=$(printf \'%s\\n\' "$s" | grep -v \'^M\' || true); [ -z "$x" ] || { echo "only modify files: $x"; exit 1; }; '
        "c=$(git diff --name-only $B); "
        f"o=$(printf '%s\\n' $c | grep -Ev {shlex.quote(allowed)} || true); "
        '[ -z "$o" ] || { echo "out of scope: $o"; exit 1; }; '
        'u=$(git ls-files -o --exclude-standard); [ -z "$u" ] || { echo "no new files: $u"; exit 1; }; '
        "nixfmt --check $c; LINT_RATCHET_UPSTREAM=$B python3 scripts/lint_ratchet.py nix $c; "
        "echo ok"
    )


def paddock_ready() -> None:
    off = f"asus serves Paddock only in its power window ({PADDOCK_WINDOW})"
    try:
        with urllib.request.urlopen(f"{GATEWAY_ADMIN}/status", timeout=10) as r:
            status = json.load(r)
    except OSError as e:
        raise Unavailable(f"acer's gateway status is unreachable ({e}); nothing was run") from e
    states = [m["health"]["state"] for m in status.get("models", []) if m["model"].startswith(PADDOCK_PROVIDER)]
    if states != ["ready"]:
        raise Unavailable(f"Paddock is not ready on acer's gateway ({states or 'not listed'}); {off}; nothing was run")
    served = acer(f"curl -fsS -m 5 {PADDOCK}/v1/models", check=False)
    ids = [] if served.returncode else [d["id"] for d in json.loads(served.stdout).get("data", [])]
    if not any(MODEL in i for i in ids):
        raise Unavailable(f"Paddock serves {ids or 'nothing'}, not {MODEL}: another model holds the GPU; {off}")


def agent_run(rev: str, run_id: str, text: str, check: str) -> dict:
    paddock_ready()
    start = int(time.time())
    proc = run(
        SSH + [f"deploy@{ACER}", f"sudo -n agent-run {REPO} {rev} {run_id} {shlex.quote(check)}"],
        stdin=text,
        check=False,
    )
    if proc.returncode:
        raise Unavailable(f"agent-run refused: {tail(proc.stderr, 5)}")
    slot = proc.stdout.split(":", 1)[0].strip()
    log(f"Pi is running in {slot} on {ACER} as pool/{run_id}")
    time.sleep(15)
    while run(
        SSH + [f"deploy@{ACER}", "systemctl", "is-active", f"container@{slot}"], check=False
    ).stdout.strip() not in (
        "inactive",
        "failed",
    ):
        time.sleep(10)
    journal = run(
        SSH + [f"deploy@{ACER}", f"sudo -n journalctl -u container@{slot} --since @{start} -o cat"], check=False
    ).stdout
    lines = [ln[ln.index('{"status"') :] for ln in journal.splitlines() if '{"status"' in ln]
    result = json.loads(lines[-1]) if lines else {"status": "no result"}
    result["elapsed_wall_s"] = int(time.time()) - start
    return result


def gate(repo: str, t: Target, run_id: str, result: dict) -> Gate:
    rows: list[tuple[str, str]] = []
    models = result.get("models") or []

    def fail(step: str, why: str, head: str = "") -> Gate:
        rows.append((step, "FAIL"))
        return Gate(False, rows, f"{step}: {why}", head, "")

    if not models or any(not (m.startswith("paddock/") and MODEL in m) for m in models):
        return fail("local model only", f"models {models}")
    rows.append(("local model only", ", ".join(models)))
    if result.get("status") != "passed":
        return fail("in-guest check", f"Pi's run ended {result.get('status')}: {result.get('summary', '')}")
    rows.append(("in-guest check (scope, nixfmt, statix/deadnix ratchet)", f"passed, {result.get('rounds')} round(s)"))
    if run(["git", "-C", repo, "fetch", "-q", "origin", f"pool/{run_id}"], check=False).returncode:
        return fail("branch", f"pool/{run_id} was not pushed")
    head = run(["git", "-C", repo, "rev-parse", "FETCH_HEAD"]).stdout.strip()
    ok, why = scope(run(["git", "-C", repo, "diff", "--name-status", t.base, head]).stdout, t.host_dir, t.module)
    if not ok:
        return fail("scope", why, head)
    rows.append(("scope", why))
    wt = worktree(f"pool/{run_id}", head)
    try:
        try:
            ev = evaluate(wt, t.host, t.service)
        except RuntimeError as e:
            return fail(f"{t.host} evaluates", tail(str(e)), head)
        if value(ev, t.path) is not True:
            return fail("enabled", f"{t.path} is {value(ev, t.path)!r} on {t.host}, not true", head)
        rows.append((f"{t.host} evaluates, {t.path}", "false at base, true at head"))
        lints = acer(f"cd {wt} && git fetch -q origin main && devenv tasks run {LINTS} 2>&1", check=False)
        if lints.returncode:
            return fail("repo lints", tail(lints.stdout), head)
        rows.append(("repo lints", LINTS.replace("nixos:", "")))
        par = acer(f"cd {wt} && flock -o /run/work-locks/heavy-work.lock just parity {t.base} 2>&1", check=False)
        ok, why = parity(par.stdout, t.host, t.hosts)
        if not ok:
            return fail("parity", why, head)
        rows.append(("drvPath parity, heavy lock", why))
    finally:
        drop(wt)
    if t.has_check:
        cc = run(["just", "check-commit", head, f"deploy-activate-{t.host}"], cwd=repo, check=False)
        if cc.returncode:
            return fail(f"check-commit deploy-activate-{t.host}", tail(cc.stdout + cc.stderr), head)
        rows.append((f"check-commit deploy-activate-{t.host}", f"success on {head[:12]}"))
    else:
        rows.append((f"check-commit deploy-activate-{t.host}", "no such check (not an x86 deploy node)"))
    return Gate(True, rows, "", head, ev["drvPath"])


def open_pr(repo: str, t: Target, request: str, g: Gate, run_id: str, result: dict) -> str:
    branch = f"pi-nix/{t.host}-{t.service.replace('.', '-')}-{run_id[-8:]}"
    title = f"feat({t.host}): enable {t.service}"[:72]
    model = ", ".join(result.get("models") or [])
    why = f'Why: the owner asked pi-nix to "{request}"; Pi on {model} wrote it and the derived gate passed.'
    gated = run(["git", "-C", repo, "rev-parse", f"{g.head}^{{tree}}"]).stdout.strip()
    wt = tempfile.mkdtemp(prefix="pi-nix-pr-")
    os.rmdir(wt)
    run(["git", "-C", repo, "worktree", "add", "-q", "-b", branch, wt, t.base])
    try:
        run(["git", "read-tree", "-u", "--reset", g.head], cwd=wt)
        run(["git", "commit", "-q", "-m", title, "-m", why], cwd=wt)
        tree = run(["git", "rev-parse", "HEAD^{tree}"], cwd=wt).stdout.strip()
        if tree != gated:
            raise RuntimeError(f"the commit's tree {tree} is not the gated tree {gated}; nothing pushed")
        run(["git", "push", "-q", "-u", "origin", branch], cwd=wt)
        sha = run(["git", "rev-parse", "HEAD"], cwd=wt).stdout.strip()
    finally:
        run(["git", "-C", repo, "worktree", "remove", "--force", wt], check=False)
    draft, note = False, ""
    if t.has_check:
        cc = run(["just", "check-commit", sha, f"deploy-activate-{t.host}"], cwd=repo, check=False)
        if cc.returncode:
            draft, note = (
                True,
                f"\n**check-commit on this head failed, so this PR is a draft:**\n```\n{tail(cc.stdout + cc.stderr, 15)}\n```\n",
            )
    table = "\n".join(f"| {a} | {b} |" for a, b in g.rows)
    body = f"""Request: `{request}`

{why}

Pi run: agent-run `{run_id}` on {ACER}, {result.get("rounds")} round(s), {result.get("elapsed_s")} s, {result.get("pi_tokens")} tokens. Pi's branch: `pool/{run_id}` at {g.head}; this head {sha} has the same tree ({gated}).
{note}
## Gate (pi-nix, on {ACER})

| step | result |
|---|---|
{table}

## drvPath

| host | base {t.base[:12]} | head |
|---|---|---|
| {t.host} | `{t.base_drv}` | `{g.head_drv}` |
| every other host and deploy node | same | same |

Not merged or deployed. Refs #807

{ATTRIBUTION}
"""
    argv = ["gh", "pr", "create", "-R", REPO, "--base", "main", "--head", branch, "--title", title, "--body", body]
    return run(argv + (["--draft"] if draft else []), cwd=repo).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(prog="pi-nix", description=__doc__)
    ap.add_argument("request", help='"enable <service> on <host>"')
    ap.add_argument("--repo", default=os.environ.get("PI_NIX_REPO", str(Path.home() / "nixos-config")))
    a = ap.parse_args()
    try:
        t = prepare(a.repo, a.request)
        log(f"target: {t.path} on {t.host} (hosts/{t.host_dir}/{', module ' + t.module if t.module else ''})")
        text = prompt(a.repo, t, a.request)
        check = guest_check(t)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rev, extra = t.base, ""
        for attempt in (1, 2):
            run_id = f"pi-nix-{stamp}-{attempt}"
            result = agent_run(rev, run_id, text + extra, check)
            log(
                f"attempt {attempt}: Pi {result.get('status')}, {result.get('rounds')} round(s), {result.get('elapsed_s')} s"
            )
            g = gate(a.repo, t, run_id, result)
            for step, res in g.rows:
                log(f"  {step}: {res}")
            if g.ok:
                print(open_pr(a.repo, t, a.request, g, run_id, result))
                return 0
            log(f"gate failed: {g.failure}")
            if g.head:
                rev = g.head
            extra = f"\n\nYour previous attempt failed the gate after the run. Fix exactly this and keep everything else:\n{g.failure}\n"
        log(f"stopped after one retry; no PR. Pi's attempts stay on pool/pi-nix-{stamp}-1 and -2")
        return 1
    except Refused as e:
        log(f"refused: {e}")
        return 2
    except Unavailable as e:
        log(str(e))
        return 3
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        log(f"error: {tail(str(e), 10)}")
        return 4


if __name__ == "__main__":
    sys.exit(main())
