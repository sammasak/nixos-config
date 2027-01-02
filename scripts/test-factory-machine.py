"""pkgs/factory-machine against its table, docs/factory-states.md, the exporter's state names and limits, and the
picker's job literals, loop bounds and edge literals; each real-file assertion with a mutant that must fail.
Run: python3 scripts/test-factory-machine.py"""

import ast
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import re
import sys
import tempfile
import types
from pathlib import Path

from gate_probe import check, finish

ROOT = Path(__file__).resolve().parent.parent


def source(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


fm = source("factory_machine", ROOT / "pkgs/factory-machine/factory_machine.py")
TEXT = (ROOT / "pkgs/factory-machine/table.json").read_text()
DOC = (ROOT / "docs/factory-states.md").read_text()
X_PATH, P_PATH = ROOT / "pkgs/factory-outcomes/factory_outcomes.py", ROOT / "pkgs/factory-pick/factory_pick.py"
X_SRC, P_SRC = X_PATH.read_text(), P_PATH.read_text()
X, P = source("factory_outcomes", X_PATH), source("factory_pick", P_PATH)
T = fm.TABLE


def kinds_of(pattern):
    m = re.search(r"Job: \(([a-z|]+)\)", pattern)
    return tuple(m.group(1).split("|")) if m else ()


KINDS = kinds_of(P.CLAIM.pattern)


def states(table, machine):
    return [s.name for s in table.states if s.machine == machine]


def events(table, machine=None):
    return {r.event for r in table.rows if machine in (None, r.machine)}


def mutant(text, old, new):
    assert text.count(old) == 1, f"mutant anchor {old!r} is not unique"
    return text.replace(old, new)


def step_problems(table):
    bad = []
    for r in table.rows:
        got = fm.step(r.machine, r.state, r.event, {r.guard} - {""}, table)
        if got != (r.next, (fm.Effect("transition", r.machine, r.state, r.event, r.next),)):
            bad.append(f"{r}: step gives {got}")
    return bad


UNMATCHED = [("work-item", "completed", "grade", ()), ("work-item", "limbo", "close", ()),
             ("robot", "ready", "close", ()), ("work-item", "review", "merge", ())]


def unmatched_problems(table):
    bad = []
    for m, s, e, holds in UNMATCHED:
        try:
            got = fm.step(m, s, e, holds, table)
        except Exception as x:
            bad.append(f"step({m}, {s}, {e}) raised {x!r}")
            continue
        if got != (s, (fm.Effect("unmatched", m, s, e, s),)):
            bad.append(f"step({m}, {s}, {e}) gives {got}, not unmatched")
    return bad


def property_problems(table):
    bad = []
    for m in fm.MACHINES:
        guards = {r.guard for r in table.rows if r.machine == m} - {""}
        for s in states(table, m):
            for e in sorted(events(table, m)):
                for holds in ((), guards):
                    nxt, (effect,) = fm.step(m, s, e, holds, table)
                    ok = {r.next for r in table.rows if r[:3] == (m, s, e)}
                    if not (effect.kind == "unmatched" and nxt == s or effect.kind == "transition" and nxt in ok):
                        bad.append(f"{m} {s} {e} {sorted(holds)}: {nxt} {effect}")
            if not any(r.machine == m and r.state == s and r.next != s for r in table.rows):
                bad.append(f"{m} {s} has no exit")
        seen, todo = {fm.EDGE}, [fm.EDGE]
        while todo:
            at = todo.pop()
            for r in table.rows:
                if r.machine == m and r.state == at and r.next not in seen:
                    seen.add(r.next)
                    todo.append(r.next)
        bad += [f"{m} {s} is unreachable" for s in states(table, m) if s not in seen]
    return bad


def cycles(table, machine):
    adj = {}
    for r in table.rows:
        if r.machine == machine and fm.EDGE not in (r.state, r.next):
            adj.setdefault(r.state, set()).add(r.next)
    found = []

    def walk(start, at, path):
        for n in sorted(adj.get(at, ())):
            if n == start:
                found.append(path)
            elif n > start and n not in path:
                walk(start, n, [*path, n])
    for s in sorted(adj):
        walk(s, s, [s])
    return found


def cycle_problems(table):
    bad = []
    for m in fm.MACHINES:
        for c in cycles(table, m):
            hops = set(zip(c, [*c[1:], c[0]]))
            if not any(r.bound for r in table.rows if r.machine == m and (r.state, r.next) in hops):
                bad.append(f"{m}: {' -> '.join([*c, c[0]])}")
    return bad


def load_error(data=None, text=None):
    try:
        fm.load(text if text is not None else json.dumps(data))
    except fm.Bad as e:
        return str(e)
    except Exception as e:
        return e
    return None


def where(data, *cells):
    return next(i for i, r in enumerate(data["rows"]) if r[:len(cells)] == list(cells))


def load_mutants():
    base = json.loads(TEXT)
    out = []

    def add(name, expect, edit=None, text=None):
        data = copy.deepcopy(base)
        if edit:
            edit(data)
        out.append((name, expect, data, text))

    add("bad next", "no state of", lambda d: d["rows"][0].__setitem__(4, "nowhere"))

    def unguarded_first(d):
        i = where(d, "work-item", "untriaged", "close", "triage_ready")
        d["rows"][i], d["rows"][i + 1] = d["rows"][i + 1], d["rows"][i]
    add("unguarded row first", "follows the unguarded row", unguarded_first)

    def dead_end(d):
        d["states"].append(["work-item", "limbo", "nobody", None])
        d["rows"].insert(where(d, "work-item", "ready", "hold"), ["work-item", "ready", "go", "", "limbo", "picker", None])
    add("dead-end state", "has no row out", dead_end)

    def unreachable(d):
        d["states"].append(["work-item", "limbo", "nobody", None])
        d["rows"].append(["work-item", "limbo", "go", "", "ready", "picker", None])
    add("unreachable state", "unreachable", unreachable)
    add("repeated key", "repeated key", text=mutant(TEXT, ' "sizes": [', ' "aliases": [],\n "sizes": ['))
    add("wrong columns", "wrong columns", lambda d: d["columns"].reverse())
    add("guard x > 1", "bad event or guard", lambda d: d["rows"][where(d, "work-item", "untriaged", "close")]
        .__setitem__(3, "x > 1"))
    add("owner bot", "unknown owner", lambda d: d["rows"][0].__setitem__(5, "bot"))
    add("duplicate state", "duplicate state", lambda d: d["states"].append(list(d["states"][0])))
    add("bound soon", "bad bound", lambda d: d["rows"][where(d, "work-item", "running", "timeout")].__setitem__(6, "soon"))
    add("row of 6 cells", "not 7 cells", lambda d: d["rows"][0].pop())
    add("unknown machine", "unknown machine", lambda d: d["rows"][0].__setitem__(0, "robot"))
    add("duplicate row", "duplicate row", lambda d: d["rows"].insert(1, list(d["rows"][0])))
    add("rows not contiguous", "not contiguous", lambda d: d["rows"].append(
        ["work-item", "untriaged", "close", "late", "ready", "picker", None]))
    add("alias of no state", "alias", lambda d: d["aliases"].append(["slot", "idle", "resting"]))
    add("alias equal to a state", "alias", lambda d: d["aliases"].append(["slot", "free", "working"]))
    add("size of no state", "size", lambda d: d["sizes"].append(["work-item", "sleeping", "size:l", 200]))
    add("states 5", "not all lists", lambda d: d.__setitem__("states", 5))
    add("rows null", "not all lists", lambda d: d.__setitem__("rows", None))
    add("size of a list machine", "not a string", lambda d: d["sizes"].append([["work-item"], "running", "size:l", 9]))
    add("alias Bu sy", "no name", lambda d: d["aliases"].append(["slot", "Bu sy", "working"]))
    add("duplicate alias", "duplicate alias", lambda d: d["aliases"].append(["slot", "busy", "working"]))
    add("duplicate size", "duplicate size", lambda d: d["sizes"].append(["work-item", "running", "size:s", 80]))
    add("empty size label", "no size label", lambda d: d["sizes"].append(["work-item", "running", "", 80]))
    add("edge to edge", "goes from", lambda d: d["rows"].insert(2, ["work-item", "[*]", "noop", "", "[*]", "nobody", None]))
    add("no stages", "keys are not", lambda d: d.pop("stages"))
    add("stages null", "not all lists", lambda d: d.__setitem__("stages", None))
    add("three stages", "not 1 to 4", lambda d: d["stages"].pop())
    add("a fifth stage", "not 1 to 4", lambda d: d["stages"].append([5, "polish", "x"]))
    add("stages reversed", "not 1 to 4", lambda d: d["stages"].reverse())
    add("stage 1 as true", "not 1 to 4", lambda d: d["stages"][0].__setitem__(0, True))
    add("stage 2 as 2.0", "not 1 to 4", lambda d: d["stages"][1].__setitem__(0, 2.0))
    add("stage named Work ing", "not 1 to 4", lambda d: d["stages"][0].__setitem__(1, "Work ing"))
    add("stage of 2 cells", "not 3 cells", lambda d: d["stages"][0].pop())
    add("stage question null", "not a string", lambda d: d["stages"][2].__setitem__(2, None))
    return out


def section(doc, letter):
    m = re.search(rf"^## {letter}\. .*?(?=^## |\Z)", doc, re.M | re.S)
    return m.group(0) if m else ""


def state_table(text):
    rows, header = [], None
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else None
        if header is None and cells and cells[0] == "State" and "Limit" in cells:
            header = cells
        elif header is not None and cells is None:
            break
        elif header is not None and not set(cells[0]) <= set("- "):
            rows.append(dict(zip(header, cells)))
    return rows


def doc_problems(table, doc):
    bad = []
    for m, letter in fm.MACHINES.items():
        rows = state_table(section(doc, letter))
        names = [r["State"].split()[0] for r in rows]
        if names != states(table, m):
            bad.append(f"{m}: the doc's states {names} are not the table's {states(table, m)}")
        for r, s in zip(rows, (s for s in table.states if s.machine == m)):
            d = re.search(r"\b(\d+) (min|h|days?)\b", r["Limit"])
            limit = int(d.group(1)) * {"min": 1, "h": 60}.get(d.group(2), 1440) if d else None
            if limit != s.limit:
                bad.append(f"{m} {s.name}: the doc's limit {r['Limit']!r} is {limit} min, the table's {s.limit}")
            if s.owner not in (r.get("Owner") or r.get("Who moves it") or "").lower():
                bad.append(f"{m} {s.name}: owner {s.owner} is not in the doc's {r.get('Owner')!r}")
    return bad


def chart_problems(table, doc):
    bad = []
    for m, letter in fm.MACHINES.items():
        drawn = set(re.findall(r"^\s+(\w+) --> (\w+)", section(doc, letter), re.M))
        want = {(r.state, r.next) for r in table.rows if r.machine == m and fm.EDGE not in (r.state, r.next)}
        if drawn != want:
            bad.append(f"{m}: edges outside the table {sorted(drawn - want)}, table edges not drawn {sorted(want - drawn)}")
    return bad


def glossary_problems(table, doc):
    bad = []
    for m, letter in fm.MACHINES.items():
        para = re.search(r"^\*\*Moves\.\*\* .*?(?=\n\n|\Z)", section(doc, letter), re.M | re.S)
        named = set(re.findall(r"`([a-z][a-z0-9_]*)`:", para.group(0))) if para else set()
        want = {r.event for r in table.rows if r.machine == m} | {r.guard for r in table.rows if r.machine == m} - {""}
        if named != want:
            bad.append(f"{m}: **Moves.** lacks {sorted(want - named)}, names no event or guard {sorted(named - want)}")
    return bad


def exporter_problems(table, x, src):
    tree = ast.parse(src)
    built = {t.id: {i.id for i in ast.walk(n.value) if isinstance(i, ast.Name)} for n in tree.body
             if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    bad = [f"{name} is not built from TABLE" for name in ("LIMITS", "ITEM_STATES") if "TABLE" not in built.get(name, ())]
    for m, names in (("work-item", x.STATES), ("slot", x.SLOT_STATES)):
        known = set(states(table, m)) | {a for mc, a, _ in table.aliases if mc == m}
        bad += [f"{m} name {s} in the exporter is no state or alias" for s in names if s not in known]
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    bad += [f"alias {a} is no string in the exporter" for _, a, _ in table.aliases if a not in consts]
    return bad


def literals(node, kinds):
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else [], True
    if isinstance(node, ast.IfExp):
        a, ok_a = literals(node.body, kinds)
        b, ok_b = literals(node.orelse, kinds)
        return a + b, ok_a and ok_b
    if kinds and isinstance(node, ast.Name) and node.id == "kind":
        return list(kinds), True
    return [], False


def job_problems(src, table, kinds=KINDS):
    bad, known, seen = [], events(table), 0
    tree = ast.parse(src)
    jobs = [f for outer in ast.walk(tree) if isinstance(outer, ast.FunctionDef)
            for f in ast.walk(outer) if f is not outer and isinstance(f, ast.FunctionDef) and f.name == "job"]
    values = [n.value for f in jobs for n in ast.walk(f) if isinstance(n, ast.Return) and n.value is not None]
    values += [v for n in ast.walk(tree) if isinstance(n, ast.Dict)
               for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value == "job"]
    if not jobs:
        bad.append("no nested def job")
    for v in values:
        found, ok = literals(v, kinds)
        seen += len(found)
        if not ok:
            bad.append(f"line {v.lineno}: job {ast.unparse(v)} is not a literal")
        bad += [f"line {v.lineno}: job {e!r} is no event of the table" for e in found if e not in known]
    if not seen:
        bad.append("no job literal found")
    return bad


def constant_problems(table, p):
    bad = []
    for r in table.rows:
        if r.event == "timeout" and r.bound != f"{p.TIMEOUT // 60}m":
            bad.append(f"{r}: bound is not TIMEOUT {p.TIMEOUT // 60} min")
        if r.event == "hold" and r.bound != f"{p.BOUND}x":
            bad.append(f"{r}: bound is not BOUND {p.BOUND}")
        if (r.event, r.guard) in (("park", ""), ("grade", "rounds_spent")) and r.bound != f"{p.ROUNDS}x":
            bad.append(f"{r}: bound is not ROUNDS {p.ROUNDS}")
    bad += [f"no {e} row binds its bound" for e in ("timeout", "hold", "park") if not any(r.event == e for r in table.rows)]
    return bad


CLAIMED = {"triage": "untriaged", "implement": "running", "review": "review", "fix": "fix"}


def timeout_problems(table, p, kinds=KINDS):
    bad = [f"claim kind {k} has no claimed work-item state" for k in kinds if k not in CLAIMED]
    for k in kinds:
        _, (effect,) = fm.step("work-item", CLAIMED.get(k, ""), "timeout", (), table)
        if (effect.kind == "transition") != (k in p.LIMITED):
            bad.append(f"a {k} claim times out in the picker: {k in p.LIMITED}, in the table: {effect.kind}")
    return bad


def edge_problems(src, table, kinds=KINDS):
    bad = []
    lists = [v for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Dict)
             for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value == "edge"]
    lists += [n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "edge"
                      for t in n.targets)]
    for v in lists:
        at = f"line {v.lineno}: edge {ast.unparse(v)}"
        if not isinstance(v, ast.List) or len(v.elts) < 3:
            bad.append(f"{at} is not a list of machine, state, event")
            continue
        m = v.elts[0].value if isinstance(v.elts[0], ast.Constant) and isinstance(v.elts[0].value, str) else None
        (froms, ok_s), (evs, ok_e) = literals(v.elts[1], kinds), literals(v.elts[2], kinds)
        if m is None or not (ok_s and ok_e and froms and evs):
            bad.append(f"{at}: machine, state and event are not literals")
            continue
        rows = {r[:3] for r in table.rows}
        bad += [f"{at}: no row {m} {s} {e}" for s in froms for e in evs if (m, s, e) not in rows]
        guards = {r.guard for r in table.rows if r.machine == m} - {""}
        for extra in v.elts[3:]:
            bad += [f"{at}: {g!r} is no guard of {m}" for n in ast.walk(extra)
                    if isinstance(n, ast.Constant) and isinstance(g := n.value, str) and g not in guards]
    return bad


