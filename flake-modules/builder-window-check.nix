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
    "2026-12-19 12:00:00"
    "2026-12-20 10:00:00"
  ];
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      nixos = host: config.flake.nixosConfigurations.${host}.config.systemd;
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
        host:
        let
          inherit (config.flake.nixosConfigurations.${host}.config.sam.fleet) hosts builder;
        in
        hosts.${builder}.address;
      reachLocal =
        host: port:
        if lib.hasSuffix " ${builder host} 22" (reach host) then
          lib.removeSuffix " ${builder host} 22" (reach host) + " 127.0.0.1 ${port}"
        else
          reach host;
      nc = "${pkgs.netcat-openbsd}/bin/nc";
      wakes =
        let
          lenovo = config.flake.nixosConfigurations.lenovo.config;
          inherit (lenovo.sam.fleet) hosts builder;
        in
        map (t: lenovo.systemd.timers.${t}.timerConfig.OnCalendar) (
          lib.filter (
            t:
            lib.hasSuffix "-wake" t
            && lib.hasInfix hosts.${builder}.power.mac (
              lenovo.systemd.services.${t}.serviceConfig.ExecStart or ""
            )
          ) (lib.attrNames lenovo.systemd.timers)
        );
      elapse = "${pkgs.systemd}/bin/systemd-analyze calendar --base-time='2026-12-14 00:00:00'";
      firstOpen =
        host: lib.head (lib.toList (nixos host).timers.nix-builder-window.timerConfig.OnCalendar);
      unit =
        host:
        pkgs.writeText "nix-builder-window-${host}.service"
          (nixos host).units."nix-builder-window.service".text;
      close =
        host:
        pkgs.writeText "nix-builder-window-close-${host}.service"
          (nixos host).units."nix-builder-window-close.service".text;
      systemctl =
        host: "${config.flake.nixosConfigurations.${host}.config.systemd.package}/bin/systemctl";
      persistent =
        host:
        lib.any (t: (nixos host).timers.${t}.timerConfig.Persistent or true != false) [
          "nix-builder-window"
          "nix-builder-window-close"
        ];
      faketime = "${pkgs.libfaketime}/bin/faketime";
      cases =
        host:
        lib.concatMapStrings (t: ''
          ${condition host} "${t}" || fail "${host} $TZ: closed at ${t}"
          ${faketime} -f "${t}" ${condition host} || fail "${host} $TZ: manual start refused at ${t}"
        '') open
        + lib.concatMapStrings (t: ''
          if ${condition host} "${t}"; then fail "${host} $TZ: open at ${t}"; fi
          if ${faketime} -f "${t}" ${condition host}; then fail "${host} $TZ: manual start opened at ${t}"; fi
        '') shut
        + ''
          grep -qxF 'ExecCondition=${condition host}' ${unit host} || fail "${host}: the unit runs no ExecCondition on a start"
          ${lib.boolToString (lib.hasSuffix " ${builder host} 22" (reach host))} || fail "${host}: the second ExecCondition does not probe the builder's ssh port"
          [ "$(grep '^ExecCondition=' ${unit host})" = "$(printf 'ExecCondition=%s\nExecCondition=%s' '${condition host}' '${reach host}')" ] || fail "${host}: the reachability probe does not run after the time condition, so it could contact the builder outside its window"
          ${lib.boolToString (wakes != [ ])} || fail "${host}: lenovo sends the builder no wake"
          ${lib.concatMapStrings (w: ''
            [[ "$(${elapse} ${lib.escapeShellArg w} | sed -n 's/^ *Next elapse: //p')" < "$(${elapse} ${lib.escapeShellArg (firstOpen host)} | sed -n 's/^ *Next elapse: //p')" ]] || fail "${host}: the window first opens (${firstOpen host}) no later than the builder's wake (${w}), so the probe refuses while it boots"
          '') wakes}
          ${reachLocal host "40022"} || fail "${host}: the window refused to open with the builder answering"
          if ${reachLocal host "40023"}; then fail "${host}: the window opened with the builder not answering"; fi
          grep -qxF 'RemainAfterExit=true' ${unit host} || fail "${host}: a second start of an open window is not a no-op"
          ${lib.boolToString (!persistent host)} || fail "${host}: a window timer is Persistent"
          if grep -q '^Conflicts=' ${close host}; then fail "${host}: the close unit conflicts with the window, so the window's 21:00 start kills it (Result=signal, a failed unit)"; fi
          grep -qxF 'ExecStart=${systemctl host} stop nix-builder-window.service' ${close host} || fail "${host}: the close unit does not stop the window, which removes its machines link"
        '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        builder-window = pkgs.runCommand "builder-window" { TZDIR = "${pkgs.tzdata}/share/zoneinfo"; } ''
          failed=0
          fail() { echo "FAIL $1"; failed=1; }
          ${nc} -lk 127.0.0.1 40022 &
          until ${nc} -z 127.0.0.1 40022; do sleep 0.1; done
          for TZ in UTC Europe/Stockholm; do
            export TZ
            ${cases "lenovo"}
            ${cases "acer-swift"}
          done
          kill %1
          [ $failed = 0 ] || exit 1
          echo "PASS (UTC, Europe/Stockholm): open Mon-Fri 08:30-20:59 only while the builder answers on its ssh port (probed after the time condition), first opened after the builder's wake, shut at 21:00, before 08:30 and at weekends, by timer or manual start; timers not Persistent; the close unit stops the window and conflicts with nothing, so it cannot end failed" > $out
          cat $out
        '';
      };
    };
}
