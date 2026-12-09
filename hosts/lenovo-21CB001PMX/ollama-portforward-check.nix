{
  config,
  factsCheck,
  pkgs,
  ...
}:
let
  service = config.systemd.user.services.ollama-portforward.serviceConfig;
in
{
  sam.checks.ollama-portforward = factsCheck pkgs "ollama-portforward" ./test-ollama-portforward.py {
    unit = {
      ExecStart = builtins.unsafeDiscardStringContext service.ExecStart;
      inherit (service) Restart RestartSec;
    };
  };
}