def run_main(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = fm.main(list(args))
    return rc, out.getvalue()


check(fm.load(TEXT) == T, "the real table loads, and equals the module's TABLE")
check({s.machine for s in T.states} == set(fm.MACHINES), "every machine has states")

PANE = {"working": None, "waiting": None, "done_unposted": 15, "idle": 30, "dialog": None, "typed": 5, "gone": None}


def pane_problems(table):
    got = {s.name: s.limit for s in table.states if s.machine == "pane"}
    bad = [] if got == PANE else [f"pane states and limits {got} are not #2098's {PANE}"]
    for s in sorted(set(PANE) - {"gone"}):
        if fm.step("pane", s, "closed", (), table)[0] != "gone":
            bad.append(f"pane {s} closed does not go to gone")
    for s, e, n in (("working", "finished", "idle"), ("working", "outbox_written", "done_unposted"),
                    ("done_unposted", "posted", "idle"), ("typed", "ran", "working")):
        if fm.step("pane", s, e, (), table)[0] != n:
            bad.append(f"pane {s} {e} does not go to {n}")
    return bad


check(fm.MACHINES.get("pane") == "F", f"the driver pane is machine F {fm.MACHINES}")
check(pane_problems(T) == [], f"the pane machine has #2098's states, limits and moves {pane_problems(T)}")
check(pane_problems(T._replace(states=tuple(s._replace(limit=20) if s[:2] == ("pane", "idle") else s for s in T.states)))
      != [], "mutant: idle at 20 min fails the pane machine")
check(pane_problems(T._replace(rows=tuple(r for r in T.rows if r[:3] != ("pane", "typed", "closed")))) != [],
      "mutant: a typed pane with no closed row fails the pane machine")
check(pane_problems(T._replace(rows=tuple(r for r in T.rows if r[:3] != ("pane", "working", "outbox_written")))) != [],
      "mutant: a working pane with no outbox_written row fails the pane machine")

check(step_problems(T) == [], f"each row's step gives its next with one transition effect {step_problems(T)[:3]}")
check(step_problems(fm.Table(T.states, tuple(reversed(T.rows)), T.sizes, T.aliases, T.stages)) != [],
      "mutant: rows reversed, an unguarded row before its guarded ones, fails the per-row step")

check(unmatched_problems(T) == [], f"unmatched input stays put with one unmatched effect {unmatched_problems(T)}")
check(unmatched_problems(T._replace(rows=(*T.rows, fm.Row("work-item", "completed", "grade", "", "fix", "slot", None))))
      != [], "mutant: a completed grade row fails the unmatched case")
for holds, want in (("xnine_or_more_x", "fix"), ("nine_or_more", "mergeable"), (None, "fix"), ([["x"]], "fix")):
    try:
        got = fm.step("work-item", "review", "grade", holds)[0]
    except Exception as e:
        got = repr(e)
    check(got == want, f"step review grade with holds {holds!r} gives {want}, as one guard name or none: {got}")

check(property_problems(T) == [], f"every state x event of its machine moves by a row or stays put {property_problems(T)[:3]}")
check(property_problems(T._replace(states=(*T.states, fm.State("work-item", "limbo", "nobody", None)))) != [],
      "mutant: a state with no exit and no way in fails the property")

unbounded = cycle_problems(T)
known = {"work-item: ready -> ready", "pane: dialog -> working -> dialog",
         "pane: done_unposted -> idle -> working -> done_unposted", "pane: idle -> working -> idle",
         "pane: typed -> working -> typed", "pane: typed -> working -> waiting -> typed",
         "pane: waiting -> working -> waiting"}
print(f"cycles with no bound: {len(unbounded)}", *unbounded, sep="\n  ")
check(set(unbounded) == known, f"every elementary cycle of each machine has a row with a bound but the known ones {unbounded}")
check({m: len(cycles(T, m)) for m in fm.MACHINES} == {"work-item": 23, "slot": 6, "delivery": 2, "improvement": 1, "pane": 6}
      and ["mergeable"] in cycles(T, "work-item") and ["closing", "free", "working", "exiting"] in cycles(T, "slot"),
      "the cycle walk finds each cycle once, self-loops and the four-hop slot cycle included")
for m, s, e in (("work-item", "fix", "head_pushed"), ("work-item", "mergeable", "prove"),
                ("slot", "free", "host_off"), ("improvement", "held", "released")):
    loose = T._replace(rows=tuple(r._replace(bound=None) if r[:3] == (m, s, e) else r for r in T.rows))
    check(set(cycle_problems(loose)) - known != set(), f"mutant: {m} {s} {e} with no bound leaves a cycle unbounded")

for name, expect, data, text in load_mutants():
    got = load_error(data, text)
    check(isinstance(got, str) and expect in got, f"load mutant {name} raises Bad naming {expect!r}: {got!r}")

check(doc_problems(T, DOC) == [], f"the doc's state tables match the table's states, limits and owners {doc_problems(T, DOC)}")
check(doc_problems(T, mutant(DOC, "| off | The picker cannot", "| limbo | x | picker | x | none | x |\n| off | The picker cannot"))
      != [], "mutant: an extra limbo row in a doc state table fails")
check(doc_problems(T, mutant(DOC, "| `agent:pool-ready` | picker | `Slot: <host>-<slot>` with `Job: implement`; the picker "
                                  "swaps the label to running | 15 min |",
                             "| `agent:pool-ready` | picker | `Slot: <host>-<slot>` with `Job: implement`; the picker "
                             "swaps the label to running | 20 min |")) != [], "mutant: ready at 20 min in the doc fails")

check(fm.render(DOC) == DOC, "the doc's mermaid and event tables are the table rendered")
check(fm.render(fm.render(DOC)) == fm.render(DOC), "render is idempotent")
check(chart_problems(T, DOC) == [], f"each section's drawn edges are its table's edges {chart_problems(T, DOC)}")
teleport = mutant(DOC, "\n**Assigned.**", "\n  ready --> completed: teleport\n\n**Assigned.**")
check(fm.render(teleport) == teleport and chart_problems(T, teleport) != [],
      "mutant: an edge line outside the generated fence renders unchanged and fails the drawn edges")
fence = mutant(DOC, "\n**Assigned.**", "\n```mermaid\nstateDiagram-v2\n  ready --> completed: teleport\n```\n\n**Assigned.**")
check(chart_problems(T, fence) != [], "mutant: a second mermaid fence with an extra edge fails the drawn edges")
check(chart_problems(T._replace(rows=tuple(r for r in T.rows if r.event != "reset")), DOC) != [],
      "mutant: a table with one edge less fails the drawn edges")
check(glossary_problems(T, DOC) == [], f"each section's **Moves.** names each event and guard once {glossary_problems(T, DOC)}")
check(glossary_problems(T, mutant(DOC, "`mode_boot`:", "`mode boot`:")) != [], "mutant: a guard missing from **Moves.** fails")
check(glossary_problems(T._replace(rows=tuple(r for r in T.rows if r.event != "reset")), DOC) != [],
      "mutant: **Moves.** naming an event no row has fails")
dropped = mutant(DOC, "  running --> ready: timeout\n", "")
edited = mutant(DOC, "| hold | drop |  | dropped | coordinator |  |\n", "| hold | drop |  | ready | coordinator |  |\n")
check(fm.render(dropped) != dropped and fm.render(dropped) == DOC, "mutant: a removed mermaid line differs and renders back")
check(fm.render(edited) != edited and fm.render(edited) == DOC, "mutant: an edited event-table row differs and renders back")
check([(s.number, s.name) for s in T.stages] == [(1, "working"), (2, "integration"), (3, "quality"), (4, "maintainability")]
      and all(f"| {s.number} | {s.name} | {s.question} |\n" in section(DOC, "A") for s in T.stages)
      and "`nine_or_more` holds for a grade of 9 or more on the head whose `Stage:` is at least the item's stage" in DOC,
      f"the four stages load in order and the doc's part A prints each with what nine_or_more means ({T.stages})")
restaged = mutant(DOC, "| 2 | integration |", "| 2 | wiring |")
check(fm.render(restaged) != restaged and fm.render(restaged) == DOC, "mutant: an edited stage row differs and renders back")
asked = T._replace(stages=(*T.stages[:3], T.stages[3]._replace(question="Anything else?")))
check("| 4 | maintainability | Anything else? |\n" in fm.render(DOC, asked),
      "mutant: a table with another stage question renders it into the doc")
unstaged = re.sub(r"\*\*Stages\.\*\* .*?\n\n\| Stage \|.*?\n\n", "", DOC, count=1, flags=re.S)
try:
    fm.render(unstaged)
    got = None
except fm.Bad as e:
    got = str(e)
check(unstaged != DOC and got is not None and "section A. has no block" in got,
      f"mutant: a doc with no stages block in part A fails to render ({got})")
try:
    fm.render(re.sub(r"(## B\. .*?)```mermaid", r"\1```text", DOC, count=1, flags=re.S))
    check(False, "a section with no mermaid fence raises Bad")
except fm.Bad:
    check(True, "a section with no mermaid fence raises Bad")
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp, "factory-states.md")
    path.write_text(DOC)
    check(run_main(str(path)) == (0, ""), "main exits 0 on the real doc and prints nothing")
    for name, text in (("removed mermaid line", dropped), ("edited event row", edited)):
        path.write_text(text)
        rc, out = run_main(str(path))
        check(rc == 1 and out.startswith("---") and "\n+" in out, f"main exits 1 with a unified diff on the {name}")
        check(run_main("--write", str(path)) == (0, "") and path.read_text() == DOC, f"main --write repairs the {name}")

