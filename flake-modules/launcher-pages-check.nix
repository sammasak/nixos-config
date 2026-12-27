{ config, lib, ... }:
let
  matrix = import ../modules/homelab/access/matrix.nix lib;
  table = import ../modules/homelab/access/table.nix;
  inherit (config.flake.nixosConfigurations.acer-swift.config.sam.fleet) domain;
  signOut = "/outpost.goauthentik.io/sign_out";
  expected = {
    artex-operators = [ "artex" ];
    assistant-owners = [ "chat" ];
    grafana-admins = [ "grafana" ];
    grafana-viewers = [ "grafana" ];
    home-friends = [ ];
    home-owners = [ "herman" ];
  };
  links =
    html:
    lib.sort lib.lessThan (
      map lib.head (lib.filter lib.isList (builtins.split ''href="([^"]*)"'' html))
    );
  opens =
    t: g: n:
    let
      type =
        lib.head
          (lib.head (lib.filter (c: lib.elem g c.groups) (lib.attrValues t.classes))).userTypes;
    in
    (matrix.rows t).${n}.launcher.eligible
    && lib.any (
      network:
      matrix.allows t {
        kind = "human";
        groups = [ g ];
        inherit type network;
      } n
    ) t.networks;
  banned = [
    "<script"
    "<link"
    "<img"
    "<iframe"
    "<form"
    " src="
    "url("
    "@import"
    "http://"
    "{{"
  ];
  problems =
    t: pages:
    let
      rows = matrix.rows t;
      groups = lib.sort lib.lessThan (lib.unique (matrix.declaredGroups t));
      pageProblems =
        g: html:
        let
          allowed = lib.filter (opens t g) (lib.attrNames rows);
          denied = lib.subtractLists allowed (lib.attrNames rows);
          want = lib.sort lib.lessThan (
            [ signOut ] ++ map (n: "https://${n}.${domain}${rows.${n}.launcher.path}") allowed
          );
        in
        lib.optional (links html != want) "${g}: links ${toString (links html)}, expected ${toString want}"
        ++ map (b: "${g}: carries ${b}") (lib.filter (b: lib.hasInfix b html) banned)
        ++ lib.concatMap (
          n:
          lib.optional (lib.hasInfix "${n}.${domain}" html) "${g}: names the host of ${n}, which it may not open"
          ++ lib.optional (
            rows.${n}.launcher.eligible && lib.hasInfix rows.${n}.launcher.name html
          ) "${g}: shows the label of ${n}, which it may not open"
        ) denied;
    in
    lib.optional (
      lib.attrNames pages != groups
    ) "pages ${toString (lib.attrNames pages)}, expected one per group ${toString groups}"
    ++ lib.concatLists (lib.mapAttrsToList pageProblems pages);
  site = name: patch: lib.recursiveUpdate table { sites.${name} = patch; };
  red =
    what: t: pages: reason:
    let
      v = problems t pages;
    in
    lib.assertMsg (lib.any (lib.hasInfix reason) v) "launcher-pages: ${what} passes; got ${toString v}";
  expect = what: ok: lib.assertMsg ok "launcher-pages: ${what}";
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      render =
        t:
        pkgs.callPackage ../modules/homelab/access/launcher.nix { } {
          table = t;
          inherit domain;
        };
      base = render table;
      inject =
        g: text:
        base.pages // { ${g} = lib.replaceStrings [ "<main>" ] [ "<main>${text}" ] base.pages.${g}; };
      grant = site "herman" {
        groups = [
          "home-owners"
          "home-friends"
        ];
      };
      revoke = site "herman" { status = "inactive"; };
      granted = render grant;
      revoked = render revoke;
      hostile = render (site "grafana" { launcher.description = ''<script>alert("x")</script>''; });
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        launcher-pages =
          assert expect "the pages fail: ${lib.concatStringsSep "; " (problems table base.pages)}" (
            problems table base.pages == [ ]
          );
          assert expect "cards ${builtins.toJSON base.cards}, expected ${builtins.toJSON expected}" (
            base.cards == expected
          );
          assert red "a Grafana card on the friends page" table
            (inject "home-friends" ''<a href="https://grafana.${domain}/">Grafana</a>'')
            "home-friends: links";
          assert red "an ARTEX label without a link on the owners page" table (inject "home-owners" "ARTEX")
            "home-owners: shows the label of artex";
          assert red "a script on the friends page" table (inject "home-friends" "<script></script>")
            "home-friends: carries <script";
          assert red "an off-site asset" table
            (inject "grafana-viewers" ''<img src="https://example.org/x.png">'')
            "grafana-viewers: carries <img";
          assert red "a page missing for a group" table (removeAttrs base.pages [
            "artex-operators"
          ]) "expected one per group";
          assert red "pages from a table that grants Herman to friends" table granted.pages
            "home-friends: links";
          assert expect "granting Herman to friends leaves their page unchanged" (
            granted.pages.home-friends != base.pages.home-friends
            && lib.hasInfix "https://herman.${domain}/" granted.pages.home-friends
          );
          assert expect "the granted table's own pages fail" (problems grant granted.pages == [ ]);
          assert expect "revoking Herman leaves the owners page unchanged" (
            revoked.pages.home-owners != base.pages.home-owners
            && !lib.hasInfix "herman.${domain}" revoked.pages.home-owners
          );
          assert red "pages from a table that revokes Herman" revoke base.pages "home-owners: links";
          assert expect "owners and Grafana viewers get the same page" (
            base.pages.home-owners != base.pages.grafana-viewers
          );
          assert expect "Grafana viewers and admins differ though the table treats them alike" (
            base.pages.grafana-viewers == base.pages.grafana-admins
          );
          assert expect "a hostile description is not escaped" (
            !lib.hasInfix "<script" hostile.pages.grafana-viewers
            && lib.hasInfix "&lt;script&gt;" hostile.pages.grafana-viewers
          );
          base.out;
      };
    };
}
