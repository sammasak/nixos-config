{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  inherit (config.sam.fleet) edge hosts;
  cfg = config.homelab.openTerminal;
  host = config.networking.hostName;
  user = "open-terminal";
  state = "/var/lib/${user}";
  socket = "/run/${user}/ot.sock";
  pinnedKey = ../../hosts/acer-swift/assistant-machines.pub;
  shell = pkgs.bashInteractive;
  sandbox = {
    User = user;
    Group = user;
    StateDirectory = user;
    StateDirectoryMode = "0700";
    RuntimeDirectory = user;
    RuntimeDirectoryMode = "0700";
    WorkingDirectory = state;
    UMask = "0077";
    Slice = "system-openterminal.slice";
    OOMScoreAdjust = 500;
    TasksMax = 64;
    PrivateNetwork = true;
    RestrictAddressFamilies = "AF_UNIX";
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    PrivateUsers = true;
    DevicePolicy = "closed";
    NoNewPrivileges = true;
    CapabilityBoundingSet = "";
    AmbientCapabilities = "";
    RestrictSUIDSGID = true;
    RestrictNamespaces = true;
    RestrictRealtime = true;
    RemoveIPC = true;
    PrivateIPC = true;
    LockPersonality = true;
    ProtectClock = true;
    ProtectHostname = true;
    ProtectKernelLogs = true;
    ProtectKernelModules = true;
    ProtectKernelTunables = true;
    ProtectControlGroups = true;
    ProtectProc = "invisible";
    SystemCallArchitectures = "native";
    SystemCallFilter = [
      "@system-service"
      "~@privileged"
    ];
    TemporaryFileSystem = [
      "/var/lib:ro"
      "/dev/shm"
    ];
    BindPaths = [ state ];
    InaccessiblePaths = [
      "-/run/secrets"
      "-/run/secrets.d"
      "-/run/keys"
      "-/run/credentials"
      "-/var/backup"
      "-/var/cache"
      "-/srv"
      "-/dev/mqueue"
      "/nix/var/nix/daemon-socket"
    ];
  };
  unit = config.systemd.services.open-terminal.serviceConfig;
  key = ''restrict,from="${
    lib.concatStringsSep "," ([ hosts.${edge}.address ] ++ hosts.${edge}.extraAddresses)
  }",command="${lib.getExe pkgs.open-terminal} bridge ${socket}" ${cfg.callerKey}'';
in
{
  options.homelab.openTerminal = {
    enable = lib.mkEnableOption "an Open Terminal server for the assistant's Machines menu: a shell as the unprivileged ${user} user in a sandbox with no network, reached only over SSH from ${edge} with its assistant-machines key (docs/adr/0108-assistant-machines.md)";
    callerKey = mkOption {
      type = types.nullOr (types.strMatching "ssh-ed25519 [A-Za-z0-9+/=]+( .*)?");
      default = if builtins.pathExists pinnedKey then lib.trim (builtins.readFile pinnedKey) else null;
      description = "The public half of ${edge}'s assistant-machines key, generated on ${edge} by assistant-machines-key.service and pinned in hosts/acer-swift/assistant-machines.pub; null while it is not pinned, and then this host serves no terminal.";
    };
    apiKey = mkOption {
      type = types.str;
      readOnly = true;
      default = "not-a-secret-the-socket-and-ssh-are-the-boundary";
      description = "Open Terminal's bearer key, which it cannot run without. It is no credential and lies in the store: only ${user} and root open its socket (mode 0600 in a 0700 directory), only ${edge}'s assistant-machines key from ${edge}'s address reaches that socket over SSH, and on ${edge} only root and the assistant open the forward.";
    };
  };

  config = lib.mkIf (cfg.enable && cfg.callerKey != null) {
    users = {
      groups.${user} = { };
      users.${user} = {
        isSystemUser = true;
        group = user;
        home = "/var/empty";
        createHome = false;
        inherit shell;
        openssh.authorizedKeys.keys = [ key ];
      };
    };
    services.openssh.settings.AllowUsers = [ user ];

    systemd.slices.system-openterminal.sliceConfig.MemoryMax = "256M";

    systemd.services.open-terminal = {
      description = "Open Terminal for the assistant's Machines menu, as ${user} with no network, on a socket only ${user} opens";
      wantedBy = [ "multi-user.target" ];
      path = [ "/run/current-system/sw" ];
      environment = {
        HOME = state;
        SHELL = lib.getExe shell;
        OPEN_TERMINAL_API_KEY = cfg.apiKey;
        OPEN_TERMINAL_CORS_ALLOWED_ORIGINS = "";
        OPEN_TERMINAL_ENABLE_BROWSER = "false";
        OPEN_TERMINAL_ENABLE_DESKTOP = "false";
        OPEN_TERMINAL_ENABLE_AGENTS = "false";
        OPEN_TERMINAL_ENABLE_NOTEBOOKS = "false";
        OPEN_TERMINAL_MULTI_USER = "false";
        OPEN_TERMINAL_MAX_SESSIONS = "4";
      };
      serviceConfig = sandbox // {
        ExecStart = "${lib.getExe pkgs.open-terminal} run --isolated --ipc ${socket}";
        Restart = "on-failure";
        RestartSec = 5;
      };
    };

    assertions = [
      {
        assertion = host != edge && !hosts.${host}.sleeps;
        message = "modules/homelab/open-terminal.nix: ${host} is ${edge} or may be powered off; a terminal runs only on another always-on host.";
      }
      {
        assertion = lib.all (n: unit.${n} or null == sandbox.${n}) (lib.attrNames sandbox);
        message = "modules/homelab/open-terminal.nix: open-terminal.service overrides its pinned sandbox: ${
          toString (lib.filter (n: unit.${n} or null != sandbox.${n}) (lib.attrNames sandbox))
        }.";
      }
      {
        assertion =
          config.users.users.${user}.openssh.authorizedKeys.keys == [ key ]
          && config.users.users.${user}.openssh.authorizedKeys.keyFiles == [ ]
          && config.users.users.${user}.extraGroups == [ ]
          && !config.users.users.${user}.isNormalUser;
        message = "modules/homelab/open-terminal.nix: ${user} holds only ${edge}'s assistant-machines key with restrict, from= ${edge} and the bridge command=, no key file and no extra group (no wheel, no systemd-journal).";
      }
      {
        assertion = !lib.any (r: lib.elem user (r.users or [ ])) (config.security.sudo.extraRules or [ ]);
        message = "modules/homelab/open-terminal.nix: ${user} has a sudo rule; the terminal is unprivileged.";
      }
      {
        assertion =
          !lib.any (t: t == user || t == "*" || t == "@${user}") config.nix.settings.trusted-users;
        message = "modules/homelab/open-terminal.nix: ${user} is a trusted Nix user.";
      }
    ];
  };
}
