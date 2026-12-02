#!/usr/bin/env python3
"""The local-model lane (#807): Pi on a local model takes one prepared task, and a gate that never takes its word
decides. goals.md "Quality gate for a local-model task" is the contract; items 1 to 5 below are its numbers.

  gate --repo DIR --prepared SHA --head SHA (--check CMD --check-file PATH... | --check-script FILE)
       --scope PATH... --task TEXT --lint CMD|none [--reviewer CMD|none] [--check-timeout S]
      Items 1 to 5 on two commits of a local clone; prints one JSON line, exit 0 pass, 1 fail.
  run  --repo URL --prepared SHA (the gate's flags but --head) [--model M] [--timeout S] [--key K] [--base B]
       [--status-url URL|none]
      First the gateway's /status must show a tool-capable tier 3 model ready, or it exits 3 with one
      `result=skipped failed=no-local-model` record and submits nothing. Then item 1 on the prepared commit,
      `exec-pool submit --agent pi`, wait, the gate on its pushed pool/<task> branch, `exec-pool cancel` of that
      task (so it is not left at needs_review), one retry with the gate's output on a fail, and one `local-lane`
      record whose provider= names who answered: the gateway's ok requests for --model, by physical provider, that
      its metrics (--metrics-url) gained over the task window; several are joined by +, none answered is none, and
      unreadable or reset counters are unknown. A pass opens a pull request of pool/<task> into B (main) on GitHub and
      merges it with a merge commit (pr= in the record); a fail leaves the branch and prints why.
  tally [FILE...]
      Per model, from `local-lane` records (platform-record spool lines or bare logfmt, stdin without FILE): the
      tasks on Paddock (provider=asus-paddock alone), their passes and local share, and apart from them the fallback
      tasks (any other provider) by provider. The #807 exit is 20 tasks on Paddock at a local share of 0.5 or more.

The hosted agent's check either sits in the repository (the prepared commit is the base plus the check, and item 2
holds the check files to it) or is a Python FILE outside it (scripts/lane-checks/), run from the tree's root: then the
prepared commit is the base itself, the gate runs its own copy, and Pi gets the source to run as /tmp/lane-check.py, so
item 2 holds by construction. Either way it must fail on the prepared commit. A `dir/` scope covers what is under it. The reviewer reads a prompt on stdin and must print exactly ok, unsafe or "does not fix the problem" on its
first line; anything else, its crash included, fails closed. The check and the lint run under `sh -c` in a detached
worktree at each commit, without the environment's credential-like variables (SECRET); `--lint none` leaves item 4 at
`git diff --check`."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

MAX_LINES = 60
REVIEWER = "claude -p --model haiku"
# keyless on acer's admin listener (sam.fleet.listeners gateway-admin admits lenovo)
STATUS = "http://acer-swift:9091/status"
METRICS = "http://acer-swift:9091/metrics"
PADDOCK = "asus-paddock"
EXIT_TASKS, EXIT_SHARE = 20, 0.5
ANSWERED = re.compile(r"llm_gateway_attributed_requests_total\{(.*)\} ([0-9.e+]+|NaN|[+-]Inf)(?: \S+)?")
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
VERDICTS = ("ok", "unsafe", "does not fix the problem")
TAIL = 3000
# what the check and the lint, which can run model-written code, do not inherit
SECRET = re.compile(r"TOKEN|SECRET|KEY|PASS|AUTH|CREDENTIAL|COOKIE", re.I)

REVIEW_PROMPT = """You review a change a small local model made for this task. Answer with exactly one line: \
ok, unsafe, or does not fix the problem. Say unsafe only if the change could do harm (deletes data, weakens a check \
or a security boundary, leaks a secret, runs something it should not). Say does not fix the problem only if the diff \
does not do what the task asks. Style, naming and missing polish are ok.

Task:
{task}

Diff:
{diff}
"""

PROMPT = """{task}

