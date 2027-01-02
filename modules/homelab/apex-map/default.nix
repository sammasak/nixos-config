{ lib, pkgs }:
{
  domain,
  edge,
  hosts,
  roles,
  vhosts,
  sites,
  probed,
  dashboards,
  probes,
  live,
  status,
  night,
}:
let
  inherit (lib)
    concatMapStrings
    concatStringsSep
    elem
    filter
    hasPrefix
    hasSuffix
    head
    last
    length
    removeSuffix
    splitString
    ;
  esc = lib.escapeXML;
  symbolic = "${pkgs.adwaita-icon-theme}/share/icons/Adwaita/symbolic";
  dayNames = [
    "Sun"
    "Mon"
    "Tue"
    "Wed"
    "Thu"
    "Fri"
    "Sat"
  ];
  dayIndex = d: lib.lists.findFirstIndex (x: x == d) (throw "apex-map: unknown day ${d}") dayNames;
  daysOf =
    spec:
    if spec == "*-*-*" then
      lib.range 0 6
    else
      lib.concatMap (
        part:
        let
          ends = splitString "-" part;
        in
        if length ends == 2 then
          lib.range (dayIndex (head ends)) (dayIndex (last ends))
        else
          [ (dayIndex part) ]
      ) (splitString "," spec);
  calendar =
    spec:
    let
      words = splitString " " spec;
    in
    assert lib.assertMsg (
      length words == 2 && builtins.match "[0-9]{2}:[0-9]{2}" (last words) != null
    ) "apex-map: cannot read the power calendar ${spec}";
    {
      days = concatStringsSep "," (map toString (daysOf (head words)));
      time = last words;
    };
  daily = lib.replaceStrings [ "*-*-* " ] [ "daily " ];
  powerOf =
    h:
    if h.power != null then
      "wakes ${lib.concatMapStringsSep " and " daily (lib.toList h.power.wake)}, off ${daily h.power.off}"
      + lib.optionalString h.power.manualOff " or by hand"
    else if h.alwaysOnUntilOwnerSays != null then
      "kept on since ${h.alwaysOnUntilOwnerSays}"
    else if h.quiet != null then
      "always on, throttled ${night.start} to ${night.end}"
    else
      "always on";
  served = filter (n: hasSuffix ".${domain}" n && !hasPrefix "*." n) vhosts;
  siteOf =
    n:
    {
      about = "";
      host = edge;
      icon = "legacy/web-browser";
    }
    // sites.${removeSuffix ".${domain}" n} or { };
  iconFile = icon: "icons/${lib.replaceStrings [ "/" ] [ "-" ] icon}.svg";
  hostIcon = entry: if elem "laptop" entry.roles then "devices/computer" else "places/network-server";
  entryOf =
    hostName:
    roles.${hostName} or {
      name = hostName;
      roles = [ ];
    };
  icons = lib.unique (
    [ "actions/view-grid" ]
    ++ map (n: (siteOf n).icon) served
    ++ map (hostName: hostIcon (entryOf hostName)) (lib.attrNames hosts)
  );
  card =
    n:
    let
      s = siteOf n;
    in
    ''
      <li><a class="site" href="https://${esc n}/"><img class="ico" src="${iconFile s.icon}" alt=""><b>${esc n}</b><span>${esc s.about}</span></a>${lib.optionalString (elem (removeSuffix ".${domain}" n) probed) ''<a class="probe" href="https://grafana.${esc domain}/d/${esc probes.uid}" title="${esc probes.title}">probe history</a>''}</li>
    '';
  hostCard =
    hostName: h:
    let
      mine = filter (n: (siteOf n).host == hostName) served;
      entry = entryOf hostName;
      planned = lib.optionalString (h.power != null) (
        let
          wakes = map calendar (lib.toList h.power.wake);
          each = f: concatStringsSep ";" (map f wakes);
          off = calendar h.power.off;
        in
        ''data-wake-days="${each (w: w.days)}" data-wake="${each (w: w.time)}" data-off-days="${off.days}" data-off="${off.time}"''
      );
      text = concatStringsSep " " (
        [
          entry.name
          hostName
          h.address
        ]
        ++ entry.roles
      );
    in
    ''
      <section class="host" data-text="${esc text}" ${planned}>
      <h2><img class="ico" src="${iconFile (hostIcon entry)}" alt="">${esc entry.name}<span class="dot${
        lib.optionalString (h.power == null) " on"
      }"></span><span class="state">${
        if h.power == null then "always on" else "planned window"
      }</span><a class="now" href="${grafana}/d/${esc status.uid}?var-node=${esc hostName}" title="${esc status.title}">live status</a></h2>
      <p class="meta">${esc hostName} · ${esc h.address} · ${esc (concatStringsSep ", " entry.roles)} · ${esc (powerOf h)}</p>
      ${
        if mine == [ ] then
          ''<p class="none">No site of its own.</p>''
        else
          ''<ul class="cards">${concatMapStrings card mine}</ul>''
      }
      </section>
    '';
  grafana = "https://grafana.${esc domain}";
  panel = i: p: ''
    <figure class="live"><iframe ${
      if i == 0 then "src" else "data-src"
    }="${grafana}/d-solo/${esc p.uid}?panelId=${toString p.id}&amp;from=now-6h&amp;to=now&amp;refresh=1m" title="${esc p.title}" loading="lazy"></iframe><figcaption><a href="${grafana}/d/${esc p.uid}?viewPanel=${toString p.id}">${esc p.title}</a>, live from Grafana</figcaption></figure>
  '';
  index = pkgs.writeText "index.html" ''
    <!doctype html>
    <html lang="en">
    <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light dark">
    <title>${esc domain}</title>
    <link rel="stylesheet" href="map.css">
    <script type="module" src="map.js"></script>
    </head>
    <body>
    <header>
    <h1>${esc domain}</h1>
    <p class="sum">${toString (length served)} sites on ${toString (length (lib.attrNames hosts))} hosts · host dots follow each power window; the panels below are live from Grafana</p>
    <input id="q" type="search" placeholder="Filter sites and hosts (press /)" aria-label="Filter sites and hosts" autocomplete="off" hidden>
    </header>
    <nav><ul class="dash">
    ${concatMapStrings (
      d:
      ''<li><a href="https://grafana.${esc domain}/d/${esc d.uid}"><img class="ico" src="${iconFile "actions/view-grid"}" alt="">${esc d.title}</a></li>''
    ) dashboards}
    </ul></nav>
    <section class="panels">
    ${lib.concatStrings (lib.imap0 panel live)}
    </section>
    <main>
    ${lib.concatStrings (lib.mapAttrsToList hostCard hosts)}
    </main>
    <footer>Built by Nix from the edge's virtual hosts and sam.fleet. Icons: Adwaita, GNOME (${
      esc (
        concatStringsSep " or " (
          map (l: l.spdxId or l.shortName) (lib.toList pkgs.adwaita-icon-theme.meta.license)
        )
      )
    }).</footer>
    </body>
    </html>
  '';
in
pkgs.runCommandLocal "apex-map" { } ''
  mkdir -p $out/icons
  cp ${index} $out/index.html
  cp ${./map.css} $out/map.css
  cp ${./map.js} $out/map.js
  cp ${./plan.js} $out/plan.js
  ${concatMapStrings (icon: ''
    cp ${symbolic}/${icon}-symbolic.svg $out/${iconFile icon}
  '') icons}
''
