{ lib, pkgs }:
let
  envNames = [
    "ARTEX_EDGE_PEERS"
    "ARTEX_EDGE_USERS"
    "ARTEX_EDGE_USER_HEADER"
    "ARTEX_INTENT_BUDGET_TOKENS"
    "ARTEX_INTENT_BUDGET_TURNS"
    "ARTEX_JWT_KEY_DIR"
    "ARTEX_LLM_BASE_URL"
    "ARTEX_LLM_MODEL"
    "ARTEX_LLM_PROVIDER"
    "ARTEX_METRICS_ADDR"
    "ARTEX_PG_DSN"
    "ARTEX_SKILL_DIR"
    "ARTEX_TASK_BUDGET_TOKENS"
    "ARTEX_TASK_BUDGET_TURNS"
    "LOCALE_ARCHIVE"
    "NORMA_DISABLE_RIPGREP"
    "PATH"
    "TZDIR"
  ];
  managerNames = [
    "LOCALE_ARCHIVE"
    "PATH"
    "TZDIR"
  ];
  execStart = "${lib.getExe pkgs.artex} -addr 10.234.0.2:8787 -data /var/lib/artex/data -proxy= -exec-uid -1";
  sorted = name: list: pkgs.writeText name (lib.concatLines (lib.sort lib.lessThan list));
  golden = {
    env = sorted "artex-env" envNames;
    manager = sorted "artex-manager" managerNames;
  };
  render =
    v:
    if lib.isDerivation v then
      v.name
    else if builtins.isPath v then
      (if toString v == toString pkgs.path then "<host nixpkgs>" else toString v)
    else if builtins.isAttrs v then
      lib.mapAttrs (_: render) v
    else if builtins.isList v then
      map render v
    else if builtins.isFunction v then
      "<function>"
    else
      v;
  definition =
    container:
    lib.mapAttrs
      (
        _: v:
        let
          t = builtins.tryEval v;
        in
        if t.success then render t.value else "<unset>"
      )
      (
        removeAttrs container [
          "config"
          "path"
        ]
      );
  jq = lib.getExe pkgs.jq;
  startVars = [
    "EXTRA_NSPAWN_FLAGS"
    "FLAKE"
    "HOST_ADDRESS"
    "HOST_ADDRESS6"
    "HOST_BRIDGE"
    "HOST_PORT"
    "INSTANCE"
    "INTERFACES"
    "LOCAL_ADDRESS"
    "LOCAL_ADDRESS6"
    "LOCAL_MAC_ADDRESS"
    "MACVLANS"
    "NETWORK_NAMESPACE_PATH"
    "PRIVATE_NETWORK"
    "PRIVATE_USERS"
    "SYSTEM_PATH"
    "root"
  ];
  normalise = "sed -E 's|/nix/store/[a-z0-9]{32}-|/nix/store/@hash@-|g'";