check(exporter_problems(T, X, X_SRC) == [], f"the exporter builds LIMITS and ITEM_STATES from TABLE, its state names are table names {exporter_problems(T, X, X_SRC)}")
idle = types.SimpleNamespace(**{**vars(X), "SLOT_STATES": ("idle", "free", "stuck")})
check(exporter_problems(T, idle, X_SRC) != [], "mutant: SLOT_STATES with idle fails")
check(exporter_problems(T, X, X_SRC + '\nLIMITS = {("ready", ""): 20}\n') != [], "mutant: a literal LIMITS fails")
check(exporter_problems(T, X, X_SRC + '\nITEM_STATES = ("ready", "running")\n') != [],
      "mutant: a literal ITEM_STATES fails")
check(exporter_problems(T, X, X_SRC.replace('"parked"', '"parkd"')) != [], "mutant: no parked string in the exporter fails")

check(job_problems(P_SRC, T) == [], f"every picker job literal is an event of the table {job_problems(P_SRC, T)}")
anchor = '                    return None\n            return "review"'
check(job_problems(mutant(P_SRC, anchor, anchor.replace("review", "frobnicate")), T) != [],
      "mutant: return frobnicate fails")
check(job_problems(mutant(P_SRC, '"job": "prove"', '"job": name()'), T) != [], "mutant: a job from a call fails")

