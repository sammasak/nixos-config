#!/usr/bin/env python3
"""homelab.ollama.createdModels (modules/homelab/ollama-host.nix) as msi renders it: the loader creates factum's tag
after its pulls from a Modelfile with the FROM and num_ctx the option names. Seeded: a tag built on one loadModels does
not pull fails, and so does any created tag on a host with modelDigests (asus), whose pinned loader would drop it."""

import re

import gate_probe
from gate_probe import check, finish

P = gate_probe.section("ollama-created")
script, created, F = P["script"], P["created"], P["failing"]
check(created == {"factum-qwen2.5-coder-7b:q4_K_M-ctx8192": {"from": "qwen2.5-coder:7b-instruct-q4_K_M", "numCtx": 8192}},
      f"msi creates factum's tag ({created})")
m = re.search(r"/bin/ollama create factum-qwen2\.5-coder-7b:q4_K_M-ctx8192 -f (/nix/store/\S+)", script)
check(m is not None and script.index(" pull") < m.start(), "msi's loader creates it after the pulls")
if m:
    text = open(m.group(1)).read()
    check(text == "FROM qwen2.5-coder:7b-instruct-q4_K_M\nPARAMETER num_ctx 8192\n", f"its Modelfile ({text!r})")
check(not [x for x in F["msi"] if "createdModels" in x], f"msi fails no createdModels assertion ({F['msi']})")
check(any("does not pull: llama3.1:70b" in x for x in F["notLoaded"]), f"seeded: a tag on an unpulled model fails ({F['notLoaded']})")
check(any("pinned loader replaces its script" in x for x in F["pinned"]), f"seeded: a created tag beside modelDigests fails ({F['pinned']})")

finish()
