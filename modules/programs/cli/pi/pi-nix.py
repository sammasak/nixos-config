"""pi-nix: the local Pi model as a Nix expert for nixos-config, on lenovo.

  pi-nix [chat [PI_ARGS...]]
      An interactive Pi chat (homelab/local while Paddock on asus is ready, else homelab/auto) in a fresh nixos-config
      worktree from origin/main under ~/.cache/pi-nix/chats; PI_ARGS go to pi. In the chat, /gate HOST [VERIFY: ...] gates the change and
      /pr HOST [VERIFY: ...] gates it and opens the pull request. On exit an unchanged worktree is removed.
  pi-nix find HOST options|option|packages QUERY
      Read-only lookups for HOST at the base, built on acer: options REGEX (option names and descriptions),
      option NAME (one option), packages REGEX (the pinned nixpkgs).
  pi-nix gate HOST [--verify CLAUSES] [--request TEXT]
      From inside a chat worktree: the deterministic gate on acer over the worktree's change for HOST.
  pi-nix pr HOST [--verify CLAUSES] [--request TEXT]
      The same gate, then the pull request when it passes (never merged).
  pi-nix -p [--no-pr] [--repo REPO] "<request about one host>"
      One-shot: the local Pi model understands the request, looks things up, changes nixos-config and states how to
      verify it; a deterministic gate checks the change without trusting the model, and a pull request is opened
      when it passes (--no-pr: report the result, open no PR).

Exit 0 passed (PR opened, or reported with --no-pr), 1 gate failed, 2 request refused, 3 Paddock or the agent slot
unavailable, 4 a tool or host failed (git, ssh, nix, gh)."""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO = "sammasak/nixos-config"
ACER = "acer-swift"
GATEWAY_ADMIN = "@gatewayAdmin@"
PADDOCK = "@paddock@"
PADDOCK_WINDOW = "@paddockWindow@"
NIX_FIND = "@nixFind@"
PI_MODELS = "@piModels@"
PI_SETTINGS = "@piSettings@"
PI_EXTENSION = "@piExtension@"
STATE = Path.home() / ".cache" / "pi-nix"
HOST_NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
FIND_KINDS = ("options", "option", "packages")
CHAT_ENV = (
    "HOME",
    "USER",
    "LOGNAME",
    "PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "COLORTERM",
    "SHELL",
    "TMPDIR",
    "XDG_RUNTIME_DIR",
    "SSH_AUTH_SOCK",
    "NIX_PATH",
    "PI_NIX_REPO",
)
PROVIDER_KEYS = (
    "GEMINI_API_KEY",
    "CLOUDFLARE_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
)
PADDOCK_PROVIDER = "asus-paddock/"
MODEL = "@paddockModel@"
MAX_REQUEST = 500
ALLOWED_ROOTS = ("modules/",)
FORBIDDEN = ("modules/programs/cli/pi/", "modules/core/checks.nix")
TRIPWIRE = re.compile(
    r"assertion|assert |assertMsg|throwIf|throwIfNot|builtins\.throw|\bthrow\b|\babort\b"
    r"|sam\.checks|\bchecks\s*[.=]|factsCheck|failedAssertions"
)
CONTEXT = 8
NEGATION = re.compile(r"\b(no|not|without|never|nor)\b|n't\b", re.IGNORECASE)
TEST_NAME = re.compile(r"(^|/)(tests?/|test[-_]|check[-_])|[-_](test|check)s?\.nix$")
LINTS = "nixos:lint-nix nixos:lint-glue-ratchet nixos:fmt-check nixos:lint-comments nixos:lint-pointers"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
ATTRIBUTION = "🤖 Generated with Pi on the local Paddock model, through pi-nix"
SEGMENT = r'(?:[A-Za-z_][A-Za-z0-9_\'-]*|"[A-Za-z0-9_.@:-]+")'
PATH = re.compile(rf"{SEGMENT}(?:\.{SEGMENT})*")
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY|AGE-SECRET-KEY-1|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_|sk-[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{16}|xox[abpr]-[A-Za-z0-9-]{10,}"
)
LIMIT_NOTE = (
    "The gate proves the VERIFY clauses hold and, when the host changed, that they did not hold before; it cannot "
    "judge whether they are the right test of the request. Read the request against the diff. An option clause reads "
    "the evaluated config by attribute path; a package clause checks that the package's derivation is in the build "
    "closure of the host's toplevel derivation (build inputs included), not that it is installed at runtime. "
    "Assertions and checks are guarded by count, drvPath and a text tripwire over every line of a changed hunk (8 lines "
    "of context), and by each host's assertion and warning definitions per file and priority. Residuals: a value an "
    "assertion reads, changed elsewhere, can weaken it unseen; flake checks that test assertion failures run only in the scheduled gate; and the tripwire also "
    "refuses harmless changes near an assertion."
)

SYSTEM = """You are the nixos-config Nix expert. Understand the request, look up what you need, plan the smallest
clean change in the style of the guide below, and make it. No refactors the request does not need, no comments.
If the request cannot be done in this repository, change nothing and say why in your reply."""


class Refused(Exception):
    pass


class Unavailable(Exception):
    pass


