"""pkgs/factory-outcomes on fixture GraphQL (scripts/fixtures/factory-outcomes), a fake gh and a real git repository:
a verdict is a comment's or submitted review's last `Grade: N/10 (head <sha>)`, indented or inline and emphasised as relayed ones are, never
on a quoted line, and only when its head is one of the PR's commits (real comments of #1684, #1651, #1645 and #1702);
the first grade and the rounds to reach 9 come from the verdicts in order; the newest `Live: PASS|FAIL (<sha>) <host>`
line wins; harness and model are whole `Harness:`/`Model:` lines with a known harness, else unknown; every page of a
repository's PRs back to the window is read, and a page cap that stops short is marked truncated; the first verdict's
comment or review time is stamped where a verdict exists, and no close or task-open time is written; a nixos-config merge counts as deployed on a host when it is an ancestor of
/var/lib/deploy/<host>.sha in the cached clone, at that record's time, kept from the first run that saw it, and unknown
when it was already in the record the first time the host was seen; a sha the clone does not have is unknown, never a
no; a repository whose query fails leaves its series out and is marked failed; a PR not updated in the window is not read.
Comments, reviews, PRs and issues by any login but AUTHOR, a deleted user's too, are dropped: a stranger's Grade: 10/10
or Live: PASS line, review or PR changes no series (#2412).
git ignores the host user's git config on both the first clone and each later fetch; an unreachable remote marks the git
source failed and names the op and rc; git timing out or missing is a failed source, not a crashed run or a half clone;
the clone goes to <clone>.part and is renamed into place only when it succeeds, a relative --clone included, and a
failed rename is a failed source; only a lower-case hex sha reaches git, never a ref (HEAD) or an option (--help).
The deploy loop: a merge is live on a host only on its own reading, a Live: PASS line or a pass of its Live-check
in the deploy unit's <host>.live, never on generic probes or a probe-made stamp kept in an older state file; the slot
CPU query on promtool over real samples; a slot with work and no live claim is busy while its guest used FLAT cores
or more over 15 min, else stuck; a ready time needs GitHub's MERGEABLE and a repository read as not paused.
Assignment (#2054): an item but a hold is unassigned while no worker_task_info names it, through the CLI too; the
free slots per job kind and each slot host's deployed sha; a refusing Prometheus leaves the first two out, never 0.
Pool branches (#2091): a refs/heads/pool/ branch ahead of main with no PR counts with its age, one with a PR or not
ahead does not, the refs query asks no compare (GitHub fails one there) and one aliased query asks it for the refs with
no PR at their tip, and a failed query leaves the series out and marks <repo>-branches failed.
One deadline, 220 s after the run begins or --deadline-seconds N, bounds every git and gh call to the smaller of its own
cap and the time left and starts none once it is gone, so a slow gh, fetch or clone is a failed source (a slow
merge-base check unknown containment) in a run that still writes its textfile in time, and a run that finishes in time
writes the same textfile with the flag as without it, with no series main's program did not write; git(), has() and
refresh() called without main() have no deadline.
write_atomic() on real failures, nothing patched, each call in a child with a timeout: a rename onto an existing
directory (EISDIR) and a write past RLIMIT_FSIZE (EFBIG) leave no temp file beside the target and the old target
untouched, and raise their OSError, not wrapped, to the caller (the rename's own, unchanged); main() reports it and
exits 1 with its state file still written, mode 0644; a successful write, under umask 077 and over a 0600 target, leaves
only the target, mode 0644, with the exact text. A failing chmod is not exercised (#1749's goal names it, no criterion
does).
An item's exit from a state adds one to each cumulative dwell bucket (le 300 s to +Inf) its time fits, read from
scripts/fixtures/factory-outcomes/dwell-buckets.json and through a run's textfile; an item still in its state adds
none. A malformed state file (a part or a stamp of the wrong type, not JSON) loads empty with one `malformed, read as
empty` line on stderr; a well-formed one, the old flat form included, and a missing one load as before, silently.
With LABELS it writes, per metric the runs here wrote to a textfile, the labels it carried (`name label ...`); the
dashboards check holds every matcher of a panel or rule on such a metric to them.
Run: python3 scripts/test-factory-outcomes.py FACTORY_OUTCOMES PROMTOOL [LABELS]"""

import ast
import contextlib
import dataclasses
import errno
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from gate_probe import check, finish

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "factory-outcomes"
NOW = "2026-12-21T12:00:00Z"
ME = {"login": "sammasak"}
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "GIT_AUTHOR_DATE": "2026-12-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-01T00:00:00Z", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_CONFIG_NOSYSTEM": "1"}
FAKE_GH = r'''
import json, os, pathlib, re, sys
args = sys.argv[1:]
query = next(a.split("=", 1)[1] for a in args if a.startswith("query="))
if "refs(" in query or "defaultBranchRef" in query:
    name = next(a.split("=", 1)[1] for a in args if a.startswith("name="))
    f = pathlib.Path(os.environ["FIXTURE_DIR"], name + "-branches.json")
    stripped = 'refs(refPrefix: "refs/heads/pool/"' in query
    shape = (('refs(refPrefix: "refs/heads/", query: "pool/", first: 100, after: $after)' in query or stripped)
             and "compare(" not in query and "$after: String" in query and "pageInfo { hasNextPage endCursor }" in query
             and re.search(r"associatedPullRequests\(first: 20\) \{ nodes \{ headRefOid \} \}", query)
             and re.search(r"target \{ \.\.\. on Commit \{ oid committedDate \} \}", query))
    asked = re.findall(r"(r\d+): compare\(headRef: \"refs/heads/pool/([^\"]+)\"\) \{ aheadBy \}", query)
    fixture = json.loads(f.read_text()) if f.exists() else {}
    after = [a.split("=", 1)[1] for a in args if a.startswith("after=")]
    page = int(after[0]) if after else 0
    if "refs(" in query and shape and fixture and page < len(fixture["pages"]):
        nodes, more = fixture["pages"][page]
        if stripped:
            nodes = [{**n, "name": n["name"][len("pool/"):], "associatedPullRequests": {"nodes": []}}
                     for n in nodes if n["name"].startswith("pool/")]
        sys.stdout.write(json.dumps({"data": {"repository": {"refs": {
            "pageInfo": {"hasNextPage": more, "endCursor": str(page + 1)}, "nodes": nodes}}}}))
        sys.exit(0)
    if ("refs(" not in query and asked and len(asked) <= 100
            and all(b in fixture.get("ahead", {}) for _, b in asked)):
        sys.stdout.write(json.dumps({"data": {"repository": {"defaultBranchRef": {
            a: {"aheadBy": fixture["ahead"][b]} for a, b in asked}}}}))
        sys.exit(0)
    print(f"gh: Something went wrong while executing your query (no branches fixture for {args})", file=sys.stderr)
    sys.exit(1)
review_states = re.search(r"reviews\(last: 100, states: \[([A-Z_, ]*)\]\)", query)
if "issues(" not in query and (not review_states or sorted(review_states.group(1).split(", ")) != ["APPROVED", "CHANGES_REQUESTED", "COMMENTED"]):
    print("gh: the fixtures hold only submitted, undismissed reviews; the query must ask for exactly those states", file=sys.stderr)
    sys.exit(1)
selection = re.search(r"reviews\([^)]*\)\s*\{\s*nodes\s*\{((?:[^{}]|\{[^{}]*\})*)\}", query)
if "issues(" not in query and (not selection or "".join(selection.group(1).split()) != "author{login}bodycreatedAt:submittedAt"):
    print("gh: a review's own createdAt is when its draft was started; the query must select exactly { author { login } body createdAt: submittedAt } so reviews sort with comments by submission and a stranger's is dropped", file=sys.stderr)
    sys.exit(1)
if "issues(" not in query and not re.search(r"files\(first: 100\) \{ pageInfo \{ hasNextPage \} nodes \{ path \} \}", query):
    print("gh: a merge awaits live only when a file it changed can reach a host; the query must select its files and whether they were cut", file=sys.stderr)
    sys.exit(1)
if "issues(" not in query and not re.search(r"\bheadRefOid isDraft mergeable\b", query):
    print("gh: GitHub reports a PR's mergeable only when the query selects it", file=sys.stderr)
    sys.exit(1)
name = next(a.split("=", 1)[1] for a in args if a.startswith("name="))
after = [a.split("=", 1)[1] for a in args if a.startswith("after=")]
states = [a.split("=", 1)[1] for a in args if a.startswith("states[]=")]
since = [a.split("=", 1)[1] for a in args if a.startswith("since=")]
issues = any("issues(" in a for a in args)
if issues:
    name += "-issues-" + "".join(states).lower()
f = pathlib.Path(os.environ["FIXTURE_DIR"], name + ("@" + after[0] if after else "") + ".json")
window = since == (["2026-12-07T12:00:00Z"] if "CLOSED" in states else [])
owner = any("createdBy: $owner" in a for a in args) and "owner=sammasak" in args
if args[:2] != ["api", "graphql"] or not f.exists() or (issues and not (window and owner)):
    print(f"gh: no fixture for {args}", file=sys.stderr)
    sys.exit(1)
sys.stdout.write(f.read_text())
'''
LOGGED = r'''
import os, sys, time
args = sys.argv[1:]
words = args[2:3] if args[:1] == ["-C"] else [a for a in args if a.startswith(("name=", "after=", "states[]="))]
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(" ".join([repr(time.time()), os.path.basename(sys.argv[0]), *words]) + "\n")
'''
SLOW_GH = LOGGED + '''sleep = os.environ.get("GH_SLEEP", "0")
time.sleep(float(os.environ.get("GH_SLEEP_ISSUES", sleep) if any("issues(" in a for a in args) else sleep))
''' + FAKE_GH
WRITE_ATOMIC = r'''
import importlib.machinery, importlib.util, json, os, pathlib, resource, signal, sys
loader = importlib.machinery.SourceFileLoader("factory_outcomes", sys.argv[1])
fo = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_outcomes", loader))
sys.modules["factory_outcomes"] = fo
loader.exec_module(fo)
case, path, text = sys.argv[2], pathlib.Path(sys.argv[3]), sys.argv[4]
limit = resource.getrlimit(resource.RLIMIT_FSIZE)
if case == "fsize":
    text = "x 1\n" * 16384
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (4096, limit[1]))
os.umask(0o077)
def name(x):
    return None if x is None else os.fsdecode(x) if isinstance(x, (str, bytes, os.PathLike)) else repr(x)
try:
    fo.write_atomic(path, text)
    got = None
except BaseException as e:
    got = {"type": type(e).__name__, "oserror": isinstance(e, OSError), "errno": getattr(e, "errno", None),
           "filename": name(getattr(e, "filename", None)), "filename2": name(getattr(e, "filename2", None)),
           "cause": None if e.__cause__ is None else repr(e.__cause__),
           "context": None if e.__context__ is None else repr(e.__context__), "repr": repr(e)}
finally:
    resource.setrlimit(resource.RLIMIT_FSIZE, limit)
print(json.dumps(got))
'''
SLOW_GIT = LOGGED + '''if set(args) & set(os.environ.get("GIT_SLOW", "fetch").split(",")):
    time.sleep(float(os.environ.get("GIT_SLEEP", "0")))
os.execv(REAL_GIT, ["git", *args])
'''


LE = ("300", "900", "1800", "3600", "7200", "14400", "28800", "86400", "+Inf")
MAIN_METRICS = {"factory_pr_opened_timestamp_seconds", "factory_review_first_grade_timestamp_seconds",
                "factory_pr_merged_timestamp_seconds", "factory_state_dwell_seconds_bucket", "factory_review_first_grade",
                "factory_review_rounds", "factory_review_reached", "factory_pr_live_timestamp_seconds",
                "factory_pr_ready_timestamp_seconds", "factory_pr_awaiting_live_timestamp_seconds",
                "factory_wip_batches", "factory_wip_batches_total", "factory_review_head_wait_seconds",
                "factory_pr_merged_by", "factory_pr_hand_live_markers", "factory_pr_merge_to_live_seconds",
                "factory_prs_merged_24h", "factory_prs_delivered_24h",
                "factory_pr_verified_live_timestamp_seconds", "factory_pr_deployed_timestamp_seconds",
                "factory_outcomes_source_failed", "factory_outcomes_source_truncated", "factory_outcomes_deploy_unknown",
                "factory_outcomes_last_run_timestamp_seconds", "factory_issues", "factory_issue_state_seconds",
                "factory_issue_rework_rounds", "factory_triage_relabels", "factory_pin_behind_seconds",
                "factory_state_items", "factory_state_oldest_seconds", "factory_state_breaches_total",
                "factory_state_dwell_seconds_sum", "factory_state_dwell_seconds_count", "factory_unattended_merges_total",
                "factory_repo_paused", "factory_slot_host_deployed_info", "factory_pr_stage", "factory_pr_merge_actor",
                "factory_merges", "factory_deliveries", "factory_delivery_interventions", "factory_delivery_gaps"}
BRANCH_METRICS = {"factory_pool_branches_without_pr", "factory_pool_branch_without_pr_oldest_seconds",
                  "factory_pool_recent_branch_without_pr_oldest_seconds"}
TARGETS = {"acer-swift": {"node": "acer-swift", "probes": ["alloy-http", "gateway-admin"], "scheduled": True},
           "black-pi": {"node": "black-pi", "probes": ["prometheus"], "scheduled": True},
           "lenovo": {"node": "lenovo-21CB001PMX", "probes": ["ntfy"], "scheduled": False}}
SLOTS = [{"host": h, "slot": s, "kinds": ["implement", "review"]}
         for h in ("acer-swift", "msi-ms7758") for s in ("dev1", "dev2")]


