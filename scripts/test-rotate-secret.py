#!/usr/bin/env python3
import contextlib
import http.server
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rotate_secret", HERE / "rotate-secret.py")
assert spec and spec.loader
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)

SAMPLES = {
    "claude": "sk-ant-oat01-" + "a1_B-" * 20,
    "cloudflare": "Cf0" * 14,
    "github": "github_pat_" + "Z9_" * 20,
    "github-assistant": "github_pat_" + "Q7_" * 20,
    "google-drive-client": "123456789012-a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6.apps.googleusercontent.com",
    "google-drive-key": "AIza" + "Sy_B-9" * 5 + "x9Z1q",
    "onedrive-client": "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b",
    "tailscale": "tskey-auth-k1A2b3C4d5-" + "x" * 30,
    "wifi": "c0rrect horse!#%&()~",
}
WRONG = {"claude": "sk-ant-api03-xyz", "cloudflare": "short", "github": "gho_" + "a" * 36,
         "github-assistant": "ghp_" + "a" * 36, "google-drive-client": "123456789012.apps.googleusercontent.com",
         "google-drive-key": "AIza" + "x" * 34, "onedrive-client": "0f1e2d3c4b5a69788a9b0c1d2e3f4a5b",
         "tailscale": "tskey-client-abc123456789", "wifi": "has$dollar1"}


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


check("every flow has a sample", sorted(SAMPLES), sorted(rs.ROTATIONS))
for name, r in rs.ROTATIONS.items():
    check(f"{name} accepts its shape", bool(r.shape.fullmatch(SAMPLES[name])), True)
    check(f"{name} refuses a wrong value", bool(r.shape.fullmatch(WRONG[name])), False)
for bad in ("short7!", "x" * 64, " leading space", "trailing space ", 'quo"te12', "back\\slash", "tick'quote"):
    check(f"wifi refuses {bad!r}", bool(rs.PSK.fullmatch(bad)), False)
check("github is written as the nix.conf line", rs.ROTATIONS["github"].compose("ghp_x", lambda: ""),
      "access-tokens = github.com=ghp_x")
check("the index is sops's JSON path", rs.ROTATIONS["cloudflare"].index, '["cloudflare"]["api_token"]')
OLD_ENV = "HOME_WIFI_SSID=home\nHOME_WIFI_PSK=old\\1psk\n"
check("wifi replaces only the PSK line and keeps the trailing newline", rs.wifi("n3w\\1psk!", lambda: OLD_ENV),
      "HOME_WIFI_SSID=home\nHOME_WIFI_PSK=n3w\\1psk!\n")
for env in ("HOME_WIFI_SSID=home\n", "HOME_WIFI_PSK=a\nHOME_WIFI_PSK=b\n"):
    try:
        rs.wifi("new", lambda env=env: env)
        check(f"wifi refuses env {env!r}", "no exit", "exit")
    except SystemExit:
        check(f"wifi refuses env {env!r}", "exit", "exit")

FAKE_SOPS = f"""#!{sys.executable}
import json, os, sys
store_path = os.environ["FAKE_SOPS_STORE"]
store = json.load(open(store_path))
args = sys.argv[1:]
store["calls"].append([os.getcwd(), *args[:2]])
if args[0] == "--decrypt":
    sys.stdout.write(store["values"][args[3] + args[2]])
elif args[0] == "encrypt":
    file, tmp = args[args.index("--output") + 1], args[-1]
    assert args[args.index("--filename-override") + 1] == file and not os.path.exists(file)
    store["tmp"] = [tmp, oct(os.stat(tmp).st_mode & 0o777)]
    doc, index = json.load(open(tmp)), ""
    while isinstance(doc, dict):
        (key, doc), = doc.items()
        index += '["' + key + '"]'
    store["values"][file + index] = doc + os.environ.get("FAKE_SOPS_CORRUPT", "")
    open(file, "w").write("encrypted")
elif args[0] == "set":
    _, _, file, index, tmp = args
    store["tmp"] = [tmp, oct(os.stat(tmp).st_mode & 0o777)]
    store["values"][file + index] = json.load(open(tmp)) + os.environ.get("FAKE_SOPS_CORRUPT", "")
json.dump(store, open(store_path, "w"))
"""

pages: list[tuple[dict[str, str], str]] = []


class Ntfy(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        pages.append(({k: v for k, v in self.headers.items()}, body))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"id":"x"}')

    def log_message(self, *args: object) -> None:
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Ntfy)
threading.Thread(target=server.serve_forever, daemon=True).start()
NTFY = f"http://127.0.0.1:{server.server_port}/homelab-owner"