@dataclass
class Clause:
    kind: str
    path: list[str]
    value: object = None

    def __str__(self) -> str:
        name = ".".join(x if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_'-]*", x) else f'"{x}"' for x in self.path)
        if self.kind == "package":
            return f"package {name}"
        if self.kind == "absent":
            return f"option {name} absent"
        return f"option {name} = {json.dumps(self.value)}"


@dataclass
class Target:
    host: str
    host_dir: str
    base: str
    base_drv: str
    find: str
    tools: list[str]
    has_check: bool
    hosts: list[str]


@dataclass
class Gate:
    ok: bool
    rows: list[tuple[str, str]] = field(default_factory=list)
    failure: str = ""
    head: str = ""
    head_drv: str = ""
    verify: str = ""
    declined: bool = False
    outcome: str = ""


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


def host_in(request: str, hosts: list[str]) -> str:
    """The one host the request names, by flake attribute or its first dash-separated word (acer, msi, asus)."""
    words = set(re.findall(r"[a-z0-9][a-z0-9-]*", request.lower()))
    named = sorted({h for h in hosts if h in words or h.split("-")[0] in words})
    if len(named) != 1:
        raise Refused(f"name exactly one host of {', '.join(hosts)}; found {named or 'none'}")
    return named[0]


def parse_verify(summary: str) -> list[Clause]:
    """The clauses of the last `VERIFY:` in Pi's reply; an unreadable clause raises ValueError."""
    if "VERIFY:" not in summary:
        return []
    clauses = []
    for part in clauses_of(summary.rsplit("VERIFY:", 1)[1]):
        part = part.strip().rstrip(".").strip("`").strip()
        if not part:
            continue
        m = re.fullmatch(rf"package\s+({PATH.pattern})", part)
        if m:
            clauses.append(Clause("package", split(m.group(1))))
            continue
        m = re.fullmatch(rf"option\s+({PATH.pattern})\s+absent", part)
        if m:
            clauses.append(Clause("absent", split(m.group(1))))
            continue
        m = re.fullmatch(rf"option\s+({PATH.pattern})\s*=\s*(.+)", part)
        if not m:
            raise ValueError(f"unreadable VERIFY clause: {part!r}")
        try:
            clauses.append(Clause("option", split(m.group(1)), json.loads(m.group(2))))
        except json.JSONDecodeError as e:
            raise ValueError(f"the value in {part!r} is not JSON") from e
    return clauses


def clauses_of(text: str) -> list[str]:
    """Split on `;` outside double-quoted strings, so a JSON string value may hold one."""
    parts, cur, quoted, escaped = [], [], False, False
    for ch in text:
        if escaped:
            escaped = False
        elif ch == "\\" and quoted:
            escaped = True
        elif ch == '"':
            quoted = not quoted
        elif ch == ";" and not quoted:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    return parts


def nix_list(path: list[str]) -> str:
    """A Nix list of strings; JSON string escapes are Nix string escapes, and a segment has no `${`."""
    return "[ " + " ".join(json.dumps(x) for x in path) + " ]"


def split(path: str) -> list[str]:
    return [s.strip('"') for s in re.findall(SEGMENT, path)]


def scope(raw: str, host_dir: str) -> tuple[bool, str]:
    """`git diff --raw` output: only added or modified regular .nix files under hosts/<host_dir>/ or modules/, outside
    pi-nix's own directory, and no test or check file."""
    roots = (f"hosts/{host_dir}/",) + ALLOWED_ROOTS
    entries = [line.split("\t") for line in raw.splitlines() if line.startswith(":")]
    if not entries:
        return False, "the diff is empty"
    done = []
    for meta, *paths in entries:
        fields = meta.split()
        new_mode, status, path = fields[1], fields[4], paths[-1]
        if status[0] not in "AM":
            return False, f"only added or modified files, not {status} {path}"
        if new_mode != "100644":
            return False, f"only regular files, not mode {new_mode} on {path}"
        if not path.endswith(".nix"):
            return False, f"only .nix files, not {path}"
        if path.startswith(FORBIDDEN):
            return False, f"pi-nix may not change {path} (forbidden: {', '.join(FORBIDDEN)})"
        if not path.startswith(roots):
            return False, f"only {' and '.join(roots)} may change, not {path}"
        if TEST_NAME.search(path):
            return False, f"no test or check file may change: {path}"
        done.append(f"{status[0]} {path}")
    return True, ", ".join(done)


def same(a: object, b: object) -> bool:
    """JSON equality with types: true is not 1, 1 is not 1.0."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def outcome(moved: bool, refactor: bool) -> str:
    """What a passing gate opens: ready when the host changed, draft when it did not and no refactor was asked;
    a refactor that moved the host fails."""
    if refactor:
        return "fail" if moved else "ready"
    return "ready" if moved else "draft"


def guards(base: dict, head: dict, target: str) -> list[str]:
    """Per host: fewer assertions, a sam.checks entry gone or with another drvPath, or a new entry outside the target
    host is a finding. pi-nix may not touch checks; enabling a module may add one to the target."""
    out = []
    for host, b in sorted(base.items()):
        h = head.get(host)
        if h is None:
            out.append(f"{host} is gone")
            continue
        if h["assertions"] < b["assertions"]:
            out.append(f"{host}: assertions {b['assertions']} -> {h['assertions']}")
        for name, drv in sorted(b["checks"].items()):
            if name not in h["checks"]:
                out.append(f"{host}: sam.checks.{name} gone")
            elif h["checks"][name] != drv:
                out.append(f"{host}: sam.checks.{name} changed")
        for kind, label in (("asserts", "assertions"), ("warns", "warnings")):
            if kind not in b:
                continue
            bk, hk = b[kind], h.get(kind, {"prio": None, "files": {}})
            if hk["prio"] != bk["prio"]:
                out.append(f"{host}: {label} priority {bk['prio']} -> {hk['prio']} (an override)")
            for f, n in sorted(bk["files"].items()):
                if f not in hk["files"]:
                    out.append(f"{host}: {label} from {f} gone")
                elif hk["files"][f] < n:
                    out.append(f"{host}: {label} from {f} {n} -> {hk['files'][f]}")
        added = sorted(set(h["checks"]) - set(b["checks"]))
        if added and host != target:
            out.append(f"{host}: sam.checks added {', '.join(added)}")
    return out


def tripwire(diff: str) -> list[str]:
    """Every line, context included, of each hunk that changes something, when it touches assertions or checks:
    a changed condition below a bare `assertion =` is in the same hunk (read with -U8)."""
    hits: list[str] = []
    path, hunk = "", []

    def flush() -> None:
        if any(ln[:1] in "+-" for ln in hunk):
            hits.extend(f"{path}: {ln[:100]}" for ln in hunk if TRIPWIRE.search(ln))

    for line in diff.splitlines():
        if line.startswith(("diff --git", "@@")):
            flush()
            hunk = []
            continue
        if line.startswith(("+++ ", "--- ")):
            path = line[6:] if line[4:6] in ("a/", "b/") else path
            continue
        hunk.append(line)
    flush()
    return hits


def wants_refactor(request: str) -> bool:
    """The request asks for a refactor: the word, without a negation in the three words before it."""
    for m in re.finditer(r"\brefactor", request, re.IGNORECASE):
        before = " ".join(request[: m.start()].split()[-3:])
        if not NEGATION.search(before):
            return True
    return False


def neutral(text: str) -> str:
    """Model text made inert in Markdown: no code spans, table cells, issue references or mentions."""
    text = text.replace("`", "'").replace("|", "/")
    text = re.sub(r"#(\d)", r"# \1", text)
    return text.replace("@", "(at)")


def fence(text: str) -> str:
    """Model text for a PR body, neutral and inside a code fence."""
    return f"```text\n{neutral(text)}\n```"


def shown(clauses: list[Clause], held: list[bool], actual: list) -> str:
    """The evaluated value of each option clause that does not hold, so the model can correct its clause."""
    lines = [
        f"\n  {c.kind} {'.'.join(c.path)} evaluates to {json.dumps(v)[:400]}"
        for c, h, v in zip(clauses, held, actual)
        if not h and c.kind == "option"
    ]
    return "".join(lines)


def secrets(diff: str) -> list[str]:
    return [ln[:80] for ln in diff.splitlines() if ln.startswith("+") and SECRET.search(ln)]


def judge(clauses: list[Clause], base: list[bool], head: list[bool], moved: bool) -> tuple[bool, str]:
    """Each clause must hold at head; when the host moved, none but `absent` may already hold at base, and one must
    be new. When it did not move, parity has proven the configuration unchanged and the clauses only have to hold."""
    if not clauses:
        return False, "Pi stated no VERIFY clause"
    failed = [str(c) for c, h in zip(clauses, head) if not h]
    if failed:
        return False, f"does not hold with the change: {'; '.join(failed)}"
    if not moved:
        return True, "all hold; the host's build is unchanged"
    stale = [str(c) for c, b in zip(clauses, base) if b and c.kind != "absent"]
    if stale:
        return False, f"already held without the change, so it proves nothing: {'; '.join(stale)}"
    if all(b for b in base):
        return False, "every clause already held without the change"
    return True, "all hold, and the new ones did not before"


def parity(out: str, host: str, hosts: list[str]) -> tuple[bool, str, bool]:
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
        return False, f"parity printed no line for {', '.join(sorted(missing))}:\n{tail(out)}", False
    if moved - {host}:
        return False, f"parity: moved {sorted(moved)}, only {host} may:\n{tail(out)}", False
    return True, (f"only {host} moved" if moved else "no host moved"), bool(moved)


def worktree(ref: str | None, sha: str) -> str:
    """A fresh worktree on acer at sha, fetched from origin's ref first unless ref is None (already there)."""
    fetch = f"git fetch -q origin {shlex.quote(ref)}\n" if ref else ""
    return acer(
        f"cd ~/nixos-config && {fetch}"
        f'wt=$(mktemp -d /tmp/pi-nix.XXXXXX) && git -c core.hooksPath=/dev/null worktree add -q --detach "$wt" {sha} && echo "$wt"\n'
    ).stdout.strip()


def drop(wt: str) -> None:
    acer(f"git -C ~/nixos-config worktree remove --force {shlex.quote(wt)}", check=False)


def evaluate(wt: str, host: str, clauses: list[Clause], seen: list | None = None) -> tuple[str, list[bool]]:
    """The host's toplevel drvPath and, per clause, whether it holds in that tree."""
    items = " ".join(f"{{ kind = {json.dumps(c.kind)}; path = {nix_list(c.path)}; }}" for c in clauses)
    expr = f"""c: let
  lib = c.pkgs.lib;
  probe = i: if i.kind == "package" then {{ drv = (lib.attrByPath i.path null c.pkgs).drvPath or null; }}
    else {{ present = lib.hasAttrByPath i.path c.config;
      value = if i.kind == "option" && lib.hasAttrByPath i.path c.config then lib.attrByPath i.path null c.config else null; }};
in {{ drvPath = c.config.system.build.toplevel.drvPath; probes = map probe [ {items} ]; }}"""
    out = acer(
        f"cd {shlex.quote(wt)} && err=$(mktemp /tmp/pi-nix-eval.XXXXXX)\n"
        f'nix eval --json .#nixosConfigurations.{host} --apply {shlex.quote(expr)} 2>"$err" || {{ tail -30 "$err"; rm -f "$err"; exit 1; }}\n'
        'rm -f "$err"\n'
    )
    res = json.loads(out.stdout)
    drv = res["drvPath"]
    need = [p["drv"] for c, p in zip(clauses, res["probes"]) if c.kind == "package" and p["drv"]]
    closure: set[str] = set()
    if need:
        closure = set(acer(f"nix-store -qR {shlex.quote(drv)}").stdout.split())
    held = []
    if seen is not None:
        seen[:] = [p.get("value") if p.get("present", True) else "<absent>" for p in res["probes"]]
    for c, p in zip(clauses, res["probes"]):
        if c.kind == "package":
            held.append(p["drv"] is not None and p["drv"] in closure)
        elif c.kind == "absent":
            held.append(not p["present"])
        else:
            held.append(p["present"] and same(p["value"], c.value))
    return drv, held


def guarded(wt: str) -> dict:
    """Per host: assertion count, sam.checks drvPaths, and for assertions and warnings the winning priority and the
    count of definitions per declaring file (store prefix cut, so base and head compare)."""
    expr = """cs: builtins.mapAttrs (_: c: let
  per = o: {
    prio = o.highestPrio;
    defs = map (d: { file = toString d.file; n = if builtins.isList d.value then builtins.length d.value else 1; })
      o.definitionsWithLocations;
  };
in {
  assertions = builtins.length c.config.assertions;
  checks = builtins.mapAttrs (_: d: d.drvPath) (c.config.sam.checks or { });
  asserts = per c.options.assertions;
  warns = per c.options.warnings;
}) cs"""
    raw = json.loads(
        acer(f"cd {shlex.quote(wt)} && nix eval --json .#nixosConfigurations --apply {shlex.quote(expr)}").stdout
    )
    for host in raw.values():
        for kind in ("asserts", "warns"):
            files: dict[str, int] = {}
            for d in host[kind].pop("defs"):
                name = d["file"].split("-source/", 1)[-1]
                files[name] = files.get(name, 0) + d["n"]
            host[kind]["files"] = files
    return raw


def target(repo: str, base: str, request: str = "", host: str = "", find: bool = True) -> Target:
    """Facts about one host at base, read on acer: the host named in the request, or given."""
    wt = worktree("main", base)
    try:
        hosts = json.loads(acer(f"cd {wt} && nix eval --json .#nixosConfigurations --apply builtins.attrNames").stdout)
        host = host or host_in(request, hosts)
        if not HOST_NAME.fullmatch(host) or host not in hosts:
            raise Refused(f"{host} is no nixosConfiguration; hosts: {', '.join(hosts)}")
        log(f"base {base[:12]}; reading {host} on {ACER}")
        has = shlex.quote(f"c: c ? {json.dumps(f'deploy-activate-{host}')}")
        has_check = json.loads(acer(f"cd {wt} && nix eval --json .#checks.x86_64-linux --apply {has}").stdout)
        host_dir = json.loads(
            acer(f"cd {wt} && nix eval --json .#nixosConfigurations.{host}.config.networking.hostName").stdout
        )
        base_drv = evaluate(wt, host, [])[0]
        tools = acer(
            f"cd {wt} && mkdir -p ~/.cache/pi-nix && nix build --inputs-from . --out-link ~/.cache/pi-nix/tools "
            "--print-out-paths nixpkgs#nixfmt nixpkgs#statix nixpkgs#deadnix"
        ).stdout.split()
        nix_find = build_find(wt, host, base) if find else ""
    finally:
        drop(wt)
    return Target(host, host_dir, base, base_drv, nix_find, tools, has_check, hosts)


def origin_main(repo: str) -> str:
    base = run(["git", "-C", repo, "ls-remote", "origin", "refs/heads/main"]).stdout.split()[0]
    run(["git", "-C", repo, "fetch", "-q", "origin", "main"])
    return base


def prepare(repo: str, request: str) -> Target:
    request = request.strip()
    if not request or len(request) > MAX_REQUEST:
        raise Refused(f"the request must be 1 to {MAX_REQUEST} characters")
    return target(repo, origin_main(repo), request=request)


def build_find(wt: str, host: str, base: str) -> str:
    source = Path(NIX_FIND).read_text()
    expr = f"""let
  f = builtins.getFlake (toString ./.);
  c = f.nixosConfigurations.{host};
  pkgs = c.pkgs;
  opts = (pkgs.nixosOptionsDoc {{
    options = builtins.removeAttrs c.options [ "_module" ];
    warningsAreErrors = false;
    transformOptions = o: builtins.removeAttrs o [ "default" "example" ];
  }}).optionsJSON;
in pkgs.writers.writePython3Bin "nix-find" {{ doCheck = false; }} (builtins.replaceStrings
  [ "@options@" "@packages@" "@host@" ]
  [ "${{opts}}/share/doc/nixos/options.json" (builtins.getEnv "PI_NIX_PACKAGES") "{host}" ]
  (builtins.readFile ./nix-find.py))"""
    return (
        acer(
            f"cd {wt}\n"
            f"cat > nix-find.py <<'PI_NIX_EOF'\n{source}PI_NIX_EOF\n"
            "nixpkgs=$(nix eval --raw --impure --expr '(builtins.getFlake (toString ./.)).inputs.nixpkgs.outPath')\n"
            'link=~/.cache/pi-nix/packages-$(basename "$nixpkgs")\n'
            'if [ ! -e "$link" ]; then\n'
            "  t=$(mktemp)\n"
            '  nix-env -f "$nixpkgs" -qaP --json --meta 2>/dev/null'
            ' | jq -c \'[to_entries[] | [.key, .value.version, (.value.meta.description // "")]]\' > "$t"\n'
            '  p=$(nix store add-file --name pi-nix-packages.json "$t") && rm -f "$t"\n'
            '  nix-store --realise --add-root "$link" "$p" >/dev/null\n'
            "fi\n"
            'export PI_NIX_PACKAGES=$(readlink -f "$link")\n'
            f"nix build --impure --print-out-paths --out-link ~/.cache/pi-nix/find-{host}-{base[:12]} --expr {shlex.quote(expr)}\n"
        ).stdout.split()[-1]
        + "/bin/nix-find"
    )


def prompt(repo: str, t: Target, request: str) -> str:
    guide = run(["git", "-C", repo, "show", f"{t.base}:docs/nix-modules.md"]).stdout
    return f"""{SYSTEM}

Request: {request}

Target host: {t.host} (flake attribute); its files are under hosts/{t.host_dir}/. Base: origin/main {t.base}.

Read-only lookups, built for {t.host} at that base:
- `{t.find} options REGEX`: option names and descriptions declared on {t.host} (only modules it imports; search the repository for the others)
- `{t.find} option NAME`: one option's type, description and declaring files
- `{t.find} packages REGEX`: the pinned nixpkgs packages (attribute, version, description)
- the repository itself: rg, grep, read. There is no internet and no nix evaluation here.

Rules:
- Change only files under hosts/{t.host_dir}/ and modules/. Never touch secrets, docs, scripts, flake or devenv files.
- Your final reply is one line ending with `VERIFY:` and clauses separated by `;`, each one of
  `option <path> = <JSON value>`, `option <path> absent`, `package <nixpkgs attribute>`
  (an option clause reads {t.host}'s evaluated config by attribute path, so quote names such as
  `systemd.services."foo".enable`; `absent` means that path does not exist in the config; a package must end up in
  {t.host}'s build closure). pi-nix evaluates them on {t.host} after your run: they must
  hold with your change and, when {t.host}'s configuration changes, must not already hold without it. Name what
  proves the request is done, not something easy.
- You do not need to run git commit.

The guide (docs/nix-modules.md):

{guide}
The check is appended below. It must print `ok` and exit 0; run it from the repository root.
"""


def guest_check(t: Target) -> str:
    bins = ":".join(f"{p}/bin" for p in t.tools)
    allowed = f"^(hosts/{re.escape(t.host_dir)}/|modules/)"
    return (
        f"export PATH={bins}:$PATH; set -e; B={t.base}; "
        "s=$({ git diff --name-only $B; git ls-files -o --exclude-standard; } | sort -u); "
        "[ -n \"$s\" ] || { echo 'ok (no change: say in your reply why the request cannot be done)'; exit 0; }; "
        f"o=$(printf '%s\\n' $s | grep -Ev {shlex.quote(allowed)} || true); "
        '[ -z "$o" ] || { echo "out of scope: $o"; exit 1; }; '
        'n=$(for f in $s; do [ -f "$f" ] && [[ $f == *.nix ]] && echo "$f"; done); '
        '[ -z "$n" ] || { nixfmt --check $n; statix check; deadnix --fail $n; }; '
        "echo ok"
    )


LANE = re.compile(r"([A-Za-z0-9_-]+) \(lane model (local|auto)\):")


def gateway_status() -> dict:
    try:
        with urllib.request.urlopen(f"{GATEWAY_ADMIN}/status", timeout=10) as r:
            status = json.load(r)
    except (OSError, ValueError) as e:
        raise Unavailable(f"acer's gateway status is unreachable ({e}); nothing was run") from e
    return status if isinstance(status, dict) else {}


def paddock_reason(status: dict) -> str | None:
    """None when the gateway reports an asus-paddock model ready, else why not."""
    states = [m["health"]["state"] for m in status.get("models", []) if m["model"].startswith(PADDOCK_PROVIDER)]
    if states == ["ready"]:
        return None
    return f"Paddock is not ready on acer's gateway ({states or 'not listed'}); asus serves it only in its power window ({PADDOCK_WINDOW})"


def paddock_served() -> list[str]:
    served = acer(f"curl -fsS -m 5 {PADDOCK}/v1/models", check=False)
    return [] if served.returncode else [d["id"] for d in json.loads(served.stdout).get("data", [])]


def lane_model(status: dict, served: list[str]) -> str:
    """local while Paddock is ready and serves MODEL, auto (the free cloud tiers) while it is off or serves nothing (for
    about a minute after it stops, the gateway still reports it ready); another model on the GPU is refused, as an A/B
    arm pi-nix was not meant for."""
    if paddock_reason(status) is not None or not served:
        return "auto"
    if not any(MODEL in i for i in served):
        raise Unavailable(f"Paddock serves {served or 'nothing'}, not {MODEL}: another model holds the GPU")
    return "local"


def lane_of(stdout: str) -> tuple[str, str | None]:
    """agent-run's first line: its slot and the lane's model (local or auto), None from an agent-run without it."""
    first = stdout.strip().splitlines()[0] if stdout.strip() else ""
    if m := LANE.match(first):
        return m[1], m[2]
    slot, sep, _ = first.partition(":")
    if not sep or not re.fullmatch(r"[A-Za-z0-9_-]+", slot.strip()):
        raise Refused(f"agent-run printed no slot: {first[:200]!r}")
    return slot.strip(), None


def lane_models_ok(models: list[str], lane: str | None) -> str | None:
    """None when the run's models fit its lane: Paddock's MODEL for local (and for an unknown lane), any model the
    gateway's free tiers chose for auto."""
    if not models:
        return f"models {models}"
    if lane == "auto":
        return None
    if any(not (m.startswith("paddock/") and MODEL in m) for m in models):
        return f"models {models} on the {lane or 'local'} lane"
    return None


def paddock_requests() -> int:
    """asus-paddock's request count today on acer's gateway, 0 when unreadable."""
    try:
        with urllib.request.urlopen(f"{GATEWAY_ADMIN}/status", timeout=10) as r:
            models = json.load(r).get("models", [])
    except (OSError, ValueError):
        return 0
    return sum(m.get("today", {}).get("requests", 0) for m in models if m["model"].startswith(PADDOCK_PROVIDER))


def agent_run(rev: str, run_id: str, text: str, check: str, auto: bool = False) -> dict:
    status = gateway_status()
    reason = paddock_reason(status)
    expected = "auto" if auto else lane_model(status, paddock_served() if reason is None else [])
    log(f"{reason or 'Paddock is ready'}: agent-run's lane should run {expected}")
    start = int(time.time())
    force = expected == "auto" and reason is None
    proc = run(
        SSH + [f"deploy@{ACER}", f"sudo -n agent-run{' --auto' * force} {REPO} {rev} {run_id} {shlex.quote(check)}"],
        stdin=text,
        check=False,
    )
    if proc.returncode:
        raise Unavailable(f"agent-run refused: {tail(proc.stderr, 5)}")
    slot, lane = lane_of(proc.stdout)
    log(f"Pi is running in {slot} on {ACER} as pool/{run_id}, lane model {lane or 'not stated'}")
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
    result["lane"] = lane
    return result


def lane_run(rev: str, run_id: str, text: str, check: str) -> tuple[str, dict]:
    """agent_run, once more on auto as run_id + "a" when the local lane's Paddock was shutting down under it."""
    result = agent_run(rev, run_id, text, check)
    if not (
        result.get("lane") == "local"
        and result.get("status") in ("failed", "error")
        and result.get("pi_tokens") == 0
        and "server is shutting down" in str(result.get("summary") or "")
    ):
        return run_id, result
    log(f"{run_id}: Paddock shut down under the local lane; the same attempt runs again on auto")
    return run_id + "a", agent_run(rev, run_id + "a", text, check, auto=True)


def gate(repo: str, t: Target, run_id: str, result: dict, request: str) -> Gate:
    g = Gate(False)
    models = result.get("models") or []

    def fail(step: str, why: str) -> Gate:
        g.rows.append((step, "FAIL"))
        g.failure = f"{step}: {why}"
        return g

    lane = result.get("lane")
    if why := lane_models_ok(models, lane):
        return fail("lane model", why)
    g.rows.append((f"lane model ({lane or 'local'})", ", ".join(models)))
    if result.get("status") != "passed":
        return fail("in-guest check", f"Pi's run ended {result.get('status')}: {result.get('summary', '')}")
    g.rows.append(
        ("in-guest check (scope, nixfmt, statix, deadnix)", f"passed, {result.get('rounds')} round(s)")
    )
    summary = str(result.get("summary") or "")
    try:
        clauses = parse_verify(summary)
    except ValueError as e:
        return fail("VERIFY", str(e))
    if run(["git", "-C", repo, "fetch", "-q", "origin", f"pool/{run_id}"], check=False).returncode:
        g.declined = not clauses
        return fail("change", f"Pi changed nothing; its reply: {summary[:300]}")
    g.head = run(["git", "-C", repo, "rev-parse", "FETCH_HEAD"]).stdout.strip()
    return check_tree(repo, t, g, clauses, request, f"pool/{run_id}", summary)


def check_tree(repo: str, t: Target, g: Gate, clauses: list[Clause], request: str, ref: str | None, said: str) -> Gate:
    """The gate from scope on, for the tree at g.head (in repo, and on acer after fetching ref)."""

    def fail(step: str, why: str) -> Gate:
        g.rows.append((step, "FAIL"))
        g.failure = f"{step}: {why}"
        return g

    g.verify = "; ".join(map(str, clauses))
    ok, why = scope(
        run(["git", "-C", repo, "diff", "--no-textconv", "--raw", "--no-abbrev", t.base, g.head]).stdout, t.host_dir
    )
    if not ok:
        g.declined = why == "the diff is empty" and not clauses
        return fail("scope", why)
    g.rows.append(("scope", why))
    diff = run(["git", "-C", repo, "diff", "--no-ext-diff", "--no-textconv", f"-U{CONTEXT}", t.base, g.head]).stdout
    found = secrets(diff)
    if found:
        return fail("no secrets", f"{len(found)} added line(s) look like a key or token")
    touched = tripwire(diff)
    if touched:
        return fail("assertions and checks untouched", "; ".join(touched[:5]))
    g.rows.append(("no secrets; assertions and checks untouched", "ok"))
    if not clauses:
        return fail("VERIFY", f"no VERIFY clause was stated; the reply: {said[:300]}")
    wt = worktree(ref, g.head)
    try:
        try:
            actual: list = []
            g.head_drv, held = evaluate(wt, t.host, clauses, actual)
        except RuntimeError as e:
            return fail(f"{t.host} evaluates", tail(str(e)))
        lints = acer(f"cd {wt} && git fetch -q origin main && devenv tasks run {LINTS} 2>&1", check=False)
        if lints.returncode:
            return fail("repo lints", tail(lints.stdout))
        g.rows.append(("repo lints", LINTS.replace("nixos:", "")))
        par = acer(f"cd {wt} && flock -o /run/work-locks/heavy-work.lock just parity {t.base} 2>&1", check=False)
        ok, why, moved = parity(par.stdout, t.host, t.hosts)
        if not ok:
            return fail("parity", why)
        g.rows.append(("drvPath parity, heavy lock", why))
        after = guarded(wt)
        if ref is None and t.has_check:
            built = acer(
                f"cd {wt} && nix build --no-link .#checks.x86_64-linux.deploy-activate-{t.host} 2>&1", check=False
            )
            if built.returncode:
                return fail(f"build deploy-activate-{t.host} on {ACER}", tail(built.stdout))
            g.rows.append((f"build deploy-activate-{t.host} on {ACER}", "success"))
    finally:
        drop(wt)
    bwt = worktree("main", t.base)
    try:
        _, before = evaluate(bwt, t.host, clauses)
        lost = guards(guarded(bwt), after, t.host)
    finally:
        drop(bwt)
    if lost:
        return fail("assertions and sam.checks kept", "; ".join(lost))
    g.rows.append(("assertions and sam.checks kept, every host", "no drop"))
    g.outcome = outcome(moved, wants_refactor(request))
    if g.outcome == "fail":
        return fail("refactor", f"the request asks for a refactor, but {t.host}'s configuration changed")
    ok, why = judge(clauses, before, held, moved)
    if not ok:
        return fail("VERIFY", why + shown(clauses, held, actual))
    g.rows.append((f"VERIFY on {t.host}: {g.verify}", why))
    if t.has_check and ref is not None:
        cc = run(["just", "check-commit", g.head, f"deploy-activate-{t.host}"], cwd=repo, check=False)
        if cc.returncode:
            return fail(f"check-commit deploy-activate-{t.host}", tail(cc.stdout + cc.stderr))
        g.rows.append((f"check-commit deploy-activate-{t.host}", f"success on {g.head[:12]}"))
    elif not t.has_check:
        g.rows.append((f"check-commit deploy-activate-{t.host}", "no such check (not an x86 deploy node)"))
    g.ok = True
    return g


def open_pr(repo: str, t: Target, request: str, g: Gate, tag: str, model: str, reply: str, origin: str) -> str:
    branch = f"pi-nix/{t.host}-{tag}-{time.strftime('%H%M%S')}"
    plain = re.sub(r"[#@`]", "", " ".join(request.split()))
    title = f"{t.host}: " + ("no configuration change" if g.outcome == "draft" else plain)
    title = title[:72]
    why = f"Why: the owner asked pi-nix: {plain[:200]}; Pi on {model} made it and the gate passed."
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
    draft, note = g.outcome == "draft", ""
    if draft:
        note = f"\n**No configuration change: {t.host}'s build is identical to base and the request did not ask for a refactor, so this PR is a draft.**\n"
    if t.has_check:
        cc = run(["just", "check-commit", sha, f"deploy-activate-{t.host}"], cwd=repo, check=False)
        if cc.returncode:
            draft = True
            note += f"\n**check-commit on this head failed, so this PR is a draft:**\n```\n{tail(cc.stdout + cc.stderr, 15)}\n```\n"
    table = "\n".join(f"| {neutral(a)} | {neutral(b)} |" for a, b in g.rows)
    body = f"""Request:
{fence(request)}

{why}

Pi's reply (model text, not checked):
{fence(reply[:600])}

{origin} Gated commit {g.head}; this head {sha} has the same tree ({gated}).
{note}
## Gate (pi-nix, on {ACER})

| step | result |
|---|---|
{table}

Limit: {LIMIT_NOTE}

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


CHAT = """You are the nixos-config Nix expert, chatting with the repository's owner in a fresh worktree of
nixos-config at origin/main. Understand what they ask, look things up, propose the smallest clean change in the style of
the guide below, and make it when they agree. No refactors they did not ask for, no comments.

Tools:
- nix_find(host, kind, query): kind `options` (regex over option names and descriptions declared on that host),
  `option` (one option's type, description, declaring files) or `packages` (regex over the pinned nixpkgs). The first
  call for a host takes about a minute.
- nix_gate(host, verify): the deterministic gate on acer over this worktree's diff against its base: scope (only
  added or modified .nix files under hosts/<dir>/ and modules/), lints, parity (no other host moves), assertion and
  check guards, check-commit, and your VERIFY clauses. It takes several minutes; call it when the change is done.
- The repository: rg, grep, read. Read docs/nix-modules.md (the module house style) before your first change;
  CLAUDE.md at the root is the long repo guide, grep it for what you need.
- Do not run nix eval or nix build here (this is lenovo, which must not evaluate or build); nix_gate evaluates on
  acer and shows the evaluated value of an option clause that does not hold.

When a change is done, end your reply with `VERIFY:` and clauses separated by `;`, each one of
`option <path> = <JSON value>`, `option <path> absent`, `package <nixpkgs attribute>`: an option clause reads the
host's evaluated config by attribute path (quote names such as `systemd.services."foo".enable`); a package must end up
in the host's build closure. Name what proves the request, not something easy. The owner runs /gate <host> or
/pr <host> to check it and open a pull request; never commit, push or open PRs yourself. Never repeat a tool call
whose result you already have."""


def chat_state(wt: str) -> tuple[str, str]:
    """The base and stamp pi-nix recorded for a chat worktree."""
    base = os.environ.get("PI_NIX_BASE") or run(["git", "-C", wt, "merge-base", "HEAD", "origin/main"]).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise Refused(f"not a commit: {base!r}")
    stamp = os.environ.get("PI_NIX_STAMP") or time.strftime("%Y%m%d-%H%M%S")
    return base, stamp


def snapshot_commit(wt: str, base: str) -> str:
    """A commit of the worktree's tracked and untracked files on top of base, built in a private index, so the
    worktree's own index, branch and files are untouched."""
    with tempfile.TemporaryDirectory(prefix="pi-nix-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": f"{tmp}/index"}
        subprocess.run(["git", "-C", wt, "read-tree", base], env=env, check=True)
        subprocess.run(["git", "-C", wt, "add", "-A"], env=env, check=True)
        tree = subprocess.run(
            ["git", "-C", wt, "write-tree"], env=env, check=True, capture_output=True, text=True
        ).stdout.strip()
    if tree == run(["git", "-C", wt, "rev-parse", f"{base}^{{tree}}"]).stdout.strip():
        return base
    return run(
        ["git", "-C", wt, "commit-tree", tree, "-p", base, "-m", "pi-nix chat snapshot", "-m", "Why: gate input."]
    ).stdout.strip()


def snapshot(wt: str, base: str, stamp: str) -> str:
    """snapshot_commit, sent to acer as refs/pi-nix/<stamp> through a bundle."""
    sha = snapshot_commit(wt, base)
    ref = f"refs/pi-nix/{stamp}"
    run(["git", "-C", wt, "update-ref", ref, sha])
    if sha != base:
        with tempfile.TemporaryDirectory(prefix="pi-nix-bundle-") as tmp:
            run(["git", "-C", wt, "bundle", "create", "-q", f"{tmp}/b", ref, f"^{base}"])
            remote = f"/tmp/pi-nix-{stamp}.bundle"
            run(["scp", "-q", "-o", "BatchMode=yes", f"{tmp}/b", f"{ACER}:{remote}"])
            acer(
                f"cd ~/nixos-config && git fetch -q origin main && git fetch -q -f {remote} {ref}:{ref}; rm -f {remote}"
            )
    return sha


def chat_gate(host: str, verify: str, request: str, pr: bool) -> int:
    wt = run(["git", "rev-parse", "--show-toplevel"]).stdout.strip()
    base, stamp = chat_state(wt)
    clauses = parse_verify(verify if "VERIFY:" in verify else f"VERIFY: {verify}") if verify.strip() else []
    t = target(wt, base, host=host, find=False)
    g = Gate(False)
    g.head = snapshot(wt, base, stamp)
    served = paddock_requests() - int(os.environ.get("PI_NIX_PADDOCK_START", "0") or 0)
    model = f"homelab/{os.environ.get('PI_NIX_MODEL') or 'local'}"
    g.rows.append((
        "model",
        f"{model}; the gateway's asus-paddock served {served} requests since this chat started",
    ))
    if g.head == base:
        print("nothing to gate: the worktree has no change against its base")
        return 1
    try:
        g = check_tree(wt, t, g, clauses, request or f"chat change on {host}", None, verify)
    finally:
        run(["git", "-C", wt, "update-ref", "-d", f"refs/pi-nix/{stamp}"], check=False)
        acer(f"git -C ~/nixos-config update-ref -d refs/pi-nix/{stamp}", check=False)
    print("\n".join(f"{step}: {res}" for step, res in g.rows))
    if not g.ok:
        print(f"GATE FAILED: {g.failure}")
        return 1
    print("GATE PASSED" + (" (no configuration change: a PR would be a draft)" if g.outcome == "draft" else ""))
    if pr:
        origin = (
            f"Pi chat `{stamp}` on lenovo (pi-nix), model {model} ({served} asus-paddock requests through acer's "
            "gateway since the chat started). The chat model ran with the owner's shell: this gate verifies a wrong "
            "model's change, not a hostile one."
        )
        print(open_pr(wt, t, request or f"chat change on {host}", g, f"chat-{stamp}", model, verify, origin))
    return 0


def valid_find(host: str, kind: str) -> None:
    """Refuse before anything reaches a shell: a host name shape and a known kind."""
    if not HOST_NAME.fullmatch(host):
        raise Refused(f"not a host name: {host!r}")
    if kind not in FIND_KINDS:
        raise Refused(f"kind must be one of {', '.join(FIND_KINDS)}")


def find(host: str, kind: str, query: str) -> int:
    valid_find(host, kind)
    wt = run(["git", "rev-parse", "--show-toplevel"], check=False).stdout.strip() or os.getcwd()
    base, _ = chat_state(wt)
    have = acer(
        f"readlink -f .cache/pi-nix/{shlex.quote(f'find-{host}-{base[:12]}')}/bin/nix-find 2>/dev/null || true"
    ).stdout.strip()
    if not have:
        have = target(wt, base, host=host).find
    out = acer(f"{shlex.quote(have)} {shlex.quote(kind)} {shlex.quote(query)}", check=False)
    print(out.stdout + out.stderr, end="")
    return out.returncode


def chat(repo: str) -> int:
    status = gateway_status()
    model = lane_model(status, paddock_served() if paddock_reason(status) is None else [])
    if model == "auto":
        log(f"{paddock_reason(status) or 'Paddock serves nothing'}: the chat runs on the gateway's free cloud tiers (homelab/auto)")
    base = origin_main(repo)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    wt = STATE / "chats" / stamp
    agent = STATE / "chats" / f"{stamp}.agent"
    branch = f"pi-nix/chat-{stamp}"
    wt.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "-C", repo, "worktree", "add", "-q", "-b", branch, str(wt), base])
    agent.mkdir(parents=True)
    for src, name in ((PI_MODELS, "models.json"), (PI_SETTINGS, "settings.json")):
        (agent / name).write_text(Path(src).read_text())
    system = agent / "pi-nix-system.md"
    system.write_text(CHAT)
    env = {k: v for k, v in os.environ.items() if k in CHAT_ENV}
    env.update(
        PI_NIX_PADDOCK_START=str(paddock_requests()),
        PI_CODING_AGENT_DIR=str(agent),
        PI_NIX_BASE=base,
        PI_NIX_STAMP=stamp,
        PI_NIX_MODEL=model,
        PI_NIX_SELF=os.path.realpath(sys.argv[0]),
        PI_SKIP_VERSION_CHECK="1",
        PI_TELEMETRY="0",
    )
    log(f"chat worktree {wt} on branch {branch}, base origin/main {base[:12]}; model homelab/{model}")
    argv = ["pi", "--no-extensions", "-e", PI_EXTENSION, "--no-skills", "--no-prompt-templates", "--no-mcp"]
    argv += ["--append-system-prompt", str(system), "--model", f"homelab/{model}", "--models", f"homelab/{model}"]
    argv += ["--session-dir", str(STATE / "sessions")]
    rc = subprocess.run(argv + sys.argv[2:], cwd=wt, env=env, check=False).returncode
    run(["git", "-C", repo, "update-ref", "-d", f"refs/pi-nix/{stamp}"], check=False)
    changed = run(["git", "-C", str(wt), "status", "--porcelain"]).stdout.strip()
    ahead = run(["git", "-C", str(wt), "rev-list", "--count", f"{base}..HEAD"]).stdout.strip()
    if not changed and ahead == "0":
        run(["git", "-C", repo, "worktree", "remove", "--force", str(wt)])
        run(["git", "-C", repo, "branch", "-D", branch])
        shutil.rmtree(agent, ignore_errors=True)
        log("no change: the chat worktree and branch are removed")
    else:
        log(f"kept: {wt} (branch {branch}); remove it with: git -C {repo} worktree remove {wt}")
    return rc


