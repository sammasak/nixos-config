{
  config,
  inputs,
  lib,
  ...
}:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  decided = lib.importJSON ../modules/homelab/artex-routes.json;
  src = inputs.artex;
  matches = re: text: lib.filter builtins.isList (builtins.split re text);
  read = f: builtins.readFile "${src}/server/${f}";
  literal =
    f:
    map (m: "${lib.elemAt m 0} ${lib.elemAt m 1}") (
      matches ''HandleFunc[(]"([A-Z]+) ([^"]+)"'' (read f)
    );
  base = lib.head (lib.head (matches ''base := "([^"]+)"'' (read "finding_traffic.go")));
  traffic = map (m: "${lib.elemAt m 0} ${base}${toString (lib.elemAt m 2)}") (
    matches ''HandleFunc[(]"([A-Z]+) "[+]base([+]"([^"]*)")?,'' (read "finding_traffic.go")
  );
  side = read "side_questions.go";
  sideParents = map lib.head (matches ''[{]"(/api/[^"]+)", "[a-z]+"[}]'' side);
  sideMethods = map lib.head (
    matches ''"([A-Z]+)"'' (lib.head (lib.head (matches "range [[][]]string[{]([^}]*)[}]" side)))
  );
  sideGenerated = lib.concatMap (p: map (m: "${m} ${p}/side-questions") sideMethods) sideParents;
  registered = lib.sort lib.lessThan (
    literal "server.go" ++ literal "side_questions.go" ++ traffic ++ sideGenerated
  );
  listed = lib.sort lib.lessThan (map (r: "${r.method} ${r.path}") decided.routes);
  readFiles = map (f: "server/${f}") [
    "finding_traffic.go"
    "server.go"
    "side_questions.go"
  ];
  goFiles =
    dir:
    lib.filter (f: lib.hasSuffix ".go" f && !lib.hasSuffix "_test.go" f) (
      map (p: builtins.unsafeDiscardStringContext (lib.removePrefix "${src}/" (toString p))) (
        lib.filesystem.listFilesRecursive "${src}/${dir}"
      )
    );
  realRead = f: builtins.readFile "${src}/${f}";
  metricsFile = "homelabmetrics/metrics.go";
  metricsGuard = lib.concatStringsSep "\n" [
    "\treturn http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {"
    "\t\tif r.URL.Path != \"/metrics\" {"
    "\t\t\thttp.NotFound(w, r)"
    "\t\t\treturn"
    "\t\t}"
    "\t\tif r.Method != http.MethodGet {"
  ];
  problems =
    { files, read }:
    let
      count = re: f: lib.length (matches re (read f));
      calls = count "[.](HandleFunc|Handle)[(]";
      parsed =
        f:
        count ''[.]HandleFunc[(]"[A-Z]+ [^"]+"'' f
        + count ''[.]HandleFunc[(]"[A-Z]+ "[+]base([+]"[^"]*")?,'' f
        + count ''[.]HandleFunc[(]method[+]" "[+]route[.]path[+]"/side-questions",'' f
        + count ''[.](HandleFunc|Handle)[(]"/[^"]*"'' f;
      methodless = lib.sort lib.lessThan (
        lib.concatMap (
          f: map (m: lib.elemAt m 1) (matches ''[.](HandleFunc|Handle)[(]"(/[^"]*)"'' (read f))
        ) readFiles
      );
      listeners = lib.filter (
        f: count "net[.]Listen[(]|ListenAndServe(TLS)?[(]|[.]Serve(TLS)?[(]" f > 0
      ) files;
    in
    map (f: "${f} registers handlers and is not a file the parser reads") (
      lib.subtractLists readFiles (lib.filter (f: calls f > 0) files)
    )
    ++ map (
      f: "${f}: ${toString (calls f)} registrations, ${toString (parsed f)} of a form the parser reads"
    ) (lib.filter (f: calls f != parsed f) readFiles)
    ++ lib.optional (
      methodless != [
        "/"
        "/api/"
      ]
    ) "method-less registrations ${toString methodless}, not / and /api/"
    ++ lib.optional (
      listeners != [
        "cmd/artex/main.go"
        metricsFile
      ]
    ) "listeners in ${toString listeners}, not cmd/artex/main.go and ${metricsFile}"
    ++ lib.optional (
      !(lib.hasInfix metricsGuard (read metricsFile)) || count "http[.]HandlerFunc[(]" metricsFile != 1
    ) "${metricsFile} serves more than GET /metrics";
  real = {
    files = lib.sort lib.lessThan (goFiles "cmd" ++ goFiles "homelabmetrics" ++ goFiles "server");
    read = realRead;
  };
  seeded =
    extra:
    problems {
      files = lib.sort lib.lessThan (lib.unique (real.files ++ lib.attrNames extra));
      read = f: extra.${f} or (realRead f);
    };
  seeds = {
    new-file = seeded {
      "server/seeded_api.go" =
        "package server\n\nfunc (s *Server) seeded(mux *http.ServeMux) {\n\tmux.HandleFunc(\"POST /api/seeded/exec\", s.seeded)\n}\n";
    };
    root = seeded {
      "server/server.go" = realRead "server/server.go" + "\n\troot.HandleFunc(\"/debug/seeded\", nil)\n";
    };
    form = seeded {
      "server/server.go" = realRead "server/server.go" + "\n\tmux.Handle(\"GET /api/seeded\", h)\n";
    };
    listener = seeded {
      "cmd/artex/debug.go" = "package main\n\nfunc init() { go http.ListenAndServe(\":6060\", nil) }\n";
    };
    metrics = seeded {
      ${metricsFile} =
        builtins.replaceStrings
          [ ''r.URL.Path != "/metrics"'' ]
          [ ''!strings.HasPrefix(r.URL.Path, "/metrics")'' ]
          (realRead metricsFile);
    };
  };
  greenSeeds = lib.attrNames (lib.filterAttrs (_: p: p == [ ]) seeds);
  served = lib.filter (r: r.served) decided.routes;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        artex-edge-routes =
          assert lib.assertMsg (decided.rev == src.rev)
            "artex-edge-routes: modules/homelab/artex-routes.json decides ARTEX ${decided.rev}, the input is ${src.rev}";
          assert lib.assertMsg (registered == listed)
            "artex-edge-routes: routes the fork registers and the list does not decide: ${toString (lib.subtractLists listed registered)}; listed and not registered: ${toString (lib.subtractLists registered listed)}";
          assert lib.assertMsg (lib.length registered == 285 && lib.length served == 106)
            "artex-edge-routes: ${toString (lib.length registered)} routes, ${toString (lib.length served)} served, not 285 and 106";
          assert lib.assertMsg (lib.all
            (
              r:
              lib.elem r.method [
                "GET"
                "POST"
              ]
            )
            served
          ) "artex-edge-routes: a served route is neither GET nor POST, which the artex site does not render";
          assert lib.assertMsg (lib.all (r: !(lib.hasInfix "..." r.path || lib.hasInfix "{$}" r.path)) served)
            "artex-edge-routes: a served route has a Go multi-segment or exact-match wildcard, which the artex site's segment pattern does not render";
          assert lib.assertMsg (
            problems real == [ ]
          ) "artex-edge-routes: ${lib.concatStringsSep "; " (problems real)}";
          assert lib.assertMsg (
            greenSeeds == [ ]
          ) "artex-edge-routes: seeds ${toString greenSeeds} did not fail";
          pkgs.runCommand "artex-edge-routes" { } ''
            ${lib.concatStrings (
              lib.mapAttrsToList (
                n: p: "echo ${lib.escapeShellArg "seed ${n} red: ${lib.concatStringsSep "; " p}"}\n"
              ) seeds
            )}
            echo ${toString (lib.length registered)} > $out
          '';
        artex-ui-policy =
          pkgs.runCommand "artex-ui-policy"
            {
              nativeBuildInputs = [ pkgs.python3 ];
            }
            ''
              python3 -I ${../modules/homelab/test-artex-ui-policy.py} ${acer.pkgs.artex.ui} ${src}/web/src
              touch $out
            '';
        artex-edge-vm = import ../tests/artex-edge-vm.nix {
          inherit pkgs lib;
          acer = acer.config;
          inherit (decided) routes;
        };
      };
    };
}
