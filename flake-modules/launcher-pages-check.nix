{ config, lib, ... }:
let
  matrix = import ../modules/homelab/access/matrix.nix lib;
  table = import ../modules/homelab/access/table.nix;
  inherit (config.flake.nixosConfigurations.acer-swift.config.sam.fleet) domain sites;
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
  hrefKey = builtins.match "https://([a-z0-9-]+)\\.${lib.escapeRegex domain}/[A-Za-z0-9._~/-]*";
  words =
    text:
    " ${lib.concatStringsSep " " (lib.filter lib.isString (builtins.split "[^a-z0-9-]+" (lib.toLower text)))} ";
  mentions = html: w: lib.hasInfix (words w) (words html);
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
          allowed = lib.sort lib.lessThan (lib.filter (opens t g) (lib.attrNames rows));
          denied = lib.subtractLists allowed (lib.attrNames rows);
          hrefs = links html;
          cardHrefs = lib.remove signOut hrefs;
          keys = lib.sort lib.lessThan (
            map (h: lib.head (hrefKey h)) (lib.filter (h: hrefKey h != null) cardHrefs)
          );
        in
        lib.optional (lib.count (h: h == signOut) hrefs != 1)
          "${g}: carries the sign-out link ${toString (lib.count (h: h == signOut) hrefs)} times"
        ++ map (h: "${g}: href ${h} is not https://<site>.${domain}/<plain path>") (
          lib.filter (h: hrefKey h == null) cardHrefs
        )
        ++ lib.optional (
          keys != allowed || lib.length cardHrefs != lib.length allowed
        ) "${g}: links ${toString hrefs}, expected one card each for ${toString allowed}"
        ++ map (b: "${g}: carries ${b}") (lib.filter (b: lib.hasInfix b (lib.toLower html)) banned)
        ++ lib.concatMap (
          n:
          lib.optional (mentions html n) "${g}: names ${n}, which it may not open"
          ++ lib.optional (
            rows.${n}.launcher.eligible && mentions html rows.${n}.launcher.name
          ) "${g}: shows the label of ${n}, which it may not open"
        ) (lib.intersectLists denied (lib.attrNames t.sites));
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
      renderWith =
        s: t:
        pkgs.callPackage ../modules/homelab/access/launcher.nix { } {
          table = t;
          sites = s;
          inherit domain;
        };
      render = renderWith sites;
      refused = r: !(builtins.tryEval (builtins.deepSeq r.pages true)).success;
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
      hostile = render (
        site "grafana" {
          launcher = {
            name = ''Graf "a" & <b>'';
            description = ''<script>alert("x")</script> & co'';
          };
        }
      );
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
          assert red "a hidden element naming ARTEX by key on the friends page" table
            (inject "home-friends" ''<li hidden data-app="artex"></li>'')
            "home-friends: names artex";
          assert red "a comment naming Grafana in capitals on the friends page" table
            (inject "home-friends" "<!-- GRAFANA -->")
            "home-friends: names grafana";
          assert red "a userinfo link to another host on the Grafana page" table
            (inject "grafana-viewers" ''<a href="https://grafana.${domain}@example.org/">x</a>'')
            "grafana-viewers: href https://grafana.${domain}@example.org/";
          assert red "a second sign-out link" table (inject "home-friends" ''<a href="${signOut}">x</a>'')
            "home-friends: carries the sign-out link 2 times";
          assert expect "a table path with userinfo renders" (
            refused (render (site "grafana" { launcher.path = "@example.org/"; }))
          );
          assert expect "a table path with a quote renders" (
            refused (render (site "grafana" { launcher.path = ''/a"b''; }))
          );
          assert expect "a card for a host outside the fleet's sites renders" (
            refused (renderWith (lib.remove "grafana" sites) table)
          );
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
          assert expect "a hostile name or description is not escaped" (
            !lib.hasInfix "<script" hostile.pages.grafana-viewers
            && !lib.hasInfix "<b>" hostile.pages.grafana-viewers
            && lib.hasInfix "<strong>Graf &quot;a&quot; &amp; &lt;b&gt;</strong>" hostile.pages.grafana-viewers
            && lib.hasInfix "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; co" hostile.pages.grafana-viewers
          );
          base.out;
      };
    };
}
