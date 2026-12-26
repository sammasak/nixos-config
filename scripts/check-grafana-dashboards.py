#!/usr/bin/env python3
"""The provisioned Grafana dashboards against what the fleet exports (flake-modules/grafana-dashboards-check.nix):
each dashboard's structure; every PromQL expression, panel or variable, through promtool and every LogQL one through
logcli's parser; every metric name in an exporter's own output, a rule file's records, a Go service's metric name
literals or the OTLP allow-list; every `job` a query selects scraped by Prometheus or written to Loki by the repo; every variable
defined; no host named by hand in a query; and each host label matched on the node variable reaching, for every
option, a value its source writes (SPEC label_values: the OTLP pipeline's lower-cased hosts, the deploy records' node
names; any other host label carries the fleet's hosts), and each literal value of a label a source declares (SPEC
label_values with literal, such as factory-outcomes' result) one it writes.
With SPEC factory_states (docs/factory-states.md), the dashboard with uid factory-map has a canvas node per state with
its limit, no other node, draws only the doc's transitions, and names as next to act on a card someone the doc's
Owner column names for that state (no such line where it says nobody).
With SPEC series_labels (a file of `name label ...` lines, the labels an exporter's fixture runs wrote on each metric),
a matcher on such a metric names only a label it carries or one the scrape adds (job, instance, node).
Black-pi's alert and recording rules (SPEC alert_rules, YAML: run with PyYAML) are held to the same names and jobs.
A name selected with a literal job="X" must come from that job: X's expositions or X's name literals (a record, a
builtin series, or a job the check has no vocabulary for, is not held to it).
Usage: check-grafana-dashboards.py SPEC.json PROMTOOL LOGCLI [JOB=]EXPOSITION...; exits non-zero on any FAIL.
EXPOSITION is an exporter's /metrics output, JOB the scrape job it is served under; SPEC names the dashboards, the
fleet's hosts, the rule files and the metric sources.
check-grafana-dashboards.py --needs SPEC.json LIVEJOB,... [JOB=]EXPOSITION... prints, as "JOB NAME" lines, what the
services run live (scripts/monitoring-exposition.sh) must export before the check reads them: each name selected under
a live job, and as "* NAME" each name no other source provides."""
import json
import pathlib
import re
import subprocess
import sys
import tempfile

needs = None
if sys.argv[1] == "--needs":
    needs = {}
    sys.argv[1:4] = [sys.argv[2], None, None, sys.argv[3]]
    live = set(sys.argv[4].split(","))
    del sys.argv[4]
spec = json.load(open(sys.argv[1]))
promtool, logcli = sys.argv[2], sys.argv[3]
hosts = set(spec["hosts"])
# names any job may carry: Prometheus's own per-target series, and the records
anyjob = set(spec["builtin"])
for f in spec["rule_files"]:
    anyjob |= set(re.findall(r'record"?\s*:\s*"?([A-Za-z_:][\w:]*)', open(f).read()))
# a generator's whole vocabulary: its rules exist only for the results committed so far
for f in spec["record_sources"]:
    anyjob |= set(re.findall(r'"([a-z_]+:[a-z_:]+)"', open(f).read()))
metrics = set(anyjob)
by_job = {}
for a in sys.argv[4:]:
    job, f = a.split("=", 1) if re.match(r"[a-z][a-z-]*=", a) else (None, a)
    names = {re.match(r"[A-Za-z_:][\w:]*", line).group(0) for line in open(f) if line[:1].isalpha()}
    metrics |= names
    if job:
        by_job.setdefault(job, set()).update(names)
# a Go service's metric names as string literals in its source: the whole name, or the part after its namespace
sources = [dict(s, literals=set(open(s["literals"]).read().split())) for s in spec["sources"]]
# alloy-otlp's allow-list as Prometheus names them: dots to underscores, then a unit and a suffix
otlp = {n.replace(".", "_") for n in spec["otlp_metrics"]}
# the Loki streams the repo writes: `job = "…"`, `job: "…"`, {job="…"} and alloy-otlp's service.name values
loki_jobs = set()
for f in spec["loki_job_sources"]:
    text = open(f).read()
    loki_jobs |= set(re.findall(r'\bjob\s*[=:]\s*\\?"([a-z][a-z-]*)', text))
    loki_jobs |= set(re.findall(r'"service\.name"\], "([a-z][a-z-]*)"', text))
