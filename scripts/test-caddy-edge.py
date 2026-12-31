"""acer's Caddy edge (modules/homelab/edge.nix), as `caddy adapt` reads the deployed Caddyfile: the admin API is a
socket only caddy may write to, every name has its route and backend, grafana passes forward auth before its
backend with the five X-Authentik-* fields copied and answers /signed-in.svg itself only when its backend's /api/user
passes (the apex map loads its second panel on that), chat is native OIDC (the LAN alone, client-sent X-Authentik-*
deleted, no forward auth), otlp admits the fleet alone, llm-gateway serves /v1 only, the apex is the map behind the LAN and forward auth, any other name under the wildcard is 404, herman is
its Nix build with the Cache-Control matrix and SPA fallback of its deploy/nginx.conf, and the metrics server is
plain HTTP on its own port, serving Caddy's /metrics and, at /authentik/server/metrics and /authentik/worker/metrics,
Authentik's loopback metrics listeners only, which black-pi scrapes at the fleet address; the deployed config, run on
loopback, gives a stray name or port in the Host no series of its own."""
import copy
import http.server as http_server
import json
import os
import pathlib
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from gate_probe import check, finish



P = json.loads(pathlib.Path(sys.argv[1]).read_text())
fleet = P["fleet"]
config = json.loads(subprocess.run([P["caddy"], "adapt", "--config", P["configFile"], "--adapter", "caddyfile"],
                                   check=True, stdout=subprocess.PIPE, text=True).stdout)

authentik = "127.0.0.1:9000"
backends = {
    "artex": P["artexUi"],
    "auth": authentik,
    "chat": f"127.0.0.1:{P['assistantPort']}",
    "grafana": f"{fleet['black-pi']}:3000",
    "llm-gateway": "127.0.0.1:8081",
    "otlp": "127.0.0.1:4318",
    "ntfy": f"{fleet['lenovo-21CB001PMX']}:{P['ntfyPort']}",
}
headers = {"X-Authentik-Username", "X-Authentik-Groups", "X-Authentik-Email", "X-Authentik-Name", "X-Authentik-Uid"}


def flatten(handlers, matchers=()):
    """Each handler in the order Caddy runs it, with the matchers on the way to it."""
    for h in handlers:
        yield h, matchers
        if h.get("handler") == "subroute":
            for r in h["routes"]:
                yield from flatten(r["handle"], matchers + tuple(r.get("match", [])))


def dials(h):
    return [u["dial"] for u in h.get("upstreams", [])] if h.get("handler") == "reverse_proxy" else []


def is_forward_auth(h):
    return h.get("handler") == "reverse_proxy" and h.get("rewrite", {}).get("uri") == "/outpost.goauthentik.io/auth/caddy"


def is_probe(h):
    return h.get("handler") == "reverse_proxy" and h.get("rewrite", {}).get("uri") == "/api/user"


check(config.get("admin") == {"listen": "unix//run/caddy/admin.sock|0200"},
      f"the admin API listens on caddy's own socket, not TCP {config.get('admin')}")
check(P["enableReload"] is True, "a Caddyfile change reloads Caddy instead of restarting it (every site drops)")
check(P["failing"]["acer"] == [], f"acer fails no assertion {P['failing']['acer']}")

servers = config["apps"]["http"]["servers"]
metrics_listen = f":{P['edgeMetrics']['port']}"
metrics_target = f"{P['edgeMetrics']['address']}:{P['edgeMetrics']['port']}"
metrics = {k: v for k, v in servers.items() if metrics_listen in v.get("listen", [])}
servers = {k: v for k, v in servers.items() if k not in metrics}
check(len(metrics) == 1 and all(v["listen"] == [metrics_listen] for v in metrics.values()),
      f"one server listens for metrics, on {metrics_listen} alone {[v.get('listen') for v in metrics.values()]}")
served = [(h.get("handler"), m) for v in metrics.values() for r in v.get("routes", [])
          for h, m in flatten(r["handle"], tuple(r.get("match", []))) if h.get("handler") != "subroute"]
check([m for h, m in served if h == "metrics"] == [({"path": ["/metrics"]},)] and all(not v.get("tls_connection_policies") for v in metrics.values()),
      f"the metrics server serves Caddy's metrics once, over plain HTTP {served}")
