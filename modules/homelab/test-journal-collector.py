"""The host's rendered journal fragment of Alloy (modules/homelab/journal-collector.nix): it reads journald and no other
source, references no secret, its drop stages never ship Authentik's, user units' or login sessions' lines or a line
naming ak's command, and they are wired in: the source forwards through them, they forward to the writer, the unit
label is set from __journal__systemd_unit first and every relabel rule targets unit with plain literals only, the source's labels are job =
"host-journal" and host alone, and the private-unit and ak drops are the process's first two stages, so no stage
before them can set, drop or rewrite a label they read. Comments are stripped before any of it is read. On the real fragment each of the review's
planted breaks must be caught under its own label; a seeded host's facts (flake-modules/seeded-checks.nix) must show
exactly the breaks planted. The facts come from the module as a JSON file."""

import json
import os
import re
import sys
import tempfile
from typing import Any

OWNER = "modules/homelab/test-journal-collector.py"
KINDS = {"loki.relabel", "loki.process", "loki.source.journal", "loki.write"}
SECRET = re.compile(r"sys\.env|local\.file|remote\.|basic_auth|bearer|password|/run/secrets", re.I)
PRIVATE = {"authentik.service": True, "authentik-worker.service": True, "user@1000.service": True,
           "user@0.service": True, "session": True, "authentik-migrate.service": False, "sshd.service": False,
           "user-runtime-dir@1000.service": False, "transient": False}
AK = {"lukas : USER=root ; COMMAND=/run/current-system/sw/bin/ak shell -c print(1)": True,
      "Started run-u9.service - /nix/store/y-authentik/bin/ak worker.": True,
      "(command continued) the tail of a long ak -c snippet": True,
      "Started lint.service - tweak shellcheck over the scripts.": False}
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def components(conf: str) -> dict[tuple[str, str], str]:
    """{(kind, label): body} for each top-level component of a normalised config."""
    heads = list(re.finditer(r'(?:^| )([a-z_]+(?:\.[a-z_]+)+) "([^"]*)" \{', conf))
    return {(m[1], m[2]): conf[m.end():(heads[i + 1].start() if i + 1 < len(heads) else len(conf))]
            for i, m in enumerate(heads)}


RAW = {"authentik.service": True, "authentik-worker.service": True, "user@1000.service": True, "user@0.service": True,
       "session-12.scope": True, "authentik-migrate.service": False, "sshd.service": False,
       "user-runtime-dir@1000.service": False, "run-u7.scope": False, "systemd-coredump@0-1-0.service": False}
FIELD = r'{} = "((?:[^"\\]|\\.)*)"'
COMMENT = re.compile(r'("(?:[^"\\]|\\.)*")|//[^\n]*|/\*.*?\*/', re.S)


def relabelled(relabel: str, unit: str) -> str:
    """The unit label one journal unit ends with, the relabel rules applied in order as Alloy applies them (action
    replace: the regex fullmatches the joined source labels, then the target gets the expanded replacement)."""
    labels = {"__journal__systemd_unit": unit}
    for rule in re.split(r"\brule ?\{", relabel)[1:]:
        field = {k: json.loads(f'"{m[1]}"') for k in ("target_label", "regex", "replacement", "action")
                 if (m := re.search(FIELD.format(k), rule))}
        sources = re.search(r"source_labels = \[([^]]*)\]", rule)
        if field.get("action", "replace") != "replace" or "target_label" not in field:
            return ""
        value = ";".join(labels.get(s, "") for s in re.findall(r'"([^"]*)"', sources[1] if sources else ""))
        if m := re.fullmatch(field.get("regex", "(.*)"), value):
            labels[field["target_label"]] = re.sub(r"\$\{?(\d+)\}?", lambda g: m.group(int(g[1])) or "",
                                                   field.get("replacement", "$1"))
    return labels.get("unit", "")


def plain_rules(relabel: str) -> bool:
    """Every relabel rule targets unit by a plain literal and replaces with plain literals only: no ${N} capture
    expansion, escape or raw string can name another label or hide a value from relabelled()."""
    return "`" not in relabel and all(
        re.findall(r"\btarget_label = (\S+)", rule) == ['"unit"']
        and all(re.fullmatch(r'"[A-Za-z0-9_.-]*"', v) for v in re.findall(r"\breplacement = (\S+)", rule))
        for rule in re.split(r"\brule ?\{", relabel)[1:])


