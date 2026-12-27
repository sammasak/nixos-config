# A host's memory budget, stated once (nixos-config#354): its RAM, the hard caps of the units that can grow without
# bound, and the floors of the services that must keep answering, applied to the units here. Evaluation fails when
# every MemoryMax on the host's services and slices, set here or by any module, plus the floors exceeds the RAM; a
# service in a slice with a sized cap counts through its slice.
# The kernel, page tables and the zram store are in no cgroup and not in the sum: the budget says what is left for them.
{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.sam.memory;
  size = types.strMatching "[0-9]+[KMG]?";
  bytes =
    v:
    let
      m = builtins.match "([0-9]+)([KMG]?)" v;
    in
    lib.toInt (builtins.elemAt m 0)
    * {
      "" = 1;
      K = 1024;
      M = 1048576;
      G = 1073741824;
    }
    .${builtins.elemAt m 1};
  # "user.slice" -> systemd.slices.user.sliceConfig, "nix-daemon.service" -> systemd.services.nix-daemon.serviceConfig
  unit =
    name: settings:
    let
      m = builtins.match "(.+)[.](service|slice)" name;
      base = builtins.elemAt m 0;
    in
    if m == null then
      throw "sam.memory: ${name} is neither a .service nor a .slice"
    else if builtins.elemAt m 1 == "service" then
      { services.${base}.serviceConfig = settings; }
    else
      { slices.${base}.sliceConfig = settings; };
  capped = lib.mapAttrs (
    _: c:
    {
      MemoryMax = c.max;
    }
    // lib.optionalAttrs (c.high != null) { MemoryHigh = c.high; }
    // lib.optionalAttrs (c.swapMax != null) { MemorySwapMax = c.swapMax; }
  ) cfg.caps;
  # a service in a slice with a sized cap is held by it, and the slice is counted instead
  inCappedSlice =
    u:
    builtins.match "[0-9]+[KMG]?" (
      toString (
        config.systemd.slices.${
          lib.removeSuffix ".slice" (u.serviceConfig.Slice or "")
        }.sliceConfig.MemoryMax or ""
      )
    ) != null;
  # every cap on the host, so one a module adds later is counted too
  allCaps = lib.filterAttrs (_: v: v != null) (
    lib.mapAttrs' (n: u: lib.nameValuePair "${n}.service" (u.serviceConfig.MemoryMax or null)) (
      lib.filterAttrs (_: u: !inCappedSlice u) config.systemd.services
    )
    // lib.mapAttrs' (
      n: u: lib.nameValuePair "${n}.slice" (u.sliceConfig.MemoryMax or null)
    ) config.systemd.slices
  );
  unsized = lib.attrNames (
    lib.filterAttrs (_: v: builtins.match "[0-9]+[KMG]?" (toString v) == null) allCaps
  );
  caps = lib.foldl' (s: v: s + bytes (toString v)) 0 (
    lib.attrValues (
      lib.filterAttrs (
        n: _: !lib.elem n unsized && !cfg.expendable ? ${n} && !cfg.transient ? ${n}
      ) allCaps
    )
  );
  notOneshot = lib.filter (
    n:
    (config.systemd.services.${lib.removeSuffix ".service" n}.serviceConfig.Type or null) != "oneshot"
  ) (lib.attrNames cfg.transient);
  unexpendable = lib.attrNames (
    lib.filterAttrs (
      _: u: cfg.expendable ? ${u.serviceConfig.Slice or ""} && (u.serviceConfig.OOMScoreAdjust or 0) <= 0
    ) config.systemd.services
  );
  floors = lib.foldl' (s: f: s + bytes f) 0 (lib.attrValues cfg.floors);
  mib = b: "${toString (b / 1048576)}M";
  oomdKilled = lib.filterAttrs (n: _: !lib.hasPrefix "system-" n) cfg.expendable;
