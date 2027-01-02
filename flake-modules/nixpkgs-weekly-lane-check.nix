{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  unit = lenovo.systemd.services.nixpkgs-weekly-lane.serviceConfig;
  timer = lenovo.systemd.timers.nixpkgs-weekly-lane.timerConfig;
  hm = lenovo.home-manager.users.lukas.systemd.user;
  script = builtins.readFile ../modules/programs/cli/flake-update/default.nix;
  discard = builtins.unsafeDiscardStringContext;
  expect = name: ok: lib.assertMsg ok "nixpkgs-weekly-lane: ${name}";
  inputs = lenovo.homelab.nixpkgsWeeklyLane.inputs;
  app = lenovo.systemd.services.input-bump-lane;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixpkgs-weekly-lane =
          assert expect "a lenovo deploy never stops or starts a running lane (#2424)" (
            !lenovo.systemd.services.nixpkgs-weekly-lane.restartIfChanged
            && (inputs == [ ] || !app.restartIfChanged)
          );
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
              && lib.hasInfix "branch=''\${4:-lane/nixpkgs-$(date +%G-W%V)}" script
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
            "one input-bump-lane run, Tue..Fri 11:00, bumps at most one app pin: every listed input is pinned by rev in flake.nix; its first condition is nixpkgs-weekly's window check, open Mon-Fri 08:30 to 12:00 so its 9 h bound ends by msi's 21:00 off, then the nixpkgs lane's two reachability conditions; it gets the nixpkgs lane's limits"
            (
              inputs != [ ]
              && lib.all (
                i:
                lib.any (l: builtins.match " *${i}\\.url = \"git\\+[^\"]*[?&]rev=[0-9a-f]{40}\";" l != null) (
                  lib.splitString "\n" (builtins.readFile ../flake.nix)
                )
              ) inputs
              && app.serviceConfig.ExecStart == "${unit.ExecStart} --inputs ${lib.concatStringsSep " " inputs}"
              && lib.length app.serviceConfig.ExecCondition == 3
              && lib.hasSuffix "/bin/nixpkgs-weekly window 'Mon-Fri 08:30' 'Sat,Sun 11:00' '*-*-* 12:00'" (
                lib.head app.serviceConfig.ExecCondition
              )
              && lib.tail app.serviceConfig.ExecCondition == unit.ExecCondition
              && app.serviceConfig.TimeoutStartSec == "9h"
              && unit.TimeoutStartSec == "9h"
              && lib.all (k: app.serviceConfig.${k} == unit.${k}) [
                "MemoryMax"
                "MemorySwapMax"
                "Slice"
                "User"
              ]
              && lenovo.systemd.timers.input-bump-lane.timerConfig.OnCalendar == "Tue..Fri 11:00"
              && !(lib.any (i: lenovo.systemd.services ? "input-bump-lane-${i}") inputs)
            );
          assert expect
            "the update script copies the lane's flake.nix at the lane's base, locks it as its positional flake and pushes the lane's branch; the lane refuses any pushed flake.nix other than its own"
            (
              lib.hasInfix ''worktree add -q --detach "$tree" "$base"'' script
              && lib.hasInfix ''cp "$flake" "$tree/flake.nix"'' script
              && lib.hasInfix "\n        nix flake lock \"$tree\"\n" script
            );
          pkgs.runCommand "nixpkgs-weekly-lane"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
                pkgs.nix
              ];
            }
            ''
              cp ${../scripts/gate_probe.py} gate_probe.py
              PYTHONPATH=$PWD python3 ${../scripts/test-flake-update.py} ${toString hm.services.nixos-config-flake-update.Service.ExecStart}
              PYTHONPATH=$PWD python3 ${../scripts/test-nixpkgs-weekly-lane.py} ${
                lib.getExe (pkgs.callPackage ../pkgs/nixpkgs-weekly-lane/package.nix { })
              } ${../scripts/fixtures/nixpkgs-weekly-lane/archive-fail.json}
              touch $out
            '';
      };
    };
}
