# The gates, by binding (search `^  <name> =`): each check is a `gate` (writeShellApplication) in the let below.
# `lints` (also pre-commit's hooks), `tests` (nixos:qa runs them in order after the probe), `sideBySide` (the slowest
# tests, in parallel on asus), `qa` (nixos:qa: every gate), `qaPush` (pre-push: the lints on the pushed commit in a
# temporary worktree, recording the full gate owed); then `tasks` (one nixos:* task per gate, its description
# what `devenv tasks list` shows) and `git-hooks.hooks`. A new test is three hunks: its `gate` binding, its entry in
# `tests` or `sideBySide`, and its `tasks` entry.
{
  config,
  pkgs,
  lib,
  inputs,
  ...
}:

let
  gate =
    name: runtimeInputs: text:
    pkgs.writeShellApplication { inherit name runtimeInputs text; };

  lintComments = gate "nixos-lint-comments" [ pkgs.git ] config.tasks."platform:comment-ban".exec;

  lintPointers =
    gate "nixos-lint-pointers"
      (with pkgs; [
        git
        gawk
        gnugrep
        coreutils
      ])
      ''
        pointers() {
          local tracked
          tracked=$(mktemp)
          git ls-files >"$tracked"
          local rc=0
          gawk -v tracked="$tracked" -v allowed=scripts/path-pointers.allow -f scripts/path-pointers.awk || rc=$?
          rm -f "$tracked"
          return "$rc"
        }
        mapfile -d "" nix < <(git ls-files -z '*.nix')
        mapfile -d "" docs < <(git ls-files -z '*.md' ':!docs/records/*')
        mapfile -d "" code < <(git ls-files -z '*.sh' '*.py')
        out=$({
          grep -HnE '/[A-Za-z0-9_.@+-]+\.[a-z]' "''${nix[@]}" "''${docs[@]}" || true
          grep -HnE '^[[:space:]]*#.*/' "''${code[@]}" || true
        } | pointers)
        if [ -n "$out" ]; then
          printf '%s\n' "$out" >&2
          echo "path pointers above name no tracked file; one in another repository goes in scripts/path-pointers.allow" >&2
          exit 1
        fi
        fx=scripts/fixtures/path-pointers/dangling-pointer.nix.fixture
        if ! grep -HnE '/[A-Za-z0-9_.@+-]+\.[a-z]' "$fx" | pointers | grep -q '/power-windows[.]nix '; then
          echo "path pointers: $fx was not refused" >&2
          exit 1
        fi
        echo "path pointers: ''${#nix[@]} .nix, ''${#docs[@]} docs, ''${#code[@]} .sh and .py files, every pointer resolves"
      '';

  ratchetInputs = with pkgs; [
    python3
    git
    nix
  ];
  nixLint =
    gate "nixos-lint-nix"
      (with pkgs; [
        git
        statix
        deadnix
        findutils
      ])
      ''
        statix check
        git ls-files -z '*.nix' | xargs -0 deadnix --fail
      '';
  glueRatchet = gate "nixos-lint-glue-ratchet" ratchetInputs ''
    python3 scripts/lint_ratchet.py glue -- "$@"
  '';
  heavyLockWrappers = pkgs.symlinkJoin {
    name = "heavy-lock-wrappers";
    paths = import ./modules/workers/heavy-lock-wrappers.nix {
      inherit (pkgs) writeShellScriptBin nix;
      flock = "${pkgs.util-linux}/bin/flock";
      logger = "${pkgs.coreutils}/bin/true";
    };
  };
  lintRatchetTest = gate "nixos-lint-ratchet-test" ratchetInputs ''
    HEAVY_LOCK_WRAPPERS=${heavyLockWrappers}/bin python3 scripts/test-lint-ratchet.py
  '';
  removedNamesTest = gate "nixos-removed-names-test" ratchetInputs ''
    python3 -I scripts/test-removed-names.py
  '';
  markerGrammar = gate "nixos-lint-marker-grammar" ratchetInputs ''
    base=$(git merge-base HEAD "''${LINT_RATCHET_UPSTREAM:-origin/main}")
    python3 scripts/lint-marker-grammar.py --base "$base"
  '';
  removedNames = gate "nixos-lint-removed-names" ratchetInputs ''
    base=''${LINT_RATCHET_UPSTREAM:-origin/main}
    if git diff --quiet "$base...HEAD" -- '*.md' '*.nix'; then
      echo "removed names: no .md or .nix change since $base"
    else
      python3 scripts/removed-names.py "$base"
    fi
  '';

  # the flake's own formatter (nixfmt-tree, flake-modules/overlays.nix) in CI mode: it fails on any file it would
  # change, so formatting fails here first, not in a late step or review. It rewrites what it would change, so a
  # manual run leaves the fix in the checkout; the hook runs it in a temporary worktree.
  fmtCheck = gate "nixos-fmt-check" [ pkgs.nix ] ''
    nix fmt --no-write-lock-file -- --ci
  '';

  lintShell = gate "nixos-lint-shell" [ pkgs.shellcheck ] ''
    shellcheck scripts/*.sh
  '';

  # deploy-rs is pinned in devenv.yaml/devenv.lock and in flake.lock; a differing rev fails with each one printed
  deployRsPins = gate "nixos-deploy-rs-pins" [ pkgs.python3 ] ''
    python3 scripts/deploy-rs-pins.py
    python3 scripts/deploy-rs-pins.py --seeds
  '';

  # Skips (exit 0) on hosts without the age key; only lenovo enforces it.
  secretsVerify =
    gate "nixos-secrets-verify"
      (with pkgs; [
        bash
        sops
        age
        gawk
        gnugrep
        gnused
        coreutils
      ])
      ''
        bash scripts/secrets-verify.sh
      '';

  # Isolated config from the generated files, not ~/.config/nvim: +qa against
  # the live dir would exercise the deployed (possibly stale) generation and
  # mask errors, since +qa exits 0 even on an init throw.
  nvimCheck =
    gate "nixos-nvim-check"
      (with pkgs; [
        nix
        jq
        gnugrep
        coreutils
      ])
      ''
        p=$(cat "$(nix build --impure --no-link --print-out-paths --expr '
          let
            host = (builtins.getFlake (toString ./.)).nixosConfigurations.lenovo;
            hm = host.config.home-manager.users.lukas;
          in
          host.pkgs.writeText "nvim-check.json" (builtins.toJSON {
            nvim = hm.programs.neovim.finalPackage;
            init = hm.xdg.configFile."nvim/init.lua".text;
            nix = hm.xdg.configFile."nvim/nix.lua".text;
          })')")
        NV=$(jq -r .nvim <<<"$p")
        cfg=$(mktemp -d); trap 'rm -rf "$cfg"' EXIT
        mkdir -p "$cfg/nvim"
        ln -s "$PWD/dotfiles/nvim/lua" "$cfg/nvim/lua"
        ln -s "$PWD/dotfiles/nvim/lazy-lock.json" "$cfg/nvim/lazy-lock.json"
        jq -j .init <<<"$p" > "$cfg/nvim/init.lua"
        jq -j .nix <<<"$p" > "$cfg/nvim/nix.lua"
        out=$(XDG_CONFIG_HOME="$cfg" "$NV/bin/nvim" --headless +qa 2>&1 || true)
        if printf '%s' "$out" | grep -qiE 'error|stack traceback|E[0-9]{3,}:'; then
          printf '%s\n' "$out"; echo "nvim-check: startup errored" >&2; exit 1
        fi
      '';

  # light_held CMD...: CMD under the light-work lane where there is one and no caller holds it (WORK_LOCKS_HELD),
  # closed in CMD as flock -o would, within 900 s. light_wait
  # and light_run: its wait (0 with no lock file, unknown under a caller's hold) and CMD's seconds, for a step's record.
  lightHeld = ''
    light_held() {
      local fd="" rc=0 t=$SECONDS cap=(-w 900)
      light_wait=0
      if [ -n "''${WORK_LOCKS_HELD:-}" ]; then
        light_wait=unknown
      elif [ -e /run/work-locks/light-work.lock ]; then
        exec {fd}</run/work-locks/light-work.lock
        ${pkgs.util-linux}/bin/flock "''${cap[@]}" "$fd" || rc=$?
        light_wait=$((SECONDS - t))
      fi
      t=$SECONDS
      if [ "$rc" -ne 0 ]; then
        echo "light-work.lock still held after $light_wait s" >&2
      elif [ -n "$fd" ]; then
        WORK_LOCKS_HELD=1 "$@" {fd}<&- || rc=$?
      else
        "$@" || rc=$?
      fi
      [ -z "$fd" ] || exec {fd}<&-
      light_run=$((SECONDS - t))
      return "$rc"
    }
  '';
  # The values the tests below assert on, from one evaluation (scripts/gate-probe.nix); a test task run on
  # its own builds only its section. GC_FREE_SPACE_DIVISOR=16 collects more often: the probe holds acer too. The light
  # lane where there is one (#827): the push hook's doc tests run it, and its nix is this one, not a slot's wrapper.
  probe =
    gate "nixos-gate-probe"
      (with pkgs; [
        nix
        util-linux
      ])
      ''
        export GC_FREE_SPACE_DIVISOR=16
        lock=()
        if [ -z "''${WORK_LOCKS_HELD:-}" ] && [ -e /run/work-locks/light-work.lock ]; then
          lock=(flock -o -w 900 /run/work-locks/light-work.lock)
        fi
        WORK_LOCKS_HELD=1 "''${lock[@]}" nix build --impure --no-link --print-out-paths --expr '(import ./scripts/gate-probe.nix { }).json'
      '';

  claudeSettingsTest =
    gate "claude-settings-test"
      (with pkgs; [
        nix
        python3
        jq
      ])
      ''
        p=$(cat "$(nix build --impure --no-link --print-out-paths --expr '
          let
            host = (builtins.getFlake (toString ./.)).nixosConfigurations.lenovo;
            hm = host.config.home-manager.users.lukas;
          in
          host.pkgs.writeText "claude-settings.json" (builtins.toJSON {
            home-files = hm.home-files;
            package = hm.programs.claude-code.package;
          })')")
        CLAUDE_BIN=$(jq -r .package <<<"$p")/bin/claude \
          python3 scripts/test-native-otel-subprocess-env.py "$(jq -r '."home-files"' <<<"$p")/.claude/settings.json"
      '';

  nativeOtelFishTest =
    gate "native-otel-fish-test"
      (with pkgs; [
        fish
        nix
        python3
      ])
      ''
        nixpkgs_source=$(nix eval --raw --impure --expr '(builtins.getFlake (toString ./.)).inputs.nixpkgs.outPath')
        ${pkgs.python3}/bin/python scripts/test-native-otel-fish.py "$nixpkgs_source"
      '';

  workersEvalTest =
    gate "workers-eval-test"
      (with pkgs; [
        nix
        python3
        fish
        bash
        caddy
        git
        findutils
        nftables
        util-linux
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-workers-eval.py
      '';

  # acer's Alloy, run flags and fragment from acer's config, not devenv's packages; Loki is black-pi's version from an
  # x86 package set (acer's, the same nixpkgs)
  alloyOtlpTest =
    gate "alloy-otlp-test"
      (with pkgs; [
        nix
        python3
        jq
        curl
        gnugrep
        gnused
        gawk
        diffutils
        coreutils
      ])
      ''
        ALLOY_OTLP=$(nix build --impure --no-link --print-out-paths --expr '
          let
            flake = builtins.getFlake (toString ./.);
            host = flake.nixosConfigurations.acer-swift;
            acer = host.config;
          in
          host.pkgs.writeText "alloy-otlp.json" (builtins.toJSON {
            alloy = flake.inputs.nixpkgs.lib.getExe acer.services.alloy.package;
            inherit (acer.homelab.alloy) runFlags;
            config = acer.homelab.alloy.files.otlp;
            loki = toString host.pkgs.grafana-loki + "/bin/loki";
            lokiUrl = acer.sam.fleet.listeners.loki.url;
            inherit (acer.sam.fleet) otlpPort;
          })')
        export ALLOY_OTLP
        bash scripts/test-alloy-otlp-sanitizer.sh
        ${pkgs.python3}/bin/python scripts/test-alloy-otlp-log-loki.py
      '';

  typedInterfacesTest = gate "typed-interfaces-test" (with pkgs; [ python3 ]) ''
    ${pkgs.python3}/bin/python scripts/test-typed-interfaces.py
  '';
  hostsTableTest =
    gate "hosts-table-test"
      (with pkgs; [
        python3
        just
        bash
        coreutils
        gawk
        git
        gnugrep
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-hosts-table.py
      '';
  deployRecipesTest =
    gate "deploy-recipes-test"
      (with pkgs; [
        python3
        bash
        just
        gawk
        coreutils
        gnugrep
        gnused
        util-linux
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-deploy-recipes.py
      '';
  platformRecordsTest =
    gate "platform-records-test"
      (with pkgs; [
        python3
        coreutils
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-platform-records.py
      '';
  scorecard = pkgs.callPackage ./pkgs/scorecard/package.nix { };
  # the packaged scorecard, so the gate builds it (its ruff and mypy check phase) and tests what platform:scorecard runs
  scorecardTest = gate "scorecard-test" [ pkgs.python3 ] ''
    ${pkgs.python3}/bin/python scripts/test-scorecard.py ${lib.getExe scorecard}
  '';
  measurementTest = gate "measurement-test" [ pkgs.python3 ] ''
    ${pkgs.python3}/bin/python scripts/test-measurement.py docs/measurement.md metrics/targets.json
  '';
  shippingMetricsTest = gate "shipping-metrics-test" [ pkgs.python3 ] ''
    ${
      lib.getExe (pkgs.callPackage ./pkgs/prom-textfile/package.nix { })
    } scripts/test-shipping-metrics.py
  '';
  navMetricsTest = gate "nav-metrics-test" [ pkgs.python3 ] ''
    ${lib.getExe (pkgs.callPackage ./pkgs/prom-textfile/package.nix { })} scripts/test-nav-metrics.py
  '';
  waitMetricsTest =
    gate "wait-metrics-test"
      (with pkgs; [
        python3
        bash
        curl
        coreutils
        gnugrep
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-wait-metrics.py
      '';
  # the llm-bench harness against the fake Paddock; no nix: the rules and the exporter are flake checks
  llmBenchTest =
    gate "llm-bench-test"
      (with pkgs; [
        python3
      ])
      ''
        ${pkgs.python3}/bin/python -I scripts/test-llm-bench.py
      '';

  flakeSystemd = ''
    systemd=$(nix build --no-link --print-out-paths --inputs-from . 'nixpkgs#systemd^out')
    export PATH="$systemd/bin:$PATH"
  '';

  systemdCalendarTest =
    gate "systemd-calendar-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${flakeSystemd}
        ${pkgs.python3}/bin/python scripts/test-systemd-calendar.py
      '';

  systemdVerifyTest =
    gate "systemd-verify-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${flakeSystemd}
        ${pkgs.python3}/bin/python scripts/test-systemd-verify.py
      '';

  nightQuietTest =
    gate "night-quiet-test"
      (with pkgs; [
        nix
        python3
        bash
        coreutils
        systemd
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-night-quiet.py
      '';

  qaPushTest =
    gate "qa-push-test"
      (with pkgs; [
        nix
        python3
        git
        coreutils
        gnugrep
        bash
        util-linux
        procps
        gawk
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-qa-push.py
        ${pkgs.python3}/bin/python scripts/test-flake-show.py ${lib.getExe flakeShow}
        ${pkgs.python3}/bin/python scripts/test-prepush-one-ref.py
        ${pkgs.python3}/bin/python scripts/test-gate-steps.py
      '';

  timedRun = gate "nixos-timed" [ pkgs.git ] ''
    step=$(basename "$1")
    t=$SECONDS rc=0
    "$@" || rc=$?
    ${lib.getExe record} gate-step gate=nixos-qa-push step="$step" seconds=$((SECONDS - t)) result="$([ "$rc" = 0 ] && echo pass || echo fail)" sha="$(git rev-parse --short HEAD)" || true
    exit "$rc"
  '';
  timedEach = lib.concatMapStringsSep "\n" (g: "${lib.getExe timedRun} ${lib.getExe g}");
  lints = [
    lintComments
    lintPointers
    nixLint
    glueRatchet
    markerGrammar
    removedNames
    lintShell
    deployRsPins
  ];
  # the pre-push hook's fast set; nix fmt costs about 4 s, and a push without it can leave main red on the format step
  pushLints = lints ++ [
    fmtCheck
    secretsVerify
  ];
  pkgsRuffLint =
    gate "nixos-lint-pkgs-ruff"
      (with pkgs; [
        nix
        gnugrep
        gnused
        util-linux
      ])
      ''
        [ "$#" -gt 0 ] || set -- pkgs/*/
        ruff=""
        for dir in "$@"; do
          dir=''${dir%/}
          [ -e "$dir/package.nix" ] || continue
          # comments first (a trailing backslash does not continue one), then a backslash-continued call is one line
          text=$({ grep -vE '^[[:space:]]*#' "$dir/package.nix" || true; } | sed -e ':a' -e '/\\$/{N;s/\\\n//;ta}')
          # any ruff word with a check (or --check) after it: options first, interpolated, chained or quoted
          mapfile -t calls < <(grep -E '(^|[^[:alnum:]_-])ruff([^[:alnum:]_.-].*)?[[:space:]-]check([^[:alnum:]_-]|$)' <<<"$text" || true)
          [ "''${#calls[@]}" -gt 0 ] || continue
          mapfile -t lines < <(grep -E '^[[:space:]]*ruff[[:space:]]+check[[:space:]]' <<<"$text" || true)
          if [ "''${#lines[@]}" -ne "''${#calls[@]}" ]; then
            echo "nixos-lint-pkgs-ruff: $dir/package.nix has ''${#calls[@]} ruff check call(s), ''${#lines[@]} of them a plain 'ruff check' line, so the push cannot lint as its build does" >&2
            exit 1
          fi
          if [ -z "$ruff" ]; then
            # its build is an evaluation: the light lane, taken here so a package without ruff never waits for it
            start=$SECONDS lock=()
            [ -n "''${WORK_LOCKS_HELD:-}" ] || [ ! -e /run/work-locks/light-work.lock ] || lock=(flock -o -w 900 /run/work-locks/light-work.lock)
            ruff=$(WORK_LOCKS_HELD=1 "''${lock[@]}" nix build --no-link --print-out-paths --inputs-from . 'nixpkgs#ruff^out') || {
              echo "nixos-lint-pkgs-ruff: no ruff from the flake.lock's nixpkgs (light-work.lock held over 900 s, or its build failed)" >&2
              exit 1
            }
            ruff=$ruff/bin/ruff
            echo "nixos-lint-pkgs-ruff: ruff ready after $((SECONDS - start)) s, light-work.lock wait included"
          fi
          echo "nixos-lint-pkgs-ruff: $dir: ''${#lines[@]} ruff line(s)"
          for line in "''${lines[@]}"; do
            read -ra argv <<<"$line"
            (cd "$dir" && "$ruff" check --isolated "''${argv[@]:2}")
          done
        done
      '';
  flakeShow =
    gate "nixos-flake-show"
      (with pkgs; [
        nix
        jq
        coreutils
      ])
      ''
        ${lightHeld}
        dir=$(mktemp -d)
        waited=0
        trap 'rm -rf "$dir"; [ -z "''${NIXOS_LIGHT_WAITS:-}" ] || echo "$waited" >"$NIXOS_LIGHT_WAITS"' EXIT
        cp ${./scripts/flake-show-shard.nix} "$dir/flake.nix"
        mkdir "$dir/out"
        opts=(--no-write-lock-file --option allow-import-from-derivation false --override-input target .)
        per=8 heap=3G
        alone='["llm-gateway-asus","llm-gateway-assistant","llm-gateway-pi-lane","llm-gateway-settings-seeds-acer-swift","rf-lab-boundary","rf-lab-boundary-off"]'
        lane() {
          local rc=0 shard=$1
          printf '%s\n' "$shard" >"$dir/shard.json"
          shift
          light_held "$@" || rc=$?
          echo "nixos-flake-show: $shard took $light_run s, after $light_wait s waiting for light-work.lock" >&2
          if [ "$light_wait" = unknown ]; then
            waited=unknown
          elif [ "$waited" != unknown ]; then
            waited=$((waited + light_wait))
          fi
          return "$rc"
        }
        show() { lane "$1" "''${@:2}" nix flake show --json --all-systems "''${opts[@]}" "$dir"; }
        lane '"list"' nix eval --json "''${opts[@]}" "$dir#checks" >"$dir/list.json"
        show null >"$dir/out/rest.json" || {
          rc=$?
          echo "nixos-flake-show: the flake show of every output but checks exited $rc" >&2
          exit "$rc"
        }
        single() {
          show "$1" env -u GC_MAXIMUM_HEAP_SIZE >"$2" || {
            rc=$?
            echo "nixos-flake-show: the flake show of $1 exited $rc" >&2
            exit "$rc"
          }
        }
        solo=$(jq -c --argjson alone "$alone" \
          'to_entries[] | .key as $system | .value[] | select(IN($alone[])) | { $system, names: [.] }' "$dir/list.json")
        singles=()
        [ -z "$solo" ] || mapfile -t singles <<<"$solo"
        for c in "''${!singles[@]}"; do
          single "''${singles[c]}" "$dir/out/alone-$c.json"
        done
        list=$(jq -c --argjson per "$per" --argjson alone "$alone" \
          'to_entries[] | .key as $system | (.value - $alone) as $names | range(0; $names | length; $per) | { $system, names: $names[.:. + $per] }' \
          "$dir/list.json")
        batches=()
        [ -z "$list" ] || mapfile -t batches <<<"$list"
        for b in "''${!batches[@]}"; do
          show "''${batches[b]}" env GC_MAXIMUM_HEAP_SIZE="$heap" >"$dir/out/$b.json" && continue
          echo "nixos-flake-show: the batch ''${batches[b]} failed under GC_MAXIMUM_HEAP_SIZE=$heap: each of its checks in a process of its own" >&2
          rm "$dir/out/$b.json"
          list=$(jq -c '.system as $system | .names[] | { $system, names: [.] }' <<<"''${batches[b]}")
          mapfile -t singles <<<"$list"
          for c in "''${!singles[@]}"; do
            single "''${singles[c]}" "$dir/out/$b-$c.json"
          done
        done
        jq -s 'reduce .[] as $o ({}; . * $o)' "$dir"/out/*.json
      '';
  # the flake show, import-from-derivation off, so an output that needs IFD fails it (the light lane, per process, as
  # eval-only). Not in the pre-push hook (about 10 min): `just prove-pr nixos-config N` runs it on the PR-plus-main tree
  # for the merge comment (#1888). flakeShow runs the 5 checks of `alone` (2.1 to 3.5 GiB each, #1986) one per
  # process uncapped, the rest 8 to a process under a 3G heap cap, a batch over it one check per process. No check's derivation is evaluated,
  # and nothing is built: a check failing only when built waits for the scheduled full gate (or `just check-commit`).
  pushEvalTask = "nixos:push-eval";
  pushEval =
    gate "nixos-push-eval"
      (with pkgs; [
        nix
      ])
      ''
        # the show's JSON to a file, not a pipe: the kill's 137 is nix's own status, not jq's on a cut-off stream
        out=$(mktemp)
        trap 'rm -f "$out"' EXIT
        GC_FREE_SPACE_DIVISOR=16 ${lib.getExe flakeShow} >"$out" || {
          rc=$?
          [ "$rc" -ne 137 ] || echo "nixos-push-eval: a nix flake show was killed (SIGKILL) $SECONDS s into the push eval (the OOM killer; its largest process took 3.65 GiB on 2 Dec): push again when the host is idle" >&2
          exit "$rc"
        }
      '';
  heavyLane = name: ''
    if [ -z "''${NIXOS_QA_LOCKED:-}" ]; then
      if [ -e /run/work-locks/heavy-work.lock ]; then
        NIXOS_QA_LANE_FROM=$EPOCHSECONDS HEAVY_LOCK=/run/work-locks/heavy-work.lock HEAVY_LOCK_WAIT_MAX=21600 exec ${heavyLockWrappers}/bin/heavy-lane ${pkgs.coreutils}/bin/env NIXOS_QA_LOCKED=1 "$0" "$@"
      fi
      echo "${name}: no /run/work-locks/heavy-work.lock here, so no heavy-work lane: running unlocked" >&2
    fi
    [ -z "''${NIXOS_QA_LANE_FROM:-}" ] || export HEAVY_LOCK_WAIT_SECONDS=$((EPOCHSECONDS - NIXOS_QA_LANE_FROM)) NIXOS_QA_LANE_FROM=
  '';
  record = pkgs.callPackage ./pkgs/platform-record/package.nix { };
  # seconds per step, to see where a slow gate spends its time (#334); prek hides a passing hook's
  # output, so the push gate also appends them to NIXOS_QA_TIMES. Each step, failed ones included, also goes to the
  # Platform health dashboard (pkgs/platform-record)
  timed = lib.concatMapStringsSep "\n" (g: ''
    t=$SECONDS
    if ${lib.getExe g}; then r=pass; else r=$(step_result $?); fi
    echo "nixos-qa: ${g.name} took $((SECONDS - t)) s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
    ${lib.getExe record} gate-step gate=nixos-qa step=${g.name} seconds=$((SECONDS - t)) result="$r" sha="$sha"
    step_done ${g.name} "$r"
  '');
  # nixos:qa's step outcomes (scripts/test-qa-push.py runs them seeded): a run ends at its first red step. Exit 77 from
  # a step that read the probe while it was red (scripts/gate_probe.py) is skipped, not a red for the probe's reason.
  stepOutcomes = ''
    step_result() { if [ "$1" = 77 ] && [ "''${GATE_PROBE:-}" = red ]; then echo skipped; else echo fail; fi; }
    step_done() {
      case $2 in
        pass) ;;
        skipped) echo "nixos-qa: $1 skipped: it reads the gate probe, which is red in this run" >&2 ;;
        *) return 1 ;;
      esac
    }
  '';
  tests = [
    lintRatchetTest
    removedNamesTest
    nvimCheck
    nativeOtelFishTest
    claudeSettingsTest
    llmBenchTest
    nightQuietTest
    typedInterfacesTest
    deployRecipesTest
    hostsTableTest
    systemdCalendarTest
    systemdVerifyTest
    platformRecordsTest
    measurementTest
    scorecardTest
    shippingMetricsTest
    navMetricsTest
    waitMetricsTest
    rfBeaconsTest
    qaPushTest
  ];
  sideBySide = [
    workersEvalTest
    alloyOtlpTest
  ];
  # one nixos:qa step by the name its gate-step record gives (NIXOS_STEP), the rerun
  # RetroDueStepFailsRepeat names: about twenty steps have no task of their own, and the rest not always step's name
  qaSteps =
    lints
    ++ [
      fmtCheck
      secretsVerify
      probe
    ]
    ++ sideBySide
    ++ tests;
  stepRun = gate "nixos-step" [ ] ''
    # as nixos:qa: devenv tasks prints a failed task's stdout as its last 1000 lines only
    exec 1>&2
    case ''${NIXOS_STEP:?set NIXOS_STEP to a nixos:qa step name, as its gate-step record or alert gives it} in
    ${lib.concatMapStrings (g: "  ${g.name}) exec ${lib.getExe g} ;;\n") qaSteps}
      *) echo "nixos-step: $NIXOS_STEP is no nixos:qa step: ${
        toString (map (g: g.name) qaSteps)
      }" >&2; exit 1 ;;
    esac
  '';
  # the run's own record is written on every exit, so a failed or interrupted gate still shows
  # what this shell's gates were built from. The pre-push hook and a long-lived shell run the gates evaluated at
  # devenv entry: after a merge that changed these files they would check the new tree with the old test list. devenv
  # also loads devenv.local.nix and devenv.local.yaml when present (its bootstrapLib.nix, config.rs), so whether each
  # exists counts as well as its content
  builtFrom =
    let
      hash = p: if builtins.pathExists p then builtins.hashFile "sha256" p else "absent";
    in
    lib.concatMapStringsSep " " (p: "${baseNameOf (toString p)}=${hash p}") [
      ./devenv.nix
      ./devenv.yaml
      ./devenv.lock
      ./devenv.local.nix
      ./devenv.local.yaml
    ];
  # usage: devenv-fresh [ENTERED]: the tracked files in $PWD, the untracked local overrides in ENTERED, the checkout
  # the devenv was entered in (default $PWD; the pre-push hook checks the pushed commit in a worktree that has none)
  devenvFresh = gate "nixos-devenv-fresh" [ pkgs.coreutils ] ''
    entered=''${1:-$PWD}
    stale=""
    for pair in ${builtFrom}; do
      f=''${pair%%=*} want=''${pair#*=}
      case $f in devenv.local.*) f=$entered/$f ;; esac
      if [ "$want" = absent ]; then
        [ ! -e "$f" ] || stale="$stale $f"
        continue
      fi
      have=$(sha256sum "$f" 2>/dev/null) || have=missing
      [ "''${have%% *}" = "$want" ] || stale="$stale $f"
    done
    if [ -n "$stale" ]; then
      echo "nixos-qa: refused: this gate was built from another$stale than $PWD has (the devenv was entered before they changed): re-enter it (devenv shell -- true) and run again" >&2
      exit 1
    fi
  '';
  qa =
    gate "nixos-qa"
      (with pkgs; [
        coreutils
        gawk
        git
        jq
        python3
      ])
      ''
        # a gate built from other devenv files than this tree's would run a stale test list: refused, before the lock
        ${lib.getExe devenvFresh}
        ${heavyLane "nixos-qa"}
        sha=$(git rev-parse --short HEAD 2>/dev/null || echo none)
        NIXOS_QA_HEAD=$(git rev-parse HEAD 2>/dev/null || echo none)
        export NIXOS_QA_HEAD
        # manual: the scheduled gate is flake-check.timer (modules/homelab/flake-check.nix), which runs no nixos:qa
        mode=manual
        # devenv tasks prints a failed task's stdout as its last 1000 lines only, its stderr whole as it comes
        exec 1>&2
        # whether head= names what was checked: a manual run may be dirty
        checkout=dirty
        [ -n "$(git status --porcelain 2>/dev/null)" ] || checkout=clean
        start=$SECONDS
        on_exit() {
          local rc=$? result=fail
          [ "$rc" != 0 ] || result=pass
          ${lib.getExe record} gate gate=nixos-qa seconds=$((SECONDS - start)) result=$result sha="$sha" mode=$mode head="$NIXOS_QA_HEAD" checkout="$checkout" wait_seconds="''${HEAVY_LOCK_WAIT_SECONDS:-unknown}"
        }
        trap on_exit EXIT
        ${stepOutcomes}
        # always-loaded instructions: this repo's CLAUDE.md and the global one Home Manager links (names only, no path)
        ${lib.getExe record} instructions file=repo-CLAUDE.md bytes="$(wc -c <CLAUDE.md)"
        if [ -f "$HOME/.claude/CLAUDE.md" ]; then
          ${lib.getExe record} instructions file=global-CLAUDE.md bytes="$(wc -c <"$HOME/.claude/CLAUDE.md")"
        fi
        ${timed (
          lints
          ++ [
            fmtCheck
            secretsVerify
          ]
        )}
        ${lightHeld}
        probe_out() { GATE_PROBE=$(${lib.getExe probe}); }
        if light_held probe_out; then r=pass; else r=fail; fi
        echo "nixos-qa: ${probe.name} took $light_run s, after $light_wait s waiting for light-work.lock" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
        ${lib.getExe record} gate-step gate=nixos-qa step=${probe.name} seconds="$light_run" wait_seconds="$light_wait" result=$r sha="$sha"
        step_done ${probe.name} "$r"
        # a red probe ended the run at step_done above; a step that reads it exits 77 when red (step_result)
        [ "$r" = pass ] || GATE_PROBE=red
        export GATE_PROBE
        if [ "$r" = pass ]; then
          # each host's assertion and system.checks counts for the Platform health dashboard, one host per nix process
          for node in $(nix eval --json .#nixosConfigurations --apply builtins.attrNames | jq -r '.[]'); do
            nix eval --raw ".#nixosConfigurations.$node.config" \
              --apply 'c: toString (builtins.length c.assertions) + " " + toString (builtins.length c.system.checks) + "\n"' \
              | { read -r assertions checks; ${lib.getExe record} coverage node="$node" assertions="$assertions" system_checks="$checks"; }
          done
        fi
        # The slowest tests side by side where measured safe, each into its own log,
        # printed whole and recorded per step after all ended (#502); in this order, one after the other, elsewhere
        side_by_side() {
          local dir n e r secs bad=() order=()
          dir=$(mktemp -d)
          echo "nixos-qa: side by side, each step's log in $dir"
          while [ $# -gt 0 ]; do
            n=$1 e=$2
            shift 2
            order+=("$n")
            (
              t=$SECONDS
              if "$e" >"$dir/$n.log" 2>&1; then r=pass; else r=$(step_result $?); fi
              echo "$r $((SECONDS - t))" >"$dir/$n.res"
            ) &
          done
          wait
          for n in "''${order[@]}"; do
            # no .res: the step's subshell died (OOM, a signal) before writing one; its log is printed all the same
            # seconds=0, not "?": the dashboard unwraps it as a number
            if [ -f "$dir/$n.res" ]; then read -r r secs <"$dir/$n.res"; else
              r=fail secs=0
              echo "== $n: no result written (killed?)"
            fi
            echo "== $n: $r"
            cat "$dir/$n.log"
            echo "nixos-qa: $n took $secs s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
            ${lib.getExe record} gate-step gate=nixos-qa step="$n" seconds="$secs" result="$r" sha="$sha"
            step_done "$n" "$r" || bad+=("$n")
          done
          [ ''${#bad[@]} -eq 0 ] || { echo "nixos-qa: failed side by side: ''${bad[*]}" >&2; return 1; }
        }
        # asus only: the only host with a measured side-by-side run (24 GiB free); msi joins once its peak is measured.
        # Free memory is the smaller of the host's MemAvailable and this gate's own cgroup headroom, read once at the start:
        # a capped unit on asus saw 24 GiB available and was killed (#502)
        free_gib() {
          local avail cg max cur
          avail=$(awk '/^MemAvailable:/ { print $2 * 1024 }' /proc/meminfo)
          cg=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
          max=$(cat "$cg/memory.max" 2>/dev/null || echo max)
          if [ "$max" != max ] && cur=$(cat "$cg/memory.current" 2>/dev/null) && [ $((max - cur)) -lt "$avail" ]; then
            avail=$((max - cur))
          fi
          echo $((avail / 1073741824))
        }
        together=
        if [ "$(uname -n)" = asus-b460m ] && [ "$(free_gib)" -ge 10 ]; then together=1; fi
        if [ -n "$together" ]; then
          side_by_side ${lib.concatMapStringsSep " " (g: "${g.name} ${lib.getExe g}") sideBySide}
        else
          ${timed sideBySide}
        fi
        ${timed tests}
      '';

  # Checks the PUSHED commit in a throwaway worktree, so neither unstaged edits nor a different checked-out branch can
  # make it pass. prek runs it for the first ref that brings new commits only (the shim refuses a push that brings them
  # to two refs). It runs the lints, the format check and secrets-verify, with no evaluation, build or work lock, and
  # owes the full gate: result=owed is never a pass. The push eval is nixos:push-eval.
  qaPush =
    gate "nixos-qa-push"
      (with pkgs; [
        git
        coreutils
      ])
      ''
        rev=''${PRE_COMMIT_TO_REF:-HEAD}
        case $rev in 0000000000000000000000000000000000000000) exit 0 ;; esac
        tree=$(mktemp -d)
        trap 'git worktree remove --force "$tree"' EXIT
        git worktree add --quiet --detach "$tree" "$rev"
        cd "$tree"
        unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
        t=$SECONDS
        ${timedEach pushLints}
        echo "nixos-qa: full QA not run for $(git rev-parse HEAD), owed to the scheduled gate on main" >&2
        ${lib.getExe record} gate gate=nixos-qa-push seconds=$((SECONDS - t)) result=owed sha="$(git rev-parse --short HEAD)" mode=fast head="$(git rev-parse HEAD)" checkout=clean
      '';

  # Offline analysis of a capture (no device involved): management-frame
  # breakdown and, crucially, any deauth/disassoc frames with their reason codes
  # — how you recognise a disconnect in a trace without transmitting anything.
  rfAnalyze =
    gate "rf-analyze"
      (with pkgs; [
        coreutils
        gawk
        wireshark-cli
      ])
      ''
        exec >&2
        # shellcheck disable=SC2012
        f=''${RF_PCAP:-$(ls -t "$HOME"/rf-lab-captures/*.pcap 2>/dev/null | head -1)}
        if [ -z "''${f:-}" ] || [ ! -e "$f" ]; then echo "no pcap (set RF_PCAP=path)"; exit 1; fi
        echo "Analyzing $f"
        echo "== management-frame subtypes:"
        tshark -r "$f" -Y 'wlan.fc.type==0' -T fields -e wlan.fc.type_subtype 2>/dev/null \
          | sort | uniq -c | sort -rn | gawk '
              BEGIN{n["0x0000"]="assoc-req";n["0x0001"]="assoc-resp";n["0x0004"]="probe-req";
                    n["0x0005"]="probe-resp";n["0x0008"]="beacon";n["0x000a"]="disassoc";
                    n["0x000b"]="auth";n["0x000c"]="deauth"}
              {name=(n[$2]?n[$2]:"subtype "$2); printf "  %6d  %s\n",$1,name}'
        echo "== deauth/disassoc frames (reason codes):"
        tshark -r "$f" -Y 'wlan.fc.type_subtype==0x0c || wlan.fc.type_subtype==0x0a' \
          -T fields -e wlan.sa -e wlan.da -e wlan.fixed.reason_code 2>/dev/null \
          | sort | uniq -c | sort -rn | gawk '{printf "  %4d  src=%s dst=%s reason=%s\n",$1,$2,$3,$4} END{if(NR==0)print "  (none in this trace)"}'
        echo "== top source addresses:"
        tshark -r "$f" -T fields -e wlan.sa 2>/dev/null | sort | uniq -c | sort -rn | head -8 \
          | gawk '{printf "  %6d  %s\n",$1,$2}'
      '';

  rfBeaconsTest =
    gate "rf-beacons-test"
      (with pkgs; [
        bash
        wireshark-cli
        gawk
        coreutils
        gnugrep
      ])
      ''
        bash scripts/rf-beacons-test.sh
      '';

  # Offline classification test: assert rf:analyze's decode recognises each
  # crafted fixture (beacon count, deauth/disassoc reason codes). No device.
  rfAnalyzeTest =
    gate "rf-analyze-test"
      (with pkgs; [
        bash
        wireshark-cli
        coreutils
        gnugrep
      ])
      ''
        bash scripts/rf-analyze-test.sh
      '';

  task = description: app: {
    inherit description;
    exec = lib.getExe app;
  };

  hook = name: stage: app: {
    enable = true;
    inherit name;
    entry = lib.getExe app;
    language = "system";
    stages = [ stage ];
    pass_filenames = false;
    always_run = true;
  };
in
{
  imports = [
    "${inputs.platform}/modules/commit-conventions.nix"
    "${inputs.platform}/modules/comment-ban.nix"
    "${inputs.platform}/modules/gate-record.nix"
    "${inputs.platform}/modules/git-hooks-worktree.nix"
  ];

  packages = with pkgs; [
    just
    shellcheck
    sops
    age
    jq
    nh
    inputs.deploy-rs.packages.${pkgs.stdenv.hostPlatform.system}.default
  ];

  platform.commit-conventions.enable = true;
  platform.commentBan.enable = true;

  tasks = {
    "nixos:lint-comments" =
      task "The comment ban (platform:comment-ban): no tracked file over its comment-ban-baseline.json entry, no entry or the total above the merge base with origin/main" lintComments;
    "nixos:lint-pointers" =
      task "Path pointers in .nix files, docs and .sh and .py comments that resolve to no tracked file" lintPointers;
    "nixos:lint-nix" =
      task "statix check over the tree (statix.toml's ignores) and deadnix --fail over every tracked .nix file" nixLint;
    "nixos:lint-glue-ratchet" =
      task "the glue ratchet categories (scripts/lint_ratchet.py) of each changed file held to the merge base with origin/main; the repo's totals" glueRatchet;
    "nixos:lint-ratchet-test" =
      task "lint_ratchet.py glue: the glue ratchet in a scratch repo" lintRatchetTest;
    "nixos:lint-marker-grammar" =
      task "lint-marker-grammar.py: a Grade:, Slot:, Done: or Live: pattern in a re call outside factory_machine.py, held to scripts/marker-grammar-baseline.json, whose entries only shrink from the merge base with origin/main" markerGrammar;
    "nixos:lint-removed-names" =
      task "removed-names.py: an option or unit name the change removes, left in a tracked .md outside docs/records/, when a .md or .nix file changed since origin/main" removedNames;
    "nixos:removed-names-test" =
      task "removed-names.py in scratch repos: test-removed-names.py" removedNamesTest;
    "nixos:lint-shell" = task "shellcheck scripts/*.sh" lintShell;
    "nixos:deploy-rs-pins" =
      task "deploy-rs's rev agrees in devenv.yaml, devenv.lock and flake.lock (seeded: each drift fails with both revs)" deployRsPins;
    "nixos:fmt-check" =
      task "nix fmt -- --ci: the flake's formatter fails on any file it would change (and rewrites it)" fmtCheck;
    "nixos:lint-pkgs-ruff" =
      task "Every pkgs/<name> package.nix's ruff lines, run as its build runs them under the flake.lock's ruff; run for the pkgs/<name> a change touches, for every one when it changes flake.lock; the push hook no longer runs it" pkgsRuffLint;
    "nixos:secrets-verify" =
      task "Decrypt-check wifi credentials (skips without an age key)" secretsVerify;
    "nixos:nvim-check" = task "Build lenovo's nvim and start the generated config headless" nvimCheck;
    "nixos:flake-show" =
      task "nix flake show --json --all-systems as the push eval runs it: the checks 8 to a nix process under a 3G heap cap, the JSON merged" flakeShow;
    "nixos:claude-settings-test" =
      task "Generated Claude settings: default mode, bypass on request, no OTLP leak, Bash outlives its startup shell path" claudeSettingsTest;
    "nixos:llm-bench-test" =
      task "llm-bench (#493): the capacity run against the fake Paddock, quantile floors, no prompt in an aggregate" llmBenchTest;
    "nixos:workers-eval-test" =
      task "The developer-environment module rejects each wrong configuration at eval" workersEvalTest;
    "nixos:systemd-calendar-test" =
      task "The systemd-calendar check passes parsing NixOS and Home Manager timer specs and fails, naming the timer (and user), on a bad one (fixture trees)" systemdCalendarTest;
    "nixos:systemd-verify-test" =
      task "The systemd-verify check passes a clean tree and fails, printing the line, on an unknown key, unknown section, unparseable value, non-absolute path, removed option or refused unit, in system or Home Manager units (fixture trees)" systemdVerifyTest;
    "nixos:night-quiet-test" =
      task "The quiet hosts throttle from the clock: the decision tested over the night's edges and midnight (the power schedule itself is checks.x86_64-linux.power-schedule-hosts and power-schedule-seeds-N)" nightQuietTest;
    "nixos:qa-push-test" =
      task "The pre-push hook without Nix: every push runs the lints, format and secrets checks on the pushed commit and records the full gate owed, never a green; evaluation is not in the hook; the shim refuses new commits to two refs; nixos:qa takes the heavy-work lock once (an ancestor's counts); the push eval shows the checks 8 to a nix process under the light lane and a 3G heap cap, retrying a batch out of memory one check per process" qaPushTest;
    ${pushEvalTask} =
      task "The evaluation (nix flake show, IFD off), not in the pre-push hook: just prove-pr runs it on the PR-plus-main tree" pushEval;
    "nixos:alloy-otlp-test" =
      task "acer's OTLP fragment, as evaluated, on its own Alloy and run flags: log prompts, identities and trace ids never reach Loki (metric exemplars stop at acer's queue: Prometheus stores none)" alloyOtlpTest;
    "nixos:platform-records-test" =
      task "Platform records: every writer's kind is one the journal collector ships, the line goes to the journal as platform-<kind>, a refused line never fails the caller unless PLATFORM_RECORD_REQUIRE_JOURNAL=1" platformRecordsTest;
    "nixos:measurement-test" =
      task "Measurement doc and targets: every metric in both with the same fields, a live one with a query, target and a panel reading the same kinds and series, at most six per area or a named exception, a max age per record kind" measurementTest;
    "nixos:scorecard-test" =
      task "The packaged platform scorecard on a fake Prometheus and Loki: pass and fail against the threshold, no query, a failed, empty or non-number reading unknown, a quiet record kind stale, an unreachable or unready backend exits 2; the real targets with no answers: nothing passes" scorecardTest;
    "nixos:shipping-metrics-test" =
      task "Shipping collector on a fake GitHub and Loki: issues split actionable/parked/archived, a failed source leaves no series and keeps its stale timestamp, an undeclared name is refused" shippingMetricsTest;
    "nixos:wait-metrics-test" =
      task "The dashboards check's exporter wait: a late exporter is waited for; none listening, no expected series or an exited exporter fails as 'exporter did not start' within its bound" waitMetricsTest;
    "nixos:nav-metrics-test" =
      task "Navigation collector on fixture transcripts: counts, misses and repeat reads by role, no prompt, command or path in the textfile, a thin role writes its sample size alone, a failed section is a series" navMetricsTest;
    "nixos:typed-interfaces-test" =
      task "no types.attrs option and no `or` fallback on a sam.* option read; seeded snippets of both are caught" typedInterfacesTest;
    "nixos:hosts-table-test" =
      task "scripts/hosts-table.py on seeded tables: nodes, hostnames, check NAME refusing a non-entry with exit 1, exit 2 on no entry before the arguments or on bad usage, HOSTS_TABLE unset or empty reads flake-modules/hosts.nix; its shebang, stdlib only, no process; its glue-ratchet line; the Justfile HOST recipes and ssh-known-hosts-verify.sh call it; while origin/main has the shell version, only #1746's files differ from the merge base with it" hostsTableTest;
    "nixos:deploy-recipes-test" =
      task "just deploy and dry-activate against stub nix/ssh/sudo/systemctl: deploy starts the host's deploy unit and keeps its status; dry-activate runs in the nixwork slice behind the deploy lane, and a failed dry activation or closure diff fails it though deploy-rs reports success" deployRecipesTest;
    "nixos:qa" = task "Every gate above, in order" qa;
    "nixos:step" =
      task "One nixos:qa step by its recorded name, NIXOS_STEP=<step>: the rerun a red gate's alert names" stepRun;
    "platform:scorecard" = {
      description = "Every metric in metrics/targets.json read from Prometheus and Loki: reading, target and pass, fail, stale or unknown per area; exits 2 when a backend is unreachable (SCORECARD_PROMETHEUS_URL, SCORECARD_LOKI_URL override sam.fleet's)";
      exec = "${lib.getExe scorecard} \"$DEVENV_ROOT/metrics/targets.json\"";
    };

    "rf:analyze" =
      task "offline pcap analysis: mgmt frames + deauth/disassoc reason codes (RF_PCAP)" rfAnalyze;
    "rf:beacons-test" =
      task "offline: rf:beacons' AP table on the crafted fixtures: hidden SSIDs, escaped control bytes (#42)" rfBeaconsTest;
    "rf:analyze-test" =
      task "offline: assert rf:analyze classifies the crafted pcap fixtures" rfAnalyzeTest;
  };

  git-hooks.hooks = {
    nixfmt = {
      enable = true;
      package = pkgs.nixfmt;
      excludes = [ "^flake-modules/hosts\\.nix$" ];
    };
    nixos-lint-pointers = hook "Path pointers" "pre-commit" lintPointers;
    statix = {
      enable = true;
      package = pkgs.statix;
      stages = [ "pre-commit" ];
    };
    deadnix = {
      enable = true;
      package = pkgs.deadnix;
      stages = [ "pre-commit" ];
    };
    nixos-lint-glue-ratchet = hook "glue ratchet" "pre-commit" glueRatchet // {
      entry = "env LINT_RATCHET_STAGED=1 ${lib.getExe glueRatchet}";
      types_or = [
        "nix"
        "python"
        "shell"
      ];
      pass_filenames = true;
      require_serial = true;
      always_run = false;
    };
    nixos-lint-shell = hook "shellcheck" "pre-commit" lintShell;
    nixos-deploy-rs-pins = hook "deploy-rs pins agree" "pre-commit" deployRsPins;
    nixos-qa-push = hook "Lints, format and secrets on the pushed commit" "pre-push" qaPush;
  };
}