in
{
  options.sam.memory = {
    ram = mkOption {
      type = types.nullOr size;
      default = null;
      description = "The RAM the budget divides: MemTotal, rounded down.";
    };
    caps = mkOption {
      default = { };
      description = "Hard caps by unit name (*.service or *.slice): MemoryMax, and optionally MemoryHigh and MemorySwapMax.";
      type = types.attrsOf (
        types.submodule {
          options = {
            max = mkOption {
              type = size;
              description = "The unit's MemoryMax, the hard cap counted in the budget's sum.";
            };
            high = mkOption {
              type = types.nullOr size;
              default = null;
              description = "The unit's MemoryHigh, where the kernel starts reclaiming and throttling it; null sets none.";
            };
            swapMax = mkOption {
              type = types.nullOr size;
              default = null;
              description = "The unit's MemorySwapMax; null sets none (the systemd default, no swap limit).";
            };
          };
        }
      );
    };
    expendable = mkOption {
      type = types.attrsOf types.str;
      default = { };
      example = {
        "environments.slice" = "the workers' slots, running only while the owner is away";
      };
      description = "Slices left out of the sum, by name, each with the reason it may take the room the other caps count on: every service in one runs at an OOMScoreAdjust above 0, so when the host runs out the kernel kills there first, and the floors still hold. Together they may exceed what the caps leave, so each outside system.slice is ManagedOOMMemoryPressure=kill: systemd-oomd kills inside it once its memory pressure holds above oomd's limit, before the host thrashes into the kernel's global OOM. A system-*.slice (system-nixwork, nix-daemon's) is left to the kernel: oomd stays out of system.slice, where an oomd kill of nix-daemon would abort every build and deploy.";
    };
    transient = mkOption {
      type = types.attrsOf types.str;
      default = { };
      example = {
        "db-migrate.service" = "runs once before the database's server starts, never beside it";
      };
      description = "Oneshot services left out of the sum, by name, each with the reason it never runs beside the steady state the caps count: a short job that runs before the services it serves start, or apart from them. Their MemoryMax still applies to them; the budget's message names them, and a listed unit that is not Type=oneshot fails evaluation.";
    };
    floors = mkOption {
      type = types.attrsOf size;
      default = { };
      description = "MemoryMin by service name; system.slice gets their sum, as a child's floor holds only under its parent's.";
    };
  };

  config = lib.mkIf (cfg.ram != null) {
    systemd = lib.mkMerge (
      lib.mapAttrsToList unit capped
      ++ lib.mapAttrsToList (n: f: unit n { MemoryMin = f; }) cfg.floors
      ++ lib.mapAttrsToList (n: _: unit n { ManagedOOMMemoryPressure = "kill"; }) oomdKilled
      ++ lib.optional (cfg.floors != { }) { slices.system.sliceConfig.MemoryMin = mib floors; }
    );

    assertions = [
      {
        assertion = caps + floors <= bytes cfg.ram;
        message = "sam.memory on ${config.networking.hostName}: the caps (${mib caps}: ${
          lib.concatStringsSep ", " (lib.mapAttrsToList (n: v: "${n} ${toString v}") allCaps)
        }) plus the floors (${mib floors}) exceed the RAM (${cfg.ram}); with every capped unit at its MemoryMax the floors could not be kept. Lower a cap or a floor. Not counted, as expendable: ${toString (lib.attrNames cfg.expendable)}; as transient oneshots: ${
          lib.concatStringsSep "; " (lib.mapAttrsToList (n: r: "${n} (${r})") cfg.transient)
        }.";
      }
      {
        assertion = notOneshot == [ ];
        message = "sam.memory on ${config.networking.hostName}: sam.memory.transient lists ${toString notOneshot}, which is not a Type=oneshot service; only a short oneshot may leave the sum.";
      }
      {
        assertion = unexpendable == [ ];
        message = "sam.memory on ${config.networking.hostName}: ${toString unexpendable} runs in an expendable slice at an OOMScoreAdjust of 0 or less; set one above 0, so the kernel kills there first.";
      }
      {
        assertion = oomdKilled == { } || config.systemd.oomd.enable;
        message = "sam.memory on ${config.networking.hostName}: ${toString (lib.attrNames oomdKilled)} rely on systemd-oomd to be killed under pressure before the host thrashes; enable systemd.oomd.";
      }
      {
        assertion = unsized == [ ];
        message = "sam.memory on ${config.networking.hostName}: ${toString unsized} has a MemoryMax the budget cannot size (want bytes with K, M or G).";
      }
      {
        assertion = lib.all (n: lib.hasSuffix ".service" n) (lib.attrNames cfg.floors);
        message = "sam.memory on ${config.networking.hostName}: floors are for services in system.slice, whose MemoryMin is their sum; ${toString (lib.attrNames cfg.floors)}.";
      }
    ]
    ++ lib.concatLists (
      lib.mapAttrsToList (n: c: [
        {
          assertion = c.high == null || bytes c.high < bytes c.max;
          message = "sam.memory on ${config.networking.hostName}: ${n} MemoryHigh ${toString c.high} must be below its MemoryMax ${c.max}, so it is throttled before it is killed.";
        }
        {
          # zram is charged to no cgroup: a swap cap above a quarter of the cap hides that much more from the budget
          assertion = c.swapMax == null || bytes c.swapMax * 4 <= bytes c.max;
          message = "sam.memory on ${config.networking.hostName}: ${n} MemorySwapMax ${toString c.swapMax} is above a quarter of its MemoryMax ${c.max}.";
        }
      ]) cfg.caps
    );
  };
}
