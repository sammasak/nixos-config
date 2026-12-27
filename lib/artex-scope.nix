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

  marked = {
    egress-proxy = [ "github-egress" ];
    model-endpoint = [
      "gateway-api"
      "llm-gateway"
      "paddock-asus"
    ];
    assessor = [
      "artex"
      "artex-metrics"
      "artex-ui"
    ];
    get-writes = [ "ntfy" ];
  };

  siteUpstreams = {
    artex = [
      "authentik"
      "artex-ui"
    ];
    auth = [ "authentik" ];
    chat = [ "assistant" ];
    grafana = [
      "authentik"
      "grafana"
    ];
    herman = [ ];
    llm-gateway = [ "gateway-api" ];
    ntfy = [ "ntfy" ];
    otlp = [ "alloy-otlp" ];
  };

  waivable = [
    "edge"
    "edge-site"
    "fixed-relay"
    "served-beyond-listeners"
  ];

  known = fleet: name: fleet.listeners ? ${name} || elem name fleet.sites;

  target =
    fleet: name:
    if elem name fleet.sites then
      {
        host = fleet.edge;
        port = 443;
        proto = "tcp";
        scheme = "https";
        dnsName = "${name}.${fleet.domain}";
      }
    else
      let
        l = fleet.listeners.${name};
      in
      {
        inherit (l)
          host
          port
          proto
          dnsName
          ;
        scheme = lib.head (lib.splitString "://" l.url);
      };

  classes =
    fleet: name: review:
    let
      l = target fleet name;
      site = elem name fleet.sites;
      caches = attrNames (filterAttrs (_: h: h.storeCacheKey != null) fleet.hosts);
    in
    attrNames (
      filterAttrs (_: hit: hit) (
        lib.mapAttrs (_: names: elem name names) marked
        // {
          get-writes = elem name marked.get-writes || review.writesOnGet;
          fixed-relay = site && siteUpstreams.${name} or [ ] != [ ];
          unlisted-site = site && !(siteUpstreams ? ${name});
          store-cache = elem name (map (h: "store-cache-${h}") caches);
          edge = l.host == fleet.edge;
          edge-site = site;
          served-beyond-listeners = lib.any (
            p: (p.port == null || p.port == l.port) && (p.host == null || p.host == l.host)
          ) fleet.public;
          unserved-site =
            site && !lib.any (p: p.host == l.host && p.port == l.port && p.proto == l.proto) fleet.public;
          not-tcp = l.proto != "tcp";
          zero-port = l.port == 0;
          inherit (review) forwards;
          calls-out = review.callsOut;
        }
      )
    );

  entryRefusals =
    fleet: name: review:
    let
      hit = classes fleet name review;
      site = elem name fleet.sites;
      waived = lib.optionals site (lib.intersectLists waivable review.waives);
    in
    map (c: "${name} is never eligible: ${c}") (subtractLists waived hit)
    ++ map (c: "${name} waives ${c}, which no entry may waive") (subtractLists waivable review.waives)
    ++ map (c: "${name} waives ${c}, which only a sam.fleet.sites name may waive") (
      lib.optionals (!site) (lib.intersectLists waivable review.waives)
    )
    ++ map (c: "${name} waives ${c}, which it is not refused for") (subtractLists hit waived)
    ++ lib.optional (
      lib.unique review.waives != review.waives
    ) "${name} names a class in waives more than once";

  eligibleRefusals =
    fleet: eligible:
    lib.concatLists (
      lib.mapAttrsToList (
        name: review:
        if known fleet name then
          entryRefusals fleet name review
        else
          [ "${name} is not a sam.fleet.listeners name or a sam.fleet.sites one" ]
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
            if !known fleet n then
              "selection: ${n} is not a sam.fleet.listeners name or a sam.fleet.sites one"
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
      l = target fleet name;
    in
    {
      listener = name;
      inherit (l) scheme port;
      name = l.dnsName;
      inherit (fleet.hosts.${l.host}) address;
      protocol = l.proto;
    };
in
{
  inherit refusals siteUpstreams;

  resolve =
    args@{ config, selection }:
    let
      refused = refusals args;
    in
    if refused != [ ] then
      throw "artex-scope: ${concatStringsSep "; " refused}"
    else
      map (tuple config.sam.fleet) (lib.sort lib.lessThan selection.listeners);
}
