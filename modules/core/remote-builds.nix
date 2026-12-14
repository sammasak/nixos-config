{ config, lib, ... }:
let
  inherit (config.sam.fleet) hosts builder;
  host = config.networking.hostName;
  address = hosts.${builder}.address;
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
  ];
}
