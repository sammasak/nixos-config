lib:
let
  inherit (lib)
    attrNames
    concatLists
    concatMap
    elem
    filter
    intersectLists
    mapAttrsToList
    optional
    sort
    subtractLists
    ;
  fields = [
    "anonymous"
    "authentication"
    "credentials"
    "enforcedBy"
    "groups"
    "launcher"
    "networks"
    "pending"
    "status"
  ];
  launcherFields = [
    "description"
    "eligible"
    "icon"
    "name"
    "path"
  ];
  authentications = [
    "authentik"
    "authentik-forward-auth"
    "authentik-forward-auth-and-oidc"
    "authentik-oidc"
    "bearer-token"
    "fleet-credential"
    "none"
    "project-key"
    "topic-token"
  ];
  visitorNetworks = [
    "home-wifi"
    "outside"
  ];
  sorted = sort lib.lessThan;
in
rec {
  rows =
    table:
    table.sites
    // {
      "@apex" = table.apex;
      "@listeners" = table.listeners;
    };

  declaredGroups = table: concatLists (mapAttrsToList (_: c: c.groups) table.classes);

  effectiveGroups =
    table: who:
    intersectLists (who.groups or [ ]) (
      concatLists (
        mapAttrsToList (_: c: if elem (who.type or null) c.userTypes then c.groups else [ ]) table.classes
      )
    );

  allows =
    table: who: name:
    let
      e = (rows table).${name} or null;
      signedIn = (who.active or true) && who.kind != "anonymous";
    in
    e != null
    && e.status == "active"
    && elem who.network e.networks
    && (
      if !signedIn then
        e.anonymous
      else if who.kind == "machine" then
        elem who.credential e.credentials
      else
        e.anonymous || intersectLists (effectiveGroups table who) e.groups != [ ]
    );

  cards =
    table: who:
    filter (n: (rows table).${n}.launcher.eligible && allows table who n) (attrNames (rows table));

  rowFailures =
    table: name: e:
    let
      known = declaredGroups table;
      l = e.launcher or { };
    in
    optional (sorted (attrNames e) != fields) "${name}: its fields must be exactly ${toString fields}"
    ++ optional (
      sorted (attrNames l) != launcherFields
    ) "${name}: its launcher fields must be exactly ${toString launcherFields}"
    ++ optional (
      !elem (e.status or null) [
        "active"
        "inactive"
      ]
    ) "${name}: status must be active or inactive"
    ++ optional (
      !elem (e.authentication or null) authentications
    ) "${name}: authentication must be one of ${toString authentications}"
    ++ optional (
      subtractLists table.networks (e.networks or [ ]) != [ ]
    ) "${name}: names a network outside ${toString table.networks}"
    ++ optional (
      subtractLists known (e.groups or [ ]) != [ ]
    ) "${name}: grants ${toString (subtractLists known e.groups)}, which no identity class declares"
    ++ optional ((e.enforcedBy or [ ]) == [ ]) "${name}: names no component that enforces it"
    ++
      optional
        (
          (e.credentials or [ ]) != [ ]
          && (
            (e.groups or [ ]) != [ ]
            || (e.anonymous or false)
            || (l.eligible or false)
            || intersectLists visitorNetworks (e.networks or [ ]) != [ ]
          )
        )
        "${name}: a machine endpoint must grant no person, stay off the launcher and admit no visitor network"
    ++
      optional (name != "@apex" && (e.groups or [ ]) != [ ] && !(l.eligible or false))
        "${name}: grants ${toString e.groups} but is hidden from the launcher, so a reachable app shows no card"
    ++ optional (
      (l.eligible or false) && ((l.path or null) == null || (e.groups or [ ]) == [ ])
    ) "${name}: a launcher card needs a path and a group that may open it"
    ++ optional (
      (e.authentication or null) == "none"
      && !(e.anonymous or false)
      && (e.groups or [ ]) != [ ]
      && (e.pending or [ ]) == [ ]
    ) "${name}: grants by group with no authentication and names no issue that closes the gap";

  failures =
    table: sites:
    let
      named = rows table;
      active = filter (n: table.sites.${n}.status == "active") (attrNames table.sites);
      denied = concatLists (
        mapAttrsToList (
          class: names:
          concatMap (
            n:
            optional (
              named ? ${n}
              && (named.${n}.anonymous || intersectLists table.classes.${class}.groups named.${n}.groups != [ ])
            ) "${n}: denied to ${class}, but grants it"
            ++ optional (!named ? ${n}) "${n}: a denial row for ${class} names no row"
          ) names
        ) table.denied
      );
    in
    concatLists (mapAttrsToList (rowFailures table) named)
    ++ map (n: "${n} is served (sam.fleet.sites) but has no access rule") (
      subtractLists (attrNames table.sites) sites
    )
    ++ map (n: "${n} has an active access rule but is not in sam.fleet.sites") (
      subtractLists sites active
    )
    ++ map (n: "${n} is served but its access rule is inactive") (
      intersectLists sites (subtractLists active (attrNames table.sites))
    )
    ++ optional table.apex.launcher.eligible "@apex: is the page the cards sit on, so it is never a card"
    ++ concatMap (
      n:
      optional (!named ? ${n}) "${n}: a fleet-only row names no row"
      ++ optional (
        named ? ${n} && named.${n}.networks != [ "fleet" ]
      ) "${n}: fleet-only, but admits ${toString named.${n}.networks}"
    ) table.fleetOnly
    ++ concatMap (
      n:
      optional (
        named.${n}.authentication == "fleet-credential" && !elem n table.fleetOnly
      ) "${n}: enforced by fleet credential alone, so it must be listed fleet-only"
    ) (attrNames named)
    ++ denied;

  apexFailures =
    table: edge:
    optional ((table.apex.status == "active") != edge.served)
      "@apex: the edge ${
        if edge.served then "serves" else "does not serve"
      } the apex, but its row is ${table.apex.status}"
    ++
      optional
        (edge.served && table.apex.networks != (if edge.lanOnly then [ "lan" ] else table.networks))
        "@apex: admits ${toString table.apex.networks}, but the edge ${
          if edge.lanOnly then "answers the LAN alone" else "has no network guard"
        }"
    ++
      optional (sorted table.apex.groups != sorted edge.groups)
        "@apex: grants ${toString (sorted table.apex.groups)}, but the domain gate admits ${toString (sorted edge.groups)}"
    ++ map (p: "@apex: the domain gate also admits by policy ${p}, which no row models") (
      subtractLists [ "superusers" ] edge.policies
    );
}
