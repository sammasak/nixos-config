{ config, lib, ... }:
let
  hosts = lib.filterAttrs (_: c: c.services.devEnvironments.instances or { } != { }) (
    lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations
  );
  held = "held-by-the-host";
  secretish = s: lib.hasInfix "/run/secrets" s;
  hostSecretPaths =
    c:
    map (s: s.path) (lib.attrValues c.sops.secrets or { })
    ++ map (t: t.path) (lib.attrValues c.sops.templates or { });
  guestsOf =
    c:
    lib.mapAttrsToList (n: _: c.containers.${n} // { inherit n; }) c.services.devEnvironments.instances;
  perHost =
    h: c:
    let
      dev = c.services.devEnvironments;
      guests = guestsOf c;
      piKey = w: w.config.home-manager.users.${dev.user}.sam.pi.apiKey or null;
      takes = s: lib.filter (w: dev.egress.${s}.for dev.instances.${w.n}) guests;
      forbidden = hostSecretPaths c;
      env = w: w.config.environment.variables;
      placeholders = v: lib.all (w: !(env w ? ${v}) || (env w).${v} == held) guests;
      holds = v: s: map (w: w.n) (lib.filter (w: env w ? ${v}) guests) == map (w: w.n) (takes s);
      pi = takes "gateway";
      used = lib.filterAttrs (
        n: s: lib.any s.for (lib.attrValues dev.instances) || lib.elem n dev.hostEgress
      ) dev.egress;
      credentials = lib.concatLists (
        lib.mapAttrsToList (_: s: lib.mapAttrsToList (k: p: "${k}:${p}") s.secrets) used
      );
    in
    lib.concatMap (w: [
      {
        name = "${h}/${w.n}: no bind mount reaches /run/secrets or a host secret";
        ok = lib.all (
          m:
          !(
            secretish m || secretish w.bindMounts.${m}.hostPath || lib.elem w.bindMounts.${m}.hostPath forbidden
          )
        ) (lib.attrNames w.bindMounts);
      }
      {
        name = "${h}/${w.n}: no tmpfs, flag or guest file system names /run/secrets";
        ok =
          !lib.any secretish (
            w.tmpfs
            ++ w.extraFlags
            ++ lib.concatMap (f: [
              f.mountPoint
              (f.device or "")
            ]) (lib.attrValues w.config.fileSystems)
          );
      }
      {
        name = "${h}/${w.n}: the guest declares no sops secret";
        ok = w.config.sops.secrets or { } == { };
      }
    ]) guests
    ++ [
      {
        name = "${h}: CLAUDE_CODE_OAUTH_TOKEN is the placeholder, in each guest anthropic egress serves";
        ok = placeholders "CLAUDE_CODE_OAUTH_TOKEN" && holds "CLAUDE_CODE_OAUTH_TOKEN" "anthropic";
      }
      {
        name = "${h}: GH_TOKEN is the placeholder, in each guest github egress serves";
        ok = placeholders "GH_TOKEN" && holds "GH_TOKEN" "github";
      }
      {
        name = "${h}: every pi guest's pi key is the placeholder, and no other guest sets one";
        ok =
          pi != [ ]
          && lib.all (w: w.config.sam.profile.pi && piKey w == held) pi
          && lib.all (
            w:
            lib.elem (piKey w) [
              null
              held
            ]
          ) guests;
      }
      {
        name = "${h}: no guest's environment carries /run/secrets";
        ok = lib.all (w: !lib.any secretish (lib.attrValues (env w))) guests;
      }
      {
        name = "${h}: dev-env-egress loads exactly the egress secrets the instances use";
        ok =
          lib.sort lib.lessThan (c.systemd.services.dev-env-egress.serviceConfig.LoadCredential or [ ])
          == lib.sort lib.lessThan credentials;
      }
    ];
  results = lib.concatLists (lib.mapAttrsToList perHost hosts);
  failed = map (r: r.name) (lib.filter (r: !r.ok) results);
in
{
  x86Checks.worker-secret-boundary =
    { pkgs, ... }:
    assert lib.assertMsg (hosts != { }) "worker-secret-boundary: no host declares a worker instance";
    assert lib.assertMsg (failed == [ ]) "worker-secret-boundary: ${lib.concatStringsSep "; " failed}";
    pkgs.writeText "worker-secret-boundary" (lib.concatMapStrings (r: "ok ${r.name}\n") results);
}