check(constant_problems(T, P) == [], f"TIMEOUT, ROUNDS and BOUND are the table's loop bounds {constant_problems(T, P)}")
for name, value in (("TIMEOUT", 60 * 60), ("ROUNDS", 4), ("BOUND", 2)):
    changed = types.SimpleNamespace(**{**vars(P), name: value})
    check(constant_problems(T, changed) != [], f"mutant: {name} {value} fails")
for event in ("timeout", "hold", "park"):
    check(constant_problems(T._replace(rows=tuple(r for r in T.rows if r.event != event)), P) != [],
          f"mutant: a table with no {event} row fails the loop bounds")

check(len(KINDS) > 1, f"the claim kinds are read from the picker's CLAIM group {KINDS}")
check(timeout_problems(T, P) == [], f"a claim kind times out in the table as LIMITED says {timeout_problems(T, P)}")
check(timeout_problems(T._replace(rows=tuple(r for r in T.rows if r[:3] != ("work-item", "fix", "timeout"))), P) != [],
      "mutant: a table with no fix timeout fails")
review = types.SimpleNamespace(**{**vars(P), "LIMITED": {*P.LIMITED, "review"}})
check(timeout_problems(T, review) != [], "mutant: a picker that times out review claims fails")
deploy = kinds_of(P.CLAIM.pattern.replace("|fix)", "|fix|deploy)"))
check(timeout_problems(T, P, deploy) != [] and edge_problems('{"edge": ["slot", "free", kind]}', T, deploy) != [],
      "mutant: a claim kind deploy fails with no claimed state and no slot free deploy row")

