{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) hosts builder;
  host = config.networking.hostName;
  address = hosts.${builder}.address;
  window = hosts.${builder}.power;
  onDuty = hosts.${builder}.alwaysOnUntilOwnerSays != null;
  machines = "/run/nix-builders/machines";
  edge = when: builtins.match "(.+) ([0-9]{2}):([0-9]{2})" when;
  wake = edge window.wake;
  off = edge window.off;
  hour = e: lib.toInt (lib.removePrefix "0" (lib.elemAt e 1));
  first = hour wake + 1;
  last = hour off - (if lib.elemAt off 2 == "00" then 1 else 0);
  hourly = "${lib.head wake} ${lib.fixedWidthNumber 2 first}..${lib.fixedWidthNumber 2 last}:00";
  opens =
    let
      at = hour wake * 60 + lib.toInt (lib.removePrefix "0" (lib.elemAt wake 2)) + 10;
    in
    "${lib.head wake} ${lib.fixedWidthNumber 2 (at / 60)}:${lib.fixedWidthNumber 2 (lib.mod at 60)}";
  clients = lib.attrNames (
    lib.filterAttrs (n: h: n != builder && !h.sleeps && h.storeCacheKey != null) hosts
  );
in
{
  config = lib.mkMerge [
    (lib.mkIf (host == builder) {
      assertions = [
        {
          assertion = lib.elem "aarch64-linux" config.boot.binfmt.emulatedSystems;
          message = "modules/core/remote-builds.nix: ${host} is sam.fleet.builder and takes aarch64-linux builds, so it must emulate aarch64-linux (boot.binfmt.emulatedSystems).";
        }
      ];
      users.groups.nix-builder = { };
      users.users.nix-builder = {
        isSystemUser = true;
        group = "nix-builder";
        useDefaultShell = true;
        openssh.authorizedKeys.keys = map (
          n:
          ''restrict,from="${
            lib.concatStringsSep "," ([ hosts.${n}.address ] ++ hosts.${n}.extraAddresses)
          }",command="${config.nix.package}/bin/nix-daemon --stdio" ${
            config.programs.ssh.knownHosts.${n}.publicKey
          }''
        ) clients;
      };
      nix.settings.trusted-users = [
        "root"
        "nix-builder"
      ];
      services.openssh.settings.AllowUsers = [ "nix-builder" ];
    })
    (lib.mkIf (lib.elem host clients) {
      assertions = [
        {
          assertion = config.nix.settings.max-jobs != 0;
          message = "modules/core/remote-builds.nix: ${host} offloads its builds to ${builder}, which sleeps; max-jobs 0 would leave no local fallback while it is off.";
        }
      ];
      nix = {
        distributedBuilds = true;
        buildMachines = [
          {
            hostName = address;
            sshUser = "nix-builder";
            sshKey = "/etc/ssh/ssh_host_ed25519_key";
            protocol = "ssh-ng";
            systems = [
              "x86_64-linux"
              "aarch64-linux"
            ];
            maxJobs = 2;
            speedFactor = 2;
            supportedFeatures = [
              "benchmark"
              "big-parallel"
              "kvm"
              "nixos-test"
            ];
          }
        ];
        settings.builders-use-substitutes = true;
      };
      programs.ssh.extraConfig = lib.mkOrder 1400 ''
        Host ${address}
          ConnectTimeout 5
          ServerAliveInterval 15
          ServerAliveCountMax 4
      '';
    })
    (lib.mkIf (lib.elem host clients && window != null) {
      assertions = [
        {
          assertion = wake != null && off != null && lib.head wake == lib.head off && first <= last;
          message = "modules/core/remote-builds.nix: ${builder}'s power window (${window.wake} to ${window.off}) must be `<days> HH:MM` with the same days at both ends and a whole hour between them, for the builder's hourly re-open.";
        }
      ];
      nix.settings.builders = lib.mkForce "@${machines}";
      systemd = {
        services.nix-builder-window = {
          description = "Offer ${builder} as a remote builder ${
            if onDuty then "around the clock while it answers" else "inside its power window"
          }";
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            RuntimeDirectory = baseNameOf (dirOf machines);
            ExecCondition =
              lib.optional (!onDuty) (
                pkgs.writeShellScript "nix-builder-window-open" ''
                  next() {
                    ${config.systemd.package}/bin/systemd-analyze calendar --base-time="$base" "$1" |
                      ${pkgs.gnused}/bin/sed -n 's/^ *Next elapse: [A-Za-z]* \([^ ]* [^ ]*\).*/\1/p'
                  }
                  base=''${1:-$(${pkgs.coreutils}/bin/date '+%F %T')}
                  [[ $(next ${lib.escapeShellArg window.off}) < $(next ${lib.escapeShellArg window.wake}) ]]
                ''
              )
              ++ [ "${pkgs.netcat-openbsd}/bin/nc -z -w 3 ${address} 22" ];
            ExecStart = "${pkgs.coreutils}/bin/ln -s /etc/nix/machines ${machines}";
          };
        };
        services.nix-builder-window-close = lib.mkIf (!onDuty) {
          description = "Withdraw ${builder} as a remote builder at its power-off time, every day, so a window opened on another day (on duty, a switch) shuts that night too";
          serviceConfig = {
            Type = "oneshot";
            ExecStart = "${config.systemd.package}/bin/systemctl stop nix-builder-window.service";
          };
        };
        timers.nix-builder-window = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar =
              if onDuty then
                [ "*-*-* *:00:00" ]
              else
                [
                  opens
                  hourly
                ];
            Persistent = false;
          };
        };
        timers.nix-builder-window-close = lib.mkIf (!onDuty) {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "*-*-* ${lib.elemAt off 1}:${lib.elemAt off 2}";
            Persistent = false;
          };
        };
      };
    })
  ];
}