check(set(h for h, _ in served) <= {"metrics", "reverse_proxy", "rewrite"},
      f"the metrics server does nothing but serve metrics and proxy {sorted(set(h for h, _ in served))}")
proxied = {tuple(p for x in m for p in x.get("path", [])): dials(h) for v in metrics.values() for r in v.get("routes", [])
           for h, m in flatten(r["handle"], tuple(r.get("match", []))) if h.get("handler") == "reverse_proxy"}
check(set(proxied) == {("/authentik/server/metrics",), ("/authentik/worker/metrics",)}
      and all(len(d) == 1 and d[0].startswith("127.0.0.1:") for d in proxied.values()),
      f"it proxies only /authentik/server/metrics and /authentik/worker/metrics, each to a loopback listener {proxied}")
rewrites = [h.get("uri") for v in metrics.values() for r in v.get("routes", [])
            for h, _ in flatten(r["handle"]) if h.get("handler") == "rewrite"]
check(rewrites == ["/metrics", "/metrics"], f"each proxied path is rewritten to the listener's /metrics {rewrites}")
jobs = json.loads(P["prometheusConfig"])["scrape_configs"]
scraped = {j["job_name"]: (j.get("metrics_path", "/metrics"), t) for j in jobs
           if j["job_name"] in ("caddy", "authentik-server", "authentik-worker") for sc in j["static_configs"] for t in sc["targets"]}
check(scraped == {"caddy": ("/metrics", metrics_target), "authentik-server": ("/authentik/server/metrics", metrics_target),
                  "authentik-worker": ("/authentik/worker/metrics", metrics_target)}, f"black-pi scrapes all three {scraped}")
authentik_jobs = [j for j in jobs if j["job_name"].startswith("authentik-")]
dropped = [re.compile(r["regex"]) for j in authentik_jobs for r in j.get("metric_relabel_configs", [])
           if r == {"source_labels": ["__name__"], "regex": r["regex"], "action": "drop"}]
# the outpost histogram's method label is the client's; the panels' own families must survive the drop
check(len(authentik_jobs) == 2 and len(dropped) == 2 and all(j.get("sample_limit") for j in authentik_jobs)
      and all(d.fullmatch("authentik_outpost_proxy_request_duration_seconds_bucket") for d in dropped)
      and not any(d.fullmatch(n) for d in dropped for n in ("authentik_main_request_duration_seconds_count",
                                                            "authentik_flows_execution_stage_time_bucket",
                                                            "authentik_tasks_queued")),
      f"both Authentik jobs drop the outpost family, keep the panels' and cap their samples {authentik_jobs}")
check(config["apps"]["http"].get("metrics") == {}, f"Caddy's metrics carry no host label {config['apps']['http'].get('metrics')}")
routes = {}
for server in servers.values():
    for route in server["routes"]:
        for match in route.get("match", []):
            for host in match.get("host", []):
                routes[host] = route
wildcard = "*.sammasak.dev"
fallback = routes.pop(wildcard, None)
apex = routes.get("sammasak.dev")
check(apex is not None and apex is not fallback, "the apex has its own route, not the wildcard's 404")
expected = {f"{name}.sammasak.dev" for name in [*backends, "herman"]}
check(set(routes) == expected | {"sammasak.dev"}, f"exactly the edge's names have a route {sorted(set(routes) ^ expected)}")
answer = [(h.get("handler"), h.get("status_code"), m) for h, m in flatten((fallback or {}).get("handle", []))
          if h.get("handler") != "subroute"]
check(answer == [("static_response", 404, ())], f"any other name under the wildcard is 404 {answer}")
steps = list(flatten((apex or {}).get("handle", [])))
kinds = [("forward_auth" if is_forward_auth(h) else h.get("handler"), h.get("status_code")) for h, _ in steps
         if h.get("handler") == "file_server" or is_forward_auth(h) or h.get("status_code") == 403]
check(kinds == [("static_response", 403), ("forward_auth", None), ("file_server", None)]
      and [h.get("root") for h, _ in steps if h.get("handler") == "vars" and "root" in h] == [P["sites"]["apex"]],
      f"the apex is the LAN alone, then forward auth, then the map's files from its Nix build {kinds}")