check(edge_problems(P_SRC, T) == [], f"every picker edge literal names a row {edge_problems(P_SRC, T)}")
GOOD = '''
a = {"edge": ["work-item", "review", "grade", "nine_or_more"]}
swap[-1]["edge"] = ["work-item", "running", "timeout" if late else "close", "done_pr"]
b = {"edge": ["slot", "free", kind]}
'''
check(edge_problems(GOOD, T) == [], f"synthetic edges with rows pass {edge_problems(GOOD, T)}")
for bad in ('{"edge": ["work-item", "review", "teleport"]}', '{"edge": ["work-item", "review", event]}',
            '{"edge": ["work-item", "review", "grade", "bogus"]}', '{"edge": [machine, "review", "grade"]}',
            'swap[-1]["edge"] = ["slot", "free", "fly"]', '{"edge": edge_of(it)}',
            '{"edge": ["work-item", "completed" if x else "review", "grade"]}'):
    check(edge_problems(bad, T) != [], f"synthetic edge {bad} fails")


def fired(*args, table=T, **kw):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            got = fm.fire(*args, table=table, **kw)
        except Exception as e:
            got = repr(e)
    return got, err.getvalue()


def counts(path):
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"^(factory_\w+\{.*\}) (\d+)$", path.read_text(), re.M)}


