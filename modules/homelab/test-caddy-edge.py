"""acer's Caddy edge (modules/homelab/edge.nix), as `caddy adapt` reads the rendered Caddyfile, routes taken in order as
Caddy matches them: the admin API is a socket only caddy may write to; every served name is matched by exactly one
route, scoped by host alone (no path-scoped site ahead of it), and no route matches without a host; artex, auth and
grafana answer 404 to /outpost.goauthentik.io/auth/* before anything reaches Authentik, and artex and grafana 400 to a
request target holding a raw # or no leading / before forward auth copies it to Authentik; grafana passes
forward auth before its backend with the five X-Authentik-* fields, and lets only itself and the apex map frame it; past
forward auth, grafana answers /signed-in.svg itself, only when its backend's /api/user passes, the one name with that
probe; chat is native OIDC: the LAN alone, client-sent
X-Authentik-* deleted, then its backend, with no forward auth or Authentik call; otlp admits the fleet alone;
llm-gateway serves /v1 only; the apex is the LAN alone, then forward auth, then the map's files from its Nix build and
no other backend, while any other name under the wildcard is 404; the metrics server serves Caddy's /metrics and proxies Authentik's two metrics paths to
loopback, nothing else.
On the real Caddyfile each of the review's planted breaks must be caught under its own label; a seeded host's facts
(flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts come from the module as a JSON file."""

import json
import os
import subprocess
import sys
import tempfile
from typing import Any

OWNER = "modules/homelab/test-caddy-edge.py"
HEADERS = {"X-Authentik-Username", "X-Authentik-Groups", "X-Authentik-Email", "X-Authentik-Name", "X-Authentik-Uid"}
CHECKS = {"path": ["/outpost.goauthentik.io/auth/*"]}
REQUEST_URI = "{http.request.uri}"
PROBE = ({"path": ["/signed-in.svg"]},)
METRICS_PATHS = {("/metrics",), ("/authentik/server/metrics",), ("/authentik/worker/metrics",)}
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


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


def paths(matchers):
    return tuple(p for m in matchers for p in m.get("path", []))


def metrics_ok(server: dict[str, Any], upstreams: dict[str, str]) -> bool:
    steps = [(h, m) for r in server.get("routes", []) for h, m in flatten(r["handle"], tuple(r.get("match", [])))]
    handlers = {h.get("handler") for h, _ in steps} - {"subroute"}
    served = {paths(m) for h, m in steps if h.get("handler") in ("metrics", "reverse_proxy")}
    proxied = [d for h, _ in steps for d in dials(h)]
    return (handlers <= {"metrics", "reverse_proxy", "rewrite"} and served == METRICS_PATHS
            and all(d.startswith("127.0.0.1:") for d in proxied)
            and all(h.get("uri") == "/metrics" for h, _ in steps if h.get("handler") == "rewrite")
            and {paths(m): dials(h) for h, m in steps if h.get("handler") == "reverse_proxy"}
            == {(f"/authentik/{part}/metrics",): [listen] for part, listen in upstreams.items()}
            and [paths(m) for h, m in steps if h.get("handler") == "metrics"] == [("/metrics",)])


