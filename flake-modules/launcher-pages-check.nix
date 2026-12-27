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
  entities = [
    "&quot;"
    "&apos;"
    "&lt;"
    "&gt;"
    "&amp;"
  ];
  blank = map (_: "");
  occurrences = needle: text: lib.length (lib.splitString needle text) - 1;
  staticMetas = [
    ''<meta charset="utf-8">''
    ''<meta name="viewport" content="width=device-width, initial-scale=1">''
    ''<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">''
    ''<meta name="referrer" content="no-referrer">''
  ];
  metas = map lib.toLower staticMetas;
  elements = [
    "head"
    "title"
    "style"
    "body"
    "main"
    "h1"
    "ul"
    "li"
    "strong"
    "span"
    "p"
    "footer"
  ];
  tagForms = [
    "!doctype html"
    ''html lang="en"''
    "a "
  ]
  ++ elements
  ++ map (e: "/${e}") (
    elements
    ++ [
      "html"
      "a"
    ]
  );
  captures = re: text: lib.concatLists (lib.filter lib.isList (builtins.split re text));
  outside = re: text: lib.concatStrings (lib.filter lib.isString (builtins.split re text));
  problems =
    t: pages:
    let
      rows = matrix.rows t;
      groups = lib.sort lib.lessThan (lib.unique (matrix.declaredGroups t));
      pageProblems =
        g: html:
        let
          lower = lib.toLower html;
          allowed = lib.sort lib.lessThan (lib.filter (opens t g) (lib.attrNames rows));
          denied = lib.intersectLists (lib.subtractLists allowed (lib.attrNames rows)) (
            lib.attrNames t.sites
          );
          cardUrl = n: "https://${n}.${domain}${rows.${n}.launcher.path}";
          want = map (l: ''href="${lib.toLower l}"'') ([ signOut ] ++ map cardUrl allowed);
          rest = lib.replaceStrings (want ++ metas) (blank (want ++ metas)) lower;
          css = captures "<style>([^<]*)</style>" rest;
          markup = outside "<style>[^<]*</style>" rest;
          text = outside "<[^>]*>" markup;
          labels = map (n: lib.toLower rows.${n}.launcher.name) allowed;
          deniedNames =
            denied
            ++ map (n: lib.toLower rows.${n}.launcher.name) (
              lib.filter (n: rows.${n}.launcher.eligible) denied
            );
          scan = lib.replaceStrings labels (blank labels) (
            lib.replaceStrings entities [
              ''"''
              "'"
              "<"
              ">"
              "&"
            ] rest
          );
        in
        map (n: "${g}: the table path of ${n} is not https://<site>.${domain}/<plain path>") (
          lib.filter (n: hrefKey (cardUrl n) == null) allowed
        )
        ++ lib.concatMap (
          w:
          lib.optional (
            occurrences w lower != 1
          ) "${g}: carries ${w} ${toString (occurrences w lower)} times, expected once"
        ) (want ++ metas)
        ++ lib.optional (lib.hasInfix "&" (
          lib.replaceStrings entities (blank entities) rest
        )) "${g}: carries an entity the renderer does not emit"
        ++ lib.optional (
          lib.length css != 1
        ) "${g}: carries ${toString (lib.length css)} style elements, expected one"
        ++ map (c: "${g}: its style carries ${c}") (
          lib.filter (c: lib.any (lib.hasInfix c) css) [
            "url("
            "@"
            "//"
            "%"
            "\\"
          ]
        )
        ++ map (tag: "${g}: carries the tag <${tag}>") (
          lib.filter (tag: !lib.elem tag tagForms) (captures "<([^>]*)>" markup)
        )
        ++ map (c: "${g}: its text carries ${c}") (
          lib.filter (c: lib.hasInfix c text) [
            "<"
            ">"
            ":"
            "//"
            "%"
            "\\"
          ]
        )
        ++ lib.concatMap (
          l:
          map (d: "${g}: the allowed label ${l} contains the denied name ${d}") (
            lib.filter (d: lib.hasInfix d l) deniedNames
          )
        ) labels
        ++ lib.concatMap (
          n:
          lib.optional (lib.hasInfix n scan) "${g}: names ${n}, which it may not open"
          ++ lib.optional (
            rows.${n}.launcher.eligible && lib.hasInfix (lib.toLower rows.${n}.launcher.name) scan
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
      renderAt =
        d: s: t:
        pkgs.callPackage ../modules/homelab/access/launcher.nix { } {
          table = t;
          sites = s;
          domain = d;
        };
      renderWith = renderAt domain;
      render = renderWith sites;
      refused = r: !(builtins.tryEval (builtins.deepSeq r.pages true)).success;
      base = render table;
      inject =
        g: text:
        base.pages // { ${g} = lib.replaceStrings [ "<main>" ] [ "<main>${text}" ] base.pages.${g}; };
      admin = lib.mapAttrs (
        _: lib.replaceStrings [ ''.${domain}/"'' ] [ ''.${domain}/admin/"'' ]
      ) base.pages;
      grant = site "herman" {
        groups = [
          "home-owners"
          "home-friends"
        ];
      };
      revoke = site "herman" { status = "inactive"; };
      labelled = site "grafana" { launcher.name = "Grafana and ARTEX"; };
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
            "home-friends: carries the tag <a href=";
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
            "grafana-viewers: carries the tag <a href=";
          assert red "a second sign-out link" table (inject "home-friends" ''<a href="${signOut}">x</a>'')
            "home-friends: carries href=\"${signOut}\" 2 times, expected once";
          assert red "a meta refresh to another site on the friends page" table
            (inject "home-friends" ''<meta http-equiv="refresh" content="0;url=https://example.org/">'')
            "home-friends: carries the tag <meta";
          assert red "visible text naming denied apps with suffixes on the friends page" table
            (inject "home-friends" "<p>ARTEX-admin, Grafana-admin and ntfy-topics are hidden.</p>")
            "home-friends: names ntfy";
          assert red "an SVG link animated to Grafana on the friends page" table
            (inject "home-friends" ''<svg><a><set attributeName="href" to="http:gr%61fana.${domain}/"/><text y="20">Open</text></a></svg>'')
            "home-friends: carries the tag <svg>";
          assert red "the CSP meta tag deleted from the friends page" table (
            base.pages
            // {
              home-friends = lib.replaceStrings [ (lib.elemAt staticMetas 2) ] [ "" ] base.pages.home-friends;
            }
          ) ''home-friends: carries <meta http-equiv="content-security-policy"'';
          assert red "an allowed label that names a denied app" labelled (render labelled).pages
            "grafana-viewers: the allowed label grafana and artex contains the denied name artex";
          assert red "a denied label split by an entity on the friends page" table
            (inject "home-friends" "A&#82;TEX")
            "home-friends: carries an entity the renderer does not emit";
          assert red "a single-quoted href on the owners page" table
            (inject "home-owners" "<a href='https://herman.${domain}/'>x</a>")
            "home-owners: carries the tag <a href='";
          assert red "every card sent to /admin/" table admin
            ''grafana-viewers: carries href="https://grafana.${domain}/" 0 times, expected once'';
          assert expect "a domain with userinfo renders" (
            refused (renderAt "${domain}@example.org" sites table)
          );
          assert expect "a site key outside [a-z0-9-] renders" (
            refused (
              renderWith (sites ++ [ "Graf_x" ]) (
                lib.recursiveUpdate table { sites.Graf_x = table.sites.grafana; }
              )
            )
          );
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
            "home-friends: carries the tag <script>";
          assert red "an off-site asset" table
            (inject "grafana-viewers" ''<img src="https://example.org/x.png">'')
            "grafana-viewers: carries the tag <img";
          assert red "a page missing for a group" table (removeAttrs base.pages [
            "artex-operators"
          ]) "expected one per group";
          assert red "pages from a table that grants Herman to friends" table granted.pages
            "home-friends: names herman";
          assert expect "granting Herman to friends leaves their page unchanged" (
            granted.pages.home-friends != base.pages.home-friends
            && lib.hasInfix "https://herman.${domain}/" granted.pages.home-friends
          );
          assert expect "the granted table's own pages fail" (problems grant granted.pages == [ ]);
          assert expect "revoking Herman leaves the owners page unchanged" (
            revoked.pages.home-owners != base.pages.home-owners
            && !lib.hasInfix "herman.${domain}" revoked.pages.home-owners
          );
          assert red "pages from a table that revokes Herman" revoke base.pages "home-owners: names herman";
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