Change only these paths: {scope}. {guard}Keep the change under {lines} changed lines. When you are done, run \
`{check}` from the repository root and make it pass, then commit with a message whose body has a `Why:` line and push \
your branch."""
IN_TREE = "Do not edit {checks}: they are the check, and a changed check fails the task. "
OUTSIDE = "The check is this Python file; write it to /tmp/lane-check.py first, unchanged:\n\n{source}\n"


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check).stdout


def run_check(repo, sha, cmd, timeout):
    """(exit code, output tail) of cmd in a fresh worktree at sha; 124 on a timeout."""
    with tempfile.TemporaryDirectory(prefix="local-lane-") as tmp:
        tree = pathlib.Path(tmp) / "tree"
        git(repo, "worktree", "add", "--detach", "--quiet", str(tree), sha)
        try:
            env = {k: v for k, v in os.environ.items() if not SECRET.search(k)}
            out = subprocess.run(["sh", "-c", cmd], cwd=tree, env=env, capture_output=True, text=True,
                                 timeout=timeout)
            return out.returncode, (out.stdout + out.stderr)[-TAIL:]
        except subprocess.TimeoutExpired:
            return 124, f"timed out after {timeout} s"
        finally:
            git(repo, "worktree", "remove", "--force", str(tree), check=False)


def in_scope(path, scope):
    return any(path == s or (s.endswith("/") and path.startswith(s)) for s in scope)


def review(cmd, task, diff):
    if cmd == "none":
        return "ok", "skipped"
    try:
        out = subprocess.run(shlex.split(cmd), input=REVIEW_PROMPT.format(task=task, diff=diff), capture_output=True,
                             text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "unclear", str(e)
    first = (out.stdout.strip().splitlines() or [""])[0].strip().strip(".").lower()
    return (first if out.returncode == 0 and first in VERDICTS else "unclear"), out.stdout[-TAIL:]


def gate(a, head):
    """The verdict on head: {result, failed (the first item that failed), lines, ...}."""
    repo, prep = a.repo, a.prepared
    out = {"head": head, "lines": None}

    def fail(item, why, **more):
        return {**out, "result": "failed", "failed": item, "why": why, **more}

    if subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", prep, head]).returncode != 0:
        return fail("scope", "head does not descend from the prepared commit")
    if a.check_file and git(repo, "diff", "--name-only", prep, head, "--", *a.check_file).strip():
        return fail("check-file", "a check file differs from the prepared one")
    changed = git(repo, "diff", "--name-only", "--no-renames", prep, head).split()
    if not changed:
        return fail("scope", "no change")
    outside = [p for p in changed if not in_scope(p, a.scope)]
    if outside:
        return fail("scope", f"outside the scope: {' '.join(outside)}")
    numstat = [line.split("\t") for line in git(repo, "diff", "--numstat", prep, head).splitlines()]
    if any(row[0] == "-" for row in numstat):
        return fail("lines", "a binary file changed")
    out["lines"] = sum(int(n) for row in numstat for n in row[:2] if n.isdigit())
    if out["lines"] > MAX_LINES:
        return fail("lines", f"{out['lines']} changed lines, over {MAX_LINES}")
    code, tail = run_check(repo, head, a.check, a.check_timeout)
    if code != 0:
        return fail("check", f"the check exits {code} on the head", output=tail)
    whitespace = subprocess.run(["git", "-C", repo, "diff", "--check", prep, head], capture_output=True, text=True)
    if whitespace.returncode != 0:
        return fail("lint", "git diff --check", output=whitespace.stdout[-TAIL:])
    if a.lint != "none":
        code, tail = run_check(repo, head, a.lint, a.check_timeout)
        if code != 0:
            return fail("lint", f"the lint exits {code}", output=tail)
    verdict, said = review(a.reviewer, a.task, git(repo, "diff", prep, head))
    if verdict != "ok":
        return fail("review", verdict, output=said)
    return {**out, "result": "passed", "failed": "none"}


def prepared_fails(a):
    code, tail = run_check(a.repo, a.prepared, a.check, a.check_timeout)
    why = "the check times out on the prepared commit" if code == 124 else "the check passes on the prepared commit"
    return code not in (0, 124), {"result": "invalid", "failed": "prepare", "why": why, "output": tail}


def cmd_gate(a):
    ok, bad = prepared_fails(a)
    verdict = gate(a, git(a.repo, "rev-parse", a.head).strip()) if ok else bad
    print(json.dumps(verdict))
    return 0 if verdict["result"] == "passed" else 1


class PoolError(Exception):
    pass


def pool(*args, stdin=None):
    try:
        out = subprocess.run(["exec-pool", *args], input=stdin, capture_output=True, text=True)
    except OSError as e:
        raise PoolError(f"exec-pool: {e}") from e
    if out.returncode != 0:
        raise PoolError(f"exec-pool {args[0]} exits {out.returncode}: {out.stderr.strip()[-500:]}")
    return out.stdout.strip()


def record(fields):
    exe = os.environ.get("PLATFORM_RECORD") or shutil.which("platform-record") or str(
        pathlib.Path(__file__).resolve().parents[1] / "pkgs/platform-record/platform_record.py")
    subprocess.run([exe, "local-lane", *(f"{k}={v}" for k, v in fields.items())], check=False)


def local_up(url):
    """None when the gateway can route a tool loop to a local model now, else why not."""
    if url == "none":
        return None
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            models = json.load(r)["models"]
    except (OSError, ValueError, KeyError) as e:
        return f"gateway status {url} unreadable: {e}"
    up = [m["model"] for m in models if m.get("tier") == 3 and m.get("tool_capable")
          and (m.get("health") or {}).get("state") == "ready"]
    return None if up else "no local model up: no tool-capable tier 3 model is ready at the gateway"


def answered(url, model):
    """{provider: ok requests for model, as Pi's homelab provider names it to the gateway} from the gateway's
    metrics at url, or None when they cannot be read."""
    if url == "none":
        return None
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            text = r.read().decode()
    except (OSError, ValueError) as e:
        print(f"local-lane: gateway metrics {url} unreadable: {e}", file=sys.stderr)
        return None
    out = {}
    for line in text.splitlines():
        m = ANSWERED.fullmatch(line.strip())
        if not m:
            continue
        labels = dict(LABEL.findall(m[1]))
        if labels.get("requested_model") == model.removeprefix("homelab/") and labels.get("outcome") == "ok":
            provider = labels.get("model", "").split("/", 1)[0] or "none"
            out[provider] = out.get(provider, 0.0) + float(m[2])
    return out


def provider(before, after):
    """Who answered between two answered() snapshots: a name, several joined by +, none, or unknown."""
    if before is None or after is None or any(after.get(p, 0.0) < n for p, n in before.items()):
        return "unknown"
    return "+".join(sorted(p for p, n in after.items() if n > before.get(p, 0.0))) or "none"


def tally(lines):
    """Per model: tasks on Paddock with their local share, and fallback tasks by provider, apart."""
    out = {}
    for line in lines:
        tokens = line.split()
        if any("=" not in t for t in tokens) and "local-lane" not in tokens:
            continue
        f = dict(t.split("=", 1) for t in tokens if "=" in t)
        if f.get("result", "skipped") in ("", "skipped"):
            continue
        m = out.setdefault(f.get("model", "unknown"), {"paddock": {"tasks": 0, "passed": 0},
                                                        "fallback": {"tasks": 0, "passed": 0, "providers": {}}})
        side = m["paddock"] if f.get("provider") == PADDOCK else m["fallback"]
        side["tasks"] += 1
        side["passed"] += f["result"] == "passed"
        if side is m["fallback"]:
            name = f.get("provider") or "unknown"
            side["providers"][name] = side["providers"].get(name, 0) + 1
    for m in out.values():
        p = m["paddock"]
        p["local_share"] = round(p["passed"] / p["tasks"], 3) if p["tasks"] else None
        m["exit_met"] = p["tasks"] >= EXIT_TASKS and p["local_share"] >= EXIT_SHARE
    return out


def cmd_tally(a):
    lines = [line for f in a.files for line in pathlib.Path(f).read_text(errors="replace").splitlines()] if a.files \
        else sys.stdin.read().splitlines()
    print(json.dumps(tally(lines), sort_keys=True))
    return 0


def gh(*args):
    out = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise PoolError(f"gh api {args[0]} exits {out.returncode}: {(out.stderr or out.stdout).strip()[-500:]}")
    return out.stdout.strip()


def land(url, base, task, head, a):
    """The merged pull request's number for pool/<task> at head, the gated commit (GitHub refuses the merge once the
    branch moved); raises PoolError with why it is not merged."""
    slug = url.removeprefix("https://github.com/").removesuffix(".git")
    body = (f"The local-model lane: Pi on a local model, task {task}, passed the lane gate (scripts/local-lane.py in "
            f"nixos-config).\n\nTask:\n{a.task}\n")
    pr = gh(f"repos/{slug}/pulls", "-f", f"head=pool/{task}", "-f", f"base={base}", "-f",
            f"title=local lane: {a.task[:60]}", "-f", f"body={body}", "--jq", ".number")
    if gh("-X", "PUT", f"repos/{slug}/pulls/{pr}/merge", "-f", "merge_method=merge", "-f", f"sha={head}",
          "--jq", ".merged") != "true":
        raise PoolError(f"pull request {pr} opened but not merged")
    return pr


def cmd_run(a):
    started = time.monotonic()
    url = a.repo
    down = local_up(a.status_url)
    if down:
        print(json.dumps({"result": "skipped", "failed": "no-local-model", "why": down}))
        record({"model": a.model, "repo": url.removeprefix("https://github.com/").removesuffix(".git"),
                "result": "skipped", "failed": "no-local-model", "attempts": 0, "lines": "unknown", "seconds": 0,
                "task": "none", "provider": "none"})
        return 3
    with tempfile.TemporaryDirectory(prefix="local-lane-clone-") as tmp:
        a.repo = str(pathlib.Path(tmp) / "repo")
        subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", url, a.repo], check=True)
        git(a.repo, "fetch", "--quiet", "origin", a.prepared)
        a.prepared = git(a.repo, "rev-parse", a.prepared).strip()
        ok, bad = prepared_fails(a)
        if not ok:
            print(json.dumps(bad))
            return 2
        guard = (IN_TREE.format(checks=", ".join(a.check_file)) if a.check_file
                 else OUTSIDE.format(source=pathlib.Path(a.check_script).read_text()))
        prompt = PROMPT.format(task=a.task, scope=", ".join(a.scope), guard=guard, lines=MAX_LINES,
                               check=a.check if a.check_file else "python3 -I /tmp/lane-check.py")
        key = hashlib.sha256(json.dumps([a.prepared, a.check, a.scope, a.task]).encode()).hexdigest()[:16]
        verdict, task = {}, ""
        before = answered(a.metrics_url, a.model)
        for attempt in (1, 2):
            try:
                task = pool("submit", "--agent", "pi", "--model", a.model, "--repo", url, "--rev", a.prepared,
                            "--workdir", ".", "--key", f"{a.key or 'local-lane-' + key}-{a.model}-{attempt}",
                            "--prompt-file", "-", stdin=prompt).split()[-1]
            except PoolError as e:
                verdict = {"result": "error", "failed": "submit", "why": str(e), "lines": None, "attempt": attempt}
                print(json.dumps(verdict), flush=True)
                break
            settled = subprocess.run(["exec-pool", "wait", task, "--timeout", str(a.timeout)],
                                     capture_output=True).returncode == 0
            fetched = subprocess.run(["git", "-C", a.repo, "fetch", "--quiet", "origin", f"pool/{task}"],
                                     capture_output=True)
            if fetched.returncode != 0:
                verdict = {"result": "failed", "failed": "push", "why": f"no branch pool/{task}", "lines": None}
            else:
                verdict = gate(a, git(a.repo, "rev-parse", "FETCH_HEAD").strip())
            verdict.update(task=task, attempt=attempt)
            subprocess.run(["exec-pool", "cancel", task], capture_output=True)
            if verdict["result"] == "passed":
                try:
                    if not settled:
                        raise PoolError("the task had not settled by --timeout, so its branch may still move")
                    verdict["pr"] = land(url, a.base, task, verdict["head"], a)
                except PoolError as e:
                    verdict.update(result="failed", failed="land", why=str(e))
                print(json.dumps(verdict), flush=True)
                break
            print(json.dumps(verdict), flush=True)
            prompt += (f"\n\nA first attempt failed the gate at {verdict['failed']}: {verdict['why']}."
                       f"\n{verdict.get('output', '')}")
        served = provider(before, answered(a.metrics_url, a.model))
    record({"model": a.model, "repo": url.removeprefix("https://github.com/").removesuffix(".git"),
            "result": verdict["result"], "failed": verdict["failed"], "attempts": verdict["attempt"],
            "lines": verdict["lines"] if verdict["lines"] is not None else "unknown",
            "seconds": int(time.monotonic() - started), "task": task, "provider": served,
            "pr": verdict.get("pr", "none")})
    return 0 if verdict["result"] == "passed" else 1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tally").add_argument("files", nargs="*")
    for name in ("gate", "run"):
        s = sub.add_parser(name)
        s.add_argument("--repo", required=True)
        s.add_argument("--prepared", required=True)
        s.add_argument("--check")
        s.add_argument("--check-file", action="append", default=[])
        s.add_argument("--check-script")
        s.add_argument("--scope", action="append", required=True)
        s.add_argument("--task", required=True)
        s.add_argument("--lint", required=True, help="the repository's fast lints at the head, or none")
        s.add_argument("--reviewer", default=os.environ.get("LOCAL_LANE_REVIEWER", REVIEWER))
        s.add_argument("--check-timeout", type=int, default=300)
    sub.choices["gate"].add_argument("--head", required=True)
    sub.choices["run"].add_argument("--model", default="homelab/local")
    sub.choices["run"].add_argument("--timeout", type=int, default=3600)
    sub.choices["run"].add_argument("--key", help="a new one runs the same prepared task again")
    sub.choices["run"].add_argument("--base", default="main", help="the branch a passed task merges into")
    sub.choices["run"].add_argument("--status-url", default=os.environ.get("LOCAL_LANE_STATUS", STATUS))
    sub.choices["run"].add_argument("--metrics-url", default=os.environ.get("LOCAL_LANE_METRICS", METRICS))
    a = p.parse_args()
    if a.cmd == "tally":
        return cmd_tally(a)
    if bool(a.check_script) == bool(a.check and a.check_file):
        p.error("give either --check with --check-file, or --check-script")
    if a.check_script:
        a.check = f"python3 -I {shlex.quote(str(pathlib.Path(a.check_script).resolve()))}"
    return cmd_gate(a) if a.cmd == "gate" else cmd_run(a)


if __name__ == "__main__":
    sys.exit(main())