order = [r for server in servers.values() for r in server["routes"]]
check(fallback is not None and order[-1] is fallback, "the wildcard route comes after every named one, so they win")

tls = config["apps"].get("tls", {})
check("automation" not in tls, f"Caddy issues no certificate of its own {tls.get('automation')}")
cert = P["cert"]
check(cert["extraDomainNames"] == ["*.sammasak.dev"], f"the ACME certificate is the wildcard {cert['extraDomainNames']}")
files = tls.get("certificates", {}).get("load_files", [])
loaded = [(f["certificate"], f["key"]) for f in files]
check(loaded == [(f"{cert['directory']}/cert.pem", f"{cert['directory']}/key.pem")],
      f"Caddy loads that certificate alone {loaded}")
tags = set(files[0].get("tags", [])) if len(files) == 1 else set()
policies = [p for server in servers.values() for p in server.get("tls_connection_policies", [])]
selecting = [p for p in policies if p != {}]
check(len(selecting) == 1 and set(selecting[0].get("match", {}).get("sni", [])) == expected | {wildcard, "sammasak.dev"}
      and set(selecting[0].get("certificate_selection", {}).get("any_tag", [])) == tags != set(),
      f"one TLS policy serves it for exactly the edge's names, the wildcard and the apex {selecting}")

for name, backend in backends.items():
    route = routes.get(f"{name}.sammasak.dev")
    if route is None:
        continue
    steps = list(flatten(route["handle"]))
    proxied = [i for i, (h, _) in enumerate(steps) if backend in dials(h) and not is_forward_auth(h) and not is_probe(h)]
    check(len(proxied) == 1, f"{name} proxies to {backend}")
    if name in ("grafana", "artex"):
        auth = [i for i, (h, m) in enumerate(steps) if is_forward_auth(h) and m == ()]
        check(len(auth) == 1 and proxied and auth[0] < proxied[0],
              f"{name} runs forward_auth, unconditionally, before its backend")
        copies = [x.get("request", {}) for h, _ in steps if is_forward_auth(h) for r in h.get("handle_response", [])
                  for x, _ in flatten([y for rr in r["routes"] for y in rr["handle"]])]
        copied = {k for c in copies for k in c.get("set", {})}
        check(copied == headers, f"{name} copies the five X-Authentik-* fields {sorted(copied)}")
        for header in sorted(headers):
            deleted = [i for i, c in enumerate(copies) if header in c.get("delete", [])]
            setting = [i for i, c in enumerate(copies) if header in c.get("set", {})]
            check(len(deleted) == 1 and len(setting) == 1 and deleted[0] < setting[0],
                  f"{name} deletes a client-sent {header} before it sets the outpost's")
        check(all(dials(h) == [authentik] for h, _ in steps if authentik in dials(h)),
              f"{name}'s Authentik calls go to the native server alone")
        outpost = [m for h, m in steps if authentik in dials(h) and not is_forward_auth(h)]
        check(outpost == [({"path": ["/outpost.goauthentik.io/*"]},)],
              f"{name} sends only /outpost.goauthentik.io/* to Authentik besides forward_auth {outpost}")

steps = list(flatten(routes.get("grafana.sammasak.dev", {}).get("handle", [])))
auth = [i for i, (h, m) in enumerate(steps) if is_forward_auth(h) and m == ()]
probe = [(i, m, dials(h)) for i, (h, m) in enumerate(steps) if is_probe(h)]
check(len(auth) == 1 and len(probe) == 1 and auth[0] < probe[0][0]
      and probe[0][1:] == (({"path": ["/signed-in.svg"]},), [backends["grafana"]]),
      f"grafana's /signed-in.svg asks its backend's /api/user, after forward_auth {probe}")
check([n for n, r in routes.items() if n != "grafana.sammasak.dev" and any(is_probe(h) for h, _ in flatten(r["handle"]))]
      == [], "no other name asks a backend's /api/user")

steps = list(flatten(routes.get("chat.sammasak.dev", {}).get("handle", [])))
denied = [i for i, (h, m) in enumerate(steps) if h.get("handler") == "static_response" and h.get("status_code") == 403
          and [n["remote_ip"]["ranges"] for x in m for n in x.get("not", []) if "remote_ip" in n] == [[P["lanCidr"]]]]
