# Port-scoping rules for the NixOS firewall, emitted for BOTH backends: nftables reads only `extraInputRules`, iptables
# only `extraCommands` (nftables asserts it empty, hence the guard), so a rule written for one is silently inert on the
# other. Scoped ports stay out of `allowedTCPPorts`, which accepts from any source.
lib:
let
  inherit (lib)
    concatMapStrings
    concatStringsSep
    head
    length
    optional
    optionalString
    ;

  # A single port renders bare, not `{ 22 }`: braces would rewrite every host's firewall rules.
  nftSet = xs: if length xs == 1 then head xs else "{ ${concatStringsSep ", " xs} }";
  publicOn = host: lib.filter (p: p.host == null || p.host == host);
  opens = e: p: p.port == e.port && p.proto == e.proto;
  reaches =
    fleet: caller: e:
    e.host == caller
    || lib.elem caller e.from
    || lib.any (p: p.interface == null && opens e p) (publicOn e.host fleet.public);
in
{
  inherit publicOn opens reaches;

  insideNames =
    fleet: caller:
    lib.filterAttrs (
      _: e: e.proto == "tcp" && !fleet.hosts.${e.host}.sleeps && reaches fleet caller e
    ) (fleet.listeners // { inherit (fleet) ntfy; });

  # Does one rendered command let traffic in on any port? An unreadable accept target fails closed; a RETURN out of
  # nixos-fw or INPUT admits (INPUT's policy accepts), as does -F/-X/-P on INPUT, nixos-fw* or no chain (every chain).
  # Non-negated `-i lo` (nixos-fw accepts lo anyway), forwarding chains and nat/mangle/raw (no listener) are skipped.
  admitting =
    backend: l:
    let
      c = lib.replaceStrings [ "'" "\"" ] [ "" "" ] l;
      ws = "(^|.*[[:space:]])";
      has = re: builtins.match "${ws}${re}([[:space:]].*|$)" c != null;
      target = t: has "(-j|-g|--jump|--goto)([[:space:]]+|=)?(${t})";
      chain = builtins.match "${ws}(-[FXP]|--flush|--delete-chain|--policy)([[:space:]]+([^-[:space:]][^[:space:]]*))?([[:space:]].*|$)" c;
      chainName = if chain == null then null else lib.elemAt chain 3;
    in
    if backend == "iptables" then
      !has "(-t[[:space:]]+(nat|mangle|raw)|-[AIDRFX][[:space:]]+(FORWARD|nixos-filter-forward))"
      && !(has "(-i|--in-interface)[[:space:]]+lo" && !lib.hasInfix "!" c)
      && (
        target "nixos-fw-accept|ACCEPT|[$][^[:space:]]*"
        || has "(-g|--goto)([[:space:]]+|=)?[^[:space:]]+"
        || has "(-[AI]|--append|--insert)[[:space:]]+(nixos-fw|INPUT)" && target "RETURN"
        || has "(-[DR]|--delete|--replace)" && lib.hasInfix "nixos-fw" c
        || has "(-[DR]|--delete|--replace)[[:space:]]+(INPUT|nixos-fw[^[:space:]]*)[[:space:]]+[0-9]+"
        ||
          chain != null && (chainName == null || chainName == "INPUT" || lib.hasPrefix "nixos-fw" chainName)
      )
    else
      builtins.match "[[:space:]]*#.*" l == null
      && builtins.match "(.*[[:space:];])?accept([[:space:];].*)?" l != null
      && builtins.match "[[:space:]]*iifname \"lo\" .*" l == null;

  # `nftComment` and `dropOthers` land in the nftables output only. The assert matters: under firewalld neither output
  # is read and the scoping would vanish silently.
  mkDualBackendFirewall =
    {
      nftComment,
      ports,
      sources,
      interfaces,
      backend,
      proto ? "tcp",
      dropOthers ? false,
    }:
    assert backend == "iptables" || backend == "nftables";
    let
      portSet = nftSet (map toString ports);
    in
    {
      extraInputRules =
        concatStringsSep "\n" (
          [ "# ${nftComment}" ]
          ++ map (iface: ''iifname "${iface}" ${proto} dport ${portSet} accept'') interfaces
          ++ [ "ip saddr ${nftSet sources} ${proto} dport ${portSet} accept" ]
          ++ optional dropOthers "${proto} dport ${portSet} drop"
        )
        + "\n";

      extraCommands = optionalString (backend == "iptables") (
        concatMapStrings (
          port:
          concatMapStrings (
            iface:
            "ip46tables -w -A nixos-fw -i ${iface} -p ${proto} --dport ${toString port} -j nixos-fw-accept\n"
          ) interfaces
          + concatMapStrings (
            src: "iptables -w -A nixos-fw -s ${src} -p ${proto} --dport ${toString port} -j nixos-fw-accept\n"
          ) sources
        ) ports
      );
    };
}