def problems(caddyfile: str, P: dict[str, Any]) -> set[str]:
    config = json.loads(subprocess.run([P["caddy"], "adapt", "--config", caddyfile, "--adapter", "caddyfile"],
                                       check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       text=True).stdout)
    found = set()
    if config.get("admin") != {"listen": "unix//run/caddy/admin.sock|0200"}:
        found.add("admin")
    domain, backends, authentik = P["domain"], P["backends"], P["backends"]["auth"]
    metrics = f":{P['metricsPort']}"
    by_host: dict[str, list[dict[str, Any]]] = {}
    order = []
    for server in config["apps"]["http"]["servers"].values():
        if server.get("listen") == [metrics]:
            found |= set() if metrics_ok(server, P["authentikMetrics"]) else {"metrics"}
            continue
        if metrics in server.get("listen", []):
            found.add("metrics")
        for route in server.get("routes", []):
            order.append(route)
            match = route.get("match", [])
            if not match or any(set(m) != {"host"} for m in match):
                found.add("routes")
            for host in {h for m in match for h in m.get("host", [])}:
                by_host.setdefault(host, []).append(route)
    wildcard = f"*.{domain}"
    names = {f"{n}.{domain}" for n in P["names"]}
    if set(by_host) != names | {wildcard, domain} or any(len(r) != 1 for r in by_host.values()):
        found.add("routes")
    fallback = by_host.get(wildcard, [None])[0]
    answer = [(h.get("handler"), h.get("status_code")) for h, _ in flatten((fallback or {}).get("handle", []))
              if h.get("handler") != "subroute"]
    apex = by_host.get(domain, [None])[0]
    if (apex is None or apex is fallback or answer != [("static_response", 404)]
            or not order or order[-1] is not fallback):
        found.add("routes")
    steps = list(flatten((apex or {}).get("handle", [])))
    guard = [i for i, (h, m) in enumerate(steps) if (h.get("handler"), h.get("status_code")) == ("static_response", 403)
             and [set(n["remote_ip"]["ranges"]) for x in m for n in x.get("not", []) if "remote_ip" in n]
             == [{P["lanCidr"]}]]
    auth = [i for i, (h, m) in enumerate(steps) if is_forward_auth(h) and m == ()]
    served = [i for i, (h, _) in enumerate(steps) if h.get("handler") == "file_server"]
    roots = [h.get("root") for h, _ in steps if h.get("handler") == "vars" and "root" in h]
    proxied = {d for h, _ in steps for d in dials(h)}
    if (len(guard) != 1 or len(auth) != 1 or len(served) != 1 or not guard[0] < auth[0] < served[0]
            or roots != [P["apexRoot"]] or proxied != {authentik}):
        found.add("apex")

    def route(name: str) -> dict[str, Any]:
        return by_host.get(f"{name}.{domain}", [{}])[0]

    for name, backend in backends.items():
        steps = list(flatten(route(name).get("handle", [])))
        proxied = [i for i, (h, _) in enumerate(steps)
                   if backend in dials(h) and not is_forward_auth(h) and not is_probe(h)]
        if len(proxied) != 1:
            found.add("routes")
        if name in ("grafana", "artex"):
            auth = [i for i, (h, m) in enumerate(steps) if is_forward_auth(h) and m == ()]
            copies = [x.get("request", {}) for h, _ in steps if is_forward_auth(h) for r in h.get("handle_response", [])
                      for x, _ in flatten([y for rr in r["routes"] for y in rr["handle"]])]
            ordered = all(
                [i for i, c in enumerate(copies) if k in c.get("delete", [])][:1]
                < [i for i, c in enumerate(copies) if k in c.get("set", {})][:1] != [] for k in HEADERS)
            outpost = [m for h, m in steps if authentik in dials(h) and not is_forward_auth(h)]
            if (len(auth) != 1 or not proxied or auth[0] > proxied[0] or not ordered
                    or {k for c in copies for k in c.get("set", {})} != HEADERS
                    or outpost != [({"path": ["/outpost.goauthentik.io/*"]},)]):
                found.add("forward-auth")
    steps = list(flatten(route("grafana").get("handle", [])))
    auth = [i for i, (h, m) in enumerate(steps) if is_forward_auth(h) and m == ()]
    probe = [(i, m, dials(h)) for i, (h, m) in enumerate(steps) if is_probe(h)]
    answer = [(i, h.get("status_code")) for i, (h, m) in enumerate(steps)
              if h.get("handler") == "static_response" and m == PROBE]
    elsewhere = [n for n, rs in by_host.items() if n != f"grafana.{domain}"
                 for r in rs for h, _ in flatten(r.get("handle", [])) if is_probe(h)]
    if (len(probe) != 1 or len(auth) != 1 or probe[0][1:] != (PROBE, [backends["grafana"]])
            or not auth[0] < probe[0][0] or [s for _, s in answer] != [200] or answer[0][0] < probe[0][0]
            or elsewhere):
        found.add("probe")
    framing = [h.get("response", {}).get("set", {}).get("Content-Security-Policy")
               for h, m in flatten(route("grafana").get("handle", [])) if h.get("handler") == "headers" and m == ()
               and h.get("response", {}).get("deferred")]
    if framing != [[f"frame-ancestors 'self' https://{domain}"]]:
        found.add("framing")
    for name in ("artex", "auth", "grafana"):
        steps = list(flatten(route(name).get("handle", [])))
        refused = [i for i, (h, m) in enumerate(steps)
                   if (h.get("handler"), h.get("status_code")) == ("static_response", 404) and m == (CHECKS,)]
        reached = [i for i, (h, _) in enumerate(steps) if authentik in dials(h) and not is_forward_auth(h)]
        if len(refused) != 1 or not reached or refused[0] > reached[0]:
            found.add("outpost-checks")
    for name in ("artex", "grafana"):
        steps = list(flatten(route(name).get("handle", [])))
        refused = [i for i, (h, m) in enumerate(steps)
                   if (h.get("handler"), h.get("status_code")) == ("static_response", 400) and len(m) == 1
                   and set(m[0]) == {"vars_regexp"} and set(m[0]["vars_regexp"]) == {REQUEST_URI}
                   and m[0]["vars_regexp"][REQUEST_URI].get("pattern") == "^[^/]|[#]"]
        reached = [i for i, (h, _) in enumerate(steps) if authentik in dials(h)]
        if len(refused) != 1 or not reached or refused[0] > reached[0]:
            found.add("outpost-checks")
    steps = list(flatten(route("chat").get("handle", [])))
    proxied = [i for i, (h, _) in enumerate(steps) if backends["chat"] in dials(h)]
    guard = [i for i, (h, m) in enumerate(steps) if h.get("handler") == "static_response" and h.get("status_code") == 403
             and [set(n["remote_ip"]["ranges"]) for x in m for n in x.get("not", []) if "remote_ip" in n]
             == [{P["lanCidr"]}]]
    strip = [i for i, (h, m) in enumerate(steps) if h.get("handler") == "headers" and m == ()
             and "X-Authentik-*" in h.get("request", {}).get("delete", [])]
    if (len(proxied) != 1 or len(guard) != 1 or len(strip) != 1 or not guard[0] < strip[0] < proxied[0]
            or any(is_forward_auth(h) or authentik in dials(h) for h, _ in steps)):
        found.add("native-oidc")
    steps = list(flatten(route("otlp").get("handle", [])))
    ranges = [set(n["remote_ip"]["ranges"]) for h, m in steps
              if h.get("handler") == "static_response" and h.get("status_code") == 403
              for x in m for n in x.get("not", []) if "remote_ip" in n]
    kinds = [h.get("handler") for h, _ in steps if h.get("handler") in ("static_response", "reverse_proxy")]
    if ranges != [set(P["fleet"])] or kinds != ["static_response", "reverse_proxy"]:
        found.add("otlp")
    steps = list(flatten(route("llm-gateway").get("handle", [])))
    gateway = [m for h, m in steps if backends["llm-gateway"] in dials(h)]
    rest = [(h.get("status_code"), m) for h, m in steps if h.get("handler") == "static_response"]
    if gateway != [({"path": ["/v1", "/v1/*"]},)] or rest != [(404, ())]:
        found.add("llm-gateway")
    return found


