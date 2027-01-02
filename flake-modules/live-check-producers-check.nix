{ config, lib, ... }:
let
  inherit (config.flake.liveChecks) lenovo;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        live-check-starts-producer =
          let
            fake = pkgs.writeScript "producer" ''
              #!${pkgs.runtimeShell}
              echo "''${XDG_RUNTIME_DIR:-} ''${0##*/} $*" >> /work/calls
              [ -z "$FAIL" ] || exit 1
              printf %b "$PROM" > "$OUT"
            '';
            ssh = lib.getExe' pkgs.openssh "ssh";
            systemctl = lib.getExe' pkgs.systemd "systemctl";
            run = name: ''
              ${pkgs.bubblewrap}/bin/bwrap --unshare-all --ro-bind /nix /nix --ro-bind /bin/sh /bin/sh --proc /proc --dev /dev \
                --ro-bind ${fake} ${ssh} --ro-bind ${fake} ${systemctl} --bind "$PWD/work" /work --tmpfs /var \
                --bind "$PWD/outcomes" /var/lib/factory-outcomes --bind "$PWD/plan" /var/lib/claude-plan-metrics \
                ${lib.getExe lenovo.${name}} lenovo'';
          in
          pkgs.runCommand "live-check-starts-producer" { } ''
            mkdir work outcomes plan
            now=$(date +%s)
            rate="factory_outcomes_last_run_timestamp_seconds $now\nfactory_github_rate_read_up 1\nfactory_github_rate_remaining{resource=\"core\"} 4000\nfactory_github_rate_limit{resource=\"core\"} 5000\nfactory_github_rate_remaining{resource=\"graphql\"} 4000\nfactory_github_rate_limit{resource=\"graphql\"} 5000\n"
            plan="claude_plan_reading_up 1\nclaude_plan_used_ratio{window=\"seven_day\"} 0.5\nclaude_plan_resets_at_timestamp_seconds{window=\"seven_day\"} $((now + 3600))\n"
            export PROM OUT FAIL=

            PROM="$rate" OUT=/var/lib/factory-outcomes/factory.prom
            ${run "github-rate"} || { echo "github-rate: failed though its producer wrote a good reading when started" >&2; exit 1; }
            grep -qx " ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes deploy@lenovo sudo systemctl start factory-outcomes.service" work/calls
            FAIL=1
            if ${run "github-rate"}; then echo "github-rate: passed with its producer failing" >&2; exit 1; fi
            FAIL= PROM="factory_github_rate_read_up 1\n"
            if ${run "github-rate"}; then echo "github-rate: passed on a partial reading" >&2; exit 1; fi

            reasons= unlinked=
            for r in epic question needs-owner blocked tracking held unparsed blocked-by none; do
              reasons="$reasons""factory_hold_items{reason=\"$r\",repo=\"nixos-config\"} 0\n"
            done
            for s in ready running review fix mergeable merged_not_live hold; do
              unlinked="$unlinked""factory_state_unlinked_items{repo=\"nixos-config\",state=\"$s\"} 0\n"
            done
            ran="factory_outcomes_last_run_timestamp_seconds $now\n"
            rm work/calls
            FAIL= PROM="$ran$reasons$unlinked"
            ${run "hold-reasons"} || { echo "hold-reasons: failed though its producer wrote a good reading when started" >&2; exit 1; }
            grep -qx " ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes deploy@lenovo sudo systemctl start factory-outcomes.service" work/calls
            FAIL=1
            if ${run "hold-reasons"}; then echo "hold-reasons: passed with its producer failing" >&2; exit 1; fi
            FAIL= PROM="$ran''${reasons#*\\n}$unlinked"
            if ${run "hold-reasons"}; then echo "hold-reasons: passed with a hold reason missing" >&2; exit 1; fi
            PROM="$ran$reasons''${unlinked#*\\n}"
            if ${run "hold-reasons"}; then echo "hold-reasons: passed with an unlinked state missing" >&2; exit 1; fi
            PROM="factory_outcomes_last_run_timestamp_seconds $((now - 1000))\n$reasons$unlinked"
            if ${run "hold-reasons"}; then echo "hold-reasons: passed on a stale run" >&2; exit 1; fi

            rm work/calls
            PROM="$plan" OUT=/var/lib/claude-plan-metrics/claude-plan.prom
            ${run "claude-plan"} || { echo "claude-plan: failed though its producer wrote a good reading when started" >&2; exit 1; }
            grep -qx "/run/user/$(id -u) systemctl --user start usage-reset-pages.service" work/calls
            FAIL=1
            if ${run "claude-plan"}; then echo "claude-plan: passed with its producer failing" >&2; exit 1; fi
            FAIL= PROM="claude_plan_reading_up 0\n"
            if ${run "claude-plan"}; then echo "claude-plan: passed on a down reading" >&2; exit 1; fi
            touch $out
          '';
      };
    };
}
