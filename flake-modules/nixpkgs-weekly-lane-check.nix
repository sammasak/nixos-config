{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  unit = lenovo.systemd.services.nixpkgs-weekly-lane.serviceConfig;
  timer = lenovo.systemd.timers.nixpkgs-weekly-lane.timerConfig;
  hm = lenovo.home-manager.users.lukas.systemd.user;
  script = builtins.readFile ../modules/programs/cli/flake-update/default.nix;
  discard = builtins.unsafeDiscardStringContext;
  expect = name: ok: lib.assertMsg ok "nixpkgs-weekly-lane: ${name}";
  inputs = [
    "herman"
    "llm-gateway"
    "factum"
    "nix-audit"
    "paddock"
  ];
  app = i: lenovo.systemd.services."input-bump-lane-${i}";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixpkgs-weekly-lane =
          assert expect "lenovo runs the lane Mon 11:00, no catch-up" (
            timer.OnCalendar == "Mon 11:00" && timer.Persistent == false
          );
          assert expect "the lane skips while msi or acer does not answer, and never wakes either" (
            lib.length unit.ExecCondition == 2
            && lib.all (lib.hasInfix "/bin/deploy-due --reachable ") unit.ExecCondition
            && lib.hasSuffix " msi-ms7758" (lib.head unit.ExecCondition)
            && lib.hasSuffix " acer-swift" (lib.last unit.ExecCondition)
          );
          assert expect
            "the lane builds on msi, pulls on acer, asks acer's cache, as the owner with no new credential"
            (
              unit.User == "lukas"
              && lib.hasInfix " --builder msi-ms7758 --puller acer-swift --cache ${lenovo.sam.fleet.listeners.store-cache-acer-swift.url} " unit.ExecStart
              && unit.Slice == "system-nixwork.slice"
              && unit.MemoryMax == "2G"
            );
          assert expect
            "the lane runs #1645's branch-pushing script, the one lenovo's user service runs, and no timer of its own"
            (
              lib.hasInfix " --update ${discard (toString hm.services.nixos-config-flake-update.Service.ExecStart)} " (
                discard unit.ExecStart
              )
              && lib.hasInfix ''branch="pool/nixpkgs-$(date +%G-W%V)"'' script
              && lib.hasInfix ''origin "HEAD:refs/heads/$branch"'' script
              && lib.hasInfix ''nix flake update --flake "$tree" nixpkgs'' script
              && !(hm.timers ? nixos-config-flake-update)
            );
          assert expect
            "the lane archives the flake msi builds and acer pulls (github:<repo>/<sha>), so their private inputs come from lenovo's key"
            (
              lib.all
                (
                  h:
                  lib.hasInfix " --repo ${config.flake.nixosConfigurations.${h}.config.homelab.nixpkgsWeekly.repo} " unit.ExecStart
                )
                [
                  "msi-ms7758"
                  "acer-swift"
                ]
            );
          assert expect
            "each app input pinned in flake.nix has its lane: --input <input>, nixpkgs' lane's limits and conditions, Tue..Fri 11:00, one at a time in list order after the nixpkgs lane"
            (
              lenovo.homelab.nixpkgsWeeklyLane.inputs == inputs
              && lib.all (
                i:
                lib.any (l: builtins.match " *${i}\\.url = \"git\\+[^\"]*[?&]rev=[0-9a-f]{40}\";" l != null) (
                  lib.splitString "\n" (builtins.readFile ../flake.nix)
                )
              ) inputs
              && lib.all (
                i:
                let
                  u = (app i).serviceConfig;
                in
                lib.hasSuffix " --input ${i}" u.ExecStart
                && lib.removeSuffix " --input ${i}" u.ExecStart == unit.ExecStart
                && u.ExecCondition == unit.ExecCondition
                && u.MemoryMax == unit.MemoryMax
                && u.User == unit.User
                && lenovo.systemd.timers."input-bump-lane-${i}".timerConfig.OnCalendar == "Tue..Fri 11:00"
              ) inputs
              &&
                lib.imap0 (
                  n: i:
                  (app i).after
                  == [ "nixpkgs-weekly-lane.service" ] ++ map (j: "input-bump-lane-${j}.service") (lib.take n inputs)
                ) inputs == map (_: true) inputs
            );
          assert expect "the update script moves an app input's rev pin and pushes pool/<input>-<rev12>" (
            lib.hasInfix "branch=\"pool/$input-''\${rev:0:12}\"" script
            && lib.hasInfix ''sed -i "s/$old/$rev/g" "$tree/flake.nix"'' script
            && lib.hasInfix ''nix flake lock --flake "$tree"'' script
          );
          pkgs.runCommand "nixpkgs-weekly-lane" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-nixpkgs-weekly-lane.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/nixpkgs-weekly-lane/package.nix { })
            } ${../scripts/fixtures/nixpkgs-weekly-lane/archive-fail.json} > $out
            cat $out
          '';
      };
    };
}
