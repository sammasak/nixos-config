from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any, NamedTuple

COLUMNS = ("machine", "state", "event", "guard", "next", "owner", "bound")
STATE_COLUMNS = ("machine", "state", "owner", "limit")
KEYS = {"columns", "state_columns", "states", "stages", "sizes", "aliases", "rows"}
MACHINES = {"work-item": "A", "slot": "B", "delivery": "C", "improvement": "D", "pane": "F"}
OWNERS = {"picker", "slot", "pane", "coordinator", "timer", "nobody"}
EDGE = "[*]"
AUTHOR = "sammasak"
NAME = re.compile(r"[a-z][a-z0-9_]*")
BOUND = re.compile(r"[1-9][0-9]*[mx]")
SIZE = re.compile(r"size:[a-z]+")
CLAIM = re.compile(r"Slot: ([a-z0-9][a-z0-9-]*)-([a-z][a-z0-9]*)\nJob: (triage|implement|review|fix)")
LISTS = ("states", "stages", "sizes", "aliases", "rows")
EVENTS = ("| State | Event | Guard | Next | Owner | Bound |", "| --- | --- | --- | --- | --- | --- |")
STAGED = ("**Stages.** From `stages` in pkgs/factory-machine/table.json (docs/adr/0104-staged-review.md). An "
          "item's stage is its one `stage:N` label; no label, two, or a PR's lower than its closing issue's reads "
          "as 4. A grade's stage is its `Stage: N` line, 4 without one. `nine_or_more` holds for a grade of 9 or more "
          "on the head whose `Stage:` is at least the item's stage; a grade below the item's stage is no verdict.\n\n"
          "| Stage | Name | The review's question |\n| --- | --- | --- |\n")


class Bad(ValueError):
    pass


class Row(NamedTuple):
    machine: str
    state: str
    event: str
    guard: str
    next: str
    owner: str
    bound: str | None


class State(NamedTuple):
    machine: str
    name: str
    owner: str
    limit: int | None


class Effect(NamedTuple):
    kind: str
    machine: str
    state: str
    event: str
    next: str


class Stage(NamedTuple):
    number: int
    name: str
    question: str


class Table(NamedTuple):
    states: tuple[State, ...]
    rows: tuple[Row, ...]
    sizes: tuple[tuple[str, str, str, int], ...]
    aliases: tuple[tuple[str, str, str], ...]
    stages: tuple[Stage, ...]


def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise Bad(f"repeated key in {keys}")
    return dict(pairs)


def cells(value: Any, n: int, what: str) -> list[Any]:
    if not isinstance(value, list) or len(value) != n:
        raise Bad(f"{what} {value!r} is not {n} cells")
    return value


