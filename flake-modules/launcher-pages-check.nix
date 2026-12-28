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
  occurrences = needle: text: lib.length (lib.splitString needle text) - 1;
  skeleton = body: ''
    <!doctype html>
    <html lang="en">
    <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <meta name="referrer" content="no-referrer">
    <title>Home</title>
    <style>body{margin:0;font:1rem/1.4 system-ui,sans-serif;background:#f6f6f4;color:#1b1b1b}main{max-width:32rem;margin:0 auto;padding:1rem}h1{font-size:1.5rem}ul{list-style:none;margin:0;padding:0}li{margin:0 0 .75rem}li a{display:block;padding:1rem;border-radius:.75rem;background:#fff;color:inherit;text-decoration:none;border:1px solid #d0d0cc;overflow-wrap:anywhere}li a:focus,li a:hover{border-color:#1b1b1b}strong,span{display:block}span{color:#4a4a4a;margin-top:.25rem}footer{margin-top:2rem;color:#4a4a4a}footer a{color:#1b1b1b}</style>
    </head>
    <body>
    <main>
    <h1>Home</h1>
    ${body}
    <footer><p><a href="${signOut}">Sign out</a> ends your home sign-in on this device for every site behind it. An app with its own sign-in can keep you signed in until you sign out inside it.</p></footer>
    </main>
    </body>
    </html>
  '';
  problems =
    t: pages:
    let
      rows = matrix.rows t;
      groups = lib.sort lib.lessThan (lib.unique (matrix.declaredGroups t));
      cardUrl = n: "https://${n}.${domain}${rows.${n}.launcher.path}";
      card =
        n:
        ''<li><a href="${lib.escapeXML (cardUrl n)}"><strong>${
          lib.escapeXML rows.${n}.launcher.name
        }</strong><span>${lib.escapeXML rows.${n}.launcher.description}</span></a></li>'';
      pageProblems =
        g: html:
        let
          allowed = lib.sort lib.lessThan (lib.filter (opens t g) (lib.attrNames rows));
          denied = lib.intersectLists (lib.subtractLists allowed (lib.attrNames rows)) (
            lib.attrNames t.sites
          );
          shown = lib.filter (n: rows.${n}.launcher.eligible) denied;
          cards = map card allowed;
          rest = lib.replaceStrings cards (map (_: "") cards) html;
          deniedNames = denied ++ map (n: lib.toLower rows.${n}.launcher.name) shown;
          cardText = n: lib.toLower "${rows.${n}.launcher.name} ${rows.${n}.launcher.description}";
        in
        map (n: "${g}: the table path of ${n} is not https://<site>.${domain}/<plain path>") (
          lib.filter (n: hrefKey (cardUrl n) == null) allowed
        )
        ++ lib.concatMap (
          n:
          lib.optional (
            occurrences (card n) html != 1
          ) "${g}: carries the card of ${n} ${toString (occurrences (card n) html)} times, expected once"
        ) allowed
        ++ map (n: "${g}: carries the card of ${n}, which it may not open") (
          lib.filter (n: lib.hasInfix (card n) html) shown
        )
        ++ lib.optional (
          rest != skeleton (if allowed == [ ] then "<p>No apps are open to you yet.</p>" else "<ul></ul>")
        ) "${g}: is not the skeleton plus its cards"
        ++ lib.concatMap (
          n:
          map (d: "${g}: the card text of ${n} names the denied ${d}") (
            lib.filter (d: lib.hasInfix d (cardText n)) deniedNames
          )
        ) allowed;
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
          assert lib.all
            (x: red x.what table (inject x.page x.text) "${x.page}: is not the skeleton plus its cards")
            [
              {
                what = "an ARTEX label without a link";
                page = "home-owners";
                text = "ARTEX";
              }
              {
                what = "a hidden element naming ARTEX by key";
                page = "home-friends";
                text = ''<li hidden data-app="artex"></li>'';
              }
              {
                what = "a comment naming Grafana";
                page = "home-friends";
                text = "<!-- GRAFANA -->";
              }
              {
                what = "a userinfo link to another host";
                page = "grafana-viewers";
                text = ''<a href="https://grafana.${domain}@example.org/">x</a>'';
              }
              {
                what = "a second sign-out link";
                page = "home-friends";
                text = ''<a href="${signOut}">x</a>'';
              }
              {
                what = "a meta refresh to another site";
                page = "home-friends";
                text = ''<meta http-equiv="refresh" content="0;url=https://example.org/">'';
              }
              {
                what = "visible text naming denied apps with suffixes";
                page = "home-friends";
                text = "<p>ARTEX-admin, Grafana-admin and ntfy-topics are hidden.</p>";
              }
              {
                what = "an SVG link animated to Grafana";
                page = "home-friends";
                text = ''<svg><a><set attributeName="href" to="http:gr%61fana.${domain}/"/><text y="20">Open</text></a></svg>'';
              }
              {
                what = "a denied label split by an entity";
                page = "home-friends";
                text = "A&#82;TEX";
              }
              {
                what = "a denied label split by an empty allowed tag";
                page = "home-friends";
                text = "<p>Graf<span></span>ana</p>";
              }
              {
                what = "a single-quoted href";
                page = "home-owners";
                text = "<a href='https://herman.${domain}/'>x</a>";
              }
              {
                what = "a script";
                page = "home-friends";
                text = "<script></script>";
              }
              {
                what = "an off-site asset";
                page = "grafana-viewers";
                text = ''<img src="https://example.org/x.png">'';
              }
            ];
          assert red "a CSS content naming Grafana on the friends page" table (
            base.pages
            // {
              home-friends =
                lib.replaceStrings [ "main{" ] [ ''main::before{content:"Graf" "ana"}main{'' ]
                  base.pages.home-friends;
            }
          ) "home-friends: is not the skeleton plus its cards";
          assert red "the CSP meta tag deleted from the friends page" table (
            base.pages
            // {
              home-friends =
                lib.replaceStrings [ (lib.elemAt (lib.splitString "\n" base.pages.home-friends) 5 + "\n") ] [ "" ]
                  base.pages.home-friends;
            }
          ) "home-friends: is not the skeleton plus its cards";
          assert red "a Grafana card on the friends page" table (inject "home-friends" (
            lib.head (lib.splitString "</ul>" (lib.last (lib.splitString "<ul>" base.pages.grafana-viewers)))
          )) "home-friends: carries the card of grafana, which it may not open";
          assert red "every card sent to /admin/" table admin
            "grafana-viewers: carries the card of grafana 0 times, expected once";
          assert red "an allowed label that names a denied app" labelled (render labelled).pages
            "grafana-viewers: the card text of grafana names the denied artex";
          assert expect "a table path with userinfo renders" (
            refused (render (site "grafana" { launcher.path = "@example.org/"; }))
          );
          assert expect "a table path with a quote renders" (
            refused (render (site "grafana" { launcher.path = ''/a"b''; }))
          );
          assert expect "a card for a host outside the fleet's sites renders" (
            refused (renderWith (lib.remove "grafana" sites) table)
          );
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
          assert red "a page missing for a group" table (removeAttrs base.pages [
            "artex-operators"
          ]) "expected one per group";
          assert red "pages from a table that grants Herman to friends" table granted.pages
            "home-friends: carries the card of herman, which it may not open";
          assert expect "the granted table's own pages fail" (problems grant granted.pages == [ ]);
          assert expect "granting Herman to friends leaves their page unchanged" (
            granted.pages.home-friends != base.pages.home-friends
          );
          assert expect "revoking Herman leaves the owners page unchanged" (
            (render revoke).pages.home-owners != base.pages.home-owners
          );
          assert red "pages from a table that revokes Herman" revoke base.pages
            "home-owners: carries the card of herman, which it may not open";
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
