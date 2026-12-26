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
  registering =
    lib.filter (f: matches "HandleFunc[(]|[.]Handle[(]" (builtins.readFile "${src}/${f}") != [ ])
      (
        lib.filter (f: lib.hasSuffix ".go" f && !lib.hasSuffix "_test.go" f) (
          map (p: lib.removePrefix "${src}/" (toString p)) (lib.filesystem.listFilesRecursive "${src}")
        )
      );
  unread = lib.subtractLists readFiles registering;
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
            unread == [ ]
          ) "artex-edge-routes: ${toString unread} register routes the list cannot see";
          pkgs.runCommand "artex-edge-routes" { } "echo ${toString (lib.length registered)} > $out";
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
