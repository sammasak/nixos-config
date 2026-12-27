{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  port = 8105;
  inner = 8888;
  tokenDir = "/run/assistant-code";
  tokenFile = "${tokenDir}/jupyter.env";
  coreutils = lib.getBin pkgs.coreutils;
  python = pkgs.python3.withPackages (ps: [
    ps.jupyter-server
    ps.ipykernel
    ps.numpy
    ps.pandas
    ps.matplotlib
  ]);
  jupyterConfig = pkgs.writeText "jupyter_server_config.py" ''
    import os

    c.IdentityProvider.token = os.environ["CODE_EXECUTION_JUPYTER_AUTH_TOKEN"]
  '';
  sandbox = {
    DynamicUser = true;
    PrivateNetwork = true;
    IPAddressDeny = "any";
    IPAddressAllow = "localhost";
    RestrictAddressFamilies = [
      "AF_UNIX"
      "AF_INET"
    ];
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = "disconnected";
    PrivateDevices = true;
    DevicePolicy = "closed";
    NoNewPrivileges = true;
    CapabilityBoundingSet = "";
    AmbientCapabilities = "";
    RestrictNamespaces = true;
    RestrictRealtime = true;
    RestrictSUIDSGID = true;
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
    UMask = "0077";
  };
in
{
  config = lib.mkIf cfg.enable {
    systemd = {
      tmpfiles.rules = [ "d ${tokenDir} 0700 root root -" ];

      sockets.assistant-jupyter-proxy = {
        description = "Open WebUI's loopback port to assistant-jupyter";
        wantedBy = [ "sockets.target" ];
        listenStreams = [ "127.0.0.1:${toString port}" ];
      };

      services = {
        assistant-code-token = {
          description = "A fresh Jupyter token for Open WebUI and assistant-jupyter, in a root-only file under /run";
          before = [
            "assistant.service"
            "assistant-jupyter.service"
          ];
          requiredBy = [
            "assistant.service"
            "assistant-jupyter.service"
          ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            UMask = "0077";
            StandardOutput = "append:${tokenFile}";
            ExecStartPre = "${coreutils}/bin/truncate --size=0 ${tokenFile}";
            ExecStart = [
              "${coreutils}/bin/printf CODE_EXECUTION_JUPYTER_AUTH_TOKEN="
              "${lib.getExe pkgs.openssl} rand -hex 32"
            ];
            ExecStopPost = "${coreutils}/bin/rm -f ${tokenFile}";
          };
        };

        assistant-jupyter = {
          description = "Jupyter server for Open WebUI's jupyter engine, in a network namespace of its own";
          wantedBy = [ "multi-user.target" ];
          environment.HOME = "/tmp";
          serviceConfig = sandbox // {
            ExecStart = "${python}/bin/jupyter-server --JupyterApp.config_file=${jupyterConfig} --ServerApp.ip=127.0.0.1 --ServerApp.port=${toString inner} --ServerApp.port_retries=0 --ServerApp.open_browser=False --ServerApp.terminals_enabled=False --ServerApp.root_dir=/tmp";
            EnvironmentFile = tokenFile;
            WorkingDirectory = "/tmp";
            TemporaryFileSystem = [
              "/var"
              "/run"
            ];
            InaccessiblePaths = [ "/nix/var" ];
            Restart = "on-failure";
            RestartSec = 5;
            MemoryMax = "640M";
            MemorySwapMax = 0;
            CPUQuota = "100%";
            TasksMax = 64;
          };
        };

        assistant-jupyter-proxy = {
          description = "Forward Open WebUI's loopback port into assistant-jupyter's network namespace";
          requires = [ "assistant-jupyter.service" ];
          after = [ "assistant-jupyter.service" ];
          unitConfig.JoinsNamespaceOf = "assistant-jupyter.service";
          serviceConfig = sandbox // {
            ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd 127.0.0.1:${toString inner}";
            MemoryMax = "32M";
            TasksMax = 16;
          };
        };

        assistant = {
          wants = [ "assistant-jupyter-proxy.socket" ];
          after = [ "assistant-jupyter-proxy.socket" ];
          environment = {
            CODE_INTERPRETER_ENGINE = "pyodide";
            USER_PERMISSIONS_FEATURES_CODE_INTERPRETER = "False";
            CODE_EXECUTION_JUPYTER_URL = "http://127.0.0.1:${toString port}";
            CODE_EXECUTION_JUPYTER_AUTH = "token";
          };
          serviceConfig.EnvironmentFile = [ tokenFile ];
        };
      };
    };
  };
}