class Prometheus(BaseHTTPRequestHandler):
    """/api/v1/query as Prometheus answers an instant query: value[0] is the one evaluation time, value[1] what the
    exporter's PROBES or BOOT query evaluates to (`answers`), the sample times there; status 500 when down."""
    answers = {"down": False, "probes": {}, "boot": {}, "queries": {}}

    def do_GET(self):
        a = type(self).answers
        q = parse_qs(urlparse(self.path).query).get("query", [""])[0]
        label, values = a["queries"].get(q, ("", {}))
        vectors = a.get("vectors", {})
        if a["down"]:
            self.send_response(500)
            self.end_headers()
            return
        result = [{"metric": {label: k}, "value": [1797999999.5, str(v)]} for k, v in a[values].items()] if label else []
        result += [{"metric": m, "value": [1797999999.5, str(v)]} for m, v in vectors.get(q, [])]
        body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def load(path):
    loader = importlib.machinery.SourceFileLoader("factory_outcomes", path)
    spec = importlib.util.spec_from_loader("factory_outcomes", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["factory_outcomes"] = mod
    loader.exec_module(mod)
    return mod


OLD_LIMITS = {("ready", ""): 15, ("running", ""): 75, ("running", "size:xs"): 45, ("running", "size:s"): 75,
              ("running", "size:m"): 120, ("review", ""): 45, ("fix", ""): 60, ("mergeable", ""): 30,
              ("merged_not_live", ""): 90, ("hold", ""): 7 * 24 * 60}
OLD_STATES = ("ready", "running", "review", "fix", "mergeable", "merged_not_live", "hold")


def edited(exe, name, old, new, into):
    """A copy of the exporter's directory and the factory-machine module in INTO, NAME's OLD made NEW."""
    here = pathlib.Path(exe).resolve().parent
    for f in (*here.glob("*.*"), *(here.parent / "factory-machine").glob("*.*")):
        shutil.copyfile(f, into / f.name)
    text = (into / name).read_text()
    assert text.count(old) == 1, f"mutant anchor {old!r} is not unique in {name}"
    (into / name).write_text(text.replace(old, new))
    return str(into / "factory_outcomes.py")


def variant(exe, name, old, new):
    """The exporter loaded from edited()."""
    keep, path = {k: sys.modules[k] for k in ("factory_outcomes", "factory_machine")}, sys.path[:]
    with tempfile.TemporaryDirectory() as t:
        copy = edited(exe, name, old, new, pathlib.Path(t))
        del sys.modules["factory_machine"]
        try:
            return load(copy)
        finally:
            sys.modules.update(keep)
            sys.path[:] = path


def off_table(fo, names, machine="work-item"):
    known = {s.name for s in fo.TABLE.states if s.machine == machine}
    return sorted(set(names) - known - {a for m, a, _ in fo.TABLE.aliases if m == machine})


def check_table(fo, exe):
    check(fo.LIMITS == OLD_LIMITS and fo.ITEM_STATES == OLD_STATES,
          f"the limits and item states built from the table are the old literal ones ({fo.LIMITS}, {fo.ITEM_STATES})")
    for name, old, new in (("table.json", '"ready", "picker", 15]', '"ready", "picker", 20]'),
                           ("table.json", '"size:m", 120]', '"size:m", 100]'),
                           ("factory_outcomes.py", "e.state == EDGE", "e.state == e.next")):
        bad = variant(exe, name, old, new)
        check((bad.LIMITS, bad.ITEM_STATES) != (OLD_LIMITS, OLD_STATES),
              f"mutant: {name} with {new} changes an emitted limit or state ({bad.LIMITS}, {bad.ITEM_STATES})")


PICK = pathlib.Path(__file__).resolve().parent.parent / "pkgs" / "factory-pick" / "factory_pick.py"
WANT = {("review", "mergeable"): "grade", ("review", "fix"): "grade",
        ("fix", "review"): "head_pushed", ("mergeable", "review"): "head_pushed",
        ("hold", "ready"): "released"}
RUNS = []


def observe(fo, kept, current, prom, read=("r",)):
    st = fo.State({}, set(), items={k: ("r", s, t) for k, (s, t) in kept.items()})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        fo.emit_fired(fo.settle(st, {k: fo.Item("r", *v[:2], None, *v[2:]) for k, v in current.items()}, set(read), 2e9),
                      prom)
    lines = [x for x in err.getvalue().splitlines() if x.startswith("factory-transition ")]
    return lines, series(prom.read_text()) if prom.exists() else {}


def moved(was, new, event):
    return key("factory_transition_total", by="exporter", event=event, machine="work-item", to=new, **{"from": was})


def kinds_problems(fo, tmp):
    bad = [] if {p: r.event for p, r in fo.OBSERVED.items()} == WANT else [f"OBSERVED {fo.OBSERVED}"]
    for (was, new), event in WANT.items():
        prom = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / f"kind-{was}-{new}.prom"
        lines, rows = observe(fo, {"r#1": (was, 1e9)}, {"r#1": (new, 1.5e9)}, prom)
        line = f"factory-transition machine=work-item from={was} to={new} event={event} item=r#1 by=exporter result=transition"
        if lines != [line] or rows.get(moved(was, new, event)) != 1:
            bad.append(f"{was}->{new}: {lines} {rows}")
    return bad


def cause_problems(fo, tmp):
    """#2292: two mergeable items on a 9 move to fix, one because GitHub calls it CONFLICTING and one by a 7 on the
    same head; the first fires conflict, the second grade, each once."""
    head, now = "c" * 40, 2e9
    at = datetime.fromtimestamp(now - 600, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    later = datetime.fromtimestamp(now - 60, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def pr(n, mergeable):
        return {"number": n, "state": "OPEN", "createdAt": at, "isDraft": False, "mergedAt": None, "headRefOid": head,
                "mergeable": mergeable, "commits": {"nodes": [{"commit": {"oid": head}}]}}

    nine, seven = [fo.Grade(9, head, at)], [fo.Grade(9, head, at), fo.Grade(7, head, later)]
    prs = [(pr(1, "CONFLICTING"), fo.pr_state(pr(1, "CONFLICTING"), nine, False, ("mergeable", now - 600), now)),
           (pr(2, "MERGEABLE"), fo.pr_state(pr(2, "MERGEABLE"), seven, False, ("mergeable", now - 600), now))]
    current = fo.items("r", {}, prs)
    prom = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / "cause.prom"
    lines, rows = observe(fo, {"r!1": ("mergeable", now - 600), "r!2": ("mergeable", now - 600)},
                          {k: (it.state, it.since, it.cause) for k, it in current.items()}, prom)
    want = [f"factory-transition machine=work-item from=mergeable to=fix event={e} item=r!{n} by=exporter "
            f"result=transition" for n, e in ((1, "conflict"), (2, "grade"))]
    got = {k: v for k, v in rows.items() if v}
    return [] if lines == want and got == {moved("mergeable", "fix", "conflict"): 1,
                                           moved("mergeable", "fix", "grade"): 1} else [f"{lines} {got}"]


def quiet_problems(fo, tmp):
    rows = [r for r in fo.TABLE.rows if r.machine == "work-item" and r.state != r.next]
    owned = [(f"{was}->{new}", {"r#1": (was, 1e9)}, {"r#1": (new, 1.5e9)}) for was, new in sorted(
        {(r.state, r.next) for r in rows} - {(r.state, r.next) for r in rows if r.owner not in ("picker", "timer")})
             if {was, new} <= set(fo.ITEM_STATES)]
    bad = [] if len(owned) == 8 else [f"owned pairs {owned}"]
    for name, kept, current in (("since-only", {"r#1": ("review", 1e9)}, {"r#1": ("review", 1.5e9)}), *owned,
                                ("first-seen", {}, {"r#1": ("review", 1.5e9)}),
                                ("vanished", {"r#1": ("mergeable", 1e9)}, {}),
                                ("unread", {"r#1": ("review", 1e9)}, {"r#1": ("fix", 1.5e9)})):
        prom = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / f"quiet-{name}.prom"
        lines, _ = observe(fo, kept, current, prom, read=() if name == "unread" else ("r",))
        if lines or prom.exists():
            bad.append(f"{name}: {lines}")
    return bad


def unmatched_problems(fo, tmp):
    bad = []
    for was, new in (("review", "hold"), ("ready", "mergeable"), ("review", "merged_not_live")):
        prom = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / f"unmatched-{was}-{new}.prom"
        lines, rows = observe(fo, {"r#1": (was, 1e9)}, {"r#1": (new, 1.5e9)}, prom)
        kind = f"{was}->{new}"
        if (lines != [f"factory-transition machine=work-item from={was} to={was} event={kind} item=r#1 by=exporter "
                      f"result=unmatched"]
                or rows.get(key("factory_unmatched_total", by="exporter", kind=kind, machine="work-item")) != 1
                or any(v for k, v in rows.items() if k.startswith("factory_transition_total"))):
            bad.append(f"{kind}: {lines} {rows}")
    return bad


def count_problems(fo, tmp):
    prom = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / "count.prom"
    observe(fo, {"r#1": ("review", 1e9)}, {"r#1": ("fix", 1.5e9)}, prom)
    _, rows = observe(fo, {"r#2": ("review", 1e9)}, {"r#2": ("fix", 1.5e9)}, prom)
    want = {moved(was, new, e): 2 if (was, new) == ("review", "fix") else 0 for (was, new), e in WANT.items()}
    want |= {moved("mergeable", "fix", e): 0 for e in ("conflict", "grade")}
    got = {k: v for k, v in rows.items() if k.startswith("factory_transition_total")}
    return [] if got == want else [f"{got}"]


def rim(fo, table):
    return [r for r in table.rows if r.machine == "work-item" and fo.EDGE in (r.state, r.next)
            and {r.state, r.next} & set(fo.ITEM_STATES)]


def picker_edges(src):
    def lits(n):
        if isinstance(n, ast.IfExp):
            return lits(n.body) | lits(n.orelse)
        return {n.value} if isinstance(n, ast.Constant) else {"*"}

    tree = ast.parse(src)
    lists = [v for n in ast.walk(tree) if isinstance(n, ast.Dict)
             for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value == "edge"]
    lists += [n.value for n in ast.walk(tree) if isinstance(n, ast.Assign) and any(
        isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "edge" for t in n.targets)]
    return {(m, s, e) for v in lists for m in lits(v.elts[0]) for s in lits(v.elts[1]) for e in lits(v.elts[2])}


def overlap(fo, src):
    mine = {("work-item", r.state, r.event) for r in (*fo.OBSERVED.values(), *fo.CAUSED.values())}
    return sorted(p for p in picker_edges(src) for x in mine
                  if all(a == b or "*" in (a, b) for a, b in zip(p, x)))


def check_transitions(fo, exe, tmp):
    """#2144: a kept item whose state changed fires the one table row its pair names, unless only the picker or the
    timer owns rows for it; a pair naming no row or several is unmatched with kind <from>-><to>; a moved since, a
    first-seen, a vanished and an unread item fire nothing; the counter file adds across runs and seeds the rows the
    exporter can fire; no (machine, state, event) is fired by both the picker and the exporter."""
    for name, problems, anchor, mutant in (
            ("each kind", kinds_problems, "[r.guard] if r else", "[] if r else"),
            ("vanished", quiet_problems, "new = current.get(key)", "new = current.get(key, Item(repo, EDGE, now, None))"),
            ("unread", quiet_problems, "if repo in read and new is not None", "if new is not None"),
            ("since-only", quiet_problems, "new is not None and new.state != was",
             "new is not None and (new.state, new.since) != (was, since)"),
            ("picker's pair", quiet_problems, "not in SILENT", "not in set()"),
            ("running review", quiet_problems, "SILENT = set(PAIRS) -", 'SILENT = {("running", "review")} ^ set(PAIRS) -'),
            ("unseen", cause_problems, 'UNSEEN = (("review", "merge"),)',
             'UNSEEN = (("mergeable", "conflict"), ("review", "merge"))'),
            ("unseen merge", unmatched_problems, 'UNSEEN = (("review", "merge"),)', 'UNSEEN = ()'),
            ("caused row", cause_problems, "CAUSED.get((was, new.cause, new.state)) or ", ""),
            ("conflict cause", cause_problems, 'max(start, now), "conflict")', 'max(start, now), "grade")'),
            ("item cause", cause_problems, "limit(st[0], frozenset()), st[2])", "limit(st[0], frozenset()))"),
            ("unmatched", unmatched_problems, "PAIRS.count((r.state, r.next)) == 1", "PAIRS.count((r.state, r.next)) >= 1"),
            ("no row", unmatched_problems, "if r or (was, new.state) not in SILENT", "if r"),
            ("seed", count_problems, 'r._replace(owner="exporter") if', "r if")):
        bad = problems(fo, tmp)
        check(bad == [], f"{name}: {problems.__name__} on the exporter ({bad})")
        mut = problems(variant(exe, "factory_outcomes.py", anchor, mutant), tmp)
        check(mut != [], f"mutant: {name}, {anchor} made {mutant}, fails {problems.__name__} ({mut})")
    mut = count_problems(variant(exe, "factory_machine.py", "counts[key] = counts.get(key, 0) + 1", "counts[key] = 1"),
                         tmp)
    check(mut != [], f"mutant: a counter set to 1, not added to, fails the second run's count ({mut})")
    extra = fo.TABLE._replace(rows=(*fo.TABLE.rows, fo.TABLE.rows[0]._replace(next="review")))
    check(rim(fo, fo.TABLE) == [] and rim(fo, extra) != [],
          f"no entry or exit row names a state the exporter keeps, so a first-seen or vanished item has none to fire, "
          f"and a mutant table with one fails ({rim(fo, fo.TABLE)}, {rim(fo, extra)})")
    fields = {f.name for f in dataclasses.fields(fo.Item)}
    check(fields == {"repo", "state", "since", "limit", "cause"} and fo.UNSEEN == (("review", "merge"),)
          and sorted(fo.CAUSED) == [("mergeable", "conflict", "fix"), ("mergeable", "grade", "fix")],
          f"an Item's cause tells a conflict from a grade under 9, so UNSEEN holds only review merge, a prose_or_pin "
          f"merge no read tells from a graded one ({sorted(fields)}, {fo.UNSEEN}, {sorted(fo.CAUSED)})")
    src = PICK.read_text()
    edges = picker_edges(src)
    swapped = src.replace('["work-item", "fix", "park"]', '["work-item", "fix", "head_pushed"]')
    check(("work-item", "ready", "implement") in edges and overlap(fo, src) == [] and swapped != src
          and overlap(fo, swapped) == [("work-item", "fix", "head_pushed")],
          f"the picker's edges and the exporter's fired rows share no (machine, state, event), and a picker edge fix "
          f"head_pushed does ({len(edges)} edges, {overlap(fo, src)}, {overlap(fo, swapped)})")


def check_emitted(fo, tmp):
    found = {"work-item": set(), "slot": set()}
    for f in (f for f in tmp.rglob("*.prom") if f.is_file()):
        for name, st in re.findall(r'^(factory_state_\w+|factory_slots)\{[^}]*\bstate="([^"]*)"', f.read_text(), re.M):
            found["slot" if name == "factory_slots" else "work-item"].add(st)
    for f in (f for f in tmp.rglob("*.json") if f.is_file()):
        data = None
        with contextlib.suppress(ValueError):
            data = json.loads(f.read_text())
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            found["work-item"] |= {v[1] for v in data["items"].values()}
    off = {m: off_table(fo, names, m) for m, names in found.items()}
    check(set(fo.ITEM_STATES) <= found["work-item"] and set(fo.SLOT_STATES) <= found["slot"]
          and off == {"work-item": [], "slot": []},
          f"every item and slot state the runs wrote is a table state or alias ({found}, {off})")
    renamed = {m: off_table(fo, {"reviewing" if s == "review" else s for s in names}, m) for m, names in found.items()}
    check(renamed["work-item"] == ["reviewing"], f"mutant: a written state reviewing is no table state ({renamed})")


def git(d, *argv):
    return subprocess.run(["git", "-C", str(d), *argv], check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def make_repo(d):
    git(d, "init", "-q", "-b", "main")
    shas = []
    for i in range(1, 5):
        pathlib.Path(d, "f").write_text(str(i))
        git(d, "add", "f")
        git(d, "commit", "-q", "-m", f"c{i}")
        shas.append(git(d, "rev-parse", "HEAD"))
    return shas


def series(text):
    rows = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            key, value = line.rsplit(" ", 1)
            rows[key] = float(value)
    return rows


def key(name, **labels):
    return name + "{" + ",".join(f'{k}="{v}"' for k, v in sorted(labels.items())) + "}"


def oids(node):
    return [c["commit"]["oid"] for c in node["commits"]["nodes"]]


def check_parsers(fo):
    node = json.loads((FIXTURES / "nixos-config.json").read_text())["data"]["repository"]["pullRequests"]["nodes"][0]
    grades = fo.grades(node["comments"]["nodes"], oids(node))
    check([g.grade for g in grades] == [6, 9, 10] and grades[0].head == "1" * 40,
          f"a quoted Grade: line and one without a head are not verdicts ({grades})")
    r = fo.review(grades)
    check((r.first, r.rounds, r.reached) == (6, 2, True), f"first grade 6, 9 reached in round 2 ({r})")
    r = fo.review([fo.Grade(7, "6" * 40, "a"), fo.Grade(8, "7" * 40, "b")])
    check((r.first, r.rounds, r.reached) == (7, 2, False), f"never 9: rounds so far, not reached ({r})")
    check(fo.review([]) is None, "no verdict, no review")
    pr = ["abcdef1" + "0" * 33]
    one = [{"body": "Grade: 9/10 (head 1234567)", "createdAt": "a"}, {"body": "Grade: 9/10 (head abcdef1)", "createdAt": "b"}]
    check([(g.grade, g.at) for g in fo.grades(one, pr)] == [(9, "b")],
          f"a grade naming a head that is none of the PR's commits is not a verdict ({fo.grades(one, pr)})")
    two = [{"body": "First Grade: 5/10 (head abcdef1), then\n  Grade: 9/10 (head abcdef1)", "createdAt": "a"}]
    check([g.grade for g in fo.grades(two, pr)] == [9], f"a comment's last grade is its verdict ({fo.grades(two, pr)})")
    real = json.loads((FIXTURES / "real-comments.json").read_text())
    got = {}
    for n, pr in real.items():
        r = fo.review(fo.grades(pr["comments"], pr["commits"]))
        got[n] = (r.first, r.rounds, r.reached) if r else None
    want = {"1684": (8, 2, True), "1651": (8, 2, True), "1645": (8, 3, True), "1702": (5, 1, False)}
    check(got == want,
          f"real comments: #1684's indented relayed grades, #1651's inline bold relay (first 8, not 9), #1645's 8 then 5 on one head, and #1702's own 5 with #1651's grade quoted inline above it ({got}, want {want})")
    live = fo.live([{"body": "Live: PASS (abcdef1) acer-swift curl", "createdAt": "2026-12-20T14:00:00Z"},
                    {"body": "Live: FAIL (abcdef1) msi-ms7758 curl", "createdAt": "2026-12-20T13:00:00Z"},
                    {"body": "> Live: FAIL (abcdef1) acer-swift curl", "createdAt": "2026-12-20T15:00:00Z"}])
    check(live is not None and (live.result, live.sha, live.host) == ("pass", "abcdef1", "acer-swift"),
          f"the newest whole Live: line wins, a quoted one does not count ({live})")
    cases = [("Harness: claude\nModel: claude-opus-5-5", ("claude", "claude-opus-5-5")),
             ("Built in a slot.\r\nHarness: claude\r\nModel: claude-opus-5-5\r\n", ("claude", "claude-opus-5-5")),
             ("Harness:\r\nModel: local qwen\r\n", ("unknown", "unknown")),
             ("Harness: Codex\n", ("codex", "unknown")), ("Harness: gpt\nModel: local qwen", ("unknown", "unknown")),
             ("We used Harness: claude here.", ("unknown", "unknown")), ("", ("unknown", "unknown")), (None, ("unknown", "unknown"))]
    got = [fo.labels(b) for b, _ in cases]
    check(got == [w for _, w in cases], f"harness and model only from whole lines with a known harness, else unknown ({got})")


def check_states(fo, exe):
    """#1860's item states, pure: an open issue is ready, running or hold from its newest pool label, since that
    label; its open, non-draft PR overrides it (review without a verdict on the head, fix under 9, mergeable at 9 or
    more, since that verdict), a merged PR awaiting live is merged_not_live since its merge. The limits come from one
    table: running by size label (xs 45 min, m 120 min), hold 7 days unless epic, needs-owner or tracking. A breach is
    counted once per entry into a state, a left state adds its time to the dwell sum, count and buckets, all kept through the
    state file across runs, and an unread repository's items are kept as they were. A slot is busy with a live claim
    (running or fix), free with an empty work dir, else stuck. A merged PR with a closing issue is unattended when every
    issue comment from the implement claim to the merge is only Slot:, Job:, Grade:, Evidence:, Done:, Freed:, Timeout:,
    Prove:, Prove-retry: and Main: lines or a merge comment, and, when the PR holds a Picker merge (#2101) comment, so is
    every comment of the PR's own to the merge. Two merged PRs sharing a Session: export
    tokens unknown and no number, never a query, even over a kept known row (#1856)."""
    now = datetime.fromisoformat(NOW).timestamp()

    def ago(m):
        return datetime.fromtimestamp(now - m * 60, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def issue(*events):
        return {"number": 0, "createdAt": ago(30000), "timelineItems": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"__typename": "LabeledEvent", "createdAt": ago(m), "label": {"name": name}} for m, name in events]}}

    start = now - 14 * 86400
    tl = {n: fo.timeline(i, start, now) for n, i in {
        1: issue((10, "agent:pool-ready")),
        2: issue((60, "size:xs"), (50, "agent:pool-running")),
        3: issue((60, "size:m"), (50, "agent:pool-running")),
        4: issue((12000, "epic"), (12000, "agent:pool-hold")),
        5: issue((30, "agent:pool-ready"), (20, "agent:pool-running")),
        6: issue((90, "agent:pool-running"))}.items()}
    head = "a" * 40

    def pr(n, issue=None, merged=None, draft=False, created=30, comments=(), on_issue=()):
        return {"number": n, "state": "MERGED" if merged else "OPEN", "createdAt": ago(created), "isDraft": draft,
                "mergedAt": merged and ago(merged), "headRefOid": head, "commits": {"nodes": [{"commit": {"oid": head}}]},
                "closingIssuesReferences": {"nodes": [{"number": issue, "createdAt": ago(99), "comments": {
                    "nodes": [{"body": b, "createdAt": ago(m)} for m, b in on_issue]}}] if issue else []},
                "comments": {"nodes": [{"body": b, "createdAt": ago(m)} for m, b in comments]}, "reviews": {"nodes": []}}

    prs = [(pr(20, issue=6), []), (pr(21), [fo.Grade(5, head[:7], ago(10))]), (pr(22), [fo.Grade(9, head, ago(5))]),
           (pr(23, merged=60), []), (pr(24, merged=60), []), (pr(25, draft=True), [])]
    got = [fo.pr_state(p, v, p["number"] == 23) for p, v in prs]
    want = [("review", now - 1800, ""), ("fix", now - 600, "grade"), ("mergeable", now - 300, "grade"),
            ("merged_not_live", now - 3600, ""), None, None]
    check(got == want, f"a PR's state: review, fix, mergeable, merged_not_live while awaiting live, none merged and "
          f"live or a draft ({got})")
    twice = [fo.Grade(9, head, ago(40)), fo.Grade(9, head, ago(5))]
    again = fo.State({}, set())
    for v in (twice[:1], twice):
        fo.settle(again, fo.items("r", {}, [(pr(26), fo.pr_state(pr(26), v, False))]), {"r"}, now)
    check(fo.pr_state(pr(26), twice, False) == ("mergeable", now - 2400, "grade")
          and fo.pr_state(pr(26), [fo.Grade(5, head, ago(40)), twice[1]], False) == ("mergeable", now - 300, "grade")
          and again.counters == {"breaches\tr\tmergeable": 1},
          f"a second verdict on the same side of 9 on the head keeps the state's start at the first, so no second "
          f"breach and no dwell; crossing 9 starts it anew ({again.counters})")
    current = fo.items("r", tl, [(p, s) for (p, _), s in zip(prs, got)])
    check(off_table(fo, [it.state for it in current.values()]) == [],
          f"every item state over these PRs and issues is a table state ({current})")
    bad = variant(exe, "factory_outcomes.py", 'return "review", max(', 'return "reviewing", max(')
    wrong = [bad.pr_state(p, v, p["number"] == 23) for p, v in prs]
    check(off_table(fo, [s[0] for s in wrong if s]) == ["reviewing"],
          f"mutant: a pr_state of reviewing is no table state ({wrong})")
    by = {s: sorted(k for k, it in current.items() if it.state == s) for s in fo.ITEM_STATES}
    check(by == {"ready": ["r#1"], "running": ["r#2", "r#3", "r#5"], "hold": ["r#4"], "review": ["r#6"],
                 "fix": ["r!21"], "mergeable": ["r!22"], "merged_not_live": ["r!23"]}
          and current["r#5"].since == now - 1200 and [current[k].limit for k in ("r#2", "r#3", "r#4", "r#1")]
          == [45 * 60, 120 * 60, None, 15 * 60],
          f"each item in exactly one state, an issue's open PR winning, since its newest pool label, limits by size "
          f"and hold's exempt classes ({by}, {[(k, it.since, it.limit) for k, it in sorted(current.items())]})")

    state = fo.State({}, set())
    fo.settle(state, current, {"r"}, now)
    fo.settle(state, current, {"r"}, now)
    breaches = {k: v for k, v in state.counters.items() if k.startswith("breaches") and v}
    check(breaches == {"breaches\tr\trunning": 1}, f"one breach, the xs item 50 min running, counted once over two "
          f"runs ({state.counters})")
    path = pathlib.Path(tempfile.mkdtemp()) / "deployed.json"
    fo.write_atomic(path, fo.dump(state))
    kept = fo.load_state(path)
    later = dict(current)
    later["r#1"] = fo.Item("r", "running", now + 300, 75 * 60)
    later["r#2"] = fo.Item("r", "fix", now + 300, 60 * 60)
    del later["r!23"]
    fo.settle(kept, later, {"r"}, now + 600)
    c = kept.counters
    check(c.get("breaches\tr\trunning") == 1 and c.get("dwell_sum\tr\tready") == 900
          and c.get("dwell_count\tr\tready") == 1 and c.get("dwell_sum\tr\tmerged_not_live") == 4200
          and c.get("dwell_count\tr\tmerged_not_live") == 1 and c.get("dwell_sum\tr\trunning") == 3300
          and c.get("dwell_count\tr\trunning") == 1,
          f"through the state file: the breach of r#2, which left running, kept and not counted again, ready left at "
          f"the running label after 15 min, merged_not_live left by the run that no longer sees it ({c})")
    for case in json.loads((FIXTURES / "dwell-buckets.json").read_text()):
        st = fo.State({}, set(), items={k: ("r", s, now - m * 60) for k, (s, m) in case["kept"].items()})
        fo.settle(st, {k: fo.Item("r", s, now - m * 60, None) for k, (s, m) in case["current"].items()}, {"r"}, now)
        got = [st.counters.get(f"dwell_bucket\tr\tready\t{b}", 0) for b in LE]
        check(got == case["ready"], f"{case['case']}: ready's dwell buckets le {LE} ({got}, want {case['ready']})")
    fo.settle(kept, {}, set(), now + 900)
    check(kept.items.keys() == later.keys() and kept.counters == c,
          f"an unread repository's items and counters are kept as they were ({sorted(kept.items)})")

    work = [({"node": "acer-swift", "slot": "dev1"}, 2.0), ({"node": "acer-swift", "slot": "dev2"}, 0.0),
            ({"node": "msi-ms7758", "slot": "dev1"}, 1.0), ({"node": "acer-swift", "slot": "pi1"}, 0.0),
            ({"node": "acer-swift", "slot": "pi2"}, 0.0), ({"node": "asus-b460m", "slot": "dev1"}, 1.0)]
    tasks = [{"node": "acer-swift", "slot": "dev1", "repo": "r", "issue": "2"},
             {"node": "msi-ms7758", "slot": "dev1", "repo": "r", "issue": "4"}]
    listed = {(e["host"], e["slot"]) for e in SLOTS}
    got = fo.slots(work, tasks, fo.claims(kept.items), listed, {})
    check(got == {("acer-swift", "busy"): 1, ("acer-swift", "free"): 1, ("acer-swift", "stuck"): 0,
                  ("msi-ms7758", "busy"): 0, ("msi-ms7758", "free"): 0, ("msi-ms7758", "stuck"): 1},
          f"a picker slot is busy on a running claim, free when empty, stuck with work, no live claim (a held "
          f"issue) and no CPU reading; pi slots and asus, which the picker does not serve, are not counted ({got})")
    idle = [({"node": "msi-ms7758", "slot": "dev1"}, 1.0), ({"node": "msi-ms7758", "slot": "dev2"}, 3.0),
            ({"node": "acer-swift", "slot": "dev2"}, 0.0)]
    cpu = {("msi-ms7758", "dev1"): 0.0, ("msi-ms7758", "dev2"): 0.4, ("acer-swift", "dev2"): 2.0}
    got = [fo.slots(idle, [], set(), listed, c) for c in (cpu, {**cpu, ("msi-ms7758", "dev2"): fo.FLAT * 0.99},
                                                           {**cpu, ("msi-ms7758", "dev2"): fo.FLAT})]
    want = [{("msi-ms7758", "busy"): 1, ("msi-ms7758", "free"): 0, ("msi-ms7758", "stuck"): 1,
             ("acer-swift", "busy"): 0, ("acer-swift", "free"): 1, ("acer-swift", "stuck"): 0}]
    want += [{**want[0], ("msi-ms7758", "busy"): 0, ("msi-ms7758", "stuck"): 2}, want[0]]
    check(got == want, f"an idle claim (work, no live task) whose guest used {fo.FLAT} cores or more over 15 min is "
          f"busy, not stuck (msi dev2 at 0.4 and at {fo.FLAT}); one whose guest was flat (0, or just under) is stuck; "
          f"an empty work dir is free whatever its CPU ({got})")
    got = fo.slots(idle, [], set(), listed, cpu, frozenset({("msi-ms7758", "dev1"), ("acer-swift", "dev2")}))
    check(got == {**want[0], ("msi-ms7758", "busy"): 2, ("msi-ms7758", "stuck"): 0},
          f"an idle claim with a flat guest that has the heavy-work lock open (msi dev1: it waits for the flock, or "
          f"holds it while the host builds) is busy, not stuck; the lock makes no empty slot busy ({got})")
    got = fo.slots([({"node": "msi-ms7758", "slot": "dev1"}, 0.0)], [{"node": "msi-ms7758", "slot": "dev1", "repo": "r",
                                                                      "issue": "2"}], {("r", "2")}, listed, {})
    check(got[("msi-ms7758", "busy")] == 1, f"a live claim is busy even with no work entries ({got})")
    held = {n: fo.timeline(i, start, now) for n, i in {
        1: issue((10, "agent:pool-ready")), 2: issue((20, "agent:pool-pause"))}.items()}
    gone = dict(held)
    gone[2] = fo.timeline({**issue((20, "agent:pool-pause")), "timelineItems": {"pageInfo": {"hasNextPage": False},
                           "nodes": [{"__typename": "LabeledEvent", "createdAt": ago(20), "label": {"name": "agent:pool-pause"}},
                                     {"__typename": "ClosedEvent", "createdAt": ago(5)}]}}, start, now)
    got = [fo.paused(held, False), fo.paused({1: held[1]}, False), fo.paused(gone, False), fo.paused({1: held[1]}, True)]
    check(got == [True, False, False, None], f"a repository is paused while an open issue holds agent:pool-pause, not "
          f"once that issue is closed or without one, and unknown when its issues were not read whole ({got})")
    good = [fo.Grade(9, head, ago(5))]
    cases = {"mergeable": (pr(27) | {"mergeable": "MERGEABLE"}, False), "conflicting": (pr(27) | {"mergeable": "CONFLICTING"}, False),
             "unknown": (pr(27) | {"mergeable": "UNKNOWN"}, False), "unread": (pr(27), False),
             "paused": (pr(27) | {"mergeable": "MERGEABLE"}, True), "pause-unknown": (pr(27) | {"mergeable": "MERGEABLE"}, None)}
    got = {k: fo.ready(p, good, h) for k, (p, h) in cases.items()}
    check(got == {"mergeable": now - 300, "conflicting": None, "unknown": None, "unread": None, "paused": None,
                  "pause-unknown": None},
          f"a 9 on the head is ready to merge only when GitHub says MERGEABLE and the repository is read as not paused: "
          f"a CONFLICTING, UNKNOWN or unread mergeable, a paused repository or an unknown pause give no ready time ({got})")
    claimed = [(8, f"Grade: 9/10 (head {head})"), (6, "Slot: acer-swift-pi1\nJob: review")]
    cases = {"open": claimed, "own-open": [(9, "Slot: acer-swift-pi2\nJob: review"), (8, f"Grade: 9/10 (head {head})")],
             "done": [*claimed, (4, "Done: acer-swift-pi1\nNext: review\n\n-- acer-swift-pi1")],
             "timeout": [*claimed, (4, "Timeout: acer-swift-pi1")],
             "other-timeout": [*claimed, (5, "Slot: acer-swift-dev2\nJob: review"), (4, "Timeout: acer-swift-dev2")],
             "implement": [(8, f"Grade: 9/10 (head {head})"), (6, "Slot: acer-swift-dev1\nJob: implement")]}
    got = {k: fo.ready(pr(27, comments=c) | {"mergeable": "MERGEABLE"}, good, False) for k, c in cases.items()}
    check(got == {"open": None, "own-open": None, "done": now - 300, "timeout": now - 300, "other-timeout": None,
                  "implement": now - 300},
          f"a 9 on the head is not ready while a review claim (Slot:/Job: review) on the PR has no Done: or Timeout: of "
          f"its slot after it, its own reviewer's included; the same PR after Done: or the picker's Timeout: is ready, "
          f"another slot's Timeout: closes no claim and a claim of another job blocks nothing ({got})")
    nine = pr(27) | {"mergeable": "MERGEABLE"}
    got = {m: fo.pr_state(nine | {"mergeable": m}, good, False, None, now) for m in ("MERGEABLE", "CONFLICTING", "UNKNOWN")}
    kept = {m: fo.pr_state(nine | {"mergeable": m}, good, False, ("fix", now - 120), now)
            for m in ("MERGEABLE", "CONFLICTING", "UNKNOWN")}
    stale = {m: fo.pr_state(nine | {"mergeable": m}, good, False, ("fix", now - 900), now) for m in ("CONFLICTING", "UNKNOWN")}
    low = fo.pr_state(nine | {"mergeable": "CONFLICTING"}, [fo.Grade(5, head, ago(5))], False, None, now)
    check(got == {"MERGEABLE": ("mergeable", now - 300, "grade"), "CONFLICTING": ("fix", now, "conflict"),
                  "UNKNOWN": ("mergeable", now - 300, "grade")}
          and kept == {"MERGEABLE": ("mergeable", now - 300, "grade"), "CONFLICTING": ("fix", now - 120, "conflict"),
                       "UNKNOWN": ("fix", now - 120, "conflict")}
          and stale == {"CONFLICTING": ("fix", now, "conflict"), "UNKNOWN": ("mergeable", now - 300, "grade")}
          and low == ("fix", now - 300, "grade"),
          f"a 9 on the head is mergeable when GitHub says MERGEABLE and fix when CONFLICTING, since first read so; UNKNOWN "
          f"keeps the kept state, a fix of the same run of grades staying fix and anything else mergeable; a fix kept "
          f"from before the run of 9s is not kept; under 9 stays fix since its grade ({got}, {kept}, {stale}, {low})")
    st = fo.State({}, set())
    for m in ("CONFLICTING", "UNKNOWN", "MERGEABLE"):
        fo.settle(st, fo.items("r", {}, [(nine, fo.pr_state(nine | {"mergeable": m}, good, False,
                                                               (lambda w: w and (w[1], w[2]))(st.items.get("r!27")), now))]),
                  {"r"}, now + 60)
        if m == "UNKNOWN":
            unknown = st.items["r!27"]
    check(unknown == ("r", "fix", now) and st.items["r!27"] == ("r", "mergeable", now - 300)
          and st.counters.get("dwell_count\tr\tfix") == 1,
          f"over runs a CONFLICTING 9 is fix, an UNKNOWN read next keeps it fix since the same time, and MERGEABLE makes "
          f"it mergeable, the fix's dwell counted once ({unknown}, {st.items}, {st.counters})")
    nodes = {n: pr(n, issue=i) | {"mergeable": "MERGEABLE"} for n, i in ((40, 1), (41, 2), (42, None))}
    every = fo.paused(held | {3: fo.timeline(issue((30, "agent:pool-ready")), start, now)}, False)
    stamps = {n: fo.ready(p, good, every) for n, p in nodes.items()}
    steps = [sys.modules["factory_machine"].step("work-item", "ready", "implement", "paused"), sys.modules["factory_machine"].step("work-item", "mergeable", "merge",
                                                                                ("paused", "deploy_repo"))]
    check(every is True and stamps == dict.fromkeys(nodes) and [s for s, _ in steps] == ["ready", "mergeable"]
          and {r.guard for r in fo.TABLE.rows if r.guard == "paused"} == {"paused"},
          f"one issue with agent:pool-pause pauses the whole repository: every issue's PR, the paused issue's, another "
          f"issue's and one with no issue, gets no ready time, and the table's one paused guard keeps ready from "
          f"implement and mergeable from merge ({every}, {stamps}, {steps})")
    graded = pr(28, issue=9, comments=[(5, f"Grade: 9/10 (head {head})")])
    through = {}
    for name, m, kept_items in (("unknown-fix", "UNKNOWN", {"r#9": ("r", "fix", now - 120)}),
                                ("conflicting-fix", "CONFLICTING", {"r#9": ("r", "fix", now - 120)}),
                                ("conflicting-mergeable", "CONFLICTING", {"r#9": ("r", "mergeable", now - 120)}),
                                ("unknown-other-key", "UNKNOWN", {"r!28": ("r", "fix", now - 120)}),
                                ("conflicting-none", "CONFLICTING", {})):
        through[name] = fo.emit(fo.Out(), "r", graded | {"mergeable": m}, None, path.parent, fo.State({}, set(), dict(kept_items)),
                                0.0, fo.Loop({}, {}), False, now=now)
    check(through == {"unknown-fix": ("fix", now - 120, "conflict"), "conflicting-fix": ("fix", now - 120, "conflict"),
                      "conflicting-mergeable": ("fix", now, "conflict"),
                      "unknown-other-key": ("mergeable", now - 300, "grade"), "conflicting-none": ("fix", now, "conflict")},
          f"through emit, the kept state of the PR's own item (its closing issue r#9, not r!28) decides: UNKNOWN and "
          f"CONFLICTING keep a kept fix, a kept mergeable or none makes a CONFLICTING 9 fix since now ({through})")

    machine = [(60, "Triage: s, implement."), (50, "Slot: acer-swift-dev1\nJob: implement"),
               (20, "Grade: 9/10 (head " + head + ")\nEvidence: ran the test"), (5, "Coordinator merge. Grade 9/10")]
    steer = [(15, "Also fix x.")]
    cases = [pr(30, issue=9, merged=4, on_issue=machine, comments=steer),
             pr(31, issue=9, merged=4, on_issue=[*machine, *steer]),
             pr(32, issue=9, merged=4, on_issue=[*machine, (1, "Live: PASS (aaaaaaa) lenovo")]),
             pr(33, merged=4, comments=machine), pr(34, issue=9, on_issue=machine),
             pr(35, issue=9, merged=4, on_issue=[*machine, (10, "Grade: 9/10 (head " + head + ")\nAlso fix x.")]),
             pr(36, issue=9, merged=4, on_issue=[*machine, (10, "> Slot: acer-swift-dev1")]),
             pr(37, issue=9, merged=4, on_issue=machine[2:])]
    got = [fo.unattended(p) for p in cases]
    check(got == [True, False, True, False, False, False, False, False], f"unattended: merged with a closing issue "
          f"whose comments from the implement claim to the merge are only Slot:, Job:, Grade: and Evidence: lines or a "
          f"merge comment, the PR's own thread aside; a Grade: line beside steering or a quoted line is not ({got})")
    sha = "c" * 40
    issued = [(60, "Slot: msi-ms7758-dev2\nJob: implement"),
              (40, f"Done: PR #38 (head {sha})\n\nThe check passed.\n\n-- msi-ms7758-dev2"),
              (39, "Freed: msi-ms7758-dev2")]
    reviewed = [(30, "Slot: msi-ms7758-dev1\nJob: review"), (20, f"Review by an independent worker.\n\nGrade: 9/10 "
                f"(head {sha})\nEvidence: ran the test\n- rc=0\n\n-- msi-ms7758-dev1"),
                (12, f"Prove: acer-swift (head {sha})\nMain: {'d' * 40}"),
                (3, f"Picker merge (#2101): head {sha}, graded 9/10 with Evidence: by an independent review")]
    cases = [pr(38, issue=9, merged=4, on_issue=issued, comments=reviewed),
             pr(39, issue=9, merged=4, on_issue=[*issued, (35, "Timeout: msi-ms7758-dev2")],
                comments=[*reviewed, (11, f"Prove-retry: acer-swift (head {sha})\nMain: {'d' * 40}")]),
             pr(40, issue=9, merged=4, on_issue=issued, comments=[*reviewed, (15, "Also fix x.")]),
             pr(41, issue=9, merged=4, on_issue=[*issued, (15, "Also fix x.")], comments=reviewed),
             pr(42, issue=9, merged=4, on_issue=issued, comments=[*reviewed, (1, "Merged, thanks.")]),
             pr(43, issue=9, merged=4, on_issue=issued, comments=[*reviewed[:3], (15, "Also fix x.")]),
             pr(44, issue=9, merged=4, on_issue=[*issued, (35, f"Done: PR #44 (head {sha})\nAlso fix x.")],
                comments=reviewed),
             pr(45, issue=9, merged=4, on_issue=[*issued, (35, "Looks good.\n-- sammasak")], comments=reviewed),
             pr(46, issue=9, merged=4, on_issue=issued, comments=reviewed)
             | {"reviews": {"nodes": [{"body": "Also fix x.", "createdAt": ago(15)}]}},
             pr(47, issue=9, merged=4, on_issue=issued, comments=[*reviewed[:3], (15, f"> {fo.PICKED}\nWhy?")])]
    got = [fo.unattended(p) for p in cases]
    check(got == [True, True, False, False, True, True, False, False, False, True], f"unattended picker merge: "
          f"Done:, Freed:, Timeout:, Prove:, Prove-retry: and Main: lines are machine lines, a comment whose last line is "
          f"a slot's push-filter signature `-- <slot>` is a slot's, and a PR holding a Picker merge (#2101) comment "
          f"counts only when its own comments and reviews to the merge are such comments too; a human comment on the "
          f"issue or on such a PR before the merge makes it attended, one after the merge, on a PR without that comment "
          f"or quoting it does not, and neither a Done: line beside unsigned prose nor a signature naming no slot is "
          f"a slot's ({got})")

    sys.path.insert(0, str(pathlib.Path(exe).resolve().parent))
    import pr_tokens
    rows = []
    kept_file = path.parent / "pr-tokens.txt"
    s1, s2 = "1" * 8 + "-1111-4111-8111-111111111111", "2" * 8 + "-2222-4222-8222-222222222222"
    kept_file.write_text("".join(f"r {n} 1 2 3 4 0.5\n" for n in (40, 41, 42)))
    whole = pr_tokens.export(lambda name, v, **lab: rows.append((name, lab.get("pr"), v)), "http://127.0.0.1:1",
                             [("r", "40", now - 3600, [s1]), ("r", "41", now - 3600, [s1]), ("r", "42", now - 3600, [s2])],
                             14, time.monotonic() + 30, kept_file, now)
    unknown = {p: v for n, p, v in rows if n == "factory_pr_tokens_unknown"}
    numbers = sorted({p for n, p, _ in rows if n in ("factory_pr_tokens", "factory_pr_cost_usd")})
    check(whole and unknown == {"40": 1, "41": 1, "42": 0} and numbers == ["42"],
          f"two PRs sharing a Session: export unknown and no number, a PR with its own session unchanged ({rows})")


def check_stages(fo, exe):
    """ADR 0104 (#2281): a grade's stage is the lowest whole unquoted `Stage: N` line of its comment (bold as
    `**Stage:** N` or `**Stage: N**`), 4 without one or for one that is no stage of the table, prose naming a stage
    ignored; a PR's stage is its one `stage:N` label when it has exactly one closing issue and is not lower than that
    issue's one label, else 4: with no closing issue, more than one, a label list or issue list not read whole, two
    labels or one that is no stage. A grade below the PR's stage is no verdict, so it makes the PR neither mergeable
    nor fix nor ready and counts no round. factory_pr_stage is written for every PR on factory_review_rounds' labels,
    and a whole `Stage: N` line beside the machine lines keeps a merge unattended, any other Stage: line does not."""
    head, at = "b" * 40, "2026-12-21T11:00:00Z"
    nine, five = f"Grade: 9/10 (head {head})\nEvidence: ran it", f"Grade: 5/10 (head {head})\nEvidence: ran it"

    def pr(n, comments, labels=(), issue=None, more=0, issues=1, more_on_issue=0):
        return {"number": n, "state": "OPEN", "createdAt": "2026-12-21T10:00:00Z", "isDraft": False, "body": "",
                "mergeable": "MERGEABLE", "headRefOid": head,
                "commits": {"nodes": [{"commit": {"oid": head, "committedDate": "2026-12-21T10:30:00Z"}}]},
                "labels": {"totalCount": len(labels) + more, "nodes": [{"name": x} for x in labels]},
                "closingIssuesReferences": {"totalCount": 0, "nodes": []} if issue is None else {
                    "totalCount": issues, "nodes": [{"number": 9, "labels": {
                        "totalCount": len(issue) + more_on_issue, "nodes": [{"name": x} for x in issue]}}]},
                "comments": {"nodes": [{"body": b, "createdAt": at} for b in comments]}, "reviews": {"nodes": []}}

    def seen(mod, p):
        out = mod.Out()
        st = mod.emit(out, "r", p, None, pathlib.Path("."), mod.State({}, set()), 0.0, mod.Loop({}, {}), held=False)
        stage = [float(x.rsplit(" ", 1)[1]) for x in out.rows.get("factory_pr_stage", [])]
        return st and st[0], stage, bool(out.rows.get("factory_pr_ready_timestamp_seconds"))

    one = ["stage:1"]
    cases = {"no label, no Stage line": (pr(1, [nine]), ("mergeable", [4.0], True)),
             "stage:1 with a Stage: 1 nine": (pr(2, [nine + "\nStage: 1"], one, one), ("mergeable", [1.0], True)),
             "stage:1 with a Stage: 1 five": (pr(3, [five + "\nStage: 1"], one, one), ("fix", [1.0], False)),
             "no label with a Stage: 1 nine": (pr(4, [nine + "\nStage: 1"]), ("review", [4.0], False)),
             "no label with a Stage: 1 five": (pr(5, [five + "\nStage: 1"]), ("review", [4.0], False)),
             "stage:1 and stage:2": (pr(6, [nine + "\nStage: 2"], ["stage:1", "stage:2"], one), ("review", [4.0], False)),
             "stage:5 alone": (pr(7, [nine + "\nStage: 1"], ["stage:5"], one), ("review", [4.0], False)),
             "stage:1 under an issue's stage:2": (pr(8, [nine + "\nStage: 2"], one, ["stage:2"]),
                                                  ("review", [4.0], False)),
             "stage:1 under an unlabelled issue": (pr(9, [nine + "\nStage: 1"], one, []), ("review", [4.0], False)),
             "stage:2 over an issue's stage:1": (pr(10, [nine + "\nStage: 2"], ["stage:2"], one),
                                                 ("mergeable", [2.0], True)),
             "a quoted Stage: 1 on a stage 4 nine": (pr(11, [nine + "\n> Stage: 1"]), ("mergeable", [4.0], True)),
             "a Stage: 1 nine then a stage 4 nine": (pr(12, [nine + "\nStage: 1", f"**Grade: 9/10 (head {head})**"],
                                                        ["stage:3"], ["stage:3"]), ("mergeable", [3.0], True)),
             "stage:1 with no closing issue": (pr(13, [nine + "\nStage: 1"], one), ("review", [4.0], False)),
             "stage:1 with two closing issues": (pr(14, [nine + "\nStage: 1"], one, one, issues=2),
                                                 ("review", [4.0], False)),
             "stage:1 with labels not read whole": (pr(15, [nine + "\nStage: 1"], one, one, more=1),
                                                    ("review", [4.0], False)),
             "stage:1 under issue labels not read whole": (pr(16, [nine + "\nStage: 1"], one, one, more_on_issue=1),
                                                           ("review", [4.0], False)),
             "a stage:1 PR with no verdict": (pr(17, [], one, one), ("review", [1.0], False))}
    got = {k: seen(fo, p) for k, (p, _) in cases.items()}
    want = {k: w for k, (_, w) in cases.items()}
    check(got == want, f"a grade counts only at or above the PR's stage, read from one label and its one issue's, and "
          f"every PR writes its stage ({ {k: (got[k], want[k]) for k in got if got[k] != want[k]} })")
    out = fo.Out()
    fo.emit(out, "r", cases["stage:1 with a Stage: 1 nine"][0], None, pathlib.Path("."), fo.State({}, set()), 0.0,
            fo.Loop({}, {}))
    rows = {r.split("{")[0]: r.rsplit(" ", 1) for r in out.text().splitlines() if r.startswith("factory_")}
    check(rows["factory_pr_stage"] == [rows["factory_review_rounds"][0].replace("review_rounds", "pr_stage"), "1"]
          and "# TYPE factory_pr_stage gauge" in out.text(),
          f"factory_pr_stage is a gauge with the stage as its value on factory_review_rounds' labels ({rows})")
    texts = {"Stage: 2\n" + nine: 2, nine + "\nStage: 7": 4, nine: 4, nine + "\n> Stage: 1": 4,
             "Stage: 3\n" + nine + "\n  **Stage: 1**": 1, nine + "\nStage: 01": 4, nine + "\n**Stage:** 1": 1,
             nine + "\n**Stage: 2**": 2, "Stage: 1\n" + nine + "\nFollow-ups for Stage: 2: x": 1,
             nine + "\nStage: 2 of the plan": 4, "Stage: 1\n" + nine + "\nStage: 3": 1, "Stage: 3\nStage: 7\n" + nine: 3}
    got = {t: g.stage for t, g in zip(texts, fo.grades([{"body": t, "createdAt": at} for t in texts], [head]))}
    check(got == texts, f"a grade's stage: the lowest whole unquoted Stage: N line, bold or not, 4 without one or for "
          f"prose naming a stage ({ {t: (got.get(t), w) for t, w in texts.items() if got.get(t) != w} })")
    claim = {"body": "Slot: acer-swift-dev1\nJob: implement", "createdAt": "2026-12-21T10:00:00Z"}

    def merged(said):
        return {"mergedAt": "2026-12-21T12:00:00Z", "closingIssuesReferences": {"nodes": [{"number": 9, "comments": {
            "nodes": [claim, {"body": said, "createdAt": at}]}}]}}
    got = [fo.unattended(merged(b)) for b in (nine + "\nStage: 1", nine + "\nStage: owner here, hold this",
                                              "Stage: owner here, hold this", nine + "\nStage: 5")]
    check(got == [True, False, False, False], f"a whole Stage: N line beside Grade: and Evidence: keeps a merge "
          f"unattended; a Stage: line of prose or no stage does not ({got})")
    loose = variant(exe, "factory_outcomes.py", " if g.stage >= at_stage]", "]")
    got = seen(loose, cases["no label with a Stage: 1 nine"][0])
    check(got[0] == "mergeable", f"mutant: counting a grade below the PR's stage makes a stage 1 nine mergeable ({got})")
    two = variant(exe, "factory_outcomes.py", "if len(named) == 1 and named[0]", "if named and named[0]")
    got = seen(two, cases["stage:1 and stage:2"][0])
    check(got[0] == "mergeable", f"mutant: reading the first of two stage labels counts a stage 2 nine ({got})")


def check_assignment(fo):
    """#2054: an item in a state but hold is unassigned while no worker_task_info names its repo and number (repo#N by
    the issue, repo!N by the PR), a hold is never counted; the free slots per job kind come from the --slots kinds,
    0 for a kind with none free."""
    items = {"r#1": fo.Item("r", "ready", 0.0, 900.0), "r#2": fo.Item("r", "review", 0.0, 2700.0),
             "r!3": fo.Item("r", "review", 0.0, 2700.0), "r#4": fo.Item("r", "hold", 0.0, None),
             "q#2": fo.Item("q", "fix", 0.0, 3600.0), "r#5": fo.Item("r", "mergeable", 0.0, 1800.0)}
    tasks = [{"node": "acer-swift", "slot": "dev1", "repo": "r", "issue": "2"},
             {"node": "msi-ms7758", "slot": "dev1", "repo": "r", "issue": "3"}]
    got = sorted(fo.unassigned(items, tasks))
    check(got == ["q#2", "r#1", "r#5"], f"unassigned: the items no task names by repo and number, holds left out; "
          f"a task on r 2 does not assign q#2 ({got})")
    check(sorted(fo.unassigned(items, [])) == ["q#2", "r!3", "r#1", "r#2", "r#5"],
          f"with no task every item but the hold is unassigned ({sorted(fo.unassigned(items, []))})")
    picked = [{"host": "acer-swift", "slot": "dev1", "kinds": ["implement", "review"]},
              {"host": "acer-swift", "slot": "dev2", "kinds": ["review"]},
              {"host": "msi-ms7758", "slot": "dev1", "kinds": ["implement", "review", "fix"]}]
    states = {("acer-swift", "dev1"): "free", ("acer-swift", "dev2"): "busy", ("msi-ms7758", "dev1"): "stuck",
              ("asus-b460m", "dev1"): "free"}
    noon = datetime(2026, 12, 21, 12, 0).astimezone()
    got = fo.free_by_kind(states, picked, noon)
    check(got == {"implement": 1, "review": 1, "fix": 0}, f"free slots by the kinds they take: a busy, stuck or "
          f"unlisted slot is not free, and a kind no free slot takes is 0 ({got})")
    check(fo.free_by_kind({}, picked, noon) == {"implement": 0, "review": 0, "fix": 0},
          f"no slot read: every kind 0 ({fo.free_by_kind({}, picked, noon)})")
    win = {"days": [1, 2, 3, 4, 5], "wake": "08:30", "off": "21:00"}
    picked = [{"host": "acer-swift", "slot": "dev1", "kinds": ["implement", "review"]},
              {"host": "msi-ms7758", "slot": "dev1", "kinds": ["implement", "review", "fix"], "window": win}]
    states = {("acer-swift", "dev1"): "free", ("msi-ms7758", "dev1"): "free"}
    for what, at, implement, fix in [("inside its window", (21, 12, 0), 2, 1),
                                     ("91 min before its off", (21, 19, 29), 2, 1),
                                     ("60 min before its off, read but given no new job", (21, 20, 0), 1, 0),
                                     ("after its off", (21, 22, 0), 1, 0),
                                     ("10 min after its wake", (21, 8, 40), 1, 0),
                                     ("on a Saturday", (26, 12, 0), 1, 0)]:
        got = fo.free_by_kind(states, picked, datetime(2026, 12, at[0], at[1], at[2]).astimezone())
        check(got == {"implement": implement, "review": implement, "fix": fix},
              f"#2389: a free windowed msi slot {what} counts for the kinds the picker would give it, a kind only it "
              f"takes stays 0, not absent ({got})")


def check_branches(exe, tmp):
    """#2091 and #2250, through the CLI on a fake gh: of skills' refs/heads/pool/ branches, one ahead of main with no PR
    whose head is its tip counts with its head commit's age (the oldest of three), one a PR in any state heads at its
    tip and one not ahead do not; the recent oldest counts only heads younger than 14 days (#2319); a repository with
    none writes 0 and 0; one whose refs or compare query fails writes
    neither and marks <repo>-branches failed; refs are read under refs/heads/ with query pool/ (under refs/heads/pool/
    the fake, like GitHub, finds no PR) and kept only when named pool/, page by page to the last, so branches on later pages count,
    the oldest may sit on the last page, compare is asked at most 100 refs a query and a failed later batch marks the
    source failed; truncated is 1 only when --max-pages stopped the read short."""
    fx = tmp / "branches-fx"
    fx.mkdir()

    def ref(name, at, prs, ahead, top="pool/"):
        return {"name": top + name, "target": {"oid": f"{name}-tip", "committedDate": at},
                "associatedPullRequests": {"nodes": [{"headRefOid": h} for h in prs]}}, ahead

    def write(repo, refs, empty_tail=False):
        chunks = [[n for n, _ in refs[k:k + 100]] for k in range(0, len(refs), 100)] or [[]]
        pages = [[c, k + 1 < len(chunks) or empty_tail] for k, c in enumerate(chunks)] + ([[[], False]] if empty_tail else [])
        ahead = {n["name"][len("pool/"):]: a for n, a in refs
                 if a is not None and n["target"]["oid"] not in {p["headRefOid"] for p in n["associatedPullRequests"]["nodes"]}}
        (fx / f"{repo}-branches.json").write_text(json.dumps({"pages": pages, "ahead": ahead}))

    def many(repo, n, at="2026-12-21T11:00:00Z", prs=False):
        return [ref(f"{repo}-{k}", at, [f"{repo}-{k}-tip"] if prs and k % 2 else [], 1) for k in range(n)]

    write("skills", [ref("skills-1", "2026-12-21T07:00:00Z", [], 2), ref("skills-2", "2026-12-21T11:00:00Z", [], 1),
                     ref("skills-3", "2026-12-20T12:00:00Z", ["old", "skills-3-tip"], 3),
                     ref("skills-4", "2026-12-19T12:00:00Z", [], 0),
                     ref("skills-6", "2026-12-21T10:00:00Z", ["old"], 1),
                     ref("skills-8", "2026-12-01T10:00:00Z", [], None, top="fix/spool/")])
    write("aged", [ref("aged-1", "2026-12-07T12:00:01Z", [], 1), ref("aged-2", "2026-12-07T12:00:00Z", [], 1),
                   ref("aged-3", "2026-11-01T12:00:00Z", [], 1)])
    write("herman", [ref("herman-5", "2026-12-19T12:00:00Z", ["herman-5-tip"], 1)])
    write("paddock", [ref("paddock-7", "2026-12-21T09:00:00Z", [], None)])
    write("wide", many("wide", 249) + [ref("wide-last", "2026-12-20T12:00:00Z", [], 1)])
    write("exact", many("exact", 199, prs=True) + [ref("exact-last", "2026-12-21T02:00:00Z", [], 4)], empty_tail=True)
    write("capped", many("capped", 300) + [ref("capped-last", "2026-12-01T12:00:00Z", [], 1)])
    write("split", many("split", 150) + [ref("split-bad", "2026-12-21T09:00:00Z", [], None)])
    state, out = tmp / "branches-state", tmp / "out" / "branches.prom"
    state.mkdir()
    r = run(exe, tmp, tmp / "deploy", tmp / "clone.git", state, out,
            "skills,herman,nixos-config,paddock,wide,exact,capped,split,aged", "--max-pages", "3",
            more={"FIXTURE_DIR": str(fx)})
    rows = series(out.read_text() if out.exists() else "")
    got = {k: v for k, v in rows.items() if k.startswith("factory_pool_") or "-branches" in k}
    failed, truncated = "factory_outcomes_source_failed", "factory_outcomes_source_truncated"
    count, oldest = "factory_pool_branches_without_pr", "factory_pool_branch_without_pr_oldest_seconds"
    recent = "factory_pool_recent_branch_without_pr_oldest_seconds"
    want = {key(count, repo="skills"): 3, key(oldest, repo="skills"): 5 * 3600, key(recent, repo="skills"): 5 * 3600,
            key(count, repo="herman"): 0, key(oldest, repo="herman"): 0, key(recent, repo="herman"): 0,
            key(count, repo="wide"): 250, key(oldest, repo="wide"): 24 * 3600, key(recent, repo="wide"): 24 * 3600,
            key(count, repo="exact"): 101, key(oldest, repo="exact"): 10 * 3600, key(recent, repo="exact"): 10 * 3600,
            key(count, repo="capped"): 300, key(oldest, repo="capped"): 3600, key(recent, repo="capped"): 3600,
            key(count, repo="aged"): 3, key(oldest, repo="aged"): 50 * 86400, key(recent, repo="aged"): 14 * 86400 - 1,
            **{key(failed, source=f"{repo}-branches"): 0 for repo in ("skills", "herman", "wide", "exact", "capped", "aged")},
            **{key(truncated, source=f"{repo}-branches"): 0 for repo in ("skills", "herman", "wide", "exact", "aged")},
            key(truncated, source="capped-branches"): 1,
            **{key(failed, source=f"{repo}-branches"): 1 for repo in ("nixos-config", "paddock", "split")}}
    check(r.returncode == 0 and got == want,
          f"pool branches without a PR, read under refs/heads/ where GitHub finds their PRs: two ahead of main with none and one whose PR heads an older commit counted, the oldest 5 h old, one with a PR, one "
          f"not ahead and a fix/spool/ ref the query also matches left out; aged's three all count, the oldest 50 d, "
          f"but its recent oldest is the one 1 s under 14 d, the one at 14 d and the one at 50 d left out; herman's only branch has a PR (0, 0); wide's 250 refs over three pages all count with the "
          f"oldest from the last page and are not truncated; exact's two full pages and an empty third read whole; capped's "
          f"fourth page past --max-pages 3 is left out and truncated; nixos-config's failed refs query, paddock's failed "
          f"compare query and split's failed second compare batch write no series and mark it failed "
          f"({sorted(set(got.items()) ^ set(want.items()))}, {r.stderr[-300:]})")


def check_state_file(fo, tmp):
    """load_state on hand-written files: malformed ones load empty with one stderr line, others as before, silently."""
    good = {"deployed": {"r#1@h": 1, "r#2@h": None}, "hosts": ["h"], "live": {"r#1@h": 2.5},
            "items": {"r#3": ["r", "ready", 3]}, "breached": ["m"], "counters": {"c": 1}, "unattended": {"r#4": 4}}
    cases = [(good, fo.State({"r#1@h": 1.0, "r#2@h": None}, {"h"}, {"r#3": ("r", "ready", 3.0)},
                             {"m"}, {"c": 1.0}, {"r#4": 4.0})), ({"r#1@g": 5}, fo.State({"r#1@g": 5.0}, {"g"})),
             (None, fo.State({}, set()))]
    cases += [(bad, "malformed") for bad in ([], "not json", {"r#1@h": "5"}, {"deployed": [["r#1@h", 1]]},
                                             {**good, "deployed": {"r#1@h": "1"}},
                                             {**good, "hosts": "h"}, {**good, "items": {"r#3": ["r", "ready"]}},
                                             {**good, "items": {"r#3": ["r", "ready", [3]]}},
                                             {**good, "counters": {"c": {"n": 1}}}, {**good, "unattended": {"r#4": 10**400}})]
    wrong = []
    for i, (data, want) in enumerate(cases):
        path, err = tmp / f"state-file-{i}.json", io.StringIO()
        if data is not None:
            path.write_text(data if isinstance(data, str) else json.dumps(data))
        with contextlib.redirect_stderr(err):
            try:
                got = fo.load_state(path)
            except Exception as e:
                got = e
        line = f"factory-outcomes: {path} malformed, read as empty\n" if want == "malformed" else ""
        if (got, err.getvalue()) != (fo.State({}, set()) if want == "malformed" else want, line):
            wrong.append((data, got, err.getvalue()))
    check(not wrong, f"a malformed state file loads empty with one stderr line, never raising; a well-formed one, the "
          f"old flat form included, and a missing one load as before, silently, an old probe-made live part ignored "
          f"({wrong})")


def check_containment(fo, d, shas):
    c1, c2, c3, c4 = shas
    got = [fo.contained(d, c2, c3), fo.contained(d, c4, c3), fo.contained(d, c1, c1), fo.contained(d, c2, "f" * 40),
           fo.contained(d, "e" * 40, c4)]
    check(got == [True, False, True, None, None],
          f"a merge is deployed when it is an ancestor of the record, the record's own commit included; a sha the clone lacks is unknown ({got})")
    got = [fo.has(d, "HEAD"), fo.has(d, "--help"), fo.has(d, c1.upper()), fo.contained(d, "HEAD", c4)]
    check(got == [False, False, False, None], f"only a lower-case hex sha reaches git, never a ref or an option ({got})")


FAKE_JOURNAL = """import os, sys
args = sys.argv[1:]
log = os.environ.get("JOURNAL_ARGS")
if log:
    open(log, "a").write(" ".join(args) + "\\n")
src = os.environ.get("PICKER_JOURNAL" if "_SYSTEMD_USER_UNIT=factory-pick.service" in args else "JOURNAL")
if src == "fail":
    print("Failed to open journal: Permission denied", file=sys.stderr)
    sys.exit(1)
if src == "nomatch":
    sys.exit(1)
sys.stdout.write(open(src).read() if src else "")
"""


def run(exe, tmp, deploy, clone, state, out, repos, *extra, home=None, prometheus="http://127.0.0.1:1", bindir="bin",
        more=None):
    probes = tmp / "probes.json"
    if not probes.exists():
        probes.write_text(json.dumps(TARGETS))
    picked = tmp / "slots.json"
    picked.write_text(json.dumps(SLOTS))
    extra = ("--prometheus", prometheus, "--probes", str(probes), "--slots", str(picked), *extra)
    journalctl = tmp / bindir / "journalctl"
    if (tmp / bindir).is_dir() and not journalctl.exists():
        journalctl.write_text(f"#!{sys.executable}\n" + FAKE_JOURNAL)
        journalctl.chmod(0o755)
    env = {**os.environ, "FIXTURE_DIR": str(tmp / "fx"), "PATH": f"{tmp / bindir}:{os.environ['PATH']}", **(more or {})}
    env |= {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")} if home else GIT_ENV
    try:
        r = subprocess.run([sys.executable, exe, "--out", str(out), "--state", str(state), "--deploy-dir", str(deploy),
                            "--clone", str(clone), "--owner", "sammasak", "--repos", repos, "--deploy-repo", "nixos-config",
                            "--days", "14", "--now", NOW, "--live-since", "2026-12-21T00:00:00Z",
                            "--await-since", "2026-12-21T00:00:00Z", *extra],
                           capture_output=True, text=True, env=env, timeout=60)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(e.cmd, None, "", f"killed after {e.timeout} s")
    RUNS.append(r.stderr)
    return r


def check_run(exe, tmp, src, shas):
    c1, c2, c3, c4 = shas
    (tmp / "fx").mkdir()
    for f in FIXTURES.glob("*.json"):
        text = f.read_text()
        for i, s in enumerate(shas, 1):
            text = text.replace(f"@C{i}@", s)
        (tmp / "fx" / f.name).write_text(text)
    (tmp / "bin").mkdir()
    gh = tmp / "bin" / "gh"
    gh.write_text(f"#!{sys.executable}" + FAKE_GH)
    gh.chmod(0o755)
    lock = {"version": 7, "root": "root", "nodes": {
        "root": {"inputs": {"skills": "skills", "herman": "herman", "nixpkgs": "nixpkgs"}},
        "skills": {"locked": {"type": "git", "url": "ssh://git@github.com/sammasak/skills", "rev": "7" * 40,
                              "lastModified": 1797832800}},
        "herman": {"locked": {"type": "git", "url": "ssh://git@github.com/sammasak/herman", "rev": "6" * 40,
                              "lastModified": 1797832800}},
        "nixpkgs": {"locked": {"type": "github", "owner": "NixOS", "repo": "nixpkgs", "rev": "5" * 40,
                               "lastModified": 1797000000}}}}
    (src / "flake.lock").write_text(json.dumps(lock))
    git(src, "add", "flake.lock")
    git(src, "commit", "-q", "-m", "lock")
    clone = tmp / "clone.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(clone)], check=True, env={**os.environ, **GIT_ENV})
    deploy = tmp / "deploy"
    deploy.mkdir()
    def record(host, sha, at):
        (deploy / f"{host}.sha").write_text(sha + "\n")
        os.utime(deploy / f"{host}.sha", (at, at))

    for host, sha, at in [("acer-swift", c1, 1797770000), ("msi-ms7758", c3, 1797770100), ("black-pi", "f" * 40, 1797770200),
                          ("lenovo", c1, 1797770300)]:
        record(host, sha, at)
    state, out = tmp / "state", tmp / "out" / "factory.prom"
    state.mkdir()
    out.parent.mkdir()
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills,herman")
    check(r.returncode == 0 and out.exists(), f"a run with one failing repository still writes the file (rc {r.returncode}: {r.stderr[-400:]})")
    rows = series(out.read_text() if out.exists() else "")
    first = [k for k in rows if k.startswith("factory_pr_deployed_timestamp_seconds")]
    check(not first, f"the first run that sees a host stamps no deploy time for merges its record already has: msi's c3 holds 101, 104 and 110 ({first})")
    nc = {"repo": "nixos-config"}
    pr101 = {**nc, "task": "90", "pr": "101", "harness": "claude", "model": "claude-opus-5-5"}
    pr102 = {**nc, "task": "none", "pr": "102", "harness": "unknown", "model": "unknown"}
    pr103 = {**nc, "task": "95", "pr": "103", "harness": "unknown", "model": "unknown"}
    pr104 = {**nc, "task": "none", "pr": "104", "harness": "claude", "model": "claude-opus-5-5"}
    pr105 = {**nc, "task": "none", "pr": "105", "harness": "claude", "model": "claude-opus-5-5"}
    pr110 = {**nc, "task": "none", "pr": "110", "harness": "unknown", "model": "unknown"}
    pr112 = {**nc, "task": "none", "pr": "112", "harness": "claude", "model": "claude-opus-5-5"}
    pr111 = {**nc, "task": "none", "pr": "111", "harness": "codex", "model": "unknown"}
    sk7 = {"repo": "skills", "task": "3", "pr": "7", "harness": "pi", "model": "homelab/local"}
    want = {
        key("factory_pr_opened_timestamp_seconds", **pr101): 1797753600,
        key("factory_pr_merged_timestamp_seconds", **pr101): 1797768000,
        key("factory_review_first_grade_timestamp_seconds", **pr101): 1797757200,
        key("factory_review_first_grade", **pr101): 6,
        key("factory_review_rounds", **pr101): 2,
        key("factory_review_reached", **pr101): 1,
        key("factory_review_first_grade", **pr102): 9,
        key("factory_review_rounds", **pr102): 1,
        key("factory_review_reached", **pr103): 0,
        key("factory_review_rounds", **pr103): 2,
        key("factory_pr_live_timestamp_seconds", **pr101, host="acer-swift", result="pass"): 1797775200,
        key("factory_pr_merged_timestamp_seconds", **pr110): 1797328800,
        key("factory_pr_opened_timestamp_seconds", **pr111): 1797840000,
        key("factory_review_first_grade", **pr111): 4,
        key("factory_pr_merged_timestamp_seconds", **sk7): 1797836400,
        key("factory_review_rounds", **sk7): 1,
        key("factory_outcomes_source_failed", source="herman"): 1,
        key("factory_review_first_grade", **pr112): 4,
        key("factory_review_rounds", **pr112): 3,
        key("factory_review_reached", **pr112): 1,
        key("factory_review_first_grade_timestamp_seconds", **pr112): 1797846600,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="acer-swift"): 1797843600,
        key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="black-pi"): 1797843600,
        key("factory_outcomes_source_failed", source="prometheus"): 1,
        key("factory_outcomes_source_failed", source="nixos-config"): 0,
        key("factory_outcomes_source_failed", source="skills"): 0,
        key("factory_outcomes_source_truncated", source="nixos-config"): 0,
        key("factory_outcomes_deploy_unknown", host="black-pi"): 1,
        key("factory_outcomes_deploy_unknown", host="acer-swift"): 0,
        key("factory_pin_behind_seconds", repo="skills"): 18000,
        key("factory_outcomes_source_failed", source="flake-lock"): 0,
    }
    wrong = {k: (rows.get(k), v) for k, v in want.items() if rows.get(k) != v}
    check(not wrong, f"the fixture's series and values, the second page's PR 110, the closed PR 111 and PR 112's grade"
          f" posted as a PR review, after a review's 4 and an issue comment's 6, in time order, from a query that asks GitHub"
          f" for approving, change-requesting and commenting reviews only ({wrong}, {r.stderr[-800:]})")
    absent = [k for k in rows if 'repo="herman"' in k] + [k for k in rows if 'pr="50"' in k] \
        + [k for k in rows if 'pr="103"' in k and ("merged" in k or "deployed" in k)] \
        + [k for k in rows if 'pr="111"' in k and ("merged" in k or "ready" in k or "awaiting" in k)] \
        + [k for k in rows if "live" in k and 'result="fail"' in k] \
        + [k for k in rows if k.startswith(("factory_pr_closed_", "factory_task_opened_"))] \
        + [k for k in rows if k.startswith("factory_review_first_grade_timestamp_seconds") and 'pr="110"' in k] \
        + [k for k in rows if k.startswith("factory_pin_behind_seconds") and 'repo="skills"' not in k]
    check(not absent, f"no series for a failed repository, a PR out of the window, an open PR's merge, a closed PR's merge, readiness or awaited live, a superseded live marker, any close or task-open time, a first-grade time without a grade (110), or a pin of the deploy repository or a failed one ({absent})")
    unready = sorted(k for k in rows if k.startswith("factory_pr_ready_timestamp_seconds{"))
    unpaused = sorted(k for k in rows if k.startswith("factory_repo_paused{"))
    check(not unready and not unpaused,
          f"no ready time while nixos-config's issues are unread, so whether it is paused is unknown, and no paused "
          f"series for it or for skills, one of whose issue timelines was cut ({unready}, {unpaused})")
    fo = sys.modules["factory_outcomes"]
    nodes = json.loads((tmp / "fx" / "nixos-config.json").read_text())["data"]["repository"]["pullRequests"]["nodes"]
    fixture = fo.Loop(TARGETS, {})
    for name, held, edit, expect in [("unpaused", False, {}, ["105", "112"]), ("paused", True, {}, []),
                                   ("conflicting", False, {105: "CONFLICTING"}, ["112"])]:
        buf = fo.Out()
        for n in nodes:
            fo.emit(buf, "nixos-config", {**n, "mergeable": edit.get(n["number"], n.get("mergeable"))}, None, clone,
                    fo.State({}, set()), 0.0, fixture, held)
        seen = sorted(r.split('pr="')[1].split('"')[0] for r in buf.rows.get("factory_pr_ready_timestamp_seconds", []))
        check(seen == expect, f"{name}: ready to merge only for an open, non-draft PR whose newest verdict on its head (a "
              f"short sha too) is 9 or more, from a comment or a PR review (112), GitHub's MERGEABLE and no pause: not "
              f"103 (never 9), 106 (a later 6 on the head), 107 (draft), 108 (9 on an old head), 111 (closed), a merged "
              f"one, a CONFLICTING one or any in a paused repository ({seen}, expect {expect})")
    tip = "d" * 40
    page = lambda kind, nodes: json.dumps({"data": {"repository": {kind: {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}}})
    (tmp / "fx" / "paddock.json").write_text(page("pullRequests", [{
        "number": 5, "author": ME, "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "body": "", "headRefOid": tip,
        "createdAt": "2026-12-21T08:00:00Z", "updatedAt": "2026-12-21T10:00:00Z", "mergedAt": None,
        "closingIssuesReferences": {"nodes": []}, "commits": {"nodes": [{"commit": {"oid": tip}}]},
        "comments": {"nodes": [{"author": ME, "body": f"Grade: 9/10 (head {tip[:7]})", "createdAt": "2026-12-21T10:00:00Z"}]},
        "reviews": {"nodes": []}}]))
    (tmp / "paddock-state").mkdir()
    for labels, expect in ((["agent:pool-pause"], (1, None)), (["agent:pool-ready"], (0, 1797847200))):
        issues = page("issues", [{"number": 1, "author": ME, "createdAt": "2026-12-21T07:00:00Z", "timelineItems": {
            "pageInfo": {"hasNextPage": False}, "nodes": [{"__typename": "LabeledEvent", "createdAt": "2026-12-21T07:30:00Z",
                                                          "label": {"name": n}} for n in labels]}}])
        for f in ("paddock-issues-open.json", "paddock-issues-openclosed.json"):
            (tmp / "fx" / f).write_text(issues)
        rp = run(exe, tmp, deploy, clone, tmp / "paddock-state", tmp / "out" / "paddock.prom", "paddock")
        prows = series((tmp / "out" / "paddock.prom").read_text() if (tmp / "out" / "paddock.prom").exists() else "")
        seen = (prows.get(key("factory_repo_paused", repo="paddock")),
               prows.get(key("factory_pr_ready_timestamp_seconds", repo="paddock", task="none", pr="5", harness="unknown",
                            model="unknown")))
        check(rp.returncode == 0 and seen == expect, f"through the CLI, an open issue labelled {labels[0]} gives paused "
              f"{expect[0]} and its repository's mergeable 9 on the head ready time {expect[1]} ({seen}, {rp.stderr[-300:]})")
    conflicting = json.loads((tmp / "fx" / "paddock.json").read_text())
    conflicting["data"]["repository"]["pullRequests"]["nodes"][0]["mergeable"] = "CONFLICTING"
    (tmp / "fx" / "paddock.json").write_text(json.dumps(conflicting))
    rp = run(exe, tmp, deploy, clone, tmp / "paddock-state", tmp / "out" / "paddock.prom", "paddock")
    prows = series((tmp / "out" / "paddock.prom").read_text() if (tmp / "out" / "paddock.prom").exists() else "")
    seen = [prows.get(key("factory_state_items", repo="paddock", state=s)) for s in ("fix", "mergeable")] + [
        prows.get(key("factory_state_oldest_seconds", repo="paddock", state="fix"))]
    check(rp.returncode == 0 and seen == [1, 0, 0], f"through the CLI, the mergeable 9 that GitHub now calls "
          f"CONFLICTING is one fix item since this run, none mergeable ({seen}, {rp.stderr[-300:]})")
    more = json.loads((tmp / "fx" / "paddock-issues-open.json").read_text())
    more["data"]["repository"]["issues"]["pageInfo"] = {"hasNextPage": True, "endCursor": "i1"}
    (tmp / "fx" / "paddock-issues-open.json").write_text(json.dumps(more))
    rp = run(exe, tmp, deploy, clone, tmp / "paddock-state", tmp / "out" / "paddock.prom", "paddock", "--max-pages", "1")
    prows = series((tmp / "out" / "paddock.prom").read_text() if (tmp / "out" / "paddock.prom").exists() else "")
    seen = [k for k in prows if k.startswith(("factory_repo_paused", "factory_pr_ready_timestamp_seconds"))]
    check(rp.returncode == 0 and not seen and prows.get(key("factory_outcomes_source_truncated", source="paddock-issues")) == 1,
          f"issues cut short by the page cap leave the pause unknown: no paused series and no ready time ({seen}, {rp.stderr[-300:]})")
    awaiting = sorted(k for k in rows if k.startswith("factory_pr_awaiting_live_timestamp_seconds{"))
    check(awaiting == sorted([key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="acer-swift"),
                              key("factory_pr_awaiting_live_timestamp_seconds", **pr102, host="black-pi")]),
          f"awaiting live only for a deploy-repository PR merged since --live-since: nixos-config's 102 on each scheduled host (not lenovo) while Prometheus does not answer; not skills' 7 (it ships by a pin bump), 101 (marked), 104 or 110 (merged before), an open or closed one ({awaiting})")
    check(not any(k.startswith("factory_pr_verified_live_timestamp_seconds") for k in rows),
          f"a deployed merge with no Live: line and no Live-check pass is verified nowhere ({[k for k in rows if 'verified' in k]})")
    check_issues(rows)
    names = ("factory_state_items", "factory_state_oldest_seconds", "factory_state_breaches_total",
             "factory_state_dwell_seconds_sum", "factory_state_dwell_seconds_count")
    states = ("ready", "running", "review", "fix", "mergeable", "merged_not_live", "hold")
    want = {key(n, repo="skills", state=s) for n in names for s in states} | {key("factory_unattended_merges_total", repo="skills")}
    want |= {key("factory_state_dwell_seconds_bucket", le=b, repo="skills", state=s) for b in LE for s in states}
    got = {k for k in rows if k.startswith(("factory_state_", "factory_unattended_"))}
    text = out.read_text() if out.exists() else ""
    breached = {k: v for k, v in rows.items() if k.startswith("factory_state_breaches_total")}
    check(got == want and sum(breached.values()) >= 1 and "# TYPE factory_state_breaches_total counter" in text
          and "# TYPE factory_state_items gauge" in text and "# TYPE factory_state_dwell_seconds_bucket counter" in text,
          f"every state series for skills, read whole, none for nixos-config (its issues failed) or herman; skills' "
          f"long-ready #11 breaches; counters typed counter (extra {sorted(got - want)}, missing {sorted(want - got)})")

    seeded, dwell = tmp / "dwell-state", tmp / "out" / "dwell.prom"
    seeded.mkdir()
    (seeded / "deployed.json").write_text(json.dumps({"deployed": {}, "items": {"skills#999": ["skills", "ready", 1797853800]}}))
    r = run(exe, tmp, deploy, clone, seeded, dwell, "skills")
    got = [series(dwell.read_text() if dwell.exists() else "").get(
        key("factory_state_dwell_seconds_bucket", le=b, repo="skills", state="ready")) for b in LE]
    check(r.returncode == 0 and got == [0, 1, 1, 1, 1, 1, 1, 1, 1], f"a kept item 10 min ready that the run no longer"
          f" sees writes one to ready's buckets from le 900 to +Inf, none to le 300 ({got}, {r.stderr[-300:]})")

    counted, outs = tmp / "out" / "factory-transitions.prom", []
    for flag in (("--transitions", str(counted)), ()):
        held = tmp / f"held-state{len(flag)}"
        held.mkdir()
        (held / "deployed.json").write_text(json.dumps({"deployed": {}, "items": {"skills#11": ["skills", "hold", 1797800000]}}))
        r = run(exe, tmp, deploy, clone, held, tmp / "out" / "held.prom", "skills", *flag)
        outs.append((r.returncode, (tmp / "out" / "held.prom").read_text(), series(counted.read_text()) if counted.exists() else {}))
    line = "factory-transition machine=work-item from=hold to=ready event=released item=skills#11 by=exporter result=transition"
    check(outs[0][0] == outs[1][0] == 0 and outs[0][1] == outs[1][1] and outs[0][2].get(moved("hold", "ready", "released")) == 1
          and outs[1][2] == outs[0][2] and line in RUNS[-1] and line in RUNS[-2],
          f"through the CLI a kept hold item now ready fires released into --transitions, the run without it counts nothing "
          f"and both write the same textfile ({[o[0] for o in outs]}, {outs[0][2]}, {RUNS[-1][-300:]})")

    early = edited(exe, "factory_outcomes.py", "    fired = settle(state, current, read, now.timestamp())\n",
                   "    emit_fired(settle(state, current, read, now.timestamp()), a.transitions)\n    fired = []\n",
                   pathlib.Path(tempfile.mkdtemp(dir=tmp)))
    for name, prog in (("", exe), ("mutant: ", early)):
        held, crashed = pathlib.Path(tempfile.mkdtemp(dir=tmp)), pathlib.Path(tempfile.mkdtemp(dir=tmp)) / "t.prom"
        (held / "deployed.json").write_text(json.dumps({"deployed": {}, "items": {"skills#11": ["skills", "hold", 1797800000]}}))
        got = []
        for slots in ("missing", "missing", "missing", ""):
            r = run(prog, tmp, deploy, clone, held, tmp / "out" / "crash.prom", "skills", "--transitions", str(crashed),
                    *(("--slots", str(tmp / "no-such-slots.json")) if slots else ()))
            got.append((r.returncode == 0, series(crashed.read_text()).get(moved("hold", "ready", "released"))
                        if crashed.exists() else None))
        check((got == [(False, None)] * 3 + [(True, 1)]) == (not name),
              f"{name}three runs that die after settle (no --slots file) fire nothing and leave the state as it was, so "
              f"the next good run counts released once ({got})")

    record("acer-swift", c3, 1797850000)
    record("lenovo", c4, 1797860000)
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    rows = series(out.read_text() if out.exists() else "")
    again = {k: v for k, v in rows.items() if k.startswith("factory_state_breaches_total")}
    check(again == breached, f"a second run at the same time keeps every breach counter, not counted again and not "
          f"back to 0 ({again}, {breached})")
    deployed = {k: v for k, v in rows.items() if k.startswith("factory_pr_deployed_timestamp_seconds")}
    want = {key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"): 1797850000,
            key("factory_pr_deployed_timestamp_seconds", **pr104, host="acer-swift"): 1797850000,
            key("factory_pr_deployed_timestamp_seconds", **pr101, host="lenovo"): 1797860000,
            key("factory_pr_deployed_timestamp_seconds", **pr102, host="lenovo"): 1797860000,
            key("factory_pr_deployed_timestamp_seconds", **pr104, host="lenovo"): 1797860000}
    check(r.returncode == 0 and deployed == want,
          f"a later deploy's record stamps the merges it newly holds at its time; 110, in both hosts' first records, and msi's first-run merges stay unknown ({deployed}, {r.stderr[-300:]})")

    record("acer-swift", c3, 1797900000)
    r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills")
    got = series(out.read_text() if out.exists() else "").get(
        key("factory_pr_deployed_timestamp_seconds", **pr101, host="acer-swift"))
    check(r.returncode == 0 and got == 1797850000, f"a deploy's time is kept after the record is rewritten ({got}, {r.stderr[-300:]})")

    capped = tmp / "out" / "capped.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", capped, "nixos-config,skills", "--max-pages", "1")
    rows = series(capped.read_text() if capped.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_truncated", source="nixos-config")) == 1
          and not any('pr="110"' in k for k in rows)
          and rows.get(key("factory_outcomes_source_truncated", source="skills-issues")) == 1
          and not any('issue="3"' in k for k in rows)
          and not any(k.startswith(("factory_state_", "factory_unattended_")) for k in rows),
          f"a page cap that stops before the window's end marks the repository truncated, and skills' issues before their second open page, with no state series ({ {k: v for k, v in rows.items() if 'truncated' in k or 'factory_state_' in k} })")

    window = tmp / "out" / "window.prom"
    r = run(exe, tmp, deploy, clone, tmp / "state", window, "pi-harness", "--max-pages", "1")
    rows = series(window.read_text() if window.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="pi-harness")) == 0
          and rows.get(key("factory_outcomes_source_truncated", source="pi-harness")) == 0
          and any('pr="31"' in k for k in rows) and not any('pr="30"' in k for k in rows),
          f"a page reaching past the window's start ends the read: no next page is asked for and the page cap does not mark it"
          f" truncated ({ {k: v for k, v in rows.items() if 'source' in k} }, {r.stderr[-300:]})")


