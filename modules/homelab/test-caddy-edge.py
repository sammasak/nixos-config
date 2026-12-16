"""acer's Caddy edge (modules/homelab/edge.nix), as `caddy adapt` reads the rendered Caddyfile: the admin API is a
socket only caddy may write to, every name has its route and backend and nothing else does, grafana passes forward
auth before its backend with the five X-Authentik-* fields, otlp admits the fleet alone, llm-gateway serves /v1 only.
A seeded host's facts (flake-modules/seeded-checks.nix) must show exactly the breaks planted. The facts come from the module as a JSON file."""

import json
import subprocess
import sys
from typing import Any

OWNER = "modules/homelab/test-caddy-edge.py"
HEADERS = {"X-Authentik-Username", "X-Authentik-Groups", "X-Authentik-Email", "X-Authentik-Name", "X-Authentik-Uid"}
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


def problems(caddyfile: str, P: dict[str, Any]) -> set[str]:
    config = json.loads(subprocess.run([P["caddy"], "adapt", "--config", caddyfile, "--adapter", "caddyfile"],
                                       check=True, stdout=subprocess.PIPE, text=True).stdout)
    found = set()
    if config.get("admin") != {"listen": "unix//run/caddy/admin.sock|0200"}:
        found.add("admin")
    domain, backends, authentik = P["domain"], P["backends"], P["backends"]["auth"]
    metrics = f":{P['metricsPort']}"
    routes = {}
    order = []
    for server in config["apps"]["http"]["servers"].values():
        if metrics in server.get("listen", []):
            continue
        for route in server["routes"]:
            order.append(route)
            for match in route.get("match", []):
                for host in match.get("host", []):
                    routes[host] = route
    fallback = routes.pop(f"*.{domain}", None)
    answer = [(h.get("handler"), h.get("status_code")) for h, _ in flatten((fallback or {}).get("handle", []))
              if h.get("handler") != "subroute"]
    if (routes.pop(domain, None) is not fallback or answer != [("static_response", 404)] or not order
            or order[-1] is not fallback or set(routes) != {f"{n}.{domain}" for n in P["names"]}):
        found.add("routes")
    for name, backend in backends.items():
        steps = list(flatten(routes.get(f"{name}.{domain}", {}).get("handle", [])))
        proxied = [i for i, (h, _) in enumerate(steps) if backend in dials(h) and not is_forward_auth(h)]
        if len(proxied) != 1:
            found.add("routes")
        if name == "grafana":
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
    steps = list(flatten(routes.get(f"otlp.{domain}", {}).get("handle", [])))
    ranges = [set(n["remote_ip"]["ranges"]) for h, m in steps
              if h.get("handler") == "static_response" and h.get("status_code") == 403
              for x in m for n in x.get("not", []) if "remote_ip" in n]
    kinds = [h.get("handler") for h, _ in steps if h.get("handler") in ("static_response", "reverse_proxy")]
    if ranges != [set(P["fleet"])] or kinds != ["static_response", "reverse_proxy"]:
        found.add("otlp")
    steps = list(flatten(routes.get(f"llm-gateway.{domain}", {}).get("handle", [])))
    gateway = [m for h, m in steps if backends["llm-gateway"] in dials(h)]
    rest = [(h.get("status_code"), m) for h, m in steps if h.get("handler") == "static_response"]
    if gateway != [({"path": ["/v1", "/v1/*"]},)] or rest != [(404, ())]:
        found.add("llm-gateway")
    return found


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    got = problems(P["caddyfile"], P)
    planted = set(P["planted"])
    check(got == planted, ("seeded, each planted break caught: " if planted else "") + "the edge's Caddyfile: admin on its socket, exactly its routes, forward auth before grafana, otlp fleet-only, llm-gateway /v1 only"
          + f" (found {sorted(got)}, planted {sorted(planted)})")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