def problems(path: str) -> set[str]:
    with open(path) as f:
        raw = f.read()
    code = COMMENT.sub(lambda m: m[1] or " ", raw)
    conf = re.sub(r"\s*=\s*", " = ", re.sub(r"\s+", " ", code))
    found = set()
    comps = components(conf)
    kinds = [k for k, _ in comps]
    if not set(kinds) <= KINDS or kinds.count("loki.source.journal") != 1:
        found.add("source")
    if SECRET.search(raw):
        found.add("secret")
    source = next((b for (k, _), b in comps.items() if k == "loki.source.journal"), "")
    to = re.search(r"forward_to = \[loki\.process\.([a-z_]+)\.receiver\]", source)
    rules = re.search(r"relabel_rules = loki\.relabel\.([a-z_]+)\.rules", source)
    process = comps.get(("loki.process", to[1]), "") if to else ""
    relabel = comps.get(("loki.relabel", rules[1]), "") if rules else ""
    first = re.search(r'\brule ?\{ source_labels = \[([^]]*)\] target_label = "([^"]*)"', relabel)
    if (not process or re.search(r"forward_to = \[loki\.write\.[a-z_]+\.receiver\]", process) is None
            or not first or first.groups() != ('"__journal__systemd_unit"', "unit")):
        found.add("pipeline")
    stages = re.sub(r"^ ?forward_to = \[[^]]*\]", "", process.strip(), count=1)
    drops = re.match(r' ?stage\.match \{ selector = "\{unit = ~\\"([^"\\]+)\\"\}" action = "drop" '
                     r'drop_counter_reason = "[a-z_]+" \} stage\.match \{ selector = "\{job = \\"host-journal\\"\} '
                     r'\|~ \\"([^"\\]+)\\"" action = "drop" ', stages)
    rx = drops[1] if drops else "(?!)"
    labels = re.findall(r"\blabels = \{([^}]*)\}", source)
    pairs = re.findall(r'([A-Za-z_]+) = "([^"]*)"', labels[0]) if len(labels) == 1 else []
    if (len(pairs) != 2 or labels[0].count("=") != 2 or dict(pairs).get("job") != "host-journal"
            or set(dict(pairs)) != {"job", "host"} or not plain_rules(relabel)):
        rx = "(?!)"
    if {u: re.fullmatch(rx, u) is not None for u in PRIVATE} != PRIVATE:
        found.add("private")
    if {u: re.fullmatch(rx, relabelled(relabel, u)) is not None for u in RAW} != RAW:
        found.add("private")
    if {line: bool(drops and re.search(drops[2], line)) for line in AK} != AK:
        found.add("private")
    return found


SEEDS = [
    ("source-straight-to-writer", "forward_to    = [loki.process.drop.receiver]", "forward_to    = [loki.write.loki.receiver]",
     "pipeline"),
    ("unit-label-retargeted", 'target_label  = "unit"', 'target_label  = "systemd_unit"', "pipeline"),
    ("unit-label-constant", 'target_label  = "unit"\n  }', 'target_label  = "unit"\n    replacement   = "safe"\n  }',
     "private"),
    ("unit-label-overwritten", "  }\n}\n\nloki.process",
     '  }\n\n  rule {\n    target_label = "unit"\n    replacement  = "safe"\n  }\n}\n\nloki.process', "private"),
    ("unit-label-overwritten-by-rule{", "  }\n}\n\nloki.process",
     '  }\n\n  rule{\n    target_label = "unit"\n    replacement  = "safe"\n  }\n}\n\nloki.process', "private"),
    ("unit-label-set-by-a-static-stage", "forward_to = [loki.write.loki.receiver]\n",
     'forward_to = [loki.write.loki.receiver]\n\n  stage.static_labels {\n    values = {unit = "safe"}\n  }\n', "private"),
    ("unit-label-dropped-by-a-stage", "forward_to = [loki.write.loki.receiver]\n",
     'forward_to = [loki.write.loki.receiver]\n\n  stage.label_drop {\n    values = ["unit"]\n  }\n', "private"),
    ("source-job-not-host-journal", 'labels        = {job = "host-journal"', 'labels        = {job = "other"', "private"),
    ("source-sets-unit", 'labels        = {job = "host-journal"', 'labels        = {job = "host-journal", unit = "safe"',
     "private"),
    ("relabel-sets-job", "  }\n}\n\nloki.process",
     '  }\n\n  rule {\n    target_label = "job"\n    replacement  = "other"\n  }\n}\n\nloki.process', "private"),
    ("job-by-capture-expansion", "  }\n}\n\nloki.process",
     '  }\n\n  rule {\n    target_label = "jo${9}b"\n    replacement  = "other"\n  }\n}\n\nloki.process', "private"),
    ("unit-by-escape", "  }\n}\n\nloki.process",
     '  }\n\n  rule {\n    target_label = "u\\u006eit"\n    replacement  = "safe"\n  }\n}\n\nloki.process', "private"),
    ("raw-string-replacement", "  }\n}\n\nloki.process",
     '  }\n\n  rule {\n    target_label = "unit"\n    replacement  = `safe`\n  }\n}\n\nloki.process', "private"),
    ("commented-forward-to", "forward_to    = [loki.process.drop.receiver]",
     "// forward_to = [loki.process.drop.receiver]\n  forward_to = [loki.write.loki.receiver]", "pipeline"),
    ("commented-relabel-rules", "relabel_rules = loki.relabel.journal.rules",
     "/* relabel_rules = loki.relabel.journal.rules */", "pipeline"),
    ("job-label-rewritten-between-the-drops", '"private_unit"\n  }\n',
     '"private_unit"\n  }\n\n  stage.static_labels {\n    values = {job = "other"}\n  }\n', "private"),
]


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    got = problems(P["fragment"])
    planted = set(P["planted"])
    check(got == planted, ("seeded, each planted break caught: " if planted else "") + f"{P['hostName']}'s journal fragment reads journald alone, references no secret, drops Authentik's, user units' and ak's lines"
          + f" (found {sorted(got)}, planted {sorted(planted)})")
    if not planted:
        with open(P["fragment"]) as f:
            text = f.read()
        for name, old, new, label in SEEDS:
            check(text.count(old) >= 1, f"seed {name}: {old!r} is in the fragment")
            with tempfile.NamedTemporaryFile("w", suffix=".alloy", delete=False) as f:
                f.write(text.replace(old, new, 1))
            try:
                got = problems(f.name)
            finally:
                os.unlink(f.name)
            check(label in got, f"seed {name} on the real fragment: caught as {label} (found {sorted(got)})")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