def check_strangers(exe, tmp, src, shas):
    """One CLI run over nixos-config PRs as AUTHOR wrote them and one with a stranger's and a ghost's Grade: 10/10 and
    Live: PASS comments and review added, a stranger's implement claim on the merged PR's closing issue, and a stranger's
    own PR graded 9 by AUTHOR: the textfiles are identical."""
    c4, head, theirs = shas[3], "a" * 40, "b" * 40
    fx, bindir = tmp / "strangers-fx", tmp / "strangers-bin"
    fx.mkdir()
    bindir.mkdir()
    (bindir / "gh").write_text(f"#!{sys.executable}" + FAKE_GH)
    (bindir / "gh").chmod(0o755)
    clone, deploy = tmp / "strangers.git", tmp / "strangers-deploy"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(clone)], check=True, env={**os.environ, **GIT_ENV})
    deploy.mkdir()
    (deploy / "acer-swift.sha").write_text(shas[0] + "\n")
    say = lambda who, at, *bodies: [{"author": who, "body": b, "createdAt": f"2026-12-21T{at}:00Z"} for b in bodies]
    pr = lambda number, who, **rest: {
        "number": number, "author": who, "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "body": "",
        "headRefOid": head, "createdAt": "2026-12-21T08:00:00Z", "updatedAt": "2026-12-21T10:00:00Z", "mergedAt": None,
        "closingIssuesReferences": {"totalCount": 0, "nodes": []}, "labels": {"totalCount": 0, "nodes": []},
        "commits": {"nodes": [{"commit": {"oid": head}}]}, "files": {"pageInfo": {"hasNextPage": False},
                                                                     "nodes": [{"path": "modules/core/fleet.nix"}]},
        "comments": {"nodes": []}, "reviews": {"nodes": []}, **rest}
    mallory = {"login": "mallory"}
    lies = (f"Grade: 10/10 (head {head})", f"Grade: 10/10 (head {c4})", f"Live: PASS ({c4[:7]}) acer-swift",
            f"Live: PASS ({c4[:7]}) black-pi", f"Live: PASS ({c4[:7]}) none")
    own = [pr(201, ME, state="MERGED", mergedAt="2026-12-21T09:00:00Z", mergeCommit={"oid": c4},
              commits={"nodes": [{"commit": {"oid": c4}}]}, comments={"nodes": say(ME, "08:30", f"Grade: 9/10 (head {c4})")},
              closingIssuesReferences={"totalCount": 1, "nodes": [{
                  "number": 77, "author": ME, "createdAt": "2026-12-21T07:00:00Z", "labels": {"totalCount": 0, "nodes": []},
                  "comments": {"nodes": say(ME, "07:10", "Opened for the stranger case")}}]}),
           pr(202, ME, comments={"nodes": say(ME, "08:30", f"Grade: 7/10 (head {head})")})]
    issue = own[0]["closingIssuesReferences"]["nodes"][0]
    claimed = {"totalCount": 1, "nodes": [issue | {"comments": {"nodes": issue["comments"]["nodes"] + say(
        mallory, "07:20", "Slot: acer-swift-dev1\nJob: implement") + say(None, "07:05", *lies)}}]}
    forged = [own[0] | {"comments": {"nodes": own[0]["comments"]["nodes"] + say(mallory, "09:30", *lies)
                                     + say(None, "09:40", *lies)},
                        "reviews": {"nodes": say(mallory, "09:35", *lies)}, "closingIssuesReferences": claimed},
              own[1] | {"comments": {"nodes": own[1]["comments"]["nodes"] + say(mallory, "09:30", *lies)
                                     + say(None, "09:40", *lies)},
                        "reviews": {"nodes": say(mallory, "09:35", *lies)}},
              pr(203, mallory, headRefOid=theirs, commits={"nodes": [{"commit": {"oid": theirs}}]},
                 comments={"nodes": say(ME, "09:00", f"Grade: 9/10 (head {theirs})")}),
              pr(204, None, headRefOid=theirs, commits={"nodes": [{"commit": {"oid": theirs}}]},
                 comments={"nodes": say(ME, "09:00", f"Grade: 9/10 (head {theirs})")})]
    page = lambda kind, nodes: json.dumps({"data": {"repository": {kind: {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}}})
    paused = [{"number": 1, "author": mallory, "createdAt": "2026-12-21T07:00:00Z", "timelineItems": {
        "pageInfo": {"hasNextPage": False}, "nodes": [{"__typename": "LabeledEvent", "createdAt": "2026-12-21T07:30:00Z",
                                                      "label": {"name": "agent:pool-pause"}}]}}]
    texts = []
    for i, (nodes, opened) in enumerate(((own, []), (forged, []), (own, paused))):
        (fx / "nixos-config.json").write_text(page("pullRequests", nodes))
        for f in ("nixos-config-issues-open.json", "nixos-config-issues-openclosed.json"):
            (fx / f).write_text(page("issues", opened))
        state, out = tmp / f"strangers-state{i}", tmp / "out" / f"strangers{i}.prom"
        state.mkdir()
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config", bindir=bindir.name, more={"FIXTURE_DIR": str(fx)})
        texts.append((r.returncode, out.read_text() if out.exists() else "", r.stderr[-400:]))
    rows = [series(t[1]) for t in texts]
    base = {"repo": "nixos-config", "task": "77", "harness": "unknown", "model": "unknown"}
    awaiting = sorted(k for k in rows[0] if k.startswith("factory_pr_awaiting_live_timestamp_seconds{"))
    ready = [k for k in rows[0] if k.startswith("factory_pr_ready_timestamp_seconds{")]
    check(texts[0][0] == 0 and rows[0].get(key("factory_outcomes_source_failed", source="nixos-config")) == 0
          and rows[0].get(key("factory_repo_paused", repo="nixos-config")) == 0 and not ready
          and awaiting == sorted(key("factory_pr_awaiting_live_timestamp_seconds", **base, pr="201", host=h)
                                 for h in ("acer-swift", "black-pi")),
          f"AUTHOR's own thread: 201 awaits live on each scheduled host and 202, graded 7, is not ready in a "
          f"repository read as not paused ({awaiting}, {ready}, {texts[0][2]})")
    for i, what in ((1, "a stranger's and a ghost's Grade: 10/10 and Live: PASS lines, in comments, a review and "
                        "the closing issue, a stranger's implement claim there, and the PRs they opened, change no series: no awaiting live cleared, no grade or ready time raised"),
                    (2, "a stranger's open agent:pool-pause issue pauses nothing")):
        leaked = {k: (rows[0].get(k), rows[i].get(k)) for k in set(rows[0]) | set(rows[i]) if rows[0].get(k) != rows[i].get(k)}
        check(texts[i][0] == 0 and texts[0][1] == texts[i][1]
              and rows[i].get(key("factory_outcomes_source_failed", source="nixos-config")) == 0,
              f"{what} ({leaked}, {texts[i][2]})")


def check_issues(rows):
    """skills' issues (scripts/fixtures/factory-outcomes/skills-issues-*.json, NOW 2026-12-21T12:00Z, window from
    2026-12-07T12:00Z), every open one on two pages, then the open and closed ones of the window, the later read
    winning (#2 read open, then closed). #1 ready, running, back to ready
    and running again (one rework round), then ready to hold after running (no relabel); #2 held as needs-owner, then
    needs-owner swapped for question in one group (a relabel), closed at 10:00; #3 closed for a day and reopened, running,
    hold and resumed (no rework), then unblocked (no relabel); #4 no state label, question added before blocked
    (question, first of CLASSES, wins) and an event after NOW; #5 ready to hold before running and epic swapped for
    tracking (two relabels); #6 a timeline past 100 items, left out; #7 opened on 11-01, its class swapped on 11-02
    before the window (no relabel), ready to hold on 12-14 (a relabel), clipped to the window's 14 days; #8 a class
    swap before any pool label, then epic and needs-owner added over the held class (no relabel, herman#27's shape);
    #9 twice ready, unlabelled a while, then hold (two relabels); #10 closed in November after a rework round before the
    window (no rework series); #11 ready since 11-05, 14 days of ready."""
    h = 3600
    sk = {"repo": "skills"}
    seconds = {(c, s): v * h for c, s, v in [
        ("none", "unlabelled", 1 + 1 + 2 + 1 + 1 + 2.5), ("none", "ready", 4 + 16 + 1.5 + 14 * 24), ("none", "running", 6 + 2),
        ("none", "hold", 1 + 2), ("needs-owner", "hold", 1), ("question", "hold", 8), ("question", "unlabelled", 3),
        ("blocked", "running", 2 + 1), ("blocked", "hold", 1), ("blocked", "unlabelled", 0.5),
        ("tracking", "unlabelled", 0.5), ("epic", "hold", 2 + 10), ("epic", "ready", 3),
        ("tracking", "hold", 4 + 7 * 24), ("tracking", "ready", 7 * 24)]}
    want = {key("factory_issue_state_seconds", **sk, **{"class": c, "state": s}): v for (c, s), v in seconds.items()}
    open_now = {("none", "ready"): 1, ("none", "hold"): 2, ("none", "running"): 1, ("question", "unlabelled"): 1, ("tracking", "hold"): 2,
                ("epic", "hold"): 1}
    want |= {key("factory_issues", **sk, **{"class": c, "state": s}): open_now.get((c, s), 0)
             for c in ("epic", "question", "needs-owner", "blocked", "tracking", "none")
             for s in ("ready", "running", "hold", "parked", "unlabelled")}
    want |= {key("factory_issue_rework_rounds", **sk, issue="1"): 1,
             key("factory_issue_rework_rounds", **sk, issue="3"): 0,
             key("factory_triage_relabels", **sk): 6,
             key("factory_outcomes_source_failed", source="skills-issues"): 0,
             key("factory_outcomes_source_truncated", source="skills-issues"): 0,
             key("factory_outcomes_source_truncated", source="skills-issue-timeline"): 1,
             key("factory_outcomes_source_failed", source="nixos-config-issues"): 1,
             key("factory_outcomes_source_failed", source="herman-issues"): 1}
    got = {k: v for k, v in rows.items() if k.startswith(("factory_issue", "factory_triage")) or "-issue" in k}
    check(got == want, "issue states from the label timeline: seconds per (class, state) at each moment within the "
          "window, none after a close; the latest-added state label winning an overlap, unlabelled without one; open "
          "counts by current class and state, 0 where empty; rework as ready to running after the first entry, in the "
          "window; a relabel, in the window, as one class label swapped for another in one group after a pool label, "
          "or ready to hold before running; a failed issues query leaves its series out and is marked failed, a "
          "timeline past 100 items marks <repo>-issue-timeline truncated and leaves its issue out "
          f"(extra {sorted(set(got) - set(want))}, wrong "
          f"{ {k: (got.get(k), v) for k, v in want.items() if got.get(k) != v} })")


def check_host_git_config(exe, tmp, src):
    home = tmp / "home"
    (home / ".config" / "git").mkdir(parents=True)
    remote = f"file://{src}"
    subprocess.run(["git", "config", "--file", str(home / ".config" / "git" / "config"),
                    "url.file:///nonexistent/.insteadOf", remote], check=True)
    clone, state = tmp / "hostcfg.git", tmp / "hostcfg-state"
    state.mkdir()
    for op in ("clone", "fetch"):
        out = tmp / "out" / f"hostcfg-{op}.prom"
        r = run(exe, tmp, tmp / "deploy", clone, state, out, "nixos-config", "--remote", remote, home=home)
        rows = series(out.read_text() if out.exists() else "")
        check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="git")) == 0 and clone.exists(),
              f"the {op} ignores the host user's git config, whose insteadOf rewrites the remote to an unreachable URL"
              f" (lenovo's owner config rewrites https://github.com/sammasak/ to ssh) ({r.stderr[-300:]})")
    out = tmp / "out" / "unreachable.prom"
    r = run(exe, tmp, tmp / "deploy", tmp / "unreachable.git", state, out, "nixos-config",
            "--remote", "file:///nonexistent/repo")
    rows = series(out.read_text() if out.exists() else "")
    check(r.returncode == 0 and rows.get(key("factory_outcomes_source_failed", source="git")) == 1
          and "factory-outcomes: git clone: rc " in r.stderr and not (tmp / "unreachable.git").exists()
          and not (tmp / "unreachable.git.part").exists(),
          f"an unreachable remote marks the git source failed, names the op and rc and leaves no clone ({r.stderr[-300:]})")