def oneshot_args(argv: list[str], repo: str) -> argparse.Namespace:
    """`-p` with the request anywhere, before or after `--no-pr`."""
    ap = argparse.ArgumentParser(
        prog="pi-nix",
        usage="pi-nix [-h] [chat | find | gate | pr | -p] ...",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("-p", "--print", action="store_true", required=True, help="run one request and exit")
    ap.add_argument("request", help="one request about one host, in plain words")
    ap.add_argument("--repo", default=repo)
    ap.add_argument("--no-pr", action="store_true", help="run and gate, report the result, open no PR")
    return ap.parse_args(argv)


def main() -> int:
    argv = sys.argv[1:]
    repo = os.environ.get("PI_NIX_REPO", str(Path.home() / "nixos-config"))
    try:
        if not argv or argv[0] == "chat":
            return chat(repo)
        if argv[0] == "find":
            if len(argv) != 4:
                raise Refused("usage: pi-nix find HOST options|option|packages QUERY")
            return find(argv[1], argv[2], argv[3])
        if argv[0] in ("gate", "pr"):
            ap = argparse.ArgumentParser(prog=f"pi-nix {argv[0]}")
            ap.add_argument("host")
            ap.add_argument("--verify", default="")
            ap.add_argument("--request", default="")
            g = ap.parse_args(argv[1:])
            return chat_gate(g.host, g.verify, g.request, argv[0] == "pr")
        a = oneshot_args(argv, repo)
        t = prepare(a.repo, a.request)
        log(f"lookups for {t.host}: {t.find}")
        text = prompt(a.repo, t, a.request)
        check = guest_check(t)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rev, extra = t.base, ""
        for attempt in (1, 2):
            run_id, result = lane_run(rev, f"pi-nix-{stamp}-{attempt}", text + extra, check)
            log(
                f"attempt {attempt}: Pi {result.get('status')}, {result.get('rounds')} round(s), "
                f"{result.get('elapsed_s')} s, models {result.get('models')}; reply: {str(result.get('summary'))[:400]}"
            )
            g = gate(a.repo, t, run_id, result, a.request)
            for step, res in g.rows:
                log(f"  {step}: {res}")
            if g.ok:
                if a.no_pr:
                    log(f"passed; --no-pr, so no PR. Pi's change: pool/{run_id} at {g.head}")
                    return 0
                origin = (
                    f"Pi run: agent-run `{run_id}` on {ACER}, {result.get('rounds')} round(s), "
                    f"{result.get('elapsed_s')} s, {result.get('pi_tokens')} tokens, branch `pool/{run_id}`."
                )
                model = ", ".join(result.get("models") or [])
                reply = str(result.get("summary") or "")
                print(open_pr(a.repo, t, a.request, g, run_id[-17:], model, reply, origin))
                return 0
            log(f"gate failed: {g.failure}")
            if g.declined:
                log("Pi changed nothing and stated no VERIFY: it declined the request, so there is no retry")
                return 1
            if g.head:
                rev = g.head
            extra = f"\n\nYour previous attempt failed the gate after the run. Fix exactly this:\n{g.failure}\n"
        log(f"stopped after one retry; no PR. Pi's attempts stay on pool/pi-nix-{stamp}-*")
        return 1
    except Refused as e:
        log(f"refused: {e}")
        return 2
    except Unavailable as e:
        log(str(e))
        return 3
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        log(f"error: {tail(str(e), 10)}")
        return 4


if __name__ == "__main__":
    sys.exit(main())
