lib:
let
  inherit (lib)
    attrNames
    concatStringsSep
    elem
    filter
    filterAttrs
    subtractLists
    ;

  waivable = [
    "edge"
    "edge-site"
    "served-beyond-listeners"
  ];

  marked = {
    egress-proxy = [ "github-egress" ];
    model-endpoint = [ "paddock-asus" ];
  };

  classes =
    fleet: name: review:
    let
      l = fleet.listeners.${name};
      caches = attrNames (filterAttrs (_: h: h.storeCacheKey != null) fleet.hosts);
    in
    attrNames (
      filterAttrs (_: hit: hit) (
        lib.mapAttrs (_: names: elem name names) marked
        // {
          store-cache = elem name (map (h: "store-cache-${h}") caches);
          edge = l.host == fleet.edge;
          edge-site = elem name fleet.sites;
          served-beyond-listeners = lib.any (
            p: (p.port == null || p.port == l.port) && (p.host == null || p.host == l.host)
          ) fleet.public;
          not-tcp = l.proto != "tcp";
          zero-port = l.port == 0;
          inherit (review) forwards;
          calls-out = review.callsOut;
        }
      )
    );

  siteClasses =
    fleet: name: review:
    attrNames (
      filterAttrs (_: hit: hit) {
        edge = true;
        edge-site = elem name fleet.sites;
        served-beyond-listeners = lib.any (
          p: (p.port == null || p.port == 443) && (p.host == null || p.host == fleet.edge)
        ) fleet.public;
        inherit (review) forwards;
        calls-out = review.callsOut;
      }
    );

  eligibleRefusals =
    fleet: eligible:
    lib.concatLists (
      lib.mapAttrsToList (
        name: review:
        let
          opened = filter (c: elem c waivable) review.waives;
          refuse = hit: map (c: "${name} is never eligible: ${c}") (subtractLists opened hit);
        in
        if review.kind == "site" then
          if elem name fleet.sites then
            refuse (siteClasses fleet name review)
          else
            [ "${name} is not a sam.fleet.sites name" ]
        else if fleet.listeners ? ${name} then
          refuse (classes fleet name review)
        else
          [ "${name} is not a sam.fleet.listeners name" ]
      ) eligible
    );

  fields = [
    "listeners"
    "version"
  ];

  selectionRefusals =
    fleet: eligible: selection:
    let
      names = selection.listeners;
      named = builtins.isList names && lib.all builtins.isString names;
      unknown = subtractLists fields (attrNames selection);
      missing = subtractLists (attrNames selection) fields;
    in
    if !builtins.isAttrs selection then
      [ "selection: not an object" ]
    else if unknown != [ ] || missing != [ ] then
      [
        "selection: fields must be exactly ${toString fields}, unknown ${toString unknown}, missing ${toString missing}"
      ]
    else
      lib.optional (selection.version != 1) "selection: version must be 1"
      ++ (
        if !named then
          [ "selection: listeners must be a list of names" ]
        else
          map (n: "selection: ${n} listed more than once") (
            lib.unique (filter (n: lib.count (m: m == n) names > 1) names)
          )
          ++ map (
            n:
            if !(fleet.listeners ? ${n}) then
              "selection: ${n} is not a sam.fleet.listeners name"
            else
              "selection: ${n} is not on the eligible list"
          ) (filter (n: !(eligible ? ${n})) (lib.unique names))
      );

  refusals =
    {
      config,
      selection ? null,
    }:
    let
      fleet = config.sam.fleet;
      inherit (config.homelab.artex) eligible;
    in
    eligibleRefusals fleet eligible
    ++ lib.optionals (selection != null) (selectionRefusals fleet eligible selection);

  tuple =
    fleet: name:
    let
      l = fleet.listeners.${name};
    in
    {
      listener = name;
      scheme = lib.head (lib.splitString "://" l.url);
      name = l.dnsName;
      inherit (fleet.hosts.${l.host}) address;
      inherit (l) port;
      protocol = l.proto;
    };

  siteTuple = fleet: name: {
    site = name;
    scheme = "https";
    name = "${name}.${fleet.domain}";
    inherit (fleet.hosts.${fleet.edge}) address;
    port = 443;
    protocol = "tcp";
  };
in
{
  inherit refusals waivable;

  resolve =
    args@{ config, selection }:
    let
      refused = refusals args;
      fleet = config.sam.fleet;
      inherit (config.homelab.artex) eligible;
      pick = name: if eligible.${name}.kind == "site" then siteTuple fleet name else tuple fleet name;
    in
    if refused != [ ] then
      throw "artex-scope: ${concatStringsSep "; " refused}"
    else
      map pick (lib.sort lib.lessThan selection.listeners);
}