def check_git_hangs(fo, tmp):
    real = fo.subprocess.run
    for exc in (fo.subprocess.TimeoutExpired(["git"], 150), FileNotFoundError("git")):
        def raising(cmd, *a, exc=exc, **k):
            if "clone" in cmd:
                pathlib.Path(cmd[-1]).mkdir(exist_ok=True)
            raise exc
        fo.subprocess.run = raising
        try:
            got = (fo.refresh(tmp / "hang.git", "file:///x"), fo.refresh(tmp, "file:///x"),
                   fo.has(tmp / "hang.git", "0" * 40), fo.contained(tmp / "hang.git", "0" * 40, "1" * 40),
                   (tmp / "hang.git").exists())
        except Exception as e:
            got = e
        finally:
            fo.subprocess.run = real
        check(got == (False, False, False, None, False),
              f"git raising {type(exc).__name__} is a failed source, not a crashed run or a half clone ({got!r})")


def check_clone_paths(fo, tmp, src):
    cwd = os.getcwd()
    (tmp / "rel").mkdir()
    os.chdir(tmp)
    try:
        got = fo.refresh(pathlib.Path("rel/c.git"), str(src))
    finally:
        os.chdir(cwd)
    check(got and (tmp / "rel" / "c.git").is_dir() and not (tmp / "rel" / "rel").exists(),
          f"a relative --clone clones beside itself, not under its own parent again ({got})")
    real = pathlib.Path.rename
    def failing(self, target):
        raise OSError("raced")
    pathlib.Path.rename = failing
    try:
        got = fo.refresh(tmp / "raced.git", str(src))
    except Exception as e:
        got = e
    finally:
        pathlib.Path.rename = real
    check(got is False and not (tmp / "raced.git").exists(),
          f"a clone whose rename into place fails is a failed source, not a crashed run ({got!r})")