stripped = [i for i, (h, m) in enumerate(steps) if h.get("handler") == "headers" and m == ()
            and h.get("request", {}).get("delete") == ["X-Authentik-*"]]
upstream = [i for i, (h, _) in enumerate(steps) if dials(h) == [backends["chat"]]]
check(len(denied) == len(stripped) == len(upstream) == 1 and denied[0] < stripped[0] < upstream[0],
      f"chat answers 403 outside {P['lanCidr']}, deletes client-sent X-Authentik-*, then proxies {denied} {stripped} {upstream}")
check(not any(is_forward_auth(h) or authentik in dials(h) for h, _ in steps),
      "chat signs in by Open WebUI's own OIDC: no forward_auth and no Authentik call on its route")

steps = list(flatten(routes.get("otlp.sammasak.dev", {}).get("handle", [])))
allow = set(fleet.values())
denied = [m for h, m in steps if h.get("handler") == "static_response" and h.get("status_code") == 403]
ranges = [set(n["remote_ip"]["ranges"]) for m in denied for x in m for n in x.get("not", []) if "remote_ip" in n]
check(ranges == [allow], f"otlp answers 403 to any source but the fleet hosts {ranges}")
order = [h.get("handler") for h, _ in steps if h.get("handler") in ("static_response", "reverse_proxy")]
check(order == ["static_response", "reverse_proxy"], f"otlp checks the allowlist before it proxies {order}")

steps = list(flatten(routes.get("llm-gateway.sammasak.dev", {}).get("handle", [])))
gateway = [m for h, m in steps if "127.0.0.1:8081" in dials(h)]
check(gateway == [({"path": ["/v1", "/v1/*"]},)], f"llm-gateway proxies /v1 and /v1/* only {gateway}")
rest = [(h.get("status_code"), m) for h, m in steps if h.get("handler") == "static_response"]
check(rest == [(404, ())], f"everything else on llm-gateway is 404 {rest}")

static = {
    "herman": (["/sw.js"], ["*.wasm", "*.js", "*.css", "/manifest.json", "/favicon.ico"]),
}
for name, (fresh, no_fallback) in static.items():
    steps = list(flatten(routes.get(f"{name}.sammasak.dev", {}).get("handle", [])))
    roots = [h.get("root") for h, _ in steps if h.get("handler") == "vars"]
    check(roots == [P["sites"][name]], f"{name}'s root is its Nix build {roots}")
    served = [h for h, _ in steps if h.get("handler") == "file_server"]
    check(len(served) == 1 and served[0].get("precompressed") == {"gzip": {}},
          f"{name} is served from files, with the .gz siblings {served}")
    check(not any(h.get("handler") == "reverse_proxy" for h, _ in steps), f"{name} proxies nowhere")
    hashed = {"path": ["*.wasm", "*.js", "*.css"], "not": [{"path": fresh}], "file": {}}
    cache = [(m, h["response"].get("require"), h["response"]["set"]["Cache-Control"]) for h, m in steps
             if h.get("handler") == "headers" and "Cache-Control" in h.get("response", {}).get("set", {})]
    check(cache == [((hashed,), None, ["public, max-age=31536000, immutable"]),
                    ((), {"headers": {"Cache-Control": None}}, ["no-cache"])],
          f"{name}: hashed wasm/js/css immutable, {fresh} and everything else no-cache {cache}")
    spa = [m for h, m in steps if h.get("handler") == "rewrite" and h.get("uri") == "/index.html"]
    check(spa == [({"not": [{"path": no_fallback}, {"file": {}}]},)],
          f"{name} falls back to /index.html only for a missing file outside {no_fallback} {spa}")

# DNS: every *.sammasak.dev name reaches this Caddy, dns.sammasak.dev reaches lenovo's AdGuard
answers = {r["domain"]: r["answer"] for r in P["rewrites"]}
check(answers.get("*.sammasak.dev") == fleet["acer-swift"], f"*.sammasak.dev answers acer's address {answers}")
check(answers.get("sammasak.dev") == fleet["acer-swift"], f"the apex answers acer's address {answers}")
check(answers.get("dns.sammasak.dev") == fleet["lenovo-21CB001PMX"], f"dns.sammasak.dev answers lenovo's address {answers}")

