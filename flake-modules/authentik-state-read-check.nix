{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  unit = acer.systemd.services.authentik-state-read;
  exec = lib.splitString " " unit.serviceConfig.ExecStart;
  python = lib.elemAt exec 0;
  reader = lib.elemAt exec 2;
  package = unit.serviceConfig.WorkingDirectory;
  tester = ../scripts/test-authentik-state-read.py;
  leak = ''"sub_mode": grafana.sub_mode,'';
  emailLeak = ''"username": user.username,'';
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        authentik-state-read =
          assert lib.assertMsg (
            lib.length exec == 3
            && lib.elemAt exec 1 == "-I"
            && package == acer.systemd.services.authentik-worker.serviceConfig.WorkingDirectory
            && unit.wantedBy == [ ]
            && unit.serviceConfig.User == "authentik"
          ) "authentik-state-read: the unit must run the worker's package as authentik, only when started";
          pkgs.runCommand "authentik-state-read" { nativeBuildInputs = [ pkgs.ruff ]; } ''
            export HOME="$TMPDIR/home" PYTHONDONTWRITEBYTECODE=1 AUTHENTIK_LOG_LEVEL=warning
            mkdir -p "$HOME" "$TMPDIR/clean" "$TMPDIR/leaky"
            ruff check --isolated --no-cache --select E4,E7,E9,F,B,ANN ${reader}
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${tester}
            grep -qF ${lib.escapeShellArg leak} ${reader}
            sed 's/${leak}/${leak} "client_secret": grafana.client_secret,/' ${reader} > leaky.py
            grep -qF '"client_secret": grafana.client_secret' leaky.py
            grep -qF ${lib.escapeShellArg emailLeak} ${reader}
            sed 's/${emailLeak}/${emailLeak} "email": user.email,/' ${reader} > emailing.py
            grep -qF '"email": user.email' emailing.py
            ${python} -I ${tester} ${package} ${reader} "$TMPDIR/clean" \
              ${acer.services.postgresql.package}/bin ${lib.escapeShellArg unit.environment.PGOPTIONS} > clean.jsonl || { cat clean.jsonl; exit 1; }
            cat clean.jsonl
            if ${python} -I ${tester} ${package} "$PWD/leaky.py" "$TMPDIR/leaky" \
              ${acer.services.postgresql.package}/bin ${lib.escapeShellArg unit.environment.PGOPTIONS} > leaky.jsonl; then
              echo "the reader that prints client_secret passed" >&2
              exit 1
            fi
            cat leaky.jsonl
            grep -Fx '{"leak": "grafana_client_secret"}' leaky.jsonl
            mkdir "$TMPDIR/emailing"
            if ${python} -I ${tester} ${package} "$PWD/emailing.py" "$TMPDIR/emailing" \
              ${acer.services.postgresql.package}/bin ${lib.escapeShellArg unit.environment.PGOPTIONS} > emailing.jsonl; then
              echo "the reader that prints user emails passed" >&2
              exit 1
            fi
            cat emailing.jsonl
            grep -Fx '{"leak": "user_email"}' emailing.jsonl
            touch "$out"
          '';
      };
    };
}