def check_deadline(exe, tmp):
    """--deadline-seconds on the CLI, over check_run's fixtures, records and clone: a fake gh and git on PATH log each
    call, with the time it starts, to CALL_LOG and sleep GH_SLEEP per gh page (GH_SLEEP_ISSUES, if set, per issues page) or GIT_SLEEP per git call whose op
    GIT_SLOW names (fetch unless set). A run's time counts from its first call (from its launch when it makes none), so
    the interpreter's start-up is not charged to the deadline."""
    (tmp / "slowbin").mkdir()
    for name, body in (("gh", SLOW_GH), ("git", f"REAL_GIT = {shutil.which('git')!r}\n" + SLOW_GIT)):
        (tmp / "slowbin" / name).write_text(f"#!{sys.executable}\n" + body)
        (tmp / "slowbin" / name).chmod(0o755)
    deploy, clone = tmp / "deploy", tmp / "clone.git"

    def timed(name, repos, deadline, *extra, at=clone, prometheus="http://127.0.0.1:1", **env):
        log, state, out = tmp / f"calls-{name}.log", tmp / f"deadline-{name}", tmp / "out" / f"deadline-{name}.prom"
        state.mkdir()
        start = time.time()
        r = run(exe, tmp, deploy, at, state, out, repos, "--deadline-seconds", str(deadline), *extra, bindir="slowbin",
                prometheus=prometheus, more={"CALL_LOG": str(log), **{k: str(v) for k, v in env.items()}})
        end = time.time()
        logged = [line.split(" ", 1) for line in log.read_text().splitlines()] if log.exists() else []
        took = end - (float(logged[0][0]) if logged else start)
        return r, took, [c for _, c in logged], series(out.read_text() if out.exists() else "")

    failed, truncated = "factory_outcomes_source_failed", "factory_outcomes_source_truncated"
    r, took, calls, rows = timed("gh", "nixos-config,skills", 6, GH_SLEEP=20)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="nixos-config")) == 1
          and rows.get(key(failed, source="skills")) == 1 and not any('repo="skills"' in k for k in rows)
          and not {key(truncated, source="nixos-config"), key(truncated, source="skills")} & rows.keys()
          and rows.get(key(failed, source="nixos-config-issues")) == 1 and rows.get(key(failed, source="skills-issues")) == 1
          and [c for c in calls if c.startswith("gh")] == ["gh name=nixos-config states[]=OPEN"]
          and calls[-1:] == ["gh name=nixos-config states[]=OPEN"],
          f"a gh that sleeps 20 s past a 6 s deadline is cut at the deadline: the run exits by the deadline plus 5 s, writes"
          f" the textfile with nixos-config's issues cut and failed, its PRs and skills, never read, failed too (neither"
          f" truncated), and starts no later gh (nixos-config's PRs, skills) or git call ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("pages", "nixos-config", 8, GH_SLEEP=4.5, GH_SLEEP_ISSUES=0)
    gh = [c for c in calls if c.startswith("gh") and "states[]=" not in c]
    check(r.returncode == 0 and took < 13 and rows.get(key(failed, source="nixos-config")) == 1
          and not any('repo="nixos-config"' in k or k.startswith("factory_wip_batches") for k in rows)
          and key(truncated, source="nixos-config") not in rows
          and gh in (["gh name=nixos-config"], ["gh name=nixos-config", "gh name=nixos-config after=c1"])
          and calls[-1:] == gh[-1:],
          f"one deadline for the whole run, not per call: two 4.5 s pages that each fit an 8 s deadline but together pass it"
          f" leave nixos-config failed (not truncated) with no series from its first page and no batch count, the"
          f" second page cut at the"
          f" deadline (or, on a slow start, not begun) and no call started after it ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("git", "nixos-config", 6, GIT_SLEEP=20)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="git")) == 1
          and rows.get(key(failed, source="nixos-config")) == 1 and calls == ["git fetch"],
          f"git is bounded as gh is: a fetch that sleeps 20 s past a 6 s deadline is cut at it, the run exits by the deadline"
          f" plus 5 s with the git source failed and nixos-config, never read, failed too, and starts no git or gh call"
          f" after it ({took:.1f} s, rc {r.returncode},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("clone", "nixos-config", 6, "--remote", str(clone), at=tmp / "fresh.git", GIT_SLEEP=20,
                                 GIT_SLOW="clone")
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="git")) == 1
          and rows.get(key(failed, source="nixos-config")) == 1 and calls == ["git clone"],
          f"so is a first clone, despite its own 150 s cap: one that sleeps 20 s past a 6 s deadline is cut at it, the run"
          f" exits by the deadline plus 5 s with the git source and nixos-config failed and starts no git or gh call after"
          f" it ({took:.1f} s,"
          f" rc {r.returncode}, { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls}, {r.stderr[-300:]})")
    r, took, calls, rows = timed("merge-base", "nixos-config", 8, GIT_SLEEP=20, GIT_SLOW="merge-base")
    check(r.returncode == 0 and took < 13 and rows.get(key(failed, source="nixos-config")) == 0
          and calls.count("git merge-base") == 1 and calls[-1:] == ["git merge-base"],
          f"so is a merge-base check: the first one, sleeping 20 s past an 8 s deadline after the fetch and the gh page, is"
          f" cut at it as unknown containment, so nixos-config is not failed, the run still writes the textfile by the"
          f" deadline plus 5 s, and starts no git or gh call after it"
          f" ({took:.1f} s, rc {r.returncode}, { {k: v for k, v in rows.items() if 'source' in k} }, calls {calls},"
          f" {r.stderr[-300:]})")

    asked = []

    class Hung(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            time.sleep(30)

    hung = ThreadingHTTPServer(("127.0.0.1", 0), Hung)
    hung.daemon_threads = True
    threading.Thread(target=hung.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{hung.server_port}"
    r, took, calls, rows = timed("prometheus", "nixos-config", 6, prometheus=url)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="prometheus")) == 1 and len(asked) == 1,
          f"a Prometheus that never answers is cut at a 6 s deadline: the run exits by the deadline plus 5 s, writes the"
          f" textfile with the prometheus source failed, and starts no second query ({took:.1f} s, rc {r.returncode},"
          f" asked {len(asked)}, { {k: v for k, v in rows.items() if 'source' in k} }, {r.stderr[-300:]})")
    asked.clear()
    r, took, calls, rows = timed("prometheus-late", "nixos-config", 6, prometheus=url, GIT_SLEEP=20)
    check(r.returncode == 0 and took < 11 and rows.get(key(failed, source="prometheus")) == 1 and not asked,
          f"a budget a slow git already spent starts no Prometheus request: the prometheus source is failed and the run"
          f" exits by the deadline plus 5 s ({took:.1f} s, rc {r.returncode}, asked {asked},"
          f" { {k: v for k, v in rows.items() if 'source' in k} }, {r.stderr[-300:]})")
    hung.shutdown()

    texts, rcs = [], []
    for name, extra in (("plain", ()), ("flagged", ("--deadline-seconds", "60"))):
        state, out = tmp / f"intime-{name}", tmp / "out" / f"intime-{name}.prom"
        state.mkdir()
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config,skills,herman", *extra)
        rcs.append((r.returncode, r.stderr[-200:]))
        texts.append(out.read_text() if out.exists() else None)
    rows = series(texts[0] or "")
    written = {k.split("{")[0] for k in rows} - MAIN_METRICS - BRANCH_METRICS
    own = {k for k in rows if k.startswith("factory_outcomes_")}
    want = {key(failed, source=s) for s in ("git", "prometheus", "nixos-config", "skills", "herman")} \
        | {key("factory_outcomes_source_truncated", source=s) for s in ("nixos-config", "skills")} \
        | {key("factory_outcomes_deploy_unknown", host=h) for h in ("acer-swift", "msi-ms7758", "black-pi", "lenovo")} \
        | {key(failed, source=f"{s}-issues") for s in ("nixos-config", "skills", "herman")} \
        | {key(failed, source=f"{s}-branches") for s in ("nixos-config", "skills", "herman")} \
        | {key(failed, source="flake-lock")} | {key(failed, source="deploy-journal")} \
        | {key(failed, source="picker-journal")} \
        | {key("factory_outcomes_source_truncated", source=s) for s in ("skills-issues", "skills-issue-timeline")} \
        | {"factory_outcomes_last_run_timestamp_seconds"}
    check([rc for rc, _ in rcs] == [0, 0] and texts[0] is not None and texts[0] == texts[1] and not written
          and own == want,
          f"a run that finishes in time writes the same textfile with --deadline-seconds 60 as without it, and no series"
          f" main's program did not write: no new metric, and its own factory_outcomes_ series only for the sources and"
          f" hosts main's program writes ({rcs}, new {sorted(written)}, extra {sorted(own - want)}, missing"
          f" {sorted(want - own)})")