in
rec {
  args =
    c:
    toString [
      c.containers.artex.config.system.build.etc
      (pkgs.writeText "artex-container.json" (builtins.toJSON (definition c.containers.artex)))
      c.system.build.etc
      (builtins.unsafeDiscardStringContext (toString c.containers.artex.path))
    ];
  script = ''
    rendered() {
      s=$1/etc/systemd
      u=$s/system/artex.service
      bad=0
      grep '^Environment=' "$u" | sed -E 's/^Environment="?([A-Za-z_][A-Za-z0-9_]*)=.*/\1/' | sort > names
      diff -u ${golden.env} names || { echo "rendered: Environment names"; bad=1; }
      if grep -qE '^(EnvironmentFile|PassEnvironment)=' "$u"; then echo "rendered: EnvironmentFile or PassEnvironment"; bad=1; fi
      if [ "$(grep '^ExecStart=' "$u")" != ${lib.escapeShellArg "ExecStart=${execStart}"} ]; then echo "rendered: ExecStart"; bad=1; fi
      find -L "$s" -mindepth 1 -type d -printf '%P\n' | LC_ALL=C sort > dirs
      diff -u ${./artex-systemd-dirs.txt} dirs || { echo "rendered: systemd directories"; bad=1; }
      if cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | grep -q '^DefaultEnvironment='; then echo "rendered: DefaultEnvironment"; bad=1; fi
      cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | sed -n 's/^ManagerEnvironment=//p' | tr ' ' '\n' | sed '/^$/d; s/=.*//' | sort > manager
      diff -u ${golden.manager} manager || { echo "rendered: ManagerEnvironment names"; bad=1; }
      if [ "$(ls "$s"/system-environment-generators)" != env-generator ]; then echo "rendered: environment generators"; bad=1; fi
      ${jq} -S . "$2" > container.json
      diff -u ${./artex-container.json} container.json || { echo "rendered: container definition"; bad=1; }
      sed "s|^SYSTEM_PATH=$4\$|SYSTEM_PATH=@path@|" "$3/etc/nixos-containers/artex.conf" > artex.conf
      diff -u ${./artex.conf} artex.conf || { echo "rendered: artex.conf"; bad=1; }
      h=$3/etc/systemd
      for u in container@.service container@artex.service; do
        echo "== $u"
        cat "$h/system/$u"
        for x in $(grep -oE '^Exec[A-Za-z]*=[-@+!:]*/nix/store/[^ ]+' "$h/system/$u" | sed -E 's/^[^=]*=[-@+!:]*//' | sort -u); do
          echo "== $u $x"
          cat "$x"
        done
      done | sed -E 's|/nix/store/[a-z0-9]{32}-|/nix/store/@hash@-|g' > units
      diff -u ${./artex-units.txt} units || { echo "rendered: container units"; bad=1; }
      for d in system/container@artex.service.d system/container@.service.d system/service.d system.control system.attached; do
        if [ -n "$(find -L "$h/$d" -mindepth 1 2>/dev/null)" ]; then find -L "$h/$d" -mindepth 1; echo "rendered: container drop-ins"; bad=1; fi
      done
      find -H "$h/system" \( -name 'container@artex*' -o -lname '*container@artex*' -o -name 'container@.service' -o -lname '*container@.service' \) -printf '%P -> %l\n' | sed -E 's|/nix/store/[a-z0-9]{32}-|/nix/store/@hash@-|g' | LC_ALL=C sort > unit-names
      diff -u ${./artex-unit-names.txt} unit-names || { echo "rendered: container unit names"; bad=1; }
      for g in system-generators system-environment-generators user-generators user-environment-generators; do
        if [ -e "$h/$g" ]; then find -L "$h/$g" -mindepth 1 -printf "$g/%P\n"; fi
      done | LC_ALL=C sort | while read -r n; do
        echo "$n -> $(readlink "$h/$n") $(LC_ALL=C ${normalise} "$h/$n" | sha256sum | cut -d' ' -f1)"
      done | ${normalise} | LC_ALL=C sort > generators
      if [ -n "$(LC_ALL=C comm -13 ${./artex-generators.txt} generators)" ]; then LC_ALL=C comm -13 ${./artex-generators.txt} generators; echo "rendered: host generators"; bad=1; fi
      if cat "$h"/system.conf "$h"/system.conf.d/* 2>/dev/null | grep -qE '^[[:space:]]*DefaultEnvironment[[:space:]]*='; then echo "rendered: host DefaultEnvironment"; bad=1; fi
      if cat "$h"/system.conf "$h"/system.conf.d/* 2>/dev/null | sed -n 's/^[[:space:]]*ManagerEnvironment[[:space:]]*=//p' | tr ' ' '\n' | sed 's/=.*//' | grep -qxF ${
        lib.concatMapStrings (v: " -e ${v}") startVars
      }; then echo "rendered: host ManagerEnvironment"; bad=1; fi
      if [ "$(${jq} -c keys "$h/generator-environment.json")" != '["PATH"]' ]; then echo "rendered: host generator environment"; bad=1; fi
      if cat "$3"/etc/tmpfiles.d/*.conf | grep -qE '^[^#[:space:]]+[[:space:]]+(/etc/systemd|/run/systemd/(system|transient|generator|attached))'; then echo "rendered: unit directories in tmpfiles"; bad=1; fi
      return $bad
    }
  '';
  check =
    c:
    pkgs.runCommandLocal "artex-rendered" { } ''
      ${script}
      rendered ${args c}
      touch $out
    '';
}