class Tty(io.StringIO):
    def __init__(self, tty: bool) -> None:
        super().__init__()
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "secrets").mkdir()
    (root / "bin").mkdir()
    (root / "run").mkdir()
    fake = root / "bin" / "sops"
    fake.write_text(FAKE_SOPS)
    fake.chmod(0o755)
    store = root / "store.json"
    os.environ.update(PATH=f"{root / 'bin'}:{os.environ['PATH']}", FAKE_SOPS_STORE=str(store),
                      XDG_RUNTIME_DIR=str(root / "run"))
    rs.SECRETS = root / "secrets"
    for name, r in rs.ROTATIONS.items():
        (rs.SECRETS / r.file).parent.mkdir(parents=True, exist_ok=True)
        if name not in ("github-assistant", "google-drive-key", "google-drive-client", "onedrive-client"):
            (rs.SECRETS / r.file).touch()

    def run(name: str, value: str, tty: bool = True, ntfy: str = NTFY, corrupt: str = "") -> tuple[int, str, dict]:
        store.write_text(json.dumps({"calls": [], "values": {
            "homelab/wifi.yaml" + '["env"]': OLD_ENV, "homelab/github-access-token.yaml" + '["nix_access_token"]': "old"}}))
        os.environ["FAKE_SOPS_CORRUPT"] = corrupt
        pages.clear()
        rs.getpass.getpass = lambda prompt="": value
        out, err = io.StringIO(), io.StringIO()
        stdin, sys.stdin = sys.stdin, Tty(tty)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = rs.main([name, "--ntfy", ntfy])
        finally:
            sys.stdin = stdin
        return rc, out.getvalue() + err.getvalue(), json.loads(store.read_text())

    for name in ("wifi", "github", "tailscale", "github-assistant", "google-drive-key", "google-drive-client",
                 "onedrive-client"):
        value = SAMPLES[name]
        rc, said, state = run(name, value)
        r = rs.ROTATIONS[name]
        check(f"{name}: rotates", rc, 0)
        check(f"{name}: sops holds the composed value", state["values"][r.file + r.index],
              r.compose(value, lambda: OLD_ENV))
        check(f"{name}: the value never reaches the terminal", value in said, False)
        check(f"{name}: one page, Click is the login URL, no value in it",
              [(h.get("Click"), value in b or value in json.dumps(h)) for h, b in pages], [(r.url, False)])
        check(f"{name}: the value file was 0600 in XDG_RUNTIME_DIR and is gone",
              (Path(state["tmp"][0]).parent == root / "run", state["tmp"][1], Path(state["tmp"][0]).exists()),
              (True, "0o600", False))
        check(f"{name}: sops ran from secrets/ with the value only in a file",
              all(c[0] == str(root / "secrets") and value not in json.dumps(c) for c in state["calls"]), True)
        check(f"{name}: sops verbs", [c[1] for c in state["calls"]],
              ["encrypt", "--decrypt"] if name in ("github-assistant", "google-drive-key", "onedrive-client") else
              ["--decrypt", "set", "--decrypt"] if name == "wifi" else ["set", "--decrypt"])
    rc, said, state = run("github-assistant", SAMPLES["github-assistant"])
    check("github-assistant: once the file is in the tree, a rotation sets it",
          (rc, [c[1] for c in state["calls"]], (rs.SECRETS / "github/assistant-read.yaml").read_text()),
          (0, ["set", "--decrypt"], "encrypted"))
    check("nothing left in XDG_RUNTIME_DIR", os.listdir(root / "run"), [])

    rc, said, state = run("tailscale", WRONG["tailscale"])
    check("a wrong-shape value writes nothing", (rc, [c[1] for c in state["calls"]]), (1, []))
    check("a wrong-shape value is not shown", WRONG["tailscale"] in said, False)
    rc, said, state = run("tailscale", SAMPLES["tailscale"], tty=False)
    check("no terminal: refused before any page or read", (rc, pages, state["calls"]), (2, [], []))
    rc, said, _ = run("claude", SAMPLES["claude"], ntfy="http://127.0.0.1:9/homelab-owner")
    check("ntfy down: still rotates and says the page was not sent", (rc, "page not sent" in said), (0, True))
    rc, said, _ = run("github", SAMPLES["github"], corrupt="x")
    check("a value that does not read back fails without showing it", (rc, SAMPLES["github"] in said), (1, False))
    check("the read-back failure left no value file", os.listdir(root / "run"), [])
server.shutdown()