written = {}
if spec.get("series_labels"):
    for line in open(spec["series_labels"]):
        written[line.split()[0]] = set(line.split()[1:]) | {"job", "instance", "node", "__name__"}
failed = []

# PromQL's keywords, in any case
KEYWORDS = {"and", "or", "unless", "by", "without", "on", "ignoring", "group_left", "group_right", "bool", "offset",
            "inf", "nan", "atan2"}
HOST_LABELS = r"node|nodename|host|hostname|host_name|instance"
QUOTED = r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|`([^`]*)`'
VAR = re.compile(r"\$\{([A-Za-z_]\w*)(?::\w+)?\}|\$([A-Za-z_]\w*)|\[\[([A-Za-z_]\w*)\]\]")
SUFFIX = re.compile(r"_(total|bucket|sum|count)$")
# a Go histogram's literal is its base name; a counter's literal already ends in _total
SERIES = re.compile(r"_(bucket|sum|count)$")


def fail(where, what):
    failed.append(f"{where}: {what}")


def walk(panels):
    for p in panels:
        yield p
        yield from walk(p.get("panels", []))


def substitute(expr):
    # Grafana's interval variables as a duration, any other variable as a label value
    expr = re.sub(r"\$\{?__(rate_interval|interval|range|auto)\}?", "5m", expr)
    return VAR.sub("x", expr)


def metric_names(expr):
    e = substitute(expr)
    # a UTF-8 name (Prometheus scrapes with allow-utf-8) as the catalogs hold it: each other character an underscore
    names = {re.sub(r"[^\w:]", "_", next(g for g in m.groups() if g is not None))
             for m in re.finditer(r"__name__\s*=\s*(?:" + QUOTED + ")", e)}
    e = re.sub(QUOTED, '""', e)
    e = re.sub(r"#[^\n]*", " ", e)
    e = re.sub(r"\{[^}]*\}", " ", e)
    e = re.sub(r"\[[^\]]*\]", " ", e)
    e = re.sub(r"(?i)\b(by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", " ", e)
    e = re.sub(r"(?i)\boffset\s+\w+", " ", e)
    e = re.sub(r"(?<![\w:])\d+(\.\d+)?([eE][+-]?\d+)?", " ", e)
    for m in re.finditer(r"[A-Za-z_:][\w:]*", e):
        if m.group(0).lower() in KEYWORDS or re.match(r"\s*\(", e[m.end():]):
            continue
        names.add(m.group(0))
    return names


def known(name):
    if name in metrics:
        return True
    for s in sources:
        if name.startswith(s["prefix"]):
            return from_source(name, s)
    if name.startswith(("codex_", "claude_code_")):
        base = SUFFIX.sub("", name)
        return base in otlp or re.sub(r"_[A-Za-z]+$", "", base) in otlp
    return False


def from_source(name, s):
    if not name.startswith(s["prefix"]):
        return False
    short = name[len(s["strip"]):]
    # an underscore: a bare word (name, model) is quoted in any source for other reasons
    return any("_" in c and c in s["literals"] for c in {name, short, SERIES.sub("", short)})


def check_jobs(where, expr):
    """Each name selected with a literal job="X" that the check has X's vocabulary for comes from X."""
    e = substitute(expr)
    for m in re.finditer(r"([A-Za-z_:][\w:]*)\s*\{([^}]*)\}", e):
        name, matchers = m.groups()
        j = re.search(r'\bjob\s*=\s*"([^"]*)"', matchers)
        if not j or name in anyjob or name.lower() in KEYWORDS:
            continue
        job = j.group(1)
        own = [s for s in sources if s["job"] == job]
        if needs is not None:
            if job in live and not any(from_source(name, s) for s in own):
                needs.setdefault(job, set()).add(name)
            continue
        if job not in by_job and not own:
            continue
        if name not in by_job.get(job, set()) and not any(from_source(name, s) for s in own):
            fail(where, f"metric {name} is not exported by job {job!r}")


def check_expr(where, expr, variables, loki):
    for m in VAR.finditer(expr):
        name = next(g for g in m.groups() if g)
        if not name.startswith("__") and name not in variables:
            fail(where, f"undefined variable ${name} in {expr!r}")
    for m in re.finditer(r"\b(" + HOST_LABELS + r")\s*(=|!=|=~|!~)\s*(?:" + QUOTED + ")", expr):
        value = next(g for g in m.groups()[2:] if g is not None)
        if not re.fullmatch(r"\(\?i:\$\{?\w+\}?\)|\$\{?\w+\}?|[.*+]*", value):
            fail(where, f"host literal {m.group(1)}{m.group(2)}{value!r}: use the fleet variable")
    check_node_matchers(where, expr, loki)
    if not loki:
        check_literal_matchers(where, expr)
    jobs = loki_jobs if loki else set(spec["scrape_jobs"])
    for m in re.finditer(r"\bjob\s*=\s*(?:" + QUOTED + ")", expr):
        value = next(g for g in m.groups() if g is not None)
        if not value.startswith("$") and value not in jobs:
            fail(where, f"job {value!r}: no {'Loki stream' if loki else 'scrape job'} by that name")
    for h in hosts:
        if re.search(r"(?<![\w-])" + re.escape(h) + r"(?![\w-])", expr):
            fail(where, f"fleet host {h} named in {expr!r}: use the fleet variable")
    if loki:
        logql.append((where, expr))
        return
    promql.append((where, expr))
    for name in sorted(metric_names(expr)):
        if not known(name):
            if needs is not None:
                needs.setdefault("*", set()).add(name)
            else:
                fail(where, f"unknown metric {name}: no exporter, record or scraped service provides it")
    check_jobs(where, expr)
    check_labels(where, expr)


NODE = re.compile(r"\$\{node(?::\w+)?\}|\$node(?!\w)|\[\[node\]\]")


def vocabulary(label, loki, stream, metric):
    for v in spec.get("label_values", []):
        if v["label"] != label:
            continue
        if loki and "loki" in v and all(stream.get(k) == x for k, x in v["loki"].items()):
            return v["values"], v["source"]
        if not loki and metric and metric.startswith(tuple(v.get("prefixes", []))):
            return v["values"], v["source"]
    return sorted(hosts), "of the fleet"


def check_node_matchers(where, expr, loki):
    """Each host label matched on $node reaches, for every option of the node variable, a value its source writes."""
    selectors = list(re.finditer(r"([A-Za-z_:][\w:]*)?\s*\{([^}]*)\}", expr))
    stream = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', selectors[0].group(2))) if loki and selectors else {}
    found = []
    if loki:
        found = [(None, m) for m in re.finditer(r"\b(" + HOST_LABELS + r')\s*(=~|=)\s*"([^"]*)"', expr)]
    else:
        for sel in selectors:
            found += [(sel.group(1), m) for m in re.finditer(r"\b(" + HOST_LABELS + r')\s*(=~|=)\s*"([^"]*)"',
                                                             sel.group(2))]
    for metric, m in found:
        label, op, value = m.groups()
        if not NODE.search(value):
            continue
        values, source = vocabulary(label, loki, stream, metric)
        for h in sorted(hosts):
            pattern = NODE.sub(lambda _: re.escape(h) if op == "=~" else h, value)
            if not (any(re.fullmatch(pattern, x) for x in values) if op == "=~" else pattern in values):
                fail(where, f"{label}{op}{value!r} matches no {label} value {source} for node option {h!r}")


def check_literal_matchers(where, expr):
    for sel in re.finditer(r"([A-Za-z_:][\w:]*)?\s*\{([^}]*)\}", expr):
        for label, op, value in re.findall(r'(\w+)\s*(=~|=)\s*"([^"$]*)"', sel.group(2)):
            for v in spec.get("label_values", []):
                if v.get("literal") and v["label"] == label and (sel.group(1) or "").startswith(tuple(v["prefixes"])):
                    if not (any(re.fullmatch(value, x) for x in v["values"]) if op == "=~" else value in v["values"]):
                        fail(where, f"{label}{op}{value!r} matches no {label} value {v['source']}")


def check_labels(where, expr):
    """Each matcher on a metric SPEC series_labels lists names a label the exporter's fixture runs wrote on it."""
    for sel in re.finditer(r"([A-Za-z_:][\w:]*)\s*\{([^}]*)\}", substitute(expr)):
        for label in re.findall(r"(\w+)\s*(?:=~|!~|!=|=)", re.sub(QUOTED, '""', sel.group(2))):
            if label not in written.get(sel.group(1), {label}):
                fail(where, f"label {label} is not on {sel.group(1)} in its exporter's fixture runs")


def check_rule(where, expr):
    """An alert or recording rule: its jobs scraped, its metric names provided (hosts may be named: a rule is per host)."""
    for m in re.finditer(r"\bjob\s*=\s*(?:" + QUOTED + ")", expr):
        value = next(g for g in m.groups() if g is not None)
        if value not in spec["scrape_jobs"]:
            fail(where, f"job {value!r}: no scrape job by that name")
    for name in sorted(metric_names(expr)):
        if not known(name):
            if needs is not None:
                needs.setdefault("*", set()).add(name)
            else:
                fail(where, f"unknown metric {name}: no exporter, record or scraped service provides it")
    check_jobs(where, expr)
    check_labels(where, expr)


uids = {}
promql, logql = [], []
for f, d in sorted(spec["dashboards"].items()):
    for key in ("uid", "title", "panels"):
        if key not in d:
            fail(f, f"no {key}")
    if d.get("uid") in uids:
        fail(f, f"duplicate uid {d['uid']} (also {uids[d['uid']]})")
    uids[d.get("uid")] = f
    templating = d.get("templating", {}).get("list", [])
    variables = [v.get("name") for v in templating]
    if len(variables) != len(set(variables)):
        fail(f, f"a variable is declared twice: {variables}")
    for v in templating:
        if v.get("type") != "query":
            continue
        query = v.get("query")
        query = query.get("query", "") if isinstance(query, dict) else query or ""
        ds = v.get("datasource") or {}
        loki = (ds.get("uid") if isinstance(ds, dict) else ds) == "loki"
        m = re.fullmatch(r"\s*label_values\((.*),\s*\w+\s*\)\s*", query, re.S)
        if m:
            check_expr(f"{f} variable {v['name']}", m.group(1), variables, loki)
        elif not re.fullmatch(r"\s*label_values\(\s*\w+\s*\)\s*", query):
            fail(f"{f} variable {v['name']}", f"query {query!r} is not label_values(selector, label)")
    ids = []
    for p in walk(d.get("panels", [])):
        where = f"{f} panel {p.get('id')} {p.get('title')!r}"
        ids.append(p.get("id"))
        g = p.get("gridPos", {})
        if p.get("type") is None or not all(isinstance(g.get(k), int) for k in ("h", "w", "x", "y")):
            fail(where, "no type or gridPos h/w/x/y")
        # Grafana names a target without one
        refs = [t["refId"] for t in p.get("targets", []) if "refId" in t]
        if len(refs) != len(set(refs)):
            fail(where, f"refIds repeat: {refs}")
        for t in p.get("targets", []):
            if t.get("expr") is None:
                continue
            ds = t.get("datasource") or p.get("datasource") or {}
            check_expr(where, t["expr"], variables, (ds.get("uid") if isinstance(ds, dict) else ds) == "loki")
    if len(ids) != len(set(ids)) or None in ids:
        fail(f, "panel ids missing or repeated")


def factory_states(doc):
    """Per machine of docs/factory-states.md: its states with their limits and owners, and its drawable transitions."""
    machines = {}
    for letter, machine in zip("ABCD", ("work-item", "slot", "delivery", "improvement")):
        m = re.search(rf"^## {letter}\. .*?(?=^## |\Z)", doc, re.M | re.S)
        section = m.group(0) if m else ""
        edges = set(re.findall(r"^\s+(\w+) --> (\w+)", section, re.M))
        limits, owners, column = {}, {}, None
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
            if cells[:1] == ["State"]:
                column = cells.index("Limit") if "Limit" in cells else None
                who = next((i for i, c in enumerate(cells) if c in ("Owner", "Who moves it")), 0)
            elif cells and column is not None and len(cells) > column and not set(cells[0]) <= set("- "):
                d = re.search(r"\b(\d+) (min|h|days?)\b", cells[column])
                limits[cells[0].split()[0]] = f"{d.group(1)} {d.group(2)}" if d else "none"
                owners[cells[0].split()[0]] = cells[who].lower()
        machines[machine] = (limits, edges, owners)
    return machines


def check_map(doc, dashboards):
    """The factory map's canvas nodes, connections and limits against docs/factory-states.md."""
    where = "docs/factory-states.md"
    machines = factory_states(doc)
    for machine, (limits, _, _) in machines.items():
        if not limits:
            fail(where, f"no states found for machine {machine}")
    states = {f"{mc}/{s}": lim for mc, (limits, _, _) in machines.items() for s, lim in limits.items()}
    edges = {(f"{mc}/{a}", f"{mc}/{b}") for mc, (_, e, _) in machines.items() for a, b in e}
    owners = {f"{mc}/{s}": o for mc, (_, _, own) in machines.items() for s, o in own.items()}
    maps = [(f, d) for f, d in sorted(dashboards.items()) if d.get("uid") == "factory-map"]
    if not maps:
        fail(where, "no dashboard with uid factory-map")
    for f, d in maps:
        elements = {}
        for p in walk(d.get("panels", [])):
            if p.get("type") == "canvas":
                for e in ((p.get("options") or {}).get("root") or {}).get("elements", []):
                    elements[e.get("name")] = e
        nodes = {n for n in elements if re.fullmatch(r"(work-item|slot|delivery|improvement)/\w+", n or "")}
        for s, lim in sorted(states.items()):
            if s not in nodes:
                fail(f, f"state {s} of {where} has no node on the map")
                continue
            shown = (((elements.get(f"{s} limit") or {}).get("config") or {}).get("text") or {}).get("fixed")
            if shown != lim:
                fail(f, f"{s} shows limit {shown!r}, {where} says {lim!r}")
            acts = (((elements.get(f"{s} next") or {}).get("config") or {}).get("text") or {}).get("fixed") or "nobody"
            if acts.split()[0].lower() not in owners[s]:
                fail(f, f"{s} names {acts.split()[0]!r} as next to act, {where} says {owners[s]!r}")
        for n in sorted(nodes):
            if n not in states:
                fail(f, f"node {n} is not a state of {where}")
            for c in elements[n].get("connections") or []:
                target = c.get("targetName")
                if (n, target) not in edges:
                    fail(f, f"edge {n} -> {target} is not a transition of {where}")
                if target not in nodes:
                    fail(f, f"edge {n} -> {target}: {target} is no node on the map")


if "factory_states" in spec:
    check_map(spec["factory_states"], spec["dashboards"])

rules = 0
if spec.get("alert_rules"):
    import yaml
for f in spec.get("alert_rules", []):
    for group in yaml.safe_load(open(f))["groups"]:
        for r in group["rules"]:
            rules += 1
            where = f"rules {pathlib.Path(f).stem} {r.get('alert') or r.get('record')}"
            check_rule(where, r["expr"])
            # the first diagnostic query (docs/alert-runbooks.md), its {{ $labels.* }} as Prometheus fills them in
            query = (r.get("annotations") or {}).get("query")
            if query:
                query = re.sub(r"\{\{[^}]*\}\}", "x", query)
                check_rule(where + " query", query)
                promql.append((where + " query", query))

if needs is not None:
    for job, names in sorted(needs.items()):
        for name in sorted(names):
            print(job, name)
    sys.exit(0)

with tempfile.NamedTemporaryFile("w", suffix=".json") as recorded:
    json.dump({"groups": [{"name": "dashboards", "rules": [
        {"record": f"dashboard:expr:{i}", "expr": substitute(e)} for i, (_, e) in enumerate(promql)]}]}, recorded)
    recorded.flush()
    r = subprocess.run([promtool, "check", "rules", recorded.name], capture_output=True, text=True)
    if r.returncode != 0:
        for line in (r.stdout + r.stderr).splitlines():
            n = re.search(r"dashboard:expr:(\d+)", line)
            fail(promql[int(n.group(1))][0] if n else "promtool", f"promtool: {line.strip()}")
        if not any("promtool" in x for x in failed):
            fail("promtool", (r.stdout + r.stderr).strip())

# --stdin parses the query before it refuses a metric query; only a parse error is a failure
for where, expr in logql:
    r = subprocess.run([logcli, "query", "--stdin", "--quiet", substitute(expr)], input="", capture_output=True,
                       text=True)
    if "parse error" in r.stdout + r.stderr:
        fail(where, f"LogQL: {(r.stdout + r.stderr).strip()}")

for line in failed:
    print("FAIL: " + line)
print(f"{len(spec['dashboards'])} dashboards, {len(promql)} PromQL and {len(logql)} LogQL expressions, {rules} rules, "
      f"{len(failed)} failures")
sys.exit(1 if failed else 0)