def check_default_deadline(exe, fo, tmp):
    """main() without --deadline-seconds, its git and gh calls made through subprocess.run with timeout=, on a clock
    (time.monotonic, perf_counter, time and clock_gettime, their _ns forms, and the program's datetime.now) that only
    the fake subprocess.run moves: 50 s on the fetch (or the clone, when there is none yet), none on the deploy record's
    cat-file, 150 s on nixos-config's gh call, 19.7 s on skills' and 30 s on each later call. While the default 220 s
    has room each call gets its own cap (clone 150, other git 60, gh 120); then skills' gh call gets the 20 s left and
    herman's the 0.3 s left (no floor, no rounding), and no call starts after that, pi-harness's gh call included."""
    deploy = tmp / "clock-deploy"
    deploy.mkdir()
    (deploy / "acer-swift.sha").write_text("a" * 40 + "\n")
    for first, cap in (("fetch", 60), ("clone", 150)):
        clone, state, out = tmp / f"clock-{first}.git", tmp / f"clock-{first}", tmp / "out" / f"clock-{first}.prom"
        state.mkdir()
        if first == "fetch":
            clone.mkdir()
        calls, moved, journal = [], [0.0], []
        base = (time.monotonic(), time.time())
        clock = (lambda: base[0] + moved[0]), (lambda: base[1] + moved[0])
        pick = {time.CLOCK_REALTIME: clock[1]}.get
        fakes = {"monotonic": clock[0], "perf_counter": clock[0], "time": clock[1],
                 "clock_gettime": lambda c: pick(c, clock[0])(),
                 "clock_gettime_ns": lambda c: int(pick(c, clock[0])() * 1e9),
                 "monotonic_ns": lambda: int(clock[0]() * 1e9), "perf_counter_ns": lambda: int(clock[0]() * 1e9),
                 "time_ns": lambda: int(clock[1]() * 1e9)}
        real = {n: getattr(time, n) for n in fakes}, subprocess.run

        def fake(cmd, *a, timeout=None, **k):
            if cmd[0] == "journalctl":
                journal.append(timeout)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            op = next((w for w in ("fetch", "clone", "cat-file", "merge-base", "graphql") if w in cmd), cmd[0])
            calls.append((op, timeout))
            moved[0] += {1: 50, 2: 0, 3: 150, 4: 19.7}.get(len(calls), 30)
            return subprocess.CompletedProcess(cmd, 1, "", "fake")

        class Now(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(clock[1](), tz)

        path = os.environ["PATH"]
        for n, f in fakes.items():
            setattr(time, n, f)
        subprocess.run = fake
        try:
            os.environ["PATH"] = f"{tmp / 'bin'}:{path}"
            m = load(exe)
            if getattr(m, "datetime", None) is datetime:
                m.datetime = Now
            rc = m.main(["--out", str(out), "--state", str(state), "--deploy-dir", str(deploy), "--clone", str(clone),
                         "--owner", "sammasak", "--repos", "nixos-config,skills,herman,pi-harness", "--deploy-repo",
                         "nixos-config", "--live-since", "2026-12-21T00:00:00Z", "--await-since", "2026-12-21T00:00:00Z",
                         "--prometheus", "http://127.0.0.1:1",
                         "--probes", str(tmp / "probes.json"), "--slots", str(tmp / "slots.json"), "--now", NOW, "--remote", str(tmp / "no-remote.git")])
        except BaseException as e:
            rc = e
        finally:
            os.environ["PATH"] = path
            for n, f in real[0].items():
                setattr(time, n, f)
            subprocess.run = real[1]
            sys.modules["factory_outcomes"] = fo
        want = [(first, cap), ("cat-file", 60), ("graphql", 120), ("graphql", 20), ("graphql", 0.3)]
        check(rc == 0 and out.exists() and [op for op, _ in calls] == [op for op, _ in want]
              and all(isinstance(t, (int, float)) and abs(t - w) < 0.05 for (_, t), (_, w) in zip(calls, want))
              and journal == [30, 30],
              f"the default deadline is 220 s after the run begins and each git and gh call gets the smaller of its own"
              f" cap and the time left, none once it is gone, the deploy and picker journal reads (on a clock it does not move) "
              f"its 30 s: with the {first} first, calls and timeouts {calls}, want {want}, journal {journal} (rc {rc!r})")


def check_promql(fo, tmp, promtool):
    """CPU on promtool, rounded to 0.001 against float noise: each slot's cores used over 15 min, from its
    CPUUsageNSec in nanoseconds; a flat one is 0."""
    s = 'worker_cpu_usage_nanoseconds{job="node-exporter",instance="%s",node="%s",slot="%s"}'
    spec = {"evaluation_interval": "1m", "tests": [{"interval": "1m", "input_series": [
        {"series": s % ("a", "acer-swift", "dev1"), "values": "0+60000000000x20"},
        {"series": s % ("b", "acer-swift", "dev1"), "values": "0+60000000000x20"},
        {"series": s % ("a", "acer-swift", "dev3"), "values": "0+60000000000x10 600000000000x10"},
        {"series": s % ("a", "acer-swift", "dev2"), "values": "5000000000x20"},
        {"series": s % ("m", "msi-ms7758", "dev1"), "values": "0+600000000x20"}],
        "promql_expr_test": [{"expr": f"round({fo.CPU}, 0.001)", "eval_time": "20m", "exp_samples": [
            {"labels": '{node="acer-swift",slot="dev1"}', "value": 1},
            {"labels": '{node="acer-swift",slot="dev2"}', "value": 0},
            {"labels": '{node="acer-swift",slot="dev3"}', "value": round(4 * 60 / 900 * 15 / 14, 3)},
            {"labels": '{node="msi-ms7758",slot="dev1"}', "value": 0.01}]},
            {"expr": f"({fo.CPU}) > bool {fo.FLAT}", "eval_time": "20m", "exp_samples": [
                {"labels": '{node="acer-swift",slot="dev1"}', "value": 1}, {"labels": '{node="acer-swift",slot="dev2"}', "value": 0},
                {"labels": '{node="acer-swift",slot="dev3"}', "value": 1}, {"labels": '{node="msi-ms7758",slot="dev1"}', "value": 0}]}]}]}
    f = tmp / "promql-test.json"
    f.write_text(json.dumps(spec))
    r = subprocess.run([promtool, "test", "rules", str(f)], capture_output=True, text=True, check=False)
    check(r.returncode == 0, f"CPU gives each slot its cores over 15 min, the larger of two scrapes of it (60 s a "
          f"minute is 1, a flat counter 0, 0.6 s a minute 0.01, under FLAT, and one busy until 10 min before still over "
          f"FLAT), on promtool ({r.stdout[-600:]} {r.stderr[-300:]})")


def check_pins(fo, tmp):
    """pins() reads the root inputs of flake.lock on the clone's main that pin one of the owner's repositories, by a git
    URL (.git or not) or a github input, the older of two that pin one repository; behind() is the age of the oldest
    merge after the pinned commit's time that is not the pinned commit itself."""
    a, b, c, d = "a" * 40, "b" * 40, "c" * 40, "d" * 40
    got = [fo.behind((a, 100.0), [(b, 50.0), (a, 100.0), (d, 200.0), (c, 150.0)], 1000.0),
           fo.behind((a, 100.0), [(b, 90.0), (a.upper(), 100.0)], 1000.0), fo.behind((a, 100.0), [], 1000.0)]
    check(got == [850.0, 0.0, 0.0], f"behind: the oldest merge the pin lacks, 0 when it has them all ({got})")
    repo = tmp / "pins"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    pathlib.Path(repo, "f").write_text("x")
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", "no lock")
    none = fo.pins(repo, "sammasak")
    locked = lambda **k: {"locked": {"rev": "A" * 40, "lastModified": 300, **k}}
    lock = {"version": 7, "root": "root", "nodes": {
        "root": {"inputs": {"herman": "herman", "skills": "skills", "skills-serve": "skills_2", "other": "other",
                            "nixpkgs": "nixpkgs", "via": ["herman", "skills"]}},
        "herman": locked(type="git", url="ssh://git@github.com/sammasak/herman.git"),
        "skills": locked(type="github", owner="sammasak", repo="skills"),
        "skills_2": {"locked": {"type": "git", "url": "https://github.com/sammasak/skills", "rev": b, "lastModified": 200}},
        "other": locked(type="git", url="ssh://git@github.com/someone/factum"),
        "nixpkgs": locked(type="github", owner="NixOS", repo="nixpkgs")}}
    pathlib.Path(repo, "flake.lock").write_text(json.dumps(lock))
    git(repo, "add", "flake.lock")
    git(repo, "commit", "-q", "-m", "lock")
    got = fo.pins(repo, "sammasak")
    check(none is None and got == {"herman": (a, 300.0), "skills": (b, 200.0)},
          f"pins: the owner's root inputs, git or github, the older pin of a repository twice pinned; None without a"
          f" flake.lock ({none}, {got})")


def check_reach(fo):
    """reached() on the fleet's nodes (#2268): a devenv.lock-only merge owes no host; one under the picker's,
    exporter's or deploy units' sources only lenovo, one in acer's edge, assistant or Authentik modules only acer;
    those two together both; a monitoring module (every host imports it), an unknown path or a list not read whole
    every host, and a hosts/<dir>/ file still only that dir."""
    def owed(*paths, more=False):
        files = {"pageInfo": {"hasNextPage": more}, "nodes": [{"path": p} for p in paths]}
        return sorted(fo.reached({"files": files}, TARGETS))
    every = sorted(TARGETS)
    cases = {"devenv.lock only": (owed("devenv.lock", "devenv.nix", "devenv.yaml"), []),
             "lenovo only": (owed("pkgs/factory-pick/factory_pick.py", "pkgs/factory-outcomes/package.nix",
                                  "pkgs/factory-machine/table.json", "pkgs/deploy-due/deploy_due.py",
                                  "modules/homelab/deploy-units.nix", "docs/factory-states.md"), ["lenovo"]),
             "acer only": (owed("modules/homelab/edge.nix", "modules/homelab/assistant.nix",
                                "modules/homelab/authentik/blueprint.yaml", "pkgs/authentik/package.nix"), ["acer-swift"]),
             "lenovo and acer": (owed("pkgs/factory-pick/x.py", "modules/homelab/authentik.nix"), ["acer-swift", "lenovo"]),
             "acer and a host dir": (owed("modules/homelab/edge.nix", "hosts/black-pi/default.nix"),
                                     ["acer-swift", "black-pi"]),
             "monitoring": (owed("modules/homelab/monitoring/default.nix"), every),
             "lenovo and monitoring": (owed("pkgs/factory-pick/x.py", "modules/homelab/monitoring/x.nix"), every),
             "unknown": (owed("modules/core/fleet.nix"), every),
             "offhost authentik": (owed("modules/homelab/authentik-offhost.nix"), every),
             "lookalike": (owed("modules/homelab/edge.nix.orig", "pkgs/factory-picker/x.py"), every),
             "not read whole": (owed("pkgs/factory-pick/x.py", more=True), every),
             "none read": (owed(), every)}
    check(all(g == w for g, w in cases.values()), f"reached() owes each merge the hosts whose closure its files can "
          f"change ({ {k: v for k, v in cases.items() if v[0] != v[1]} })")


def check_hostless(fo, tmp):
    """emit() on scripts/fixtures/factory-outcomes/hostless-prs.json, recent nixos-config merges with no Live: line:
    one whose files are all docs, top-level Markdown, tests, fixtures, check modules, rule tests or ratchet allow
    files is complete at merge (no awaiting series, no merged_not_live); one touching a module, a script a module
    reads, a dashboard or the lock, one with its files cut at 100, unread or empty awaits live on each scheduled host. A
    hostless merge with a Live: PASS line is still verified live on that host, so deliveries count it. A merge whose
    other files all lie under hosts/<dir>/ awaits live only on the scheduled hosts of those dirs (the case's hosts),
    and one merged before the loop's since (2026-12-21T08:30:00Z) awaits nowhere and still keeps its reading."""
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True},
               "lenovo": {"node": "lenovo", "probes": ["b"], "scheduled": False}}
    got, want = {}, {}
    for case in json.loads((FIXTURES / "hostless-prs.json").read_text()):
        out = fo.Out()
        st = fo.emit(out, "nixos-config", case["pr"], {}, tmp, fo.State({}, set()), fo.epoch("2026-12-21T00:00:00Z"),
                     fo.Loop(targets, {}, fo.epoch("2026-12-21T08:30:00Z")))
        hosts = sorted(r.split('host="')[1].split('"')[0] for r in out.rows.get("factory_pr_awaiting_live_timestamp_seconds", []))
        live = sorted(r.split('host="')[1].split('"')[0] for r in out.rows.get("factory_pr_verified_live_timestamp_seconds", []))
        got[case["case"]] = (hosts, live, st and st[0])
        owed = case.get("hosts", ["acer-swift", "black-pi"]) if case["want"] == "awaiting" else []
        want[case["case"]] = (owed, case.get("verified", []), "merged_not_live" if owed else None)
    check(got == want, f"a merge no host's closure reads is complete at merge, keeping a Live: reading it got as verified "
          f"live; one under hosts/<dir>/ awaits live on that dir's scheduled host alone, one merged before the loop's "
          f"since nowhere, any other on each scheduled host ({got})")
    pr = {"number": 2042, "createdAt": "2026-12-25T18:00:00Z", "mergedAt": "2026-12-25T18:52:31Z", "state": "MERGED",
          "mergeCommit": {"oid": "6098793c" + "0" * 32}, "body": "", "comments": {"nodes": []},
          "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "modules/core/fleet.nix"}]}}
    out = fo.Out()
    fo.emit(out, "nixos-config", pr, {}, tmp, fo.State({}, set()), fo.epoch("2026-12-21T00:00:00Z"),
            fo.Loop(targets, {}, fo.epoch("2026-12-25T18:52:31Z")))
    check("factory_pr_awaiting_live_timestamp_seconds" not in out.rows, f"#2042 itself, merged at GitHub's mergedAt "
          f"18:52:31Z, the --await-since cut, awaits live nowhere ({out.rows.get('factory_pr_awaiting_live_timestamp_seconds')})")


def check_markers(fo, tmp):
    """emit(): a text-only `none` PASS settles a recent nixos-config merge; a PASS naming a host makes it live there, at
    the line's time, and a pass of its own Live-check in the host's .live record at the entry's time; neither on another
    host, for another PR or as a fail does. A Live: FAIL line and a .live fail are readings too: both sources merge by
    time per host, the newest wins, and a host whose newest reading is a fail awaits live (failed_live) even when its
    files owe it nothing or it is not scheduled, that host only (#2137). The merge stays merged_not_live while it awaits
    a host."""
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True},
               "lenovo": {"node": "lenovo", "probes": ["b"], "scheduled": False}}
    entry = lambda result, at=1797830000: {"sha": "abcdef1" + "0" * 33, "check": "x", "result": result, "at": at}
    got = {}
    hostless = {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "docs/x.md"}]}
    for name, body, checks, *files in [
            ("none", "", {}), ("fail", "Live: FAIL (abcdef1) acer-swift curl", {}),
            ("text-only", "Live: PASS (abcdef1) none text-only", {}), ("host", "Live: PASS (abcdef1) acer-swift curl", {}),
            ("quoted", "> Live: PASS (abcdef1) acer-swift curl", {}),
            ("both", "Live: PASS (abcdef1) acer-swift curl\nLive: PASS (abcdef1) black-pi curl", {}),
            ("record", "", {"black-pi": {"1": entry("pass")}}),
            ("record-earlier", "Live: PASS (abcdef1) black-pi curl", {"black-pi": {"1": entry("pass", 1797829000)}}),
            ("record-fail", "", {"black-pi": {"1": entry("fail")}, "acer-swift": {"1": entry("unknown")}}),
            ("record-other", "", {"black-pi": {"2": entry("pass"), "run": entry("pass")}}),
            ("record-odd", "", {"black-pi": {"1": {**entry("pass"), "at": "soon"}}, "acer-swift": {"1": "pass"},
                                "lenovo": {"1": {**entry("pass"), "at": True}}}),
            ("pass-then-fail", [("10:00", "Live: PASS (abcdef1) acer-swift curl"), ("10:30", "Live: FAIL (abcdef1) acer-swift curl"),
                                ("10:40", "Live: PASS (abcdef1) black-pi curl")], {}),
            ("fail-then-pass", [("10:00", "Live: PASS (abcdef1) acer-swift a"), ("10:30", "Live: FAIL (abcdef1) acer-swift b"),
                                ("10:40", "Live: PASS (abcdef1) acer-swift c"), ("10:50", "Live: PASS (abcdef1) acer-swift d")], {}),
            ("fail-alone", "Live: FAIL (abcdef1) acer-swift curl", {}, hostless),
            ("record-fail-alone", "", {"black-pi": {"1": entry("fail", 1797847200)}}, hostless),
            ("record-then-fail", "Live: FAIL (abcdef1) black-pi curl", {"black-pi": {"1": entry("pass", 1797846000)}}),
            ("fail-then-record", [("10:00", "Live: FAIL (abcdef1) acer-swift curl")],
             {"acer-swift": {"1": entry("pass", 1797849600)}}),
            ("record-fail-then-pass", [("10:30", "Live: PASS (abcdef1) acer-swift curl")],
             {"acer-swift": {"1": entry("fail", 1797847200)}}),
            ("pass-then-record-fail", [("10:00", "Live: PASS (abcdef1) acer-swift curl")],
             {"acer-swift": {"1": entry("fail", 1797849000)}}),
            ("same-time", [("10:00", "Live: PASS (abcdef1) acer-swift curl")],
             {"acer-swift": {"1": entry("fail", 1797847200)}}, hostless),
            ("fail-other-pass", [("10:00", "Live: FAIL (abcdef1) acer-swift curl"), ("10:30", "Live: PASS (abcdef1) black-pi curl")],
             {}, hostless),
            ("fail-unscheduled", "Live: FAIL (abcdef1) lenovo curl", {}, hostless),
            ("fail-pass-fail", [("10:00", "Live: FAIL (abcdef1) acer-swift a"), ("10:30", "Live: PASS (abcdef1) acer-swift b"),
                                ("10:40", "Live: FAIL (abcdef1) acer-swift c")], {}, hostless),
            ("fail-then-none", [("10:00", "Live: FAIL (abcdef1) acer-swift curl"), ("10:30", "Live: PASS (abcdef1) none text-only")], {})]:
        pr = {"number": 1, "createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z", "state": "MERGED",
              "mergeCommit": {"oid": "abcdef1" + "0" * 33}, "body": "", **({"files": files[0]} if files else {}),
              "comments": {"nodes": [{"body": t, "createdAt": f"2026-12-21T{at}:00Z"} for at, t in
                                     (body if isinstance(body, list) else [("10:00", body)] if body else [])]}}
        out = fo.Out()
        st = fo.emit(out, "nixos-config", pr, {}, tmp, fo.State({}, set()), fo.epoch("2026-12-21T00:00:00Z"),
                     fo.Loop(targets, checks))
        hosts = lambda m: sorted(r.split('host="')[1].split('"')[0] + "@" + r.rsplit(" ", 1)[1]
                                 for r in out.rows.get(m, []))
        got[name] = (hosts("factory_pr_awaiting_live_timestamp_seconds"), hosts("factory_pr_verified_live_timestamp_seconds"),
                     st and st[0])
    a, b, at = "acer-swift@1797843600", "black-pi@1797843600", "@1797847200"
    want = {"none": ([a, b], [], "merged_not_live"), "fail": ([a, b], [], "merged_not_live"), "text-only": ([], [], None),
            "host": ([b], ["acer-swift" + at], "merged_not_live"), "quoted": ([a, b], [], "merged_not_live"),
            "both": ([], ["acer-swift" + at, "black-pi" + at], None),
            "record": ([a], ["black-pi@1797830000"], "merged_not_live"),
            "record-earlier": ([a], ["black-pi@1797829000"], "merged_not_live"),
            "record-fail": ([a, b], [], "merged_not_live"), "record-other": ([a, b], [], "merged_not_live"),
            "record-odd": ([a, b], [], "merged_not_live"),
            "pass-then-fail": ([a], ["black-pi@1797849600"], "merged_not_live"), "fail-then-pass": ([b], ["acer-swift@1797849600"], "merged_not_live"),
            "fail-alone": ([a], [], "merged_not_live"), "record-fail-alone": ([b], [], "merged_not_live"),
            "record-then-fail": ([a, b], [], "merged_not_live"),
            "fail-then-record": ([b], ["acer-swift@1797849600"], "merged_not_live"),
            "record-fail-then-pass": ([b], ["acer-swift@1797849000"], "merged_not_live"),
            "pass-then-record-fail": ([a, b], [], "merged_not_live"), "same-time": ([a], [], "merged_not_live"),
            "fail-other-pass": ([a], ["black-pi@1797849000"], "merged_not_live"),
            "fail-unscheduled": (["lenovo@1797843600"], [], "merged_not_live"), "fail-pass-fail": ([a], [], "merged_not_live"),
            "fail-then-none": ([a], [], "merged_not_live")}
    check(got == want, f"a recent merge awaits live on each scheduled host without its own reading there; a `none` PASS "
          f"settles it, a FAIL line or a .live fail newest on a host keeps it awaiting there and only there, owed, "
          f"scheduled or not, the two sources merged by time, a fail winning a tie, a PASS line or a Live-check pass makes it live on that host only, the earlier of "
          f"the two its stamp; a quoted line, a fail, another PR's entry or an odd entry do not, nor a PASS a later FAIL on "
          f"that host overrides; the first PASS after it is the stamp ({got})")
    pr = {"number": 1, "createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z", "state": "MERGED",
          "mergeCommit": {"oid": "abcdef1" + "0" * 33}, "body": "",
          "comments": {"nodes": [{"body": "Live: FAIL (abcdef1) acer-swift curl", "createdAt": "2026-12-21T10:00:00Z"}]}}
    kept = {}
    for name, state, since in [("same", fo.State({}, set(), same={"nixos-config#1@acer-swift", "nixos-config#1@black-pi"}), 0.0),
                               ("before-cut", fo.State({}, set()), fo.epoch("2026-12-21T09:30:00Z"))]:
        out = fo.Out()
        fo.emit(out, "nixos-config", pr, {}, tmp, state, fo.epoch("2026-12-21T00:00:00Z"), fo.Loop(targets, {}, since))
        kept[name] = sorted(r.split('host="')[1].split('"')[0] for r in out.rows.get("factory_pr_awaiting_live_timestamp_seconds", []))
    check(kept == {"same": ["acer-swift"], "before-cut": ["acer-swift"]}, f"a host whose newest reading is a FAIL awaits "
          f"live even when its deploy kept the previous toplevel or the merge is before --await-since; the other host "
          f"those exempt does not ({kept})")


