{ config, lib, ... }:
let
  cfg = config.services.devEnvironments;
in
{
  options.services.devEnvironments.jumpHosts = lib.mkOption {
    type = lib.types.attrsOf lib.types.str;
    default = { };
    example = {
      work = "build-box";
    };
    description = "Client side: `ssh <name>.<prefix>` reaches instance <name> through the host this maps <prefix> to, a known host here.";
  };

  config = lib.mkIf (cfg.jumpHosts != { }) {
    assertions = lib.mapAttrsToList (prefix: host: {
      assertion =
        builtins.match "[a-z][a-z0-9-]*" prefix != null
        && lib.elem host (lib.concatMap (k: k.hostNames) (lib.attrValues config.programs.ssh.knownHosts));
      message = "services.devEnvironments.jumpHosts.${prefix}: the prefix is [a-z][a-z0-9-]*, and ${host} must be pinned in programs.ssh.knownHosts.";
    }) cfg.jumpHosts;
    programs.ssh.extraConfig = lib.concatStrings (
      lib.mapAttrsToList (prefix: host: ''
        Host *.${prefix}
          ProxyJump ${host}
          User ${cfg.user}
          UserKnownHostsFile ~/.ssh/known_hosts_environments
          StrictHostKeyChecking accept-new
          ConnectTimeout 10
          LogLevel ERROR
      '') cfg.jumpHosts
    );
  };
}
