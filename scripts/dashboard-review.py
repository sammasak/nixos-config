#!/usr/bin/env python3
"""The review Grafana of #2057: black-pi's provisioned dashboards and datasources in a throwaway Grafana on
127.0.0.1, anonymous Viewer, no login form, no admin sign-in and no credential; every dashboard is then
screenshotted whole, light and dark, for a reviewer who sees nothing else.
Usage: dashboard-review.py GRAFANA PLUGINS DASHBOARDS.json DATASOURCES.json OUT [--serve|--check]
PLUGINS is a directory of the datasource plugins from nixpkgs: Grafana 13 ships none and would download them.
OUT gets <uid>.<theme>.png per dashboard and index.tsv (uid, title, file, panels, "No data" and error marks seen);
--serve skips the screenshots and keeps Grafana up until interrupted; --check only proves the review Grafana: every
dashboard listed, nobody signed in, a write refused."""
import json
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

grafana, plugins, dashboards_file, datasources_file, out = sys.argv[1:6]
mode = sys.argv[6:]
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
dashboards = json.load(open(dashboards_file))
out = pathlib.Path(out)
work = pathlib.Path(tempfile.mkdtemp(prefix="dashboard-review."))
for d in ("data", "logs", "dashboards", "prov/dashboards", "prov/datasources", "prov/plugins", "prov/alerting"):
    (work / d).mkdir(parents=True)
for name, dashboard in dashboards.items():
    (work / "dashboards" / name).write_text(json.dumps(dashboard))
(work / "prov/datasources/review.yaml").write_text(json.dumps(
    {"apiVersion": 1, "datasources": [dict(d, editable=False) for d in json.load(open(datasources_file))]}))
(work / "prov/dashboards/review.yaml").write_text(json.dumps({"apiVersion": 1, "providers": [
    {"name": "review", "folder": "Observability", "allowUiUpdates": False,
     "options": {"path": str(work / "dashboards")}}]}))
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
base = f"http://127.0.0.1:{port}"
(work / "grafana.ini").write_text(f"""[server]
http_addr = 127.0.0.1
http_port = {port}
[paths]
data = {work}/data
logs = {work}/logs
provisioning = {work}/prov
plugins = {plugins}
[auth]
disable_login_form = true
[auth.basic]
enabled = false
[auth.anonymous]
enabled = true
org_role = Viewer
[security]
disable_initial_admin_creation = true
[users]
allow_sign_up = false
[dataproxy]
timeout = 20
[plugin.canvas]
as_external = false
[feature_toggles]
canvasPanelPanZoom = true
[analytics]
reporting_enabled = false
check_for_updates = false
check_for_plugin_updates = false
[plugins]
preinstall_disabled = true
[news]
news_feed_enabled = false
""")
log = open(work / "grafana.log", "w")
server = subprocess.Popen(
    [f"{grafana}/bin/grafana", "server", "--homepath", f"{grafana}/share/grafana", "--config",
     str(work / "grafana.ini")], stdout=log, stderr=log, env={"HOME": str(work), "PATH": "/no-path"})


def listed():
    with urllib.request.urlopen(f"{base}/api/search?type=dash-db", timeout=5) as r:
        return {d["uid"] for d in json.load(r)}


def refused(request, code):
    try:
        with urllib.request.urlopen(request, timeout=5) as r:
            sys.exit(f"dashboard-review: {request.full_url} answered {r.status}, wanted {code}")
    except urllib.error.HTTPError as e:
        if e.code != code:
            sys.exit(f"dashboard-review: {request.full_url} answered {e.code}, wanted {code}")


def shots():
    from playwright.sync_api import TimeoutError, sync_playwright
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, d in sorted(dashboards.items()):
            panels = [q for q in d["panels"] if q.get("type") != "row"]
            height = 200 + 38 * max(q["gridPos"]["y"] + q["gridPos"]["h"] for q in d["panels"])
            for theme in ("light", "dark"):
                page = browser.new_page(viewport={"width": 1920, "height": height})
                page.add_init_script("localStorage.setItem('grafana.navigation.docked', 'false')")
                page.goto(f"{base}/d/{d['uid']}?theme={theme}", wait_until="load", timeout=120000)
                page.wait_for_timeout(5000)
                try:
                    page.wait_for_function(
                        "!document.querySelector('[aria-label=\"Panel loading bar\"]')", timeout=150000)
                except TimeoutError:
                    print(f"{d['uid']}: a panel was still loading after 150 s", file=sys.stderr, flush=True)
                page.wait_for_timeout(2000)
                marks = page.get_by_text("No data", exact=True).count() + page.locator(
                    "[data-testid='data-testid Panel status error']").count()
                file = f"{d['uid']}.{theme}.png"
                page.screenshot(path=str(out / file), full_page=True)
                page.close()
                rows.append((d["uid"], d["title"], file, str(len(panels)), str(marks)))
                print("\t".join(rows[-1]), flush=True)
        browser.close()
    (out / "index.tsv").write_text("".join("\t".join(r) + "\n" for r in rows))


try:
    wanted = {d["uid"] for d in dashboards.values()}
    for _ in range(120):
        try:
            if listed() == wanted:
                break
        except OSError:
            pass
        if server.poll() is not None:
            sys.exit(f"dashboard-review: Grafana exited:\n{(work / 'grafana.log').read_text()[-2000:]}")
        time.sleep(1)
    else:
        sys.exit(f"dashboard-review: Grafana does not list exactly the {len(wanted)} provisioned dashboards")
    refused(urllib.request.Request(f"{base}/api/user"), 401)
    refused(urllib.request.Request(f"{base}/api/dashboards/db", data=b'{"dashboard":{"title":"x"}}',
                                   headers={"Content-Type": "application/json"}), 403)
    refused(urllib.request.Request(f"{base}/api/datasources", data=b'{"name":"x","type":"prometheus"}',
                                   headers={"Content-Type": "application/json"}), 403)
    if mode == ["--serve"]:
        print(f"review Grafana on {base} (anonymous Viewer, localhost only); Ctrl-C stops it", flush=True)
        server.wait()
    elif mode == ["--check"]:
        print(f"{len(wanted)} dashboards listed, nobody signed in, writes refused")
    else:
        shots()
finally:
    server.terminate()
    server.wait()
    shutil.rmtree(work, ignore_errors=True)