IMPLEMENT = ('factory_transition_total{by="picker",event="implement",from="ready",machine="work-item",to="running"}')
LINE = ("factory-transition machine=work-item from=ready to=running event=implement item=o/r#7 slot=acer-swift-dev1 "
        "by=picker result=transition\n")
with tempfile.TemporaryDirectory() as tmp:
    prom = Path(tmp, "factory-transitions.prom")
    args = ("work-item", "ready", "implement")
    kw = {"item": "o/r#7", "slot": "acer-swift-dev1", "by": "picker"}
    check(fired(*args, prom=None, **kw) == ("running", LINE) and not prom.exists(),
          f"fire without prom prints one line and writes nothing {fired(*args, prom=None, **kw)}")
    check(fired(*args, prom=None, item="o/r#7", by="picker")[1] == LINE.replace(" slot=acer-swift-dev1", ""),
          "fire with no slot leaves slot= out")
    check(fired(*args, prom=prom, **kw) == ("running", LINE), "fire with prom returns the next state and prints the line")
    fired(*args, prom=prom, **kw)
    got = counts(prom)
    picker = {r for r in T.rows if r.owner == "picker"}
    check(got.get(IMPLEMENT) == 2, f"a row fired twice counts 2 ({got.get(IMPLEMENT)})")
    check(len(got) == len({(r.machine, r.state, r.event, r.next) for r in picker}) and set(got.values()) == {0, 2},
          f"every picker row is seeded at 0 and nothing else is written ({len(got)} series)")
    text = prom.read_text()
    check("# TYPE factory_transition_total counter\n" in text and "# TYPE factory_unmatched_total counter\n" in text
          and "# HELP factory_transition_total " in text, "the file carries HELP and TYPE counter headers")
    check(not Path(tmp, "factory-transitions.prom.tmp").exists(), "the tmp file is renamed away")
    other = fm.Table(T.states, tuple(r for r in T.rows if r[:3] != args), T.sizes, T.aliases, T.stages)
    check(fired(*args, prom=prom, table=other, **kw)[0] == "ready" and counts(prom).get(IMPLEMENT) == 2,
          "mutant: a table without the row leaves the count at 2 and stays in ready")
    got, err = fired("work-item", "review", "teleport", prom=prom, item="o/r#8", by="picker")
    unmatched = 'factory_unmatched_total{by="picker",kind="teleport",machine="work-item"}'
    check(got == "review" and "from=review to=review event=teleport" in err and err.endswith("result=unmatched\n")
          and counts(prom).get(unmatched) == 1, f"an edge with no row counts factory_unmatched_total ({err!r})")
    check(sum(v for k, v in counts(prom).items() if k.startswith("factory_transition_total")) == 2,
          "an unmatched edge adds to no transition series")
    prom.write_text(prom.read_text() + "garbage line\nfactory_transition_total{to=\"x\"} 9\n"
                    + IMPLEMENT.replace("implement", "launch") + " x\n")
    fired(*args, prom=prom, **kw)
    got = counts(prom)
    check(got.get(IMPLEMENT) == 3 and got.get(unmatched) == 1 and 'factory_transition_total{to="x"}' not in got
          and "garbage" not in prom.read_text(), f"garbage lines are dropped and known counts kept ({got.get(IMPLEMENT)})")
    got, err = fired(*args, prom=Path(tmp), **kw)
    check(got == "running" and err.startswith(LINE) and err.endswith(", not counted\n")
          and f"factory-transition: {tmp}: " in err, f"a prom that is a directory does not raise ({got}, {err!r})")
    got, err = fired("robot", "x", "y", ["z"], prom=prom, item="o/r#9", by="picker")
    check(got == "x" and counts(prom).get('factory_unmatched_total{by="picker",kind="y",machine="robot"}') == 1,
          f"an unknown machine is unmatched, never raised ({got}, {err!r})")
    for what, junk in [("a byte that is not UTF-8", b"\xff\xfe junk\n"),
                       ("a value of 5000 digits", f"{unmatched} {'9' * 5000}\n".encode())]:
        prom.write_bytes(junk + f"{IMPLEMENT} 3\n".encode())
        errs = [fired(*args, prom=prom, **kw)[1] for _ in (1, 2)]
        got = {m.group(1): int(m.group(2)) for m in re.finditer(
            r"^(factory_\w+\{.*\}) (\d+)$", prom.read_bytes().decode(errors="replace"), re.M) if len(m.group(2)) < 20}
        check(got.get(IMPLEMENT) == 5 and unmatched not in got and not any("not counted" in e for e in errs)
              and junk not in prom.read_bytes(), f"{what} is dropped and counting goes on ({got.get(IMPLEMENT)}, {errs})")
    before = prom.stat().st_ino
    fired(*args, prom=prom, **kw)
    check(prom.stat().st_ino != before and counts(prom).get(IMPLEMENT) == 6,
          f"a fire replaces the file with a new one, never rewrites it in place ({before}, {prom.stat().st_ino})")