def text(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise Bad(f"{what} {value!r} is not a string")
    return value


def minutes(value: Any, what: str, empty: bool = True) -> int | None:
    if value is None and empty:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Bad(f"{what} {value!r} is not a positive number of minutes")
    return value


def load(source: str) -> Table:
    try:
        data = json.loads(source, object_pairs_hook=unique)
    except json.JSONDecodeError as e:
        raise Bad(f"not JSON: {e}") from e
    if not isinstance(data, dict) or set(data) != KEYS:
        raise Bad(f"keys are not {sorted(KEYS)}")
    if data["columns"] != list(COLUMNS) or data["state_columns"] != list(STATE_COLUMNS):
        raise Bad(f"wrong columns: {data['columns']!r} {data['state_columns']!r}")
    if not all(isinstance(data[k], list) for k in LISTS):
        raise Bad(f"{', '.join(LISTS)} are not all lists")
    states: list[State] = []
    for cell in data["states"]:
        m, name, owner, limit = cells(cell, 4, "state")
        state = State(text(m, "machine"), text(name, "state"), text(owner, "owner"), minutes(limit, f"limit of {name}"))
        if state.machine not in MACHINES or not NAME.fullmatch(state.name) or state.owner not in OWNERS:
            raise Bad(f"bad state {cell!r}")
        if any((s.machine, s.name) == (state.machine, state.name) for s in states):
            raise Bad(f"duplicate state {cell!r}")
        states.append(state)
    names = {m: {s.name for s in states if s.machine == m} for m in MACHINES}
    rows: list[Row] = []
    for cell in data["rows"]:
        r = Row._make([*(text(c, "cell") for c in cells(cell, 7, "row")[:6]), cell[6]])
        if r.machine not in MACHINES:
            raise Bad(f"unknown machine in {cell!r}")
        if not {r.state, r.next} <= names[r.machine] | {EDGE}:
            raise Bad(f"state or next of {cell!r} is no state of {r.machine}")
        if r.state == r.next == EDGE:
            raise Bad(f"row {cell!r} goes from {EDGE} to {EDGE}")
        if not NAME.fullmatch(r.event) or not (r.guard == "" or NAME.fullmatch(r.guard)):
            raise Bad(f"bad event or guard in {cell!r}")
        if r.owner not in OWNERS:
            raise Bad(f"unknown owner in {cell!r}")
        if r.bound is not None and not (isinstance(r.bound, str) and BOUND.fullmatch(r.bound)):
            raise Bad(f"bad bound in {cell!r}")
        if any(x[:4] == r[:4] for x in rows):
            raise Bad(f"duplicate row {cell!r}")
        if rows and rows[-1][:3] != r[:3] and any(x[:3] == r[:3] for x in rows):
            raise Bad(f"rows of {r[:3]} are not contiguous")
        if rows and rows[-1][:3] == r[:3] and rows[-1].guard == "":
            raise Bad(f"a row follows the unguarded row of {r[:3]}")
        rows.append(r)
    for m, own in names.items():
        for s in sorted(own):
            if not any(r.machine == m and r.state == s and r.next != s for r in rows):
                raise Bad(f"{m} state {s} has no row out")
        seen, todo = {EDGE}, [EDGE]
        while todo:
            at = todo.pop()
            for r in rows:
                if r.machine == m and r.state == at and r.next not in seen:
                    seen.add(r.next)
                    todo.append(r.next)
        if own - seen:
            raise Bad(f"{m} states {sorted(own - seen)} are unreachable from {EDGE}")
    sizes: list[tuple[str, str, str, int]] = []
    for cell in data["sizes"]:
        (m, s, label), limit = [text(c, "size cell") for c in cells(cell, 4, "size")[:3]], cell[3]
        if s not in names.get(m, set()) or not SIZE.fullmatch(label):
            raise Bad(f"size {cell!r} names no state, or no size label")
        if any(x[:3] == (m, s, label) for x in sizes):
            raise Bad(f"duplicate size {cell!r}")
        sizes.append((m, s, label, minutes(limit, f"size {label}", empty=False) or 0))
    aliases: list[tuple[str, str, str]] = []
    for cell in data["aliases"]:
        m, alias, s = [text(c, "alias cell") for c in cells(cell, 3, "alias")]
        if s not in names.get(m, set()) or not NAME.fullmatch(alias) or alias in names[m]:
            raise Bad(f"alias {cell!r} is no name, names no state, or is one")
        if any(x[:2] == (m, alias) for x in aliases):
            raise Bad(f"duplicate alias {cell!r}")
        aliases.append((m, alias, s))
    stages = tuple(Stage(n, text(name, "stage name"), text(q, "stage question"))
                   for n, name, q in (cells(c, 3, "stage") for c in data["stages"]))
    if [s.number for s in stages] != [1, 2, 3, 4] or not all(type(s.number) is int and NAME.fullmatch(s.name)
                                                               for s in stages):
        raise Bad(f"stages {data['stages']!r} are not 1 to 4 in order, each with a name")
    return Table(tuple(states), tuple(rows), tuple(sizes), tuple(aliases), stages)


TABLE = load((Path(__file__).resolve().parent / "table.json").read_text())


def step(machine: str, state: str, event: str, holds: Collection[str] = (),
         table: Table = TABLE) -> tuple[str, tuple[Effect, ...]]:
    held = (holds,) if isinstance(holds, str) else holds if isinstance(holds, Collection) else ()
    for r in table.rows:
        if (r.machine, r.state, r.event) == (machine, state, event) and (
                r.guard == "" or any(r.guard == h for h in held)):
            return r.next, (Effect("transition", machine, state, event, r.next),)
    return state, (Effect("unmatched", machine, state, event, state),)


VALUE = r'"(?:[^"\\\n]|\\.)*"'
SERIES = re.compile(rf"(factory_transition_total\{{by={VALUE},event={VALUE},from={VALUE},machine={VALUE},to={VALUE}\}}"
                    rf"|factory_unmatched_total\{{by={VALUE},kind={VALUE},machine={VALUE}\}}) ([0-9]{{1,19}})")
HEADERS = {"factory_transition_total": "Factory transitions by machine, from and to state, event and deciding program",
           "factory_unmatched_total": "Factory events that fit no transition row and input a program dropped, "
                                      "by machine and program"}


def series(name: str, labels: dict[str, str]) -> str:
    quoted = (f'{k}="' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
              for k, v in sorted(labels.items()))
    return f"{name}{{{','.join(quoted)}}}"


def instance(unit: str, item: str) -> str:
    if not unit.endswith("@.service"):
        return unit
    escaped = "".join(c if c.isascii() and (c.isalnum() or c in ":_" or (c == "." and i)) else "-" if c == "/"
                      else "".join(f"\\x{b:02x}" for b in c.encode()) for i, c in enumerate(item))
    return unit.removesuffix(".service") + escaped + ".service"


def fire(machine: str, state: str, event: str, holds: Collection[str] = (), *, item: str, slot: str = "",
         by: str, prom: Path | None = None, table: Table = TABLE, hooks: Collection[Mapping[str, str]] = ()) -> str:
    nxt, (effect,) = step(machine, state, event, holds, table)
    at = f" slot={slot}" if slot else ""
    print(f"factory-transition machine={machine} from={state} to={nxt} event={event} item={item}{at} by={by} "
          f"result={effect.kind}", file=sys.stderr)
    for hook in hooks if effect.kind == "transition" else ():
        if (hook.get("machine"), hook.get("from"), hook.get("to")) != (machine, state, nxt):
            continue
        unit = instance(hook.get("unit", ""), item)
        try:
            done = subprocess.run(["systemctl", "--user", "start", "--no-block", unit], capture_output=True, text=True,
                                  timeout=10, check=False)
            why = f"exit {done.returncode}: {done.stderr.strip()[-200:]}" if done.returncode else ""
        except (OSError, subprocess.SubprocessError) as e:
            why = repr(e)
        if why:
            print(f"factory-hook: {unit} for {item}: {why}, not started", file=sys.stderr)
    if prom is not None:
        key = series("factory_transition_total", {"by": by, "event": event, "from": state, "machine": machine,
                                                  "to": nxt}) if effect.kind == "transition" else series(
            "factory_unmatched_total", {"by": by, "kind": event, "machine": machine})
        count(prom, by, [], [key], table)
    return nxt


def unmatched(machine: str, kinds: dict[str, int], *, by: str, prom: Path | None, table: Table = TABLE) -> None:
    if prom is not None:
        keys = {k: series("factory_unmatched_total", {"by": by, "kind": k, "machine": machine}) for k in kinds}
        count(prom, by, list(keys.values()), [keys[k] for k, n in kinds.items() for _ in range(n)], table)


def count(prom: Path, by: str, seed: list[str], hits: list[str], table: Table = TABLE) -> None:
    try:
        try:
            old = prom.read_bytes().decode(errors="replace")
        except FileNotFoundError:
            old = ""
        counts = {m.group(1): int(m.group(2)) for line in old.splitlines() if (m := SERIES.fullmatch(line))}
        for r in table.rows:
            if r.owner == by:
                counts.setdefault(series("factory_transition_total", {
                    "by": by, "event": r.event, "from": r.state, "machine": r.machine, "to": r.next}), 0)
        for key in seed:
            counts.setdefault(key, 0)
        for key in hits:
            counts[key] = counts.get(key, 0) + 1
        out = "".join(f"# HELP {name} {text}\n# TYPE {name} counter\n" + "".join(
            f"{k} {v}\n" for k, v in sorted(counts.items()) if k.startswith(name + "{"))
            for name, text in HEADERS.items())
        tmp = prom.with_name(prom.name + ".tmp")
        tmp.write_text(out)
        os.replace(tmp, prom)
    except (OSError, ValueError) as e:
        print(f"factory-transition: {prom}: {e}, not counted", file=sys.stderr)


def render(doc: str, table: Table = TABLE) -> str:
    for machine, letter in MACHINES.items():
        found = re.search(rf"^## {letter}\. .*?(?=^## |\Z)", doc, re.M | re.S)
        if not found:
            raise Bad(f"no section {letter}.")
        rows = [r for r in table.rows if r.machine == machine]
        chart = "".join(f"  {r.state} --> {r.next}: {r.event}{f' if {r.guard}' if r.guard else ''}\n" for r in rows)
        events = "".join(f"| {r.state} | {r.event} | {r.guard} | {r.next} | {r.owner} | {r.bound or ''} |\n"
                         for r in rows)
        section = found.group(0)
        blocks = [(r"^```mermaid\n.*?^```$", re.M | re.S, f"```mermaid\nstateDiagram-v2\n{chart}```"),
                  (r"^\| State \| Event \|.*\n\|.*\n(?:\|.*\n)*", re.M, "\n".join(EVENTS) + "\n" + events)]
        if machine == "work-item":
            blocks.append((r"^\*\*Stages\.\*\* (?s:.*?)^\| Stage \| Name \|.*\n\|.*\n(?:\|.*\n)*", re.M,
                           STAGED + "".join(f"| {s.number} | {s.name} | {s.question} |\n" for s in table.stages)))
        for pattern, flags, block in blocks:
            at = re.search(pattern, section, flags)
            if not at:
                raise Bad(f"section {letter}. has no block {pattern}")
            section = section[:at.start()] + block + section[at.end():]
        doc = doc[:found.start()] + section + doc[found.end():]
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the factory transition table into its doc")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("doc", type=Path)
    args = parser.parse_args(argv)
    doc = args.doc.read_text()
    try:
        new = render(doc)
    except Bad as e:
        print(f"factory_machine: {e}", file=sys.stderr)
        return 1
    if new != doc and args.write:
        args.doc.write_text(new)
    elif new != doc:
        sys.stdout.writelines(difflib.unified_diff(doc.splitlines(True), new.splitlines(True), str(args.doc),
                                                   f"{args.doc} rendered"))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
