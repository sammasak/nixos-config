#!/usr/bin/env python3
"""The assistant-models live check against a local fake listener (nixos-config#2597): SCALED is the check built with
a small bound and PRODUCTION the one deploy-due runs, both with an ssh that runs the remote command here. A listener
that appears within the bound and answers 401 passes; no listener, one that accepts and hangs, an ssh that hangs, and
a 200, 403 or 500 answer fail within the bound; PRODUCTION's curl worst case stays within 60 s, it sends every preset
in one parallel curl, and its ssh calls times their timeout stay under 300 s (nixos-config#2451).

Usage: test-live-check-assistant-models.py SCALED SCALED_BOUND PRODUCTION PRODUCTION_BOUND PORT
"""

import http.server
import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

FAKE = """import json, os, shlex, subprocess, sys, time
cmd = sys.argv[-1]
mode = os.environ["FAKE_MODE"]
if mode == "record":
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps(cmd) + "\\n")
if cmd.startswith("systemctl "):
    sys.exit(0)
if "sqlite3" in cmd:
    print(json.dumps([[i, 1, "open-webui-declarative"] for i in json.loads(shlex.split(cmd)[-1])]))
    sys.exit(0)
if mode == "record":
    argv = shlex.split(cmd)
    for i, a in enumerate(argv):
        if a == "-d":
            print(json.loads(argv[i + 1])["id"], "401")
    sys.exit(0)
if mode == "hang":
    time.sleep(3600)
sys.exit(subprocess.run(["bash", "-c", cmd.removeprefix("sudo ")]).returncode)
"""

failures = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failures.append(name)


def answering(port, code):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run(script, mode, env):
    start = time.monotonic()
    p = subprocess.run([script, "acer-swift"], env={**env, "FAKE_MODE": mode}, capture_output=True, text=True,
                       timeout=600)
    return p.returncode, time.monotonic() - start


def main():
    scaled, bound, production, production_bound, port = (sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4]),
                                                     int(sys.argv[5]))
    tmp = Path(tempfile.mkdtemp())
    fake = tmp / "ssh"
    fake.write_text(f"#!{sys.executable}\n{FAKE}")
    fake.chmod(0o755)
    env = {**os.environ, "FAKE_SSH": str(fake), "FAKE_LOG": str(tmp / "log")}
    slack = 3

    server = answering(port, 401)
    rc, took = run(scaled, "run", env)
    server.shutdown()
    server.server_close()
    check("listening 401 passes", rc == 0, f"rc={rc} {took:.1f}s")

    delay = bound / 3
    started = []
    timer = threading.Timer(delay, lambda: started.append(answering(port, 401)))
    timer.start()
    rc, took = run(scaled, "run", env)
    timer.join()
    for s in started:
        s.shutdown()
        s.server_close()
    check("listener after a delay within the bound passes", rc == 0 and took >= delay, f"rc={rc} {took:.1f}s")

    rc, took = run(scaled, "run", env)
    check("never listening fails within the bound", rc != 0 and took <= bound + slack, f"rc={rc} {took:.1f}s")

    hung = socket.socket()
    hung.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    hung.bind(("127.0.0.1", port))
    hung.listen(64)
    rc, took = run(scaled, "run", env)
    hung.close()
    check("accepting and hanging fails within the bound", rc != 0 and took <= bound + slack, f"rc={rc} {took:.1f}s")

    for code in (200, 403, 500):
        server = answering(port, code)
        rc, took = run(scaled, "run", env)
        server.shutdown()
        server.server_close()
        check(f"answering {code} fails within the bound", rc != 0 and took <= bound + slack, f"rc={rc} {took:.1f}s")

    rc, took = run(scaled, "hang", env)
    check("a hanging ssh fails within the bound", rc != 0 and took <= bound + 5 + slack, f"rc={rc} {took:.1f}s")

    rc, _ = run(production, "record", env)
    calls = [json.loads(line) for line in (tmp / "log").read_text().splitlines()]
    ids = next((json.loads(shlex.split(c)[-1]) for c in calls if "sqlite3" in c), [])
    curls = [c for c in calls if "curl" in c]
    transfers = []
    for c in curls:
        transfers.append([])
        for a in shlex.split(c):
            if a == "--next":
                transfers.append([])
            else:
                transfers[-1].append(a)
    check("production check runs its deletes", rc == 0 and len(ids) > 0, f"rc={rc} {len(ids)}")
    check("production check sends every preset in one curl", len(curls) == 1 and len(transfers) == len(ids),
          f"{len(curls)} {len(transfers)} {len(ids)}")
    check("production ssh calls times their timeout under 300 s for five presets",
          len(calls) * (production_bound + 5) < 300, f"{len(calls)} calls")
    for argv in transfers:
        flag = {a: argv[i + 1] for i, a in enumerate(argv[:-1]) if a.startswith("-")}
        worst = int(flag["--retry-max-time"]) + int(flag["--retry-delay"]) + int(flag["-m"])
        check("production curl worst case within 60 s",
              "--retry-connrefused" in argv and int(flag["--retry"]) * int(flag["--retry-delay"]) >= int(flag["--retry-max-time"])
              and 0 < worst <= 60 and json.loads(flag["-d"]).get("id"), shlex.join(argv))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