MERGED = {"machine": "work-item", "from": "mergeable", "to": "merged_not_live", "unit": "factory-hook-merged@.service"}
STARTED = ["systemctl", "--user", "start", "--no-block", "factory-hook-merged@sammasak-nixos\\x2dconfig\\x232140.service"]


def hooked(*args, result=None, **kw):
    calls = []

    def run(argv, **opts):
        calls.append(argv)
        if not 0 < opts.get("timeout", 0) <= 30:
            raise AssertionError(f"systemctl started without a bounded timeout {opts}")
        if isinstance(result, Exception):
            raise result
        return types.SimpleNamespace(returncode=result or 0, stderr="unit factory-hook-merged@x.service not found\n")

    real, fm.subprocess.run = fm.subprocess.run, run
    try:
        return (*fired(*args, **kw), calls)
    finally:
        fm.subprocess.run = real


merge = ("work-item", "mergeable", "merge", ["deploy_repo"])
on = {"item": "sammasak/nixos-config#2140", "by": "picker"}
got, err, calls = hooked(*merge, hooks=[MERGED], **on)
check(got == "merged_not_live" and calls == [STARTED] and "factory-hook" not in err,
      f"a transition a hook names starts its unit once, the item as its instance ({calls}, {err!r})")
got, err, calls = hooked("work-item", "mergeable", "merge", hooks=[MERGED], **on)
check(got == "completed" and calls == [], f"a transition to another next state starts nothing ({got}, {calls})")
for what, other in [("machine", "delivery"), ("from", "review")]:
    got, err, calls = hooked(*merge, hooks=[{**MERGED, what: other}], **on)
    check(calls == [], f"a hook on another {what} starts nothing ({calls})")