# every name Caddy serves has a blackbox probe from black-pi, so a new site cannot go unwatched
blackbox = [j for j in json.loads(P["prometheusConfig"])["scrape_configs"] if j["job_name"] == "blackbox"]
probed = {t.split("://", 1)[1].split("/", 1)[0] for j in blackbox for sc in j["static_configs"] for t in sc["targets"]}
unprobed = sorted(h for h in routes if h not in probed)
check(blackbox and not unprobed, f"black-pi probes every Caddy name (unprobed: {unprobed})")



def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def redial(node, old, new):
    """Every reverse_proxy upstream at `old` sent to `new` instead, in place."""
    if isinstance(node, dict):
        if node.get("dial") == old:
            node["dial"] = new
        for v in node.values():
            redial(v, old, new)
    elif isinstance(node, list):
        for v in node:
            redial(v, old, new)


def stray_run(run):
    """`run`, the deployed config or a changed copy, on loopback ports with a throwaway certificate for the same names
    and Authentik replaced by a listener that records each request's Host and X-Forwarded-Host. Four TLS requests:
    an unserved name under the wildcard, and grafana, grafana's outpost ping and auth, each with a port in the Host.
    Grafana is a listener whose /api/user passes only with the cookie grafana_session=valid; /signed-in.svg is asked
    with and without it. Returns Caddy's caddy_http_ lines, the Host values Authentik saw and the two answers."""
    run = copy.deepcopy(run)
    run["admin"] = {"disabled": True}
    for log in run.get("logging", {}).get("logs", {}).values():
        if "writer" in log:
            log["writer"] = {"output": "discard"}
    http = run["apps"]["http"]
    https, plain, scrape = free_port(), free_port(), free_port()
    http["http_port"], http["https_port"] = plain, https
    for srv in http["servers"].values():
        srv["listen"] = [f"127.0.0.1:{scrape if srv['listen'] == [metrics_listen] else https}"]
    seen, asked, forwarded = set(), set(), set()

    class Authentik(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.update(v for v in (self.headers["Host"], self.headers["X-Forwarded-Host"]) if v)
            asked.add(self.path)
            forwarded.update(v for v in [self.headers["X-Forwarded-Uri"]] if v is not None)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass

    class Grafana(http_server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/api/user" and "grafana_session=valid" in (self.headers["Cookie"] or "")
            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    upstream = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Authentik)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    redial(run, authentik, f"127.0.0.1:{upstream.server_port}")
    grafana = http_server.ThreadingHTTPServer(("127.0.0.1", 0), Grafana)
    threading.Thread(target=grafana.serve_forever, daemon=True).start()
    redial(run, backends["grafana"], f"127.0.0.1:{grafana.server_port}")
    answers = {}
    with tempfile.TemporaryDirectory() as tmp:
        cert, key = f"{tmp}/cert.pem", f"{tmp}/key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "1", "-subj", "/CN=sammasak.dev", "-keyout", key, "-out", cert,
                        "-addext", "subjectAltName=DNS:sammasak.dev,DNS:*.sammasak.dev"],
                       check=True, capture_output=True)
        for f in run["apps"]["tls"]["certificates"]["load_files"]:
            f["certificate"], f["key"] = cert, key
        with open(f"{tmp}/caddy.json", "w") as f:
            json.dump(run, f)
        env = {**os.environ, "HOME": tmp, "XDG_DATA_HOME": tmp, "XDG_CONFIG_HOME": tmp}
        proc = subprocess.Popen([P["caddy"], "run", "--config", f"{tmp}/caddy.json"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            url = f"http://127.0.0.1:{scrape}/metrics"
            for _ in range(100):
                try:
                    urllib.request.urlopen(url, timeout=1).read()
                    break
                except OSError:
                    if proc.poll() is not None:
                        raise RuntimeError(f"caddy exited {proc.returncode}: {proc.stderr.read()}")
                    time.sleep(0.1)
            tls = ssl.create_default_context()
            tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
            for sni, host, path in (("stray-x7k2.sammasak.dev", "stray-x7k2.sammasak.dev", "/"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/outpost.goauthentik.io/ping"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/outpost.goauthentik.io/auth/nginx"),
                                    ("auth.sammasak.dev", "auth.sammasak.dev:4711", "/outpost.goauthentik.io/auth/nginx"),
                                    ("auth.sammasak.dev", "auth.sammasak.dev:4711", "/"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/?a=b"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/?#%zz"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "http:x:y"),
                                    ("grafana.sammasak.dev", "grafana.sammasak.dev:4711", "/a#b")):
                with socket.create_connection(("127.0.0.1", https), timeout=5) as raw, \
                        tls.wrap_socket(raw, server_hostname=sni) as c:
                    c.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nX-Forwarded-Host: {host}\r\n"
                              f"Connection: close\r\n\r\n".encode())
                    while c.recv(65536):
                        pass
            for cookie in ("valid", "stale"):
                with socket.create_connection(("127.0.0.1", https), timeout=5) as raw, \
                        tls.wrap_socket(raw, server_hostname="grafana.sammasak.dev") as c:
                    c.sendall(f"GET /signed-in.svg HTTP/1.1\r\nHost: grafana.sammasak.dev\r\n"
                              f"Cookie: grafana_session={cookie}\r\nConnection: close\r\n\r\n".encode())
                    reply = b""
                    while chunk := c.recv(65536):
                        reply += chunk
                head = reply.split(b"\r\n\r\n", 1)[0].decode().lower().splitlines()
                answers[cookie] = (head[0].split()[1] if head else None,
                                   next((x.split(":", 1)[1].strip() for x in head if x.startswith("content-type:")), None))
            body = urllib.request.urlopen(url, timeout=5).read().decode()
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            upstream.shutdown()
            grafana.shutdown()
    return [line for line in body.splitlines() if line.startswith("caddy_http_")], seen, asked, forwarded, answers


def stray(lines):
    return [line for line in lines if "stray-x7k2" in line or ":4711" in line]


lines, seen, asked, forwarded, answers = stray_run(config)
check(answers == {"valid": ("200", "image/svg+xml"), "stale": ("401", "application/json")},
      f"/signed-in.svg is an image only when Grafana's /api/user passes, else Grafana's own 401 {answers}")
check("/outpost.goauthentik.io/ping" in asked and "/outpost.goauthentik.io/auth/caddy" in asked
      and "/outpost.goauthentik.io/auth/nginx" not in asked,
      f"a client's /outpost.goauthentik.io/auth/* stops at Caddy, ping and Caddy's own forward auth reach Authentik "
      f"{sorted(asked)}")
check("/?a=b" in forwarded and all(uri.startswith("/") and "#" not in uri for uri in forwarded),
      f"a request target holding a raw # or no leading / stops at Caddy, a plain query reaches forward auth "
      f"{sorted(forwarded)}")
counted = [line for line in lines if line.startswith("caddy_http_requests_total{") and 'server="public"' in line]
check(stray(lines) == [] and counted, f"a stray name or Host port adds no caddy_http_ series, the public server counts "
      f"them {stray(lines)[:3]} {counted}")
check(seen == {"grafana.sammasak.dev", "auth.sammasak.dev"},
      f"Authentik gets the served name alone as Host and X-Forwarded-Host, whatever port the client sent {sorted(seen)}")
# seeded: per_host (as Caddy 2.11 runs it on a TLS server), and Authentik's calls without the Host rewrite, must let
# the stray values through, or the probe proves nothing
seeded = copy.deepcopy(config)
seeded["apps"]["http"]["metrics"] = {"per_host": True}
for h, _ in flatten([h for srv in seeded["apps"]["http"]["servers"].values() for r in srv["routes"] for h in r["handle"]]):
    if authentik in dials(h):
        for k in ("Host", "X-Forwarded-Host"):
            h.get("headers", {}).get("request", {}).get("set", {}).pop(k, None)
lines, seen, _, _, _ = stray_run(seeded)
check(any("stray-x7k2" in line for line in lines) and any(":4711" in line for line in lines)
      and "auth.sammasak.dev:4711" in seen and "grafana.sammasak.dev:4711" in seen,
      f"seeded: with per_host and no Host rewrite the stray name and port show {len(stray(lines))} {sorted(seen)}")

finish()