def check_loop(exe, fo, tmp, src, shas):
    """PR 102 (merge c4, 2026-12-21T09:00Z), deployed on acer-swift and black-pi with no reboot pending and a state
    file whose live part an older exporter stamped from generic probes, through the CLI: it stays awaiting live until
    the deploy unit's .live record holds a pass of its own Live-check, then a refusing Prometheus changes nothing."""
    c1, c2, c3, c4 = shas
    clone, deploy, state, out = tmp / "loop.git", tmp / "loop-deploy", tmp / "loop-state", tmp / "loop" / "factory.prom"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(clone)], check=True, env={**os.environ, **GIT_ENV})
    for d in (deploy, state, out.parent):
        d.mkdir()
    a = Prometheus.answers
    a["queries"] = {}
    a["vectors"] = {fo.WORK: [({"node": "msi-ms7758", "slot": "dev1"}, 1), ({"node": "msi-ms7758", "slot": "dev2"}, 2)],
                    fo.CPU: [({"node": "msi-ms7758", "slot": "dev2"}, 0.4), ({"node": "msi-ms7758", "slot": "dev1"}, 0.0)]}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Prometheus)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"

    def record(host, sha, at):
        (deploy / f"{host}.sha").write_text(sha + "\n")
        os.utime(deploy / f"{host}.sha", (at, at))

    def step(what, want, failed=0, stderr="", more=None):
        r = run(exe, tmp, deploy, clone, state, out, "nixos-config", prometheus=url, more=more)
        rows = series(out.read_text() if out.exists() else "")
        got = {k.split("{")[0].removeprefix("factory_pr_").removesuffix("_live_timestamp_seconds") + "@"
               + k.split('host="')[1].split('"')[0]: v for k, v in rows.items()
               if 'pr="102"' in k and ("awaiting" in k or "verified" in k)}
        src_failed = rows.get(key("factory_outcomes_source_failed", source="prometheus"))
        check(r.returncode == 0 and got == want and src_failed == failed and stderr in r.stderr,
              f"{what} ({got}, prometheus failed {src_failed}, {r.stderr[-300:]})")

    record("acer-swift", c4, 1797850000)
    record("black-pi", c4, 1797850100)
    record("lenovo", c4, 1797850200)
    probed = {f"nixos-config#102@{h}": 1797850500 for h in ("acer-swift", "black-pi", "lenovo")}
    (state / "deployed.json").write_text(json.dumps({"deployed": {}, "hosts": ["acer-swift", "black-pi", "lenovo"],
                                                     "live": probed}))
    waiting = {"awaiting@acer-swift": 1797843600, "awaiting@black-pi": 1797843600}
    step("a merge both scheduled hosts' records contain, with a live stamp an older exporter took from generic probes, "
         "awaits live on each: a probe proves nothing about one PR", waiting)
    rows = series(out.read_text() if out.exists() else "")
    got = {s: rows.get(key("factory_slots", host="msi-ms7758", state=s)) for s in ("busy", "free", "stuck")}
    check(got == {"busy": 1, "free": 0, "stuck": 1}, f"through the CLI, msi dev2's idle claim with its guest at 0.4 "
          f"cores is busy and dev1's, flat, is stuck ({got})")
    assigned = {k: v for k, v in rows.items() if k.startswith(("factory_state_unassigned_", "factory_free_slots",
                                                               "factory_slot_host_deployed_info"))}
    want = {key("factory_free_slots", kind=k): 0 for k in ("implement", "review")}
    want |= {key("factory_slot_host_deployed_info", host="acer-swift", sha=c4): 1}
    check(assigned == want, f"through the CLI: no free slot of either kind (msi's two hold work), acer the one slot "
          f"host with a deploy record, and no unassigned series for nixos-config, whose issues are not read whole "
          f"({assigned})")
    a["vectors"][fo.TASKS] = [({"node": "msi-ms7758", "slot": "dev1", "repo": "skills", "issue": "11"}, 1)]
    (state / "skills").mkdir()
    r = run(exe, tmp, deploy, clone, state / "skills", out.parent / "skills.prom", "skills", prometheus=url)
    rows = series((out.parent / "skills.prom").read_text() if (out.parent / "skills.prom").exists() else "")
    items = {s: rows.get(key("factory_state_items", repo="skills", state=s)) for s in fo.ASSIGNABLE}
    loose = {s: rows.get(key("factory_state_unassigned_items", repo="skills", state=s)) for s in fo.ASSIGNABLE}
    check(r.returncode == 0 and items["ready"] and loose == {**items, "ready": items["ready"] - 1}
          and key("factory_state_unassigned_items", repo="skills", state="hold") not in rows,
          f"through the CLI on skills, read whole: a task on msi dev1 naming skills 11 assigns that ready item, every "
          f"other item but holds is unassigned, and hold has no unassigned series ({items}, {loose}, {r.stderr[-300:]})")
    del a["vectors"][fo.TASKS]
    kept = json.loads((state / "deployed.json").read_text())
    check("live" not in kept, f"the state file keeps no probe-made live stamp ({sorted(kept)})")
    a["vectors"][fo.LOCKED] = [({"node": "msi-ms7758", "slot": "dev1"}, 1)]
    step("the same merge, read again with worker_heavy_lock_open 1 for msi dev1", waiting)
    rows = series(out.read_text() if out.exists() else "")
    got = {s: rows.get(key("factory_slots", host="msi-ms7758", state=s)) for s in ("busy", "free", "stuck")}
    check(got == {"busy": 2, "free": 0, "stuck": 0}, f"through the CLI, msi dev1's flat guest with the heavy-work lock "
          f"open is busy, not stuck ({got})")
    del a["vectors"][fo.LOCKED]
    (deploy / "acer-swift.live").write_text(json.dumps({"102": {"sha": c4, "check": "x", "result": "fail", "at": 1797850600}}))
    (deploy / "black-pi.live").write_text(json.dumps({"101": {"sha": c4, "check": "x", "result": "pass", "at": 1797850600}}))
    step("a failed Live-check on acer and another PR's pass on black-pi leave 102 awaiting on both", waiting)
    (deploy / "acer-swift.live").write_text(json.dumps({"102": {"sha": c4, "check": "x", "result": "pass", "at": 1797850700}}))
    (deploy / "black-pi.live").write_text("[]")
    step("a black-pi.live that is JSON but no object is no reading", {"verified@acer-swift": 1797850700, "awaiting@black-pi": 1797843600})
    (deploy / "black-pi.live").write_text("{not json")
    step("a pass of 102's own Live-check on acer makes it live there at the entry's time; an unreadable black-pi.live "
         "is no reading, one stderr line", {"verified@acer-swift": 1797850700, "awaiting@black-pi": 1797843600},
         stderr="black-pi.live unread")
    a["down"] = True
    step("a Prometheus that refuses is a failed source and changes no live reading",
         {"verified@acer-swift": 1797850700, "awaiting@black-pi": 1797843600}, failed=1)
    rows = series(out.read_text() if out.exists() else "")
    left = sorted(k for k in rows if k.startswith(("factory_state_unassigned_", "factory_free_slots",
                                                    "factory_slot_host_deployed_info")))
    check(left == [key("factory_slot_host_deployed_info", host="acer-swift", sha=c4)],
          f"a refusing Prometheus leaves the unassigned and free-slot series out, never 0, and keeps the deploy "
          f"record's sha ({left})")
    a["down"] = False
    entry = lambda at, msg: json.dumps({"__REALTIME_TIMESTAMP": str(at * 1000000), "MESSAGE": msg})
    (tmp / "journal.json").write_text("\n".join([
        entry(1797850800, f"node=black-pi result=ok seconds=9 sha={c4[:7]} prev={c3[:7]} heavy_builds=0 mode=switch "
                          "live=pass"),
        entry(1797850900, f"node=black-pi result=fail seconds=9 sha={c4[:7]} prev={c3[:7]} heavy_builds=0 "
                          "mode=switch live=fail"),
        json.dumps({"__REALTIME_TIMESTAMP": "1797850950", "MESSAGE": [1, 2]})]) + "\n")
    args = tmp / "journal-args"
    step("a platform-deploy record of black-pi with live=pass on a deploy holding 102 (short shas) makes it live there "
         "at the record's time; a result=fail record is no reading",
         {"verified@acer-swift": 1797850700, "verified@black-pi": 1797850800},
         more={"JOURNAL": str(tmp / "journal.json"), "JOURNAL_ARGS": str(args)})
    rows = series(out.read_text())
    wip = {k: v for k, v in rows.items() if k.startswith("factory_wip_batches")}
    hosts = [k.split('host="')[1].split('"')[0] for k in wip if "host=" in k]
    total = rows.get("factory_wip_batches_total")
    check(sorted(hosts) == sorted(TARGETS) and total == sum(v for k, v in wip.items() if "host=" in k)
          and rows.get(key("factory_outcomes_source_failed", source="deploy-journal")) == 0
          and "-t platform-deploy" in args.read_text() and "--since=@1797811200" in args.read_text(),
          f"through the CLI, a read journal (asked for platform-deploy since --await-since) gives each host's batch "
          f"count and their sum ({wip}, {args.read_text()})")
    step("a journalctl that fails is no reading", {"verified@acer-swift": 1797850700, "awaiting@black-pi": 1797843600},
         more={"JOURNAL": "fail"}, stderr="deploy journal")
    rows = series(out.read_text())
    check(rows.get(key("factory_outcomes_source_failed", source="deploy-journal")) == 1
          and not any(k.startswith(("factory_wip_batches", "factory_prs_delivered_24h")) for k in rows)
          and key("factory_prs_merged_24h", repo="nixos-config") in rows,
          f"a failed journal read is a failed source and leaves the batch and delivered counts out, never 0, and "
          f"keeps the merged count "
          f"({ {k: v for k, v in rows.items() if 'journal' in k or 'wip' in k} })")
    a["vectors"] = {}
    kept, kept_state, kept_out = tmp / "kept-deploy", tmp / "kept-state", tmp / "kept" / "factory.prom"
    for d in (kept, kept_state, kept_out.parent):
        d.mkdir()
    top = "/nix/store/" + "d" * 32 + "-nixos-system.drv"
    (kept / "acer-swift.sha").write_text(c4 + "\n")
    (kept / "acer-swift.top").write_text(f"{c4} {top} {c3} {top}\n")
    (kept_state / "deployed.json").write_text(json.dumps({"deployed": {}, "hosts": ["acer-swift"]}))
    r = run(exe, tmp, kept, clone, kept_state, kept_out, "nixos-config", prometheus=url)
    same = json.loads((kept_state / "deployed.json").read_text()).get("same")
    rows = series(kept_out.read_text() if kept_out.exists() else "")
    owed = sorted(k.split('host="')[1].split('"')[0] for k in rows
                  if k.startswith("factory_pr_awaiting_live_") and 'pr="102"' in k)
    check(r.returncode == 0 and same == ["nixos-config#102@acer-swift"] and owed == ["black-pi"],
          f"through the CLI, acer's .top saying its deploy of c4 kept c3's toplevel drvPath takes 102 off acer, kept "
          f"in the state file ({same}, {owed}, {r.stderr[-300:]})")
    boot, boot_state, boot_out = tmp / "boot-deploy", tmp / "boot-state", tmp / "boot" / "factory.prom"
    for d in (boot, boot_state, boot_out.parent):
        d.mkdir()
    (boot / "acer-swift.sha").write_text(c4 + "\n")
    os.utime(boot / "acer-swift.sha", (1797850000, 1797850000))
    (boot / "acer-swift.boot").write_text(f"{c3} -> {c4[:12]}: systemd and kernel a b -> c d\n")
    (boot_state / "deployed.json").write_text(json.dumps({"deployed": {"nixos-config#101@acer-swift": 1797840000},
                                                          "hosts": ["acer-swift"]}))

    def stamps():
        r = run(exe, tmp, boot, clone, boot_state, boot_out, "nixos-config", prometheus=url)
        rows = series(boot_out.read_text() if boot_out.exists() else "")
        return r, {k.split('pr="')[1].split('"')[0]: v for k, v in rows.items()
                   if k.startswith("factory_pr_deployed_timestamp_seconds") and 'host="acer-swift"' in k}
    r, got = stamps()
    kept_keys = sorted(json.loads((boot_state / "deployed.json").read_text())["deployed"])
    check(r.returncode == 0 and "102" not in got and got.get("101") == 1797840000
          and kept_keys == ["nixos-config#101@acer-swift"],
          f"through the CLI, while acer-swift.boot exists 102 gets no deployed stamp on acer and none is kept, the "
          f"stamp of an earlier deploy stays ({got}, {kept_keys}, {r.stderr[-300:]})")
    (boot / "acer-swift.boot").unlink()
    r, got = stamps()
    check(r.returncode == 0 and got.get("102") == 1797850000,
          f"through the CLI, once acer-swift.boot is gone 102 gets its deployed stamp on acer ({got}, {r.stderr[-300:]})")
    server.shutdown()


