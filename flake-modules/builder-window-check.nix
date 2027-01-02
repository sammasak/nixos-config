{ config, lib, ... }:
let
  open = [
    "2026-12-14 08:30:00"
    "2026-12-16 08:30:00"
    "2026-12-16 12:00:00"
    "2026-12-18 20:59:59"
  ];
  shut = [
    "2026-12-13 23:59:59"
    "2026-12-14 08:29:59"
    "2026-12-16 08:29:59"
    "2026-12-16 21:00:00"
    "2026-12-16 21:00:01"
    "2026-12-16 23:00:00"
    "2026-12-18 21:00:00"
  ];
  weekend = {
    open = [
      "2026-12-19 11:00:00"
      "2026-12-19 12:00:00"
      "2026-12-20 20:59:59"
    ];
    shut = [
      "2026-12-19 10:59:59"
      "2026-12-19 21:00:00"
      "2026-12-20 10:00:00"
    ];
  };
  weekdays = {
    open = [ ];
    shut = [
      "2026-12-19 12:00:00"
      "2026-12-20 10:00:00"
    ];
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      target =
        host:
        let
          inherit (config.flake.nixosConfigurations.${host}.config.sam.fleet) builder builderHelper;
        in
        if host == builder then builderHelper else builder;
      duty =
        date: host:
        (config.flake.nixosConfigurations.${host}.extendModules {
          modules = [ { sam.fleet.hosts.${target host}.alwaysOnUntilOwnerSays = lib.mkForce date; } ];
        }).config;
      offDuty = duty null;
      onDuty = duty "2026-12-21";
      nixos = host: (offDuty host).systemd;
      conditions =
        host:
        lib.toList ((nixos host).services.nix-builder-window.serviceConfig.ExecCondition or [ ])
        ++ [
          "${pkgs.coreutils}/bin/true"
          "${pkgs.coreutils}/bin/true"
        ];
      condition = host: lib.elemAt (conditions host) 0;
      reach = host: lib.elemAt (conditions host) 1;
      builder =
        host: config.flake.nixosConfigurations.${host}.config.sam.fleet.hosts.${target host}.address;
      local =
        host: port: probe:
        if lib.hasSuffix " ${builder host} 22" probe then
          lib.removeSuffix " ${builder host} 22" probe + " 127.0.0.1 ${port}"
        else
          probe;
      reachLocal = host: port: local host port (reach host);
      duty24 = host: (onDuty host).systemd;
      dutyConditions =
        host: lib.toList ((duty24 host).services.nix-builder-window.serviceConfig.ExecCondition or [ ]);
      dutyUnit =
        host:
        pkgs.writeText "nix-builder-window-duty-${host}.service"
          (duty24 host).units."nix-builder-window.service".text;
      dutyCalendar = host: lib.toList (duty24 host).timers.nix-builder-window.timerConfig.OnCalendar;
      dutyCases =
        host:
        lib.concatMapStrings (t: ''
          ${lib.concatMapStrings (c: ''
            ${faketime} -f "${t}" ${local host "40022" c} || fail "${host} $TZ on duty: the window refused to open at ${t}"
          '') (dutyConditions host)}
          for c in ${lib.escapeShellArgs (dutyCalendar host)}; do
            next=$(${pkgs.systemd}/bin/systemd-analyze calendar --base-time="${t}" "$c" | sed -n 's/^ *Next elapse: [A-Za-z]* \([^ ]* [^ ]*\).*/\1/p')
            [[ -n "$next" && "$next" < "$(date -d '${t} 1 hour' '+%F %T')" || "$next" == "$(date -d '${t} 1 hour' '+%F %T')" ]] || fail "${host} $TZ on duty: no re-open within the hour after ${t} ($c next $next)"
          done
        '') (open ++ shut)
        + ''
          ${
            lib.boolToString (dutyConditions host != [ ])
          } || fail "${host} on duty: the window runs no ExecCondition"
          ${
            lib.boolToString (lib.all (c: lib.hasSuffix " ${builder host} 22" c) (dutyConditions host))
          } || fail "${host} on duty: an ExecCondition other than the builder's ssh probe could close the window"
          for c in ${lib.escapeShellArgs (dutyConditions host)}; do grep -qxF "ExecCondition=$c" ${dutyUnit host} || fail "${host} on duty: the unit does not run $c"; done
          if ${
            local host "40023" (lib.last ([ "${pkgs.coreutils}/bin/true" ] ++ dutyConditions host))
          }; then fail "${host} on duty: the window opened with the builder not answering"; fi
          ${
            lib.boolToString (!((duty24 host).timers ? nix-builder-window-close))
          } || fail "${host} on duty: a close timer withdraws the builder"
          ${
            lib.boolToString (!((duty24 host).services ? nix-builder-window-close))
          } || fail "${host} on duty: a close unit can withdraw the builder"
          grep -qxF 'RemainAfterExit=true' ${dutyUnit host} || fail "${host} on duty: a second start of an open window is not a no-op"
        '';
      nc = "${pkgs.netcat-openbsd}/bin/nc";
      wakes =
        host:
        let
          lenovo = config.flake.nixosConfigurations.lenovo.config;
          inherit (lenovo.sam.fleet) hosts;
        in
        lib.concatMap (t: lib.toList lenovo.systemd.timers.${t}.timerConfig.OnCalendar) (
          lib.filter (
            t:
            lib.hasSuffix "-wake" t
            && lib.hasInfix hosts.${target host}.power.mac (
              lenovo.systemd.services.${t}.serviceConfig.ExecStart or ""
            )
          ) (lib.attrNames lenovo.systemd.timers)
        );
      elapse = "${pkgs.systemd}/bin/systemd-analyze calendar --base-time='2026-12-14 00:00:00'";
      opensAfter =
        host:
        lib.zipLists (wakes host) (
          lib.toList (nixos host).timers.nix-builder-window.timerConfig.OnCalendar
        );
      unit =
        host:
        pkgs.writeText "nix-builder-window-${host}.service"
          (nixos host).units."nix-builder-window.service".text;
      close =
        host:
        pkgs.writeText "nix-builder-window-close-${host}.service"
          (nixos host).units."nix-builder-window-close.service".text;
      systemctl = host: "${(offDuty host).systemd.package}/bin/systemctl";
      persistent =
        host:
        lib.any (t: (nixos host).timers.${t}.timerConfig.Persistent or true != false) [
          "nix-builder-window"
          "nix-builder-window-close"
        ];
      faketime = "${pkgs.libfaketime}/bin/faketime";
      cfg = host: config.flake.nixosConfigurations.${host}.config;
      machines = host: map (m: { inherit (m) hostName maxJobs systems; }) (cfg host).nix.buildMachines;
      keys = host: (cfg host).users.users.nix-builder.openssh.authorizedKeys.keys;
      msiAt = (cfg "msi-ms7758").sam.fleet.hosts.msi-ms7758.address;
      shape = ''
        [ ${lib.escapeShellArg (builtins.toJSON (machines "msi-ms7758"))} = ${
          lib.escapeShellArg (
            builtins.toJSON [
              {
                hostName = builder "msi-ms7758";
                maxJobs = 1;
                systems = [ "x86_64-linux" ];
              }
            ]
          )
        } ] || fail "msi: its one build machine is not asus with 1 job and x86_64-linux only (asus emulates no aarch64, and holds one 5G job): ${lib.escapeShellArg (builtins.toJSON (machines "msi-ms7758"))}"
        ${
          lib.boolToString (
            lib.all (m: m.maxJobs == 2 && lib.elem "aarch64-linux" m.systems) (
              machines "lenovo" ++ machines "acer-swift"
            )
          )
        } || fail "lenovo, acer: msi no longer takes 2 jobs and aarch64-linux"
        ${
          lib.boolToString (
            lib.length (keys "asus-b460m") == 1
            && lib.all (
              k:
              lib.hasPrefix ''restrict,from="${msiAt}",command="'' k
              && lib.hasInfix "HEAVY_LOCK_WAIT_MAX=1 " k
              && lib.hasInfix "/bin/heavy-lane " k
            ) (keys "asus-b460m")
          )
        } || fail "asus: msi's nix-builder key is not msi's address alone, or its builds skip asus's heavy lane (heavy-lane, 1 s wait), so they could share nix-daemon's 6G with asus's own heavy job"
        ${
          lib.boolToString (!lib.any (lib.hasInfix "heavy-lane") (keys "msi-ms7758"))
        } || fail "msi: its clients' builds wait on msi's heavy lane"
      '';
      cases =
        host: days:
        lib.concatMapStrings (t: ''
          ${condition host} "${t}" || fail "${host} $TZ: closed at ${t}"
          ${faketime} -f "${t}" ${condition host} || fail "${host} $TZ: manual start refused at ${t}"
        '') (open ++ days.open)
        + lib.concatMapStrings (t: ''
          if ${condition host} "${t}"; then fail "${host} $TZ: open at ${t}"; fi
          if ${faketime} -f "${t}" ${condition host}; then fail "${host} $TZ: manual start opened at ${t}"; fi
        '') (shut ++ days.shut)
        + ''
          grep -qxF 'ExecCondition=${condition host}' ${unit host} || fail "${host}: the unit runs no ExecCondition on a start"
          ${lib.boolToString (lib.hasSuffix " ${builder host} 22" (reach host))} || fail "${host}: the second ExecCondition does not probe the builder's ssh port"
          [ "$(grep '^ExecCondition=' ${unit host})" = "$(printf 'ExecCondition=%s\nExecCondition=%s' '${condition host}' '${reach host}')" ] || fail "${host}: the reachability probe does not run after the time condition, so it could contact the builder outside its window"
          ${lib.boolToString (wakes host != [ ])} || fail "${host}: lenovo sends the builder no wake"
          ${lib.concatMapStrings (p: ''
            [[ "$(${elapse} ${lib.escapeShellArg p.fst} | sed -n 's/^ *Next elapse: //p')" < "$(${elapse} ${lib.escapeShellArg p.snd} | sed -n 's/^ *Next elapse: //p')" ]] || fail "${host}: the window first opens (${p.snd}) no later than the builder's wake (${p.fst}), so the probe refuses while it boots"
          '') (opensAfter host)}
          ${reachLocal host "40022"} || fail "${host}: the window refused to open with the builder answering"
          if ${reachLocal host "40023"}; then fail "${host}: the window opened with the builder not answering"; fi
          grep -qxF 'RemainAfterExit=true' ${unit host} || fail "${host}: a second start of an open window is not a no-op"
          ${lib.boolToString (!persistent host)} || fail "${host}: a window timer is Persistent"
          if grep -q '^Conflicts=' ${close host}; then fail "${host}: the close unit conflicts with the window, so the window's 21:00 start kills it (Result=signal, a failed unit)"; fi
          grep -qxF 'ExecStart=${systemctl host} stop nix-builder-window.service' ${close host} || fail "${host}: the close unit does not stop the window, which removes its machines link"
          for base in "2026-12-19 12:00:00" "2026-12-20 10:00:00" "2026-12-16 22:00:00"; do
            next=$(${pkgs.systemd}/bin/systemd-analyze calendar --base-time="$base" ${lib.escapeShellArg (nixos host).timers.nix-builder-window-close.timerConfig.OnCalendar} | sed -n 's/^ *Next elapse: [A-Za-z]* \([^ ]* [^ ]*\).*/\1/p')
            [[ -n "$next" && ! "$next" > "$(date -d "$base 1 day" '+%F %T')" ]] || fail "${host} $TZ: the close timer leaves a window opened at $base open past a day (next close $next, #2316)"
          done
        '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        builder-window = pkgs.runCommand "builder-window" { TZDIR = "${pkgs.tzdata}/share/zoneinfo"; } ''
          failed=0
          fail() { echo "FAIL $1"; failed=1; }
          ${nc} -lk 127.0.0.1 40022 &
          until ${nc} -z 127.0.0.1 40022; do sleep 0.1; done
          ${shape}
          for TZ in UTC Europe/Stockholm; do
            export TZ
            ${cases "lenovo" weekend}
            ${cases "acer-swift" weekend}
            ${dutyCases "lenovo"}
            ${dutyCases "acer-swift"}
            ${cases "msi-ms7758" weekdays}
            ${dutyCases "msi-ms7758"}
          done
          kill %1
          [ $failed = 0 ] || exit 1
          echo "PASS (UTC, Europe/Stockholm), lenovo and acer to msi (2 jobs, aarch64 too), msi to asus (1 job, x86_64 only, inside asus's heavy lane): open Mon-Fri 08:30-20:59, and to msi Sat and Sun 11:00-20:59 (first at 11:10), only while the builder answers on its ssh port (probed after the time condition), first opened after the builder's wake, shut at 21:00, before 08:30 and, to asus, at weekends, by timer or manual start; the close timer fires every day, so a window opened on a weekend shuts within a day (#2316); timers not Persistent; the close unit stops the window and conflicts with nothing, so it cannot end failed. With the builder on duty (alwaysOnUntilOwnerSays): open at every one of those times while it answers, re-opened within the hour, no close unit or timer"
          touch $out
        '';
      };
    };
}