def planted(text: str, P: dict[str, Any]) -> list[tuple[str, str, str]]:
    d, tls = P["domain"], next((line.strip() for line in text.splitlines() if line.strip().startswith("tls ")), "")
    site = f"http://:{P['metricsPort']} {{\n"
    chat = f"chat.{d} {{\n"
    return [
        ("grafana-api-path-site", text + f"\n{'grafana.' + d}/api/* {{\n\t{tls}\n\treverse_proxy "
                                         f"{P['backends']['grafana']}\n}}\n", "routes"),
        ("otlp-path-site", text + f"\notlp.{d}/v1/* {{\n\t{tls}\n\treverse_proxy {P['backends']['otlp']}\n}}\n",
         "routes"),
        ("llm-gateway-path-site", text + f"\nllm-gateway.{d}/admin/* {{\n\t{tls}\n\treverse_proxy "
                                         f"{P['backends']['llm-gateway']}\n}}\n", "routes"),
        ("chat-forward-auth", text.replace(chat, chat + "\timport authentik\n", 1), "native-oidc"),
        ("chat-from-anywhere", text.replace(f"@outside not remote_ip {P['lanCidr']}\n\t\trespond @outside 403\n\t\t"
                                            "request_header", "request_header", 1), "native-oidc"),
        ("chat-keeps-authentik-headers", text.replace("request_header -X-Authentik-*\n", "", 1), "native-oidc"),
        ("metrics-server-proxies-grafana", text.replace(site, site + f"\thandle /g/* {{\n\t\treverse_proxy "
                                                                     f"{P['backends']['grafana']}\n\t}}\n", 1),
         "metrics"),
        ("metrics-server-rewrites-to-the-api", text.replace("rewrite * /metrics", "rewrite * /api/v3/", 1), "metrics"),
        ("metrics-server-proxies-the-authentik-api", text.replace(f"reverse_proxy {P['authentikMetrics']['server']}\n",
                                                                  f"reverse_proxy {P['backends']['auth']}\n", 1),
         "metrics"),
        ("outpost-checks-reach-authentik", text.replace("respond /outpost.goauthentik.io/auth/* 404\n", "", 1),
         "outpost-checks"),
        ("apex-without-forward-auth", text.replace(f"\timport authentik\n\t\troot * {P['apexRoot']}\n",
                                                   f"\troot * {P['apexRoot']}\n", 1), "apex"),
        ("grafana-framed-anywhere", text.replace("header >Content-Security-Policy \"frame-ancestors 'self' "
                                                 f"https://{d}\"\n", "", 1), "framing"),
        ("grafana-signed-in-unchecked", text.replace("forward_auth " + P["backends"]["grafana"] + " {\n\t\t\t\turi /api/user\n\t\t\t}\n", "", 1),
         "probe"),
        ("raw-fragment-reaches-authentik", text.replace("respond @fragment 400\n", "", 1), "outpost-checks"),
    ]


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    got = problems(P["caddyfile"], P)
    want = set(P["planted"])
    check(got == want, ("seeded, each planted break caught: " if want else "") + "the edge's Caddyfile: admin on its "
          "socket, one host-scoped route per name, forward auth before grafana, grafana's /signed-in.svg behind its /api/user, grafana framed by the apex alone, chat native OIDC on the LAN, otlp "
          "fleet-only, llm-gateway /v1 only, the apex map on the LAN behind forward auth, the metrics server metrics only "
          f"(found {sorted(got)}, planted {sorted(want)})")
    if not want:
        with open(P["caddyfile"]) as f:
            text = f.read()
        for name, mutated, label in planted(text, P):
            check(mutated != text, f"seed {name} changes the Caddyfile")
            with tempfile.NamedTemporaryFile("w", suffix=".Caddyfile", delete=False) as f:
                f.write(mutated)
            try:
                got = problems(f.name, P)
            finally:
                os.unlink(f.name)
            check(label in got, f"seed {name} on the real Caddyfile: caught as {label} (found {sorted(got)})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
