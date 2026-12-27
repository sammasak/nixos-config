{
  homelab.artex.eligible = {
    herman = {
      methods = [
        "GET"
        "HEAD"
      ];
      routes = "Every path of herman.<domain>: a file of pkgs.hermanWeb when one exists; a path ending in / that names a directory gets that directory's index.html, so / gives /index.html and, at herman 6fb2fc7, /snippets/ and every directory under it give 404; any other path is rewritten to /index.html (the SPA fallback), except a missing *.wasm, *.js, *.css, /manifest.json or /favicon.ico, which is a 404. The site is the herman block of modules/homelab/edge.nix: root, two headers, one rewrite, encode gzip and file_server, which serves a file to GET and HEAD alone, answers another method 405 (Allow: GET, HEAD) on a file and 404 where no file is served.";
      authentication = "none: the herman block imports no forward auth and has no source rule (modules/homelab/edge.nix); sam.fleet.public opens the edge's 443 to any source and says it serves herman unauthenticated (modules/core/fleet.nix). The owner states no name under the domain has a public record (ADR 0100, Scope), so it is reached from the LAN and the tailnet; the repo cannot show this (ADR 0100, Edge and Authentik).";
      forwards = false;
      callsOut = false;
      writesOnGet = false;
      worstCaseGet = "One read of one file of the herman build in the Nix store, the largest at herman 6fb2fc7 being the 3.96 MB wasm bundle, sent whole to a client that accepts no gzip and as its 1.63 MB .gz sidecar otherwise; a file with no .gz beside it is gzipped in memory by Caddy when its type is compressible; and one line in Caddy's access log on the edge, where the line that crosses 100 MiB rolls the log, gzips the rolled file and drops the oldest past ten. No upstream is dialed and nothing else is written.";
      waives = [
        "edge"
        "edge-site"
        "served-beyond-listeners"
      ];
      reviewedIn = "sammasak/nixos-config#2236";
    };
    node-exporter-asus-b460m = {
      methods = [
        "GET"
        "HEAD"
        "OPTIONS"
        "POST"
        "PUT"
        "PATCH"
        "DELETE"
      ];
      routes = "/ (landing page), /metrics (collect[] and exclude[] filter the collectors), /debug/pprof/ and its net/http/pprof subpaths; every other path is a 404 from the landing page. Listed in node_exporter v1.13.1 node_exporter.go and exporter-toolkit v0.20.0 bootstrap/bootstrap.go; no handler checks the method, so every method gets the same read-only answer.";
      authentication = "none: no --web.config.file is passed (modules/homelab/monitoring/node-exporter.nix); the firewall admits black-pi only (sam.fleet scraped), and ARTEX would reach it through its own artexrun0 public entry (ADR 0100, Network).";
      forwards = false;
      callsOut = false;
      writesOnGet = false;
      worstCaseGet = "One full scrape: reads /proc, /sys and the .prom files in every --collector.textfile.directory asus sets (/var/lib/worker-metrics, /run/journal-metrics, /var/lib/nav-metrics, /var/lib/nav-metrics-guests, /var/lib/herdr-metrics, /run/node-exporter-textfile and the store's nixpkgs-lock.prom), whose labels (repo, issue, unit names) reach the local model, and asks systemd for unit state over the local system D-Bus (systemd collector), no network call; or one /debug/pprof/profile or /debug/pprof/trace held for its seconds parameter, which no server write timeout bounds, under MemoryMax 64M, where the worst end is the exporter killed and restarted after RestartSec 5, losing scrapes. It writes nothing.";
      reviewedIn = "sammasak/nixos-config#2103";
    };
  };
}