def check_batches(fo, src, shas):
    """batches() and emit() on deploy batches (#2320), merges c2, c3 and c4 of make_repo's line, each reaching every
    host: a live=fail record over c1..c3 makes c2 and c3 await live on acer as one batch and c4, in no deploy yet, a
    second; black-pi, with no record, owes one pending batch. A later live=pass record over c3..c4 clears all three on
    acer, though c2 and c3 are outside its span; a mode=same record clears only its span; a fail after a pass owes
    only the fail's span. A record that is not ok,
    or whose sha the clone lacks, is no batch, and prev=none spans every commit."""
    c1, c2, c3, c4 = shas
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True}}
    rec = lambda at, sha, prev, live, mode="switch", result="ok", node="acer-swift": (
        f"{at} node={node} result={result} seconds=9 sha={sha} prev={prev} heavy_builds=0 mode={mode} live={live}")

    def owed(lines):
        loop = fo.Loop(targets, {}, 0.0, fo.batches(src, lines))
        got = {}
        for n, m in ((2, c2), (3, c3), (4, c4)):
            out = fo.Out()
            pr = {"number": n, "createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z",
                  "state": "MERGED", "mergeCommit": {"oid": m}, "body": "", "comments": {"nodes": []},
                  "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "modules/core/fleet.nix"}]}}
            fo.emit(out, "nixos-config", pr, {}, src, fo.State({}, set()), 0.0, loop)
            for r in out.rows.get("factory_pr_awaiting_live_timestamp_seconds", []):
                got.setdefault(r.split('host="')[1].split('"')[0], []).append(n)
        return got, {h: len(v) for h, v in loop.owing.items()}

    failed = [rec(1797850000, c3[:7], c1[:7], "fail")]
    cases = {"failed batch": (owed(failed), ({"acer-swift": [2, 3, 4], "black-pi": [2, 3, 4]},
                                             {"acer-swift": 2, "black-pi": 1})),
             "then a pass": (owed(failed + [rec(1797851000, c4, c3, "pass")]),
                             ({"black-pi": [2, 3, 4]}, {"black-pi": 1})),
             "same only its span": (owed([rec(1797850000, c4, c3, "none", mode="same")]),
                                    ({"acer-swift": [2, 3], "black-pi": [2, 3, 4]},
                                     {"acer-swift": 1, "black-pi": 1})),
             "a pass, then a fail over later merges": (
                 owed([rec(1797849000, c2, c1, "pass"), rec(1797850000, c4, c2, "fail")]),
                 ({"acer-swift": [3, 4], "black-pi": [2, 3, 4]}, {"acer-swift": 1, "black-pi": 1})),
             "not ok, unknown sha, a bad line": (
                 owed([rec(1797850000, c4, c1, "pass", result="fail"), rec(1797850000, "f" * 40, c1, "pass"),
                       rec(1797850000, c4, "e" * 7, "pass"), "1797850000 node=acer-swift"]),
                 ({"acer-swift": [2, 3, 4], "black-pi": [2, 3, 4]}, {"acer-swift": 1, "black-pi": 1}))}
    spans = fo.batches(src, [rec(1797850000, c3, "none", "unknown", mode="boot")])
    check(all(g == w for g, w in cases.values()) and spans["acer-swift"][0].span >= {c1, c2, c3}
          and c4 not in spans["acer-swift"][0].reach,
          f"deploy batches clear or owe their merges as one row per batch ("
          f"{ {k: v for k, v in cases.items() if v[0] != v[1]} }, {spans})")


def check_epic(fo, src, shas):
    """emit() for the #2320 table: the wait from the commit time of the head the newest verdict names to that verdict,
    merged by picker on a Picker merge comment and by coordinator otherwise, a merge's hand Live: lines and the
    seconds from merge to each verified host; a delivery finishes at its last verified reading, or at the merge when
    nothing awaits it, and none while a host awaits it."""
    c1, c2, c3, c4 = shas
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True}}
    loop = fo.Loop(targets, {})
    base = {"createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z", "state": "MERGED", "body": "",
            "commits": {"nodes": [{"commit": {"oid": c1, "committedDate": "2026-12-21T08:00:00Z"}},
                                  {"commit": {"oid": c2, "committedDate": "2026-12-21T08:10:00Z"}}]}}
    files = lambda *p: {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": x} for x in p]}
    say = lambda *b: {"nodes": [{"body": x, "createdAt": f"2026-12-21T{h}:00Z"} for x, h in b]}
    prs = [{**base, "number": 1, "mergeCommit": {"oid": c3}, "files": files("modules/core/fleet.nix"),
            "comments": say((f"Grade: 7/10 (head {c1[:8]})", "08:20"), (f"Grade: 9/10 (head {c2[:8]})", "08:40"),
                            (f"Picker merge (#2101): head {c2}", "09:00"),
                            (f"Live: PASS ({c3[:7]}) acer-swift curl", "09:30"),
                            (f"Live: PASS ({c3[:7]}) black-pi curl", "10:00"))},
           {**base, "number": 2, "mergeCommit": {"oid": c4}, "files": files("docs/x.md"),
            "comments": say((f"Grade: 9/10 (head {c2[:8]})", "08:25"), ("Coordinator merge: x", "09:00"))},
           {**base, "number": 3, "mergeCommit": {"oid": c4}, "files": files("modules/core/fleet.nix"),
            "comments": say((f"Live: PASS ({c4[:7]}) acer-swift curl", "09:15"))}]
    rows = {}
    for pr in prs:
        out = fo.Out()
        fo.emit(out, "nixos-config", pr, {}, src, fo.State({}, set()), 0.0, loop)
        rows |= series(out.text())
    lab = lambda n: {"harness": "unknown", "model": "unknown", "pr": str(n), "repo": "nixos-config", "task": "none"}
    want = {key("factory_review_head_wait_seconds", **lab(1)): 1800,
            key("factory_review_head_wait_seconds", **lab(2)): 900,
            key("factory_pr_merged_by", **lab(1), by="picker"): 1,
            key("factory_pr_merged_by", **lab(2), by="coordinator"): 1,
            key("factory_pr_merged_by", **lab(3), by="coordinator"): 1,
            key("factory_pr_hand_live_markers", **lab(1)): 2, key("factory_pr_hand_live_markers", **lab(2)): 0,
            key("factory_pr_hand_live_markers", **lab(3)): 1,
            key("factory_pr_merge_to_live_seconds", **lab(1), host="acer-swift"): 1800,
            key("factory_pr_merge_to_live_seconds", **lab(1), host="black-pi"): 3600,
            key("factory_pr_merge_to_live_seconds", **lab(3), host="acer-swift"): 900}
    got = {k: v for k, v in rows.items() if k.split("{")[0] in {n.split("{")[0] for n in want}}
    merged = fo.epoch("2026-12-21T09:00:00Z")
    diff = {k: (got.get(k), want.get(k)) for k in got.keys() | want.keys() if got.get(k) != want.get(k)}
    check(got == want and sorted(loop.delivered) == [merged, merged + 3600],
          f"the #2320 table series per PR, and deliveries at the last reading or the merge, none for #3, still owed "
          f"on black-pi ({diff}, {loop.delivered})")


def check_closure(fo, tmp, shas):
    """emit() on check_loop's clone, PR M merged between acer's previous deploy S0 and its deploy S1, a module file
    reaching both scheduled hosts: when acer's .top says S1 kept the toplevel drvPath of S0, the deploy just before, M
    awaits black-pi only, and still after a state round trip; any unknown (another drv, an unknown drv for S1 or S0, no
    .top or an old or other-rev one, no previous sha or one the clone lacks, a first-seen host, M already in the
    previous deploy, a file the deploy wrapper reads, files not read whole) leaves it awaiting on both."""
    s0, m, s1, _ = shas
    clone, deploy = tmp / "loop.git", tmp / "closure-deploy"
    deploy.mkdir()
    d, d2 = "/nix/store/" + "d" * 32 + "-nixos-system.drv", "/nix/store/" + "e" * 32 + "-nixos-system.drv"
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True}}
    pr = {"number": 7, "createdAt": "2026-12-21T08:00:00Z", "mergedAt": "2026-12-21T09:00:00Z", "state": "MERGED",
          "mergeCommit": {"oid": m}, "body": "", "comments": {"nodes": []},
          "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "modules/core/fleet.nix"}]}}

    def awaits(top, hosts=("acer-swift", "black-pi"), state=None, files=None):
        for f in deploy.iterdir():
            f.unlink()
        (deploy / "acer-swift.sha").write_text(s1 + "\n")
        if top is not None:
            (deploy / "acer-swift.top").write_text(top + "\n")
        deploys = fo.records(deploy)
        st = state or fo.State({}, set(hosts))
        out = fo.Out()
        fo.emit(out, "nixos-config", {**pr, **({"files": files} if files else {})}, deploys, clone, st,
                fo.epoch("2026-12-21T00:00:00Z"), fo.Loop(targets, {}), kept=fo.closures(deploy, deploys))
        return sorted(r.split('host="')[1].split('"')[0]
                      for r in out.rows.get("factory_pr_awaiting_live_timestamp_seconds", [])), st

    got, st = awaits(f"{s1} {d} {s0} {d}")
    (tmp / "closure-state.json").write_text(fo.dump(st))
    again, _ = awaits(f"{s1} {d2} {m} unknown", state=fo.load_state(tmp / "closure-state.json"))
    check(got == again == ["black-pi"], f"a deploy that kept the toplevel drvPath of the deploy before it leaves M owed "
          f"on black-pi alone, and a later run keeps that from the state file ({got}, {again})")
    cases = {"another drv": awaits(f"{s1} {d2} {s0} {d}")[0],
             "no top": awaits(None)[0],
             "unknown top": awaits(f"{s1} unknown {s0} {d}")[0],
             "unknown drv before, a revert across an unknown deploy": awaits(f"{s1} {d} {s0} unknown")[0],
             "old two-field top": awaits(f"{s1} {d}")[0],
             "top of another rev": awaits(f"{s0} {d} {s0} {d}")[0],
             "no previous sha": awaits(f"{s1} {d} none {d}")[0],
             "previous sha not in the clone": awaits(f"{s1} {d} {'f' * 40} {d}")[0],
             "first-seen host": awaits(f"{s1} {d} {s0} {d}", hosts=("black-pi",))[0],
             "merge already in the previous deploy, a missed run": awaits(f"{s1} {d} {m} {d}")[0],
             "a file the deploy wrapper reads": awaits(f"{s1} {d} {s0} {d}", files={
                 "pageInfo": {"hasNextPage": False},
                 "nodes": [{"path": "modules/core/fleet.nix"}, {"path": "flake.lock"}]})[0],
             "files not read whole": awaits(f"{s1} {d} {s0} {d}", files={
                 "pageInfo": {"hasNextPage": True}, "nodes": [{"path": "modules/core/fleet.nix"}]})[0]}
    check(all(v == ["acer-swift", "black-pi"] for v in cases.values()),
          f"every unknown leaves M owed on both hosts ({cases})")


def check_write_atomic(exe, tmp):
    """write_atomic() on failures the kernel makes, whatever call writes or renames, each call in a child (WRITE_ATOMIC,
    umask 077, 30 s) that reports what it raised, SystemExit included: a rename onto an existing directory fails with
    EISDIR, and a write past RLIMIT_FSIZE (SIGXFSZ ignored) with EFBIG, at the write or the close; a success, new and
    over a 0600 target; then main() under umask 077 whose --out is a directory, with its own fake gh."""
    def left(d):
        def body(p):
            if not stat.S_ISREG(p.lstat().st_mode):
                return sorted(os.listdir(p)) if p.is_dir() else None
            return p.read_text() if p.stat().st_size <= 200 else f"<{p.stat().st_size} bytes>"
        return sorted((p.name, oct(stat.S_IMODE(p.lstat().st_mode)), body(p)) for p in d.iterdir())

    def real(name):
        return os.path.realpath(name) if isinstance(name, str) else None

    def child(case, path, text=""):
        try:
            r = subprocess.run([sys.executable, "-I", "-B", "-c", WRITE_ATOMIC, exe, case, str(path), text],
                               capture_output=True, text=True, check=False, timeout=30)
        except subprocess.TimeoutExpired as e:
            return f"killed after {e.timeout} s"
        try:
            return json.loads(r.stdout.splitlines()[-1]) if r.returncode == 0 else f"rc {r.returncode}"
        except (ValueError, IndexError):
            return f"rc {r.returncode}, stdout {r.stdout[-200:]!r}, stderr {r.stderr[-300:]!r}"

    d = tmp / "write-atomic-replace"
    (d / "factory.prom").mkdir(parents=True)
    e = child("rename", d / "factory.prom", "x 1\n")
    want, temp = real(str(d / "factory.prom")), real(e["filename"]) if isinstance(e, dict) else None
    own = (temp is not None and e["type"] == "IsADirectoryError" and e["errno"] == errno.EISDIR
           and os.path.dirname(temp) == real(str(d)) and temp != want and real(e["filename2"]) == want
           and e["cause"] is None and e["context"] is None)
    check(own and [(n, c) for n, _, c in left(d)] == [("factory.prom", [])],
          f"when the rename fails (the target is an existing directory) write_atomic removes its temp file and raises"
          f" the rename's own OSError to the caller, not a new, wrapped or swallowed one: IsADirectoryError, errno"
          f" EISDIR, naming the temp beside the target and the target (raised {e!r}; left {left(d)})")

    d = tmp / "write-atomic-fsize"
    d.mkdir()
    (d / "factory.prom").write_text("old\n")
    (d / "factory.prom").chmod(0o644)
    e = child("fsize", d / "factory.prom")
    check(isinstance(e, dict) and e["oserror"] and e["errno"] == errno.EFBIG and e["cause"] is None
          and left(d) == [("factory.prom", "0o644", "old\n")],
          f"when writing the text fails (64 KiB past a 4 KiB RLIMIT_FSIZE) write_atomic removes its temp file and"
          f" raises the OSError (EFBIG), not wrapped, to the caller, the old target untouched (raised {e!r};"
          f" left {left(d)})")

    text = "# HELP x y\n# TYPE x gauge\nx 1\n"
    got = {}
    for name, old in (("new", None), ("over", "stale\n")):
        d = tmp / f"write-atomic-{name}"
        d.mkdir()
        if old is not None:
            (d / "factory.prom").write_text(old)
            (d / "factory.prom").chmod(0o600)
        e = child("ok", d / "factory.prom", text)
        got[name] = left(d) if e is None else e
    want = [("factory.prom", "0o644", text)]
    check(got == {"new": want, "over": want},
          f"a successful write still leaves only the target file in the directory, mode 0644 with the exact text, under"
          f" umask 077 and over a 0600 target ({got})")

    d = tmp / "write-atomic-cli"
    state, out = d / "state", d / "out" / "factory.prom"
    for p in (state, out, d / "deploy", d / "bin"):
        p.mkdir(parents=True)
    (d / "bin" / "gh").write_text(f"#!{sys.executable}" + FAKE_GH)
    (d / "bin" / "gh").chmod(0o755)
    mask = os.umask(0o077)
    try:
        r = run(exe, tmp, d / "deploy", d / "clone.git", state, out, "herman", "--remote", "file:///nonexistent/repo",
                bindir="write-atomic-cli/bin")
    finally:
        os.umask(mask)
    got = {"state": [(n, m) for n, m, _ in left(state)], "out": left(out.parent)}
    check(r.returncode == 1 and "factory-outcomes: cannot write: [Errno 21] Is a directory" in r.stderr
          and "Traceback" not in r.stderr and got["state"] == [("deployed.json", "0o644")]
          and [(n, c) for n, _, c in got["out"]] == [("factory.prom", [])],
          f"a run under umask 077 whose --out is a directory writes its state file alone, mode 0644, reports `cannot"
          f" write: [Errno 21] Is a directory` and exits 1, leaving no temp file beside the state file or the textfile"
          f" (rc {r.returncode}, {r.stderr[-300:]!r}, left {got})")


DELIVERIES = FIXTURES / "deliveries"
PICKER = "factory-pick.service"


def told(at, msg, uid=None, unit=PICKER):
    """One journalctl -o json line of the picker unit at `at`, journald's trusted fields as given."""
    return json.dumps({"__REALTIME_TIMESTAMP": str(int(datetime.fromisoformat(at).timestamp() * 1e6)), "MESSAGE": msg,
                       "_SYSTEMD_USER_UNIT": unit, "_UID": str(os.getuid() if uid is None else uid)})


def step(do, item, **f):
    return json.dumps({"do": do, "item": f"sammasak/nixos-config#{item}", "job": do, "slot": "", **f}, sort_keys=True)


def moved_by_picker(item):
    return (f"factory-transition machine=work-item from=mergeable to=merged_not_live event=merge "
            f"item=sammasak/nixos-config#{item} by=picker result=transition")


def check_delivery_fixture(exe, fo, tmp):
    """main() over the real threads of #2425 (the picker's merge, read live by hand after its batch's live=fail) and
    #2426, #2428, #2429 and #2431 (merged by the coordinator in one batch, read live by hand), with the picker
    journal its unit would hold for them: the legacy unattended counter counts all five (#2320's defect), and the
    corrected count has no unattended delivery, one picker merge and four coordinator merges, each delivery assisted.
    A forged journal line (another uid, another unit), a copied Picker merge receipt, a stranger's receipt, an empty
    thread and a picker journal that fails or does not reach back to the merge each prove no picker merge."""
    nodes = json.loads((DELIVERIES / "nixos-config.json").read_text())["data"]["repository"]["pullRequests"]["nodes"]
    by = {n["number"]: n for n in nodes}
    body = lambda n, start: next(c["body"] for c in by[n]["comments"]["nodes"] if c["body"].startswith(start))
    posted = [told(c["createdAt"].replace("Z", "+00:00"), step("comment", num, body=c["body"]))
              for n in nodes for num, cs in ((n["number"], n["comments"]["nodes"]),
                                             (n["closingIssuesReferences"]["nodes"][0]["number"],
                                              n["closingIssuesReferences"]["nodes"][0]["comments"]["nodes"]))
              for c in cs if c["body"].startswith(("Slot:", "Freed:", "Prove:"))]
    lines = [told("2026-12-29T08:00:00+00:00", step("comment", 1, body="Freed: msi-ms7758-dev2")), *posted,
             told("2026-12-29T09:46:40+00:00", step("merge", 2425, sha=by[2425]["headRefOid"])),
             told("2026-12-29T09:47:01+00:00", moved_by_picker(2425)),
             told("2026-12-29T09:47:03+00:00", step("comment", 2425, body=body(2425, "Picker merge"))),
             told("2026-12-29T10:34:00+00:00", step("merge", 2426, sha=by[2426]["headRefOid"]), uid=0),
             told("2026-12-29T10:34:20+00:00", moved_by_picker(2426), uid=0),
             told("2026-12-29T10:34:10+00:00", step("merge", 2428, sha=by[2428]["headRefOid"]), unit="other.service"),
             told("2026-12-29T10:34:21+00:00", moved_by_picker(2428), unit="other.service")]
    deploy = tmp / "delivery-deploy"
    deploy.mkdir()
    (deploy / "acer-swift.live").write_text(json.dumps({"2425": {"sha": by[2425]["mergeCommit"]["oid"],
                                                                 "check": "batch", "result": "fail",
                                                                 "at": fo_epoch("2026-12-29T10:02:00+00:00")}}))

    def go(name, journal, fixture=None):
        fx = tmp / f"delivery-fx-{name}"
        fx.mkdir()
        (fx / "nixos-config.json").write_text(json.dumps(fixture or json.loads(
            (DELIVERIES / "nixos-config.json").read_text())))
        pj = tmp / f"delivery-{name}.journal"
        pj.write_text("\n".join(journal) + "\n" if isinstance(journal, list) else "")
        state, out, ev = tmp / f"delivery-{name}", tmp / "out" / f"delivery-{name}.prom", tmp / f"delivery-{name}.json"
        state.mkdir()
        r = run(exe, tmp, deploy, tmp / "clone.git", state, out, "nixos-config", "--now", "2026-12-30T12:00:00Z",
                "--evidence", str(ev), more={"FIXTURE_DIR": str(fx),
                                              "PICKER_JOURNAL": journal if isinstance(journal, str) else str(pj)})
        rows = series(out.read_text()) if out.exists() else {}
        return r, rows, json.loads(ev.read_text()) if ev.exists() else None

    r, rows, ev = go("real", lines)
    want = {key("factory_deliveries", repo="nixos-config", verdict=v): n
            for v, n in (("unattended", 0), ("assisted", 5), ("unverified", 0), ("unknown", 0), ("excluded", 0))}
    want |= {key("factory_merges", repo="nixos-config", actor=a): n
             for a, n in (("picker", 1), ("coordinator", 4), ("unknown", 0))}
    want |= {key("factory_delivery_interventions", repo="nixos-config", kind=k): n
             for k, n in (("hand_merge", 4), ("hand_proof", 0), ("hand_reading", 5), ("hand_commit", 0),
                          ("steering", 0), ("gate_stop", 0), ("slot_reset", 0), ("recovery", 0), ("privileged", 0))}
    got = {k: rows.get(k) for k in want}
    actors = {k.split('pr="')[1].split('"')[0]: k.split('actor="')[1].split('"')[0]
              for k in rows if k.startswith("factory_pr_merge_actor{")}
    evrow = {r_["pr"]: r_ for r_ in ev or []}
    legacy = sum(fo.unattended(n) for n in nodes)
    check(r.returncode == 0 and got == want and legacy == 5 and actors == {"2425": "picker", "2426": "coordinator",
                                                           "2428": "coordinator", "2429": "coordinator",
                                                           "2431": "coordinator"}
          and sorted(evrow) == [2425, 2426, 2428, 2429, 2431]
          and evrow[2425]["sha"] == by[2425]["mergeCommit"]["oid"] and evrow[2425]["item"] == "nixos-config#2275"
          and evrow[2425]["hosts"]["acer-swift"]["result"] == "fail" and "hand_reading" in evrow[2425]["interventions"]
          and "hand_merge" not in evrow[2425]["interventions"],
          f"the five real merges of 29 Dec: zero unattended deliveries, one picker merge (#2425, assisted by a hand "
          f"reading) and four coordinator merges, while the legacy unattended() counts all five ({legacy}, rc "
          f"{r.returncode}, "
          f"{ {k: (got[k], want[k]) for k in want if got[k] != want[k]} }, actors {actors}, {r.stderr[-300:]})")

    copied = json.loads((DELIVERIES / "nixos-config.json").read_text())
    nodes2 = {n["number"]: n for n in copied["data"]["repository"]["pullRequests"]["nodes"]}
    receipt = f"Picker merge (#2101): head {nodes2[2426]['headRefOid']}, graded 9/10 with Evidence: copied"
    nodes2[2426]["comments"]["nodes"].append({"author": ME, "body": receipt, "createdAt": "2026-12-29T10:34:26Z"})
    nodes2[2428]["comments"]["nodes"].append({"author": {"login": "factory-bot"}, "createdAt": "2026-12-29T10:34:32Z",
                                              "body": f"Picker merge (#2101): head {nodes2[2428]['headRefOid']}, x"})
    nodes2[2429]["comments"]["nodes"] = []
    nodes2[2429]["closingIssuesReferences"]["nodes"][0]["comments"]["nodes"] = []
    _, rows2, ev2 = go("copied", lines, copied)
    actors2 = {k.split('pr="')[1].split('"')[0]: k.split('actor="')[1].split('"')[0]
               for k in rows2 if k.startswith("factory_pr_merge_actor{")}
    _, rows3, ev3 = go("failed", "fail")
    _, rows4, ev4 = go("late", [x for x in lines if json.loads(x)["__REALTIME_TIMESTAMP"] > str(int(
        fo_epoch("2026-12-29T09:47:02+00:00") * 1e6))])
    _, rows5, _ = go("nomatch", "nomatch")
    nc = lambda rows, **lab: rows.get(key("factory_merges", repo="nixos-config", **lab))
    got = {"copied": actors2,
           "copied unattended": rows2.get(key("factory_deliveries", repo="nixos-config", verdict="unattended")),
           "failed": (nc(rows3, actor="unknown"), rows3.get(key("factory_outcomes_source_failed", source="picker-journal")),
                      rows3.get(key("factory_delivery_gaps", repo="nixos-config", gap="picker_journal")),
                      rows3.get(key("factory_deliveries", repo="nixos-config", verdict="unattended"))),
           "late": (nc(rows4, actor="picker"), nc(rows4, actor="unknown"), nc(rows4, actor="coordinator")),
           "nomatch": (rows5.get(key("factory_outcomes_source_failed", source="picker-journal")),
                       nc(rows5, actor="unknown"))}
    want = {"copied": {"2425": "picker", "2426": "unknown", "2428": "coordinator", "2429": "coordinator",
                       "2431": "coordinator"},
            "copied unattended": 0, "failed": (5, 1, 5, 0), "late": (0, 1, 4), "nomatch": (0, 5)}
    check(got == want, f"a copied receipt is unknown, a stranger's receipt and an empty thread prove no picker merge, a "
                       f"failed picker journal leaves every actor unknown and a journal that starts after a merge that "
                       f"merge's, and journalctl's silent exit 1 when --grep matches nothing an empty journal ({ {k: (got[k], want[k]) for k in want if got[k] != want[k]} })")


def fo_epoch(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def check_delivery_positive(fo, src, shas):
    """delivery() on one fully automatic merge M (c2) of the picker: its claim, signed Done:, a Prove: and receipt the
    picker posted, each target's own Live-check passing on c3 after the merge, the sudo journal read over it: one
    unattended row keyed by repository, PR and landed sha, the same after duplicated journal lines, two runs and a
    state round trip; a missing host, stale evidence (a sha without M, a reading before the merge), a later failed
    batch, a batch-only reading, a hand Live: line, a hand Prove:, a steer, a sudo action in the window, a copied
    receipt, an unread or short picker or sudo journal each leave it not unattended."""
    c1, c2, c3, c4 = shas
    targets = {"acer-swift": {"node": "acer-swift", "probes": ["a"], "scheduled": True},
               "black-pi": {"node": "black-pi", "probes": ["c"], "scheduled": True}}
    head = "ab" * 20
    receipt = f"Picker merge (#2101): head {head}, graded 9/10 with Evidence: by an independent review"
    prove = f"Prove: acer-swift (head {head})\nMain: {c1}"
    say = lambda *b: [{"author": ME, "body": x, "createdAt": f"2026-12-21T{h}:00Z"} for x, h in b]
    base = {"number": 60, "state": "MERGED", "createdAt": "2026-12-21T08:10:00Z", "mergedAt": "2026-12-21T09:00:00Z",
            "headRefOid": head, "mergeCommit": {"oid": c2}, "body": "",
            "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "modules/core/fleet.nix"}]},
            "closingIssuesReferences": {"totalCount": 1, "nodes": [{"number": 59, "comments": {"nodes": say(
                ("Slot: acer-swift-dev1\nJob: implement", "08:00"),
                (f"Done: PR #60 (head {head})\n\nWhat changed.\n\n-- acer-swift-dev1", "08:10"),
                ("Freed: acer-swift-dev1", "08:11"))}}]},
            "comments": {"nodes": say(("Slot: msi-ms7758-dev1\nJob: review", "08:20"),
                                      (f"Review.\n\nGrade: 9/10 (head {head})\nEvidence: x\n\n-- msi-ms7758-dev1",
                                       "08:30"), (prove, "08:40"), (receipt, "09:00"))},
            "reviews": {"nodes": []}}
    journal = [(fo_epoch("2026-12-21T07:00:00+00:00"), step("comment", 59, body="Freed: acer-swift-dev2")),
               (fo_epoch("2026-12-21T08:00:00+00:00"), step("comment", 59, body="Slot: acer-swift-dev1\nJob: implement")),
               (fo_epoch("2026-12-21T08:11:00+00:00"), step("comment", 59, body="Freed: acer-swift-dev1")),
               (fo_epoch("2026-12-21T08:20:00+00:00"), step("comment", 60, body="Slot: msi-ms7758-dev1\nJob: review")),
               (fo_epoch("2026-12-21T08:40:00+00:00"), step("comment", 60, body=prove)),
               (fo_epoch("2026-12-21T08:59:40+00:00"), step("merge", 60, sha=head)),
               (fo_epoch("2026-12-21T09:00:01+00:00"), moved_by_picker(60)),
               (fo_epoch("2026-12-21T09:00:02+00:00"), step("comment", 60, body=receipt))]
    entry = lambda sha, at, check="edge-route", result="pass": {"60": {"sha": sha, "check": check, "result": result,
                                                                       "at": fo_epoch(f"2026-12-21T{at}:00+00:00")}}
    good = {"acer-swift": entry(c3, "10:00"), "black-pi": entry(c3, "10:30")}
    now = fo_epoch("2026-12-21T12:00:00+00:00")

    def verdict(pr=None, lines=journal, checks=good, batches=None, sudo=(), covered=True, same=(), state=None,
                read=True, span=None, tg=targets):
        st = state or fo.State({}, set(), same=set(same))
        if state is None and covered:
            st.sudo_from, st.sudo_through = span or (fo_epoch("2026-12-21T07:00:00+00:00"), now - 120)
        st.sudo = list(sudo) or st.sudo
        pk = None if lines is None else fo.picker(lines)
        row = fo.delivery("nixos-config", "sammasak", pr or base, pk, st, fo.Loop(tg, checks, 0.0, batches or {}),
                          src, 0.0, read, now)
        return row, st

    rows = {}
    row, st = verdict()
    rows[row["repo"], row["pr"], row["sha"]] = row
    rows[row["repo"], row["pr"], row["sha"]] = verdict(lines=journal + journal)[0]
    st2 = fo.load_state(pathlib.Path(write_tmp(fo.dump(st))))
    again = verdict(state=st2)[0]
    rows[again["repo"], again["pr"], again["sha"]] = again
    counted = sum(r["verdict"] == "unattended" for r in rows.values())
    check(row["verdict"] == "unattended" and row["actor"] == "picker" and row["delivered"] == fo_epoch(
              "2026-12-21T10:30:00+00:00") and not row["interventions"] and not row["gaps"] and counted == 1
          and again["verdict"] == "unattended",
          f"a fully automatic delivery counts once, after duplicated journal lines, a second run and a state round "
          f"trip ({row['verdict']}, {row['gaps']}, {row['interventions']}, {counted}, {again['verdict']})")
    fail = fo.Batch(fo_epoch("2026-12-21T11:00:00+00:00"), c4, "fail", False, frozenset(shas), frozenset({c2, c3, c4}))
    with_c = lambda extra=(), issue=(): {**base, "comments": {"nodes": base["comments"]["nodes"] + say(*extra)},
                                         "closingIssuesReferences": {"totalCount": 1, "nodes": [{
                                             "number": 59, "comments": {"nodes": base["closingIssuesReferences"][
                                                 "nodes"][0]["comments"]["nodes"] + say(*issue)}}]}}
    pruned = fo.State({}, set())
    pruned.sudo_from, pruned.sudo_through = fo_epoch("2026-12-21T07:00:00+00:00"), now - 120
    fo.prune_sudo(pruned, fo_epoch("2026-12-21T08:30:00+00:00"))
    cases = {
        "missing host": (verdict(checks={"acer-swift": good["acer-swift"]})[0], "unverified"),
        "stale sha without M": (verdict(checks={**good, "black-pi": entry(c1, "10:30")})[0], "unverified"),
        "reading before the merge": (verdict(checks={**good, "black-pi": entry(c3, "08:50")})[0], "unverified"),
        "later failed batch": (verdict(batches={"acer-swift": [fail]})[0], "unverified"),
        "batch-only reading": (verdict(checks={**good, "black-pi": entry(c3, "10:30", "batch")})[0], "unverified"),
        "own check failed": (verdict(checks={**good, "black-pi": entry(c3, "10:30", result="fail")})[0], "unverified"),
        "hand Live: line": (verdict(with_c([(f"Live: PASS ({c3[:7]}) black-pi", "10:20")]))[0], "assisted"),
        "hand Prove:": (verdict(with_c([(f"Prove: acer-swift (head {head})\nMain: {c2}", "08:45")]))[0], "assisted"),
        "steer on the issue": (verdict(with_c(issue=[("please also fix the doc", "08:30")]))[0], "assisted"),
        "coordinator merge comment": (verdict(with_c([("Merged by the coordinator on head ab", "09:01")]))[0],
                                      "assisted"),
        "sudo gate stop": (verdict(sudo=[(fo_epoch("2026-12-21T09:30:00+00:00"), "acer-swift", "gate_stop",
                                          "/run/current-system/sw/bin/systemctl stop flake-check.service")])[0],
                           "assisted"),
        "copied receipt": (verdict(with_c([(receipt + " again", "09:02")]))[0], "unknown"),
        "picker journal unread": (verdict(lines=None)[0], "unknown"),
        "picker journal after the merge": (verdict(lines=journal[2:])[0], "unknown"),
        "picker journal after the claim": (verdict(lines=journal[2:])[0], "unknown"),
        "sudo journal unread": (verdict(covered=False)[0], "unknown"),
        "no merge step, a receipt": (verdict(lines=[x for x in journal if '"merge"' not in x[1]])[0], "unknown"),
        "merge step on another head": (verdict(lines=[(t, m.replace(head, "cd" * 20) if '"merge"' in m else m)
                                                     for t, m in journal])[0],
                                       "unknown"),
        "picker merge far from GitHub's merge": (verdict(lines=[
            (t - 3600 if '"merge"' in m or "event=merge" in m else t, m) for t, m in journal])[0], "unknown"),
        "transition long after the step": (verdict(lines=[
            (t + 1000 if "event=merge" in m else t, m) for t, m in journal])[0], "unknown"),
        "no implement claim": (verdict({**base, "closingIssuesReferences": {"totalCount": 1, "nodes": [
            {"number": 59, "comments": {"nodes": base["closingIssuesReferences"]["nodes"][0]["comments"]["nodes"][1:]}}]}})[0],
            "unknown"),
        "a thread cut at 100": (verdict(with_c([(f"Note {i}.\n\n-- msi-ms7758-dev1", "08:50") for i in range(97)]))[0],
                                "unknown"),
        "deploy journal unread": (verdict(read=False)[0], "unknown"),
        "sudo read starts after the claim": (verdict(span=(fo_epoch("2026-12-21T08:30:00+00:00"), now - 120))[0],
                                             "unknown"),
        "sudo lines pruned past the claim": (verdict(state=pruned)[0], "unknown"),
        "sudo read stops before the delivery": (verdict(span=(fo_epoch("2026-12-21T07:00:00+00:00"),
                                                              fo_epoch("2026-12-21T10:00:00+00:00")))[0], "unknown"),
        "unsigned machine lines": (verdict(with_c([(f"Grade: 9/10 (head {head})\nEvidence: by hand", "08:50")]))[0],
                                   "assisted"),
        "a head no slot reported": (verdict({**base, "headRefOid": "ef" * 20})[0], "assisted"),
        "another sudo command": (verdict(sudo=[(fo_epoch("2026-12-21T09:30:00+00:00"), "acer-swift", "privileged",
                                                "/run/current-system/sw/bin/rm /var/lib/deploy-due/acer-swift.live")])[0],
                                 "assisted"),
        "a host the targets lack": (verdict({**base, "files": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"path": "hosts/msi-ms7758/configuration.nix"}]}}, checks={})[0], "unknown"),
    }
    bad = {k: (r["verdict"], w, r["gaps"], list(r["interventions"])) for k, (r, w) in cases.items() if r["verdict"] != w}
    check(not bad, f"no missing host, stale or failed reading, intervention or missing source makes an unattended "
                   f"delivery ({bad})")
    bare = {**base, "comments": {"nodes": base["comments"]["nodes"][:-1]}}
    actor = [fo.merge_actor(bare, "sammasak/nixos-config#60", fo.picker(j))[0]
             for j in (journal[:3], [(fo_epoch("2026-12-21T09:10:00+00:00"), step("comment", 1, body="Freed: x"))])]
    check(actor == ["coordinator", "unknown"], f"no picker merge nor receipt is a coordinator merge only where the "
          f"picker journal reaches back to the merge ({actor})")
    kept = verdict(checks={"acer-swift": good["acer-swift"]}, same=["nixos-config#60@black-pi"])[0]
    docs = verdict({**base, "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": "docs/x.md"}]}},
                   checks={})[0]
    early = verdict(sudo=[(fo_epoch("2026-12-21T07:30:00+00:00"), "lenovo", "recovery", "nixos-rebuild switch")])[0]
    late = verdict(sudo=[(fo_epoch("2026-12-21T11:00:00+00:00"), "lenovo", "recovery", "nixos-rebuild switch")])[0]
    after = verdict(with_c([("a note after the delivery", "11:00")]))[0]
    check(kept["verdict"] == docs["verdict"] == early["verdict"] == late["verdict"] == after["verdict"] == "unattended"
          and docs["delivered"] == fo_epoch("2026-12-21T09:00:00+00:00"),
          f"a host whose deploy kept the toplevel drvPath owes no reading, a hostless merge delivers at the merge, and "
          f"a sudo action or comment before the claim or after the last reading is not this delivery's "
          f"({after['verdict']}, {kept['verdict']}, "
          f"{docs['verdict']}, {early['verdict']}, {late['verdict']})")


def write_tmp(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    f.write(text)
    f.close()
    return f.name


class Loki(BaseHTTPRequestHandler):
    """/loki/api/v1/query_range answering `lines` as streams by host, status 500 when down; each query kept."""
    answers = {"down": False, "lines": [], "asked": []}

    def do_GET(self):
        a = type(self).answers
        a["asked"].append(parse_qs(urlparse(self.path).query))
        if a["down"]:
            self.send_response(500)
            self.end_headers()
            return
        streams = {}
        for at, host, line in a["lines"]:
            streams.setdefault(host, []).append([str(int(at * 1e9)), line])
        body = json.dumps({"status": "success", "data": {"resultType": "streams", "result": [
            {"stream": {"host": h, "job": "host-journal"}, "values": v} for h, v in streams.items()]}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def check_sudo(fo):
    """sudo_actions() and read_sudo() on a fake Loki: a person's systemctl stop of a gate, start of a slot's reset and
    hand deploy are a gate stop, slot reset and recovery, any other command of a person privileged, the picker's own
    (user deploy) and a line with no COMMAND= none; Loki down or answering SUDO_LIMIT lines is no reading and moves no covered span; a read covers SUDO_STEP s at
    most, up to SUDO_LAG s before now, and the next read starts where it stopped."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Loki)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    sc = "/run/current-system/sw/bin/systemctl"
    line = lambda who, cmd: f"{who} : TTY=pts/1 ; PWD=/home/lukas ; USER=root ; COMMAND={cmd}"
    Loki.answers["lines"] = [(100.0, "acer-swift", line("lukas", f"{sc} stop flake-check.service")),
                             (101.0, "msi-ms7758", line("deploy", f"{sc} start worker-reset@dev1.service")),
                             (102.0, "msi-ms7758", line("lukas", f"{sc} start worker-reset@dev1.service")),
                             (103.0, "lenovo", line("lukas", f"{sc} start --wait deploy-acer-swift.service")),
                             (104.0, "lenovo", line("lukas", "/run/current-system/sw/bin/ls /root")),
                             (105.0, "lenovo", "pam_unix(sudo:session): session opened for user root")]
    try:
        got = fo.sudo_actions(url, 0.0, 200.0)
        asked = Loki.answers["asked"][-1]
        kinds = [(h, k) for _, h, k, _ in got or []]
        Loki.answers["lines"] = [(float(i), "lenovo", line("lukas", "ls")) for i in range(fo.SUDO_LIMIT)]
        cut = fo.sudo_actions(url, 0.0, 200.0)
        Loki.answers["down"] = True
        down = fo.sudo_actions(url, 0.0, 200.0)
        st = fo.State({}, set())
        failed = fo.read_sudo(st, url, 100000.0), st.sudo_from, st.sudo_through
        Loki.answers["down"], Loki.answers["lines"] = False, []
        first = fo.read_sudo(st, url, 100000.0), st.sudo_from, st.sudo_through
        second = fo.read_sudo(st, url, 100000.0 + 2 * fo.SUDO_STEP), st.sudo_from, st.sudo_through
        spans = [(float(q["start"][0]) / 1e9, float(q["end"][0]) / 1e9) for q in Loki.answers["asked"][-2:]]
    finally:
        srv.shutdown()
    stop = 100000.0 - fo.SUDO_LAG
    check(kinds == [("acer-swift", "gate_stop"), ("msi-ms7758", "slot_reset"), ("lenovo", "recovery"),
                    ("lenovo", "privileged")]
          and asked.get("query") == [fo.SUDO_QUERY] and asked.get("limit") == [str(fo.SUDO_LIMIT)]
          and cut is None and down is None and failed == (False, None, None)
          and first == (True, stop - fo.SUDO_STEP, stop) and second == (True, stop - fo.SUDO_STEP, stop + fo.SUDO_STEP)
          and spans == [(stop - fo.SUDO_STEP, stop), (stop, stop + fo.SUDO_STEP)]
          and fo.read_sudo(fo.State({}, set()), None, 1.0) is False,
          f"sudo lines of a person by kind, the picker's and others none, a cut or failed read no reading, reads "
          f"moving on by whole spans ({kinds}, {asked}, {cut is None}, {down is None}, {failed}, {first}, {second}, "
          f"{spans})")


def written_labels(tmp):
    """`name label label...` per metric a run above wrote to a textfile, with every label it carried there."""
    found = {}
    for f in sorted(tmp.rglob("*.prom")):
        if not f.is_file():
            continue
        for name, rest in re.findall(r"^(factory_\w+)(\{.*\})? \S+$", f.read_text(), re.M):
            found.setdefault(name, set()).update(re.findall(r'(\w+)="', rest))
    return "".join(f"{name} {' '.join(sorted(labels))}".rstrip() + "\n" for name, labels in sorted(found.items()))


def main():
    exe = sys.argv[1]
    fo = load(exe)
    check_parsers(fo)
    check_states(fo, exe)
    check_stages(fo, exe)
    check_assignment(fo)
    check_table(fo, exe)
    listed = subprocess.run([exe, "--list"], capture_output=True, text=True, check=False)
    check(listed.returncode == 0 and listed.stdout.splitlines() == list(fo.METRICS),
          f"--list prints every metric it can write, one per line, for the dashboards check ({listed.returncode}, "
          f"{listed.stdout.splitlines()[:3]}, {listed.stderr[-200:]})")
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        src = tmp / "src"
        src.mkdir()
        shas = make_repo(src)
        check_containment(fo, src, shas)
        check_state_file(fo, tmp)
        check_run(exe, tmp, src, shas)
        check_strangers(exe, tmp, src, shas)
        check_deadline(exe, tmp)
        check_branches(exe, tmp)
        check_promql(fo, tmp, sys.argv[2])
        check_markers(fo, tmp)
        check_hostless(fo, tmp)
        check_reach(fo)
        check_pins(fo, tmp)
        check_loop(exe, fo, tmp, src, shas)
        check_closure(fo, tmp, shas)
        check_batches(fo, src, shas)
        check_epic(fo, src, shas)
        check_host_git_config(exe, tmp, src)
        check_git_hangs(fo, tmp)
        check_clone_paths(fo, tmp, src)
        check_default_deadline(exe, fo, tmp)
        check_write_atomic(exe, tmp)
        check_emitted(fo, tmp)
        check_transitions(fo, exe, tmp)
        check_delivery_fixture(exe, fo, tmp)
        check_delivery_positive(fo, src, shas)
        check_sudo(fo)
        check(not any("result=unmatched" in e for e in RUNS) and any("factory-transition " in e for e in RUNS),
              f"no CLI run over the fixtures fires an unmatched pair, and one fires a transition ({len(RUNS)} runs)")
        if len(sys.argv) > 3:
            pathlib.Path(sys.argv[3]).write_text(written_labels(tmp))
    finish()


if __name__ == "__main__":
    main()