got, err, calls = hooked("work-item", "mergeable", "teleport", hooks=[{**MERGED, "to": "mergeable"}], **on)
check(got == "mergeable" and calls == [], f"an unmatched event starts no hook, even on its own state ({calls})")
got, err, calls = hooked(*merge, hooks=[{**MERGED, "unit": "plain.service"}], **on)
check(calls == [STARTED[:-1] + ["plain.service"]], f"a plain unit starts as named ({calls})")
got, err, calls = hooked(*merge, hooks=[MERGED, MERGED], **on)
check(calls == [STARTED, STARTED], f"each matching entry starts its unit ({calls})")
for what, result in [("a failing start", 5), ("a missing systemctl", FileNotFoundError("systemctl")),
                     ("a hung start", fm.subprocess.TimeoutExpired("systemctl", 10))]:
    got, err, calls = hooked(*merge, hooks=[MERGED], result=result, **on)
    lines = [line for line in err.splitlines() if line.startswith("factory-hook:")]
    check(got == "merged_not_live" and calls == [STARTED] and len(lines) == 1
          and lines[0].endswith(", not started") and "sammasak/nixos-config#2140" in lines[0],
          f"{what} prints one stderr line and never raises ({got}, {err!r})")
got, err, calls = hooked(*merge, **on)
check(calls == [], f"fire with no hooks starts nothing ({calls})")
check(fm.instance("x@.service", ".a/b-c#1") == "x@\\x2ea-b\\x2dc\\x231.service"
      and fm.instance("x@.service", "a.b") == "x@a.b.service",
      "a leading dot is escaped and a later one kept, as systemd-escape does")

finish()
