import pathlib
import re
import sys

ui = pathlib.Path(sys.argv[1])
web = pathlib.Path(sys.argv[2])

blocked = {
    "new Worker(": {"0h4dtwtmz3cbc.js": 1},
    "importScripts(": {"turbopack-2u1d16houkiyo.js": 1},
    "SharedWorker": {"00_281ua1uki8.js": 1},
    "serviceWorker": {},
    "new Function(": {},
    "eval(": {},
    "blob:": {},
    "new WebSocket(": {},
    "ws://": {},
    "wss://": {},
    "<iframe": {},
    "<object": {},
    "<embed": {},
    "data:font": {},
    "url(data:": {},
    "url(http": {},
    "url(//": {},
    'src="http': {},
    'src="//': {},
    'href="//': {},
    'fetch("http': {},
    "fetch(`http": {},
    'EventSource("http': {},
    "EventSource(`http": {},
}
remote_href = re.compile(r'<link[^>]*href="https?:', re.I)

found = {p: {} for p in blocked}
links = []
for f in sorted(ui.rglob("*")):
    if not f.is_file() or f.suffix not in {".html", ".js", ".css", ".txt", ".json"}:
        continue
    text = f.read_text(errors="replace")
    for p in blocked:
        n = text.count(p)
        if n:
            found[p][f.name] = n
    if f.suffix == ".html" and remote_href.search(text):
        links.append(str(f.relative_to(ui)))

bad = [f"{p}: {found[p]} (allowed {blocked[p]})" for p in blocked if found[p] != blocked[p]]
bad += [f"remote stylesheet or preload in {f}" for f in links]
uses = [str(f) for f in web.rglob("*.ts*") if "enableWorker" in f.read_text(errors="replace")]
if uses:
    bad.append(f"enableWorker in {uses}: the G6 layout worker would start and worker-src 'none' blocks it")
if bad:
    sys.exit("artex-ui-policy:\n" + "\n".join(bad))
print(f"PASS: {sum(1 for _ in ui.rglob('*'))} entries, only the reviewed worker and serializer strings")
