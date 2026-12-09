# The gates, by binding (search `^  <name> =`): each check is a `gate` (writeShellApplication) in the let below.
# `lints` (also pre-commit's hooks), `tests` (nixos:qa runs them in order after the probe), `sideBySide` (the flake
# check and the slowest tests, in parallel on asus), `qa` (nixos:qa: every gate), `qaPush` (pre-push: qa on the pushed
# commit in a temporary worktree, recording a green tree); then `tasks` (one nixos:* task per gate, its description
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
    statix
    deadnix
    nix
  ];
  nixRatchet = gate "nixos-lint-nix-ratchet" ratchetInputs ''
    python3 scripts/lint_ratchet.py nix "$@"
  '';
  glueRatchet = gate "nixos-lint-glue-ratchet" ratchetInputs ''
    python3 scripts/lint_ratchet.py glue "$@"
  '';
  lintRatchetTest = gate "nixos-lint-ratchet-test" ratchetInputs ''
    python3 scripts/test-lint-ratchet.py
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
        python3
        jq
        gnugrep
        coreutils
      ])
      ''
        p=$(python3 scripts/gate_probe.py nvim-check)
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

  # What `nix flake check --all-systems` checks, without its one process, which holds every host and is killed under a
  # 4G cap: a node's deploy pair per nix process, the other checks in one nix-eval-jobs run, every other output in a
  # nix process of its own. Builds every x86 host (its deploy-activate check holds the toplevel)
  # and evaluates the aarch64 Pis: the one place a host build is checked. An output kind not listed here
  # fails the step, so a new kind cannot go unchecked.
  # GC_FREE_SPACE_DIVISOR=16 (Boehm default 3) collects more often: acer-swift deploy check 2809 MiB, not
  # 3174 MiB, under the 4G cap, for about +40% evaluation time on that process (#359).
  # what a gate step built off its own node would compile against: CUDA or the NVIDIA driver (#502); one pattern for the
  # flake check and scripts/gate_defer.py (GATE_HEAVY)
  gateHeavy = "-cuda[0-9._]*-|cuda_|nvidia-x11";
  # the output kinds the flake check evaluates, as `nix flake show --json | jq -c keys` prints them
  samExpected = builtins.toJSON {
    acer-swift = [ "edge-inside-names" ];
    lenovo = [ "adguard-dns" ];
  };
  flakeKinds = builtins.toJSON (lib.importJSON ./scripts/flake-output-kinds.json);
  flakeCheck =
    gate "nixos-flake-check"
      (with pkgs; [
        nix
        nix-eval-jobs
        jq
        gawk
        gnugrep
        gnused
        coreutils
      ])
      ''
        export GC_FREE_SPACE_DIVISOR=16
        names() { nix eval --json --no-write-lock-file ".#$1" --apply builtins.attrNames | jq -r '.[]'; }
        # a listing in `for x in $(names ...)` loses its exit status: a failed one would pass the step short of its outputs
        listed() { list=$(names "$1") || { echo "nixos-flake-check: listing $1 failed" >&2; exit 1; }; }
        # one line per output with its seconds, so a slow step shows where it spends them (#502)
        took() { echo "nixos-flake-check: $1 took $((SECONDS - $2)) s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2; }
        drv() {
          local t=$SECONDS
          echo "nixos-flake-check: $1" >&2
          cur=$1
          got=$(nix eval --raw --no-write-lock-file ".#$1.drvPath")
          cur=""
          took "eval $1" "$t"
        }
        # each host's toplevel drvPath, "host drv" per line: seventh-host-test takes them as its unseeded baselines, and
        # this tree's eval record (scripts/eval_record.py) at the end
        toplevels=''${NIXOS_QA_TOPLEVELS:-}
        own=""
        if [ -z "$toplevels" ]; then
          own=$(mktemp)
          toplevels=$own
        fi
        # this checkout's tree when clean: what passes here is recorded for it, a flake show recorded for it not rerun
        began=$(${lib.getExe evalRecord} tree 2>/dev/null) || began=""
        # Every output is evaluated, as before; only a build is ever left out. A check whose build would compile against
        # CUDA or the NVIDIA driver is built only on the host it deploys to (deploy-activate-<node>, deploy-schema-<node>,
        # both of which pull the node's closure) and deferred to that host's gate elsewhere: the dry-run that found it
        # already asked the substituters. A heavy check of no node is built only on a host whose own system has CUDA,
        # and fails the step elsewhere rather than go unbuilt. Deferrals are listed at the end, in NIXOS_QA_TIMES and as
        # deferred gate-step records. CUDA shows in the to-build derivations' inputs (cuda_cudart, nvidia-x11), not in a
        # name: asus's CUDA Ollama is plain ollama-0.x (#502).
        # args: this host, the check's name, the derivations a build would compile, their inputs, 1 if this host's system
        # has CUDA
        heavy='${gateHeavy}'
        decide() {
          local node=
          case $2 in deploy-activate-* | deploy-schema-*) node=''${2#deploy-*-} ;; esac
          if [ -z "$3" ] || ! grep -qE -e "$heavy" <<<"$4"; then
            echo build
          elif [ -n "$node" ]; then
            if [[ $1 == "$node"* ]]; then echo build; else echo foreign; fi
          elif [ "$5" = 1 ]; then
            echo build
          else
            echo nodeless
          fi
        }
        me=$(uname -n)
        # an output that fails to evaluate or dry-run fails the step without a build record: this one names it, or
        # ScheduledGateRed and RetroDueStepFailsRepeat can name the step alone and rerun the whole gate
        # an empty $cur records nothing: every guard and evaluation before the per-output loop names itself first
        cur=""
        failed_output() {
          local rc=$?
          [ -z "$own" ] || rm -f "$own"
          [ "$rc" -eq 0 ] || [ -z "$cur" ] \
            || ${lib.getExe record} gate-step gate=nixos-qa step=nixos-flake-check check="$cur" owner="$me" seconds=0 result=fail head="''${NIXOS_QA_HEAD:-}"
          rm -rf "''${roots:-}" || true
        }
        trap failed_output EXIT
        cudahost=0
        if nix-store -qR /run/current-system 2>/dev/null | grep -qE -e "$heavy"; then cudahost=1; fi
        deferred=()
        here=$(nix eval --raw --impure --expr builtins.currentSystem)
        # VM checks (NixOS tests, the ones with a driver) boot QEMU, up to 4 GiB: the gate refuses to run on lenovo
        if [ "$(${pkgs.coreutils}/bin/uname -n)" = lenovo-21CB001PMX ]; then
          cur=vm-list
          t=$SECONDS
          # shellcheck disable=SC2016 # the single-quoted ''${n} is Nix's, not the shell's
          vms=$(nix eval --json --no-write-lock-file ".#checks.$here" \
            --apply 'cs: builtins.filter (n: cs.''${n} ? driver) (builtins.attrNames cs)' | jq -r '.[]')
          took vm-list "$t"
          if [ -n "$vms" ]; then
            cur=""
            echo "nixos-flake-check: refused on lenovo: $(tr '\n' ' ' <<<"$vms")boot a QEMU VM (memory); run the gate on msi or acer" >&2
            exit 1
          fi
        fi
        # scripts/test-flake-output-kinds.py compares the flake with flakeKinds in seconds, without evaluating an output
        cur=flake-output-kinds
        cached=""
        if kinds=$(${lib.getExe evalRecord} flake-show); then
          cached=1
          echo "nixos-flake-check: flake show skipped: tree ''${began:0:12} passed it before under this nix (eval record; NIXOS_EVAL_RECORD=0 runs it)" >&2
        else
          kinds=$(${lib.getExe flakeShow} | jq -c 'keys')
        fi
        [ "$kinds" = '${flakeKinds}' ] \
          || { echo "nixos-flake-check: flake outputs are $kinds: add the new kind to this step" >&2; exit 1; }
        # after the comparison: recorded kinds that differ leave the fail record alone
        [ -z "$cached" ] \
          || ${lib.getExe record} gate-step gate=nixos-qa step=nixos-flake-check check=flake-output-kinds owner="$me" seconds=0 result=cached head="''${NIXOS_QA_HEAD:-}"
        # flake show omits legacyPackages' contents: pkgsDir's entries are evaluated here, built only by pool-merge-check
        cur=legacyPackages
        t=$SECONDS
        nix eval --no-write-lock-file .#legacyPackages \
          --apply 'builtins.mapAttrs (_: s: builtins.mapAttrs (_: p: p.drvPath) s.pkgsDir)' >/dev/null
        took legacyPackages "$t"
        cur=overlays
        t=$SECONDS
        nix eval --no-write-lock-file .#overlays --apply 'builtins.mapAttrs (_: o: assert builtins.isFunction o; true)' >/dev/null
        took overlays "$t"
        cur=templates
        t=$SECONDS
        nix eval --no-write-lock-file .#templates \
          --apply 'builtins.mapAttrs (_: t: assert builtins.pathExists t.path && builtins.isString t.description; true)' >/dev/null
        took templates "$t"
        cur=output-list
        all=()
        for kind in packages checks; do
          listed "$kind"
          systems=$list
          for s in $systems; do
            listed "$kind.$s"
            for o in $list; do all+=("$kind.$s.$o"); done
          done
        done
        # A host's deploy-activate check wraps its toplevel (flake-modules/deploy.nix), so evaluating that check
        # evaluates the host: a process for the toplevel alone evaluated acer and msi a second time (75 s each). After
        # the checks, its derivation must hold a NixOS system, or the toplevel is evaluated on its own after all; that
        # it is this host's rests on mkNode, which scripts/test-gate-steps.py pins.
        # args: the host, then every output; prints the deploy-activate check of that name
        covered() {
          local h=$1 c
          shift
          for c in "$@"; do
            case $c in checks.*.deploy-activate-"$h") echo "$c" && return ;; esac
          done
        }
        declare -A pre=() evalwith=() evs=() samof=()
        # args: the system, the check; true for a deploy check whose node has both
        paired() {
          local node=""
          case $2 in deploy-activate-* | deploy-schema-*) node=''${2#deploy-*-} ;; esac
          [ -n "$node" ] && [[ " ''${all[*]} " == *" checks.$1.deploy-activate-$node "* ]] \
            && [[ " ''${all[*]} " == *" checks.$1.deploy-schema-$node "* ]]
        }
        # Every other check, of every system, in one nix-eval-jobs run: its workers share nixpkgs and the fleet's modules
        # (2 workers x 2048 MiB, the run capped at their sum). A check it prints no drvPath for (an error line, a worker
        # killed over its budget, a run that died mid-line) is evaluated by drvpath in a nix eval of its own, as before:
        # never a failed step on the run's account. The roots keep the run's drvs until the step ends, its builds hours
        # later.
        roots=$(mktemp -d)
        evaljobs() {
          local t=$SECONDS c kind s o skip="" sel out rc=0 lines a v e n=0
          for c in "''${all[@]}"; do
            IFS=. read -r kind s o <<<"$c"
            [ "$kind" != checks ] || ! paired "$s" "$o" || skip+=" \"$s.$o\""
          done
          # shellcheck disable=SC2016 # the single-quoted ''${s} and ''${n} are Nix's, not the shell's
          sel='cs: let skip = ['"$skip"' ]; in builtins.mapAttrs (s: c: builtins.removeAttrs c (builtins.filter
            (n: builtins.elem "''${s}.''${n}" skip) (builtins.attrNames c)) // { recurseForDerivations = true; }) cs'
          echo "nixos-flake-check: eval every check but the deploy pairs in one nix-eval-jobs run" >&2
          out=$(nix-eval-jobs --flake .#checks --select "$sel" --workers 2 --max-memory-size 2048 --gc-roots-dir "$roots") || rc=$?
          [ "$rc" -eq 0 ] || echo "nixos-flake-check: nix-eval-jobs exited $rc: the checks it printed no drvPath for fall back" >&2
          # line by line: a truncated last line (the run killed while writing) loses only itself
          lines=$(jq -rR 'fromjson? | select(.drvPath) | "\(.attrPath | join(".")) \(.drvPath) \((.stats.wallMs // 0) / 1000 | round)"' \
            <<<"$out") || lines=""
          while read -r a v e; do
            [ -n "$a" ] || continue
            pre[checks.$a]=$v
            evs[checks.$a]=$e
            evalwith[checks.$a]=nix-eval-jobs
            n=$((n + 1))
          done <<<"$lines"
          jq -rR 'fromjson? | select(.error) | "nixos-flake-check: nix-eval-jobs failed on checks.\(.attrPath | join(".")): it falls back"' <<<"$out" >&2 || true
          took "eval $n checks in nix-eval-jobs" "$t"
        }
        # deploy-activate-<node> and deploy-schema-<node> hold the same host: one process evaluates the pair (acer: 86 s
        # and +40 MiB for both, 86 s for either alone); nix-eval-jobs refuses acer's and msi's pair at any budget up to
        # 6 GiB (4.2 GiB as a nix eval of their own). Sets d to the check's drvPath and with to its eval_with=: a pair's
        # records name each other, the pair's eval seconds on the check evaluated first, 0 on the other; a check from
        # the run names nix-eval-jobs, its own wallMs its eval seconds (evs), the run's wall time only in
        # NIXOS_QA_TIMES; a check evaluated alone names none.
        drvpath() {
          local s=''${1#checks.} o out node a v want
          o=''${s#*.}
          s=''${s%%.*}
          d=''${pre[$1]:-}
          with=''${evalwith[$1]:-}
          [ -z "$d" ] || return 0
          if paired "$s" "$o"; then
            node=''${o#deploy-*-}
            echo "nixos-flake-check: eval checks.$s.deploy-activate-$node and deploy-schema-$node in one process" >&2
            # the host's own sam.checks (modules/core/checks.nix) are printed by the same process: one evaluation per host
            out=$(nix eval --json --impure --no-write-lock-file --expr "let f = builtins.getFlake (toString ./.); cs = f.checks.$s; in {
              pair = map (n: cs.\''${n}.drvPath) [ \"deploy-activate-$node\" \"deploy-schema-$node\" ];
              sam = builtins.mapAttrs (_: c: c.drvPath) f.nixosConfigurations.$node.config.sam.checks;
            }")
            pre[checks.$s.deploy-activate-$node]=$(jq -er '.pair[0]' <<<"$out") || return 1
            pre[checks.$s.deploy-schema-$node]=$(jq -er '.pair[1]' <<<"$out") || return 1
            samof[$node]=$(jq -er '.sam | keys | join(" ")' <<<"$out") || return 1
            want=$(jq -r --arg h "$node" '.[$h] // [] | sort | join(" ")' <<<'${samExpected}')
            [ "''${samof[$node]}" = "$want" ] || {
              echo "nixos-flake-check: $node's sam.checks are [''${samof[$node]}] but the gate expects [$want] (samExpected in devenv.nix)" >&2
              return 1
            }
            while read -r a v; do
              [ -z "$a" ] || pre[sam.$node.$a]=$v
            done < <(jq -r '.sam | to_entries[] | "\(.key) \(.value)"' <<<"$out")
            evalwith[checks.$s.deploy-activate-$node]=checks.$s.deploy-schema-$node
            evalwith[checks.$s.deploy-schema-$node]=checks.$s.deploy-activate-$node
            d=''${pre[$1]}
            with=''${evalwith[$1]}
          else
            echo "nixos-flake-check: $1 not in the nix-eval-jobs run: eval in a process of its own" \
              | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
            d=$(nix eval --raw --no-write-lock-file ".#$1.drvPath")
            pre[$1]=$d
            case $o in
              deploy-*-*)
                node=''${o#deploy-*-}
                [ "$(jq -r --arg h "$node" '.[$h] // [] | length' <<<'${samExpected}')" = 0 ] || {
                  echo "nixos-flake-check: $node expects sam.checks but is not paired: it needs both deploy-activate-$node and deploy-schema-$node" >&2
                  return 1
                }
                ;;
            esac
          fi
        }
        # eval, dry-run and build one check on this host; args: its name, and the name decide() reads (a deploy check's
        # node, a sam check's own)
        build_check() {
          local c=$1 o=$2 d with ev t dry todo inputs n m r owner
          cur=$c
          t=$SECONDS
          drvpath "$c"
          ev=''${evs[$c]:-$((SECONDS - t))}
          echo "nixos-flake-check: eval $c took $ev s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
          # a failed dry-run fails the step: read as "nothing to build" it would hide the check (nix 2.34 also
          # exits 0 on "don't know how to build")
          if ! dry=$(nix build --dry-run --no-link "$d^*" 2>&1) || grep -q "know how to build" <<<"$dry"; then
            printf '%s\n' "$dry" >&2
            echo "nixos-flake-check: the dry-run of $c failed" >&2
            exit 1
          fi
          todo=$(awk '/will be built:/ { f = 1; next } /will be fetched|^[^ ]/ { f = 0 } f { print $1 }' <<<"$dry")
          inputs=""
          # shellcheck disable=SC2086 # one store path per word
          if [ -n "$todo" ]; then inputs=$(nix-store -q --references $todo); fi
          n=$(grep -c . <<<"$todo" || true)
          m=$(awk '/will be fetched/ { f = 1; next } /^[^ ]/ { f = 0 } f && $1 ~ /^[/]nix[/]store[/]/ { c++ } END { print c + 0 }' <<<"$dry")
          t=$SECONDS
          case $(decide "$me" "$o" "$todo" "$inputs" "$cudahost") in
            build)
              echo "nixos-flake-check: build $c (compiles $n) $d" >&2
              # one record per check built here, for "where a gate's time goes" (Shipping): build and eval seconds,
              # the derivations it compiled and fetched, and its result: compiled here (built), only substituted
              # (fetched), already in the store (present), a failed build (fail), or nothing built at all (dry).
              # owner is this host, so an owning host's own deploy check is the other half of a deferral
              if [ -n "''${NIXOS_FLAKE_CHECK_DRY:-}" ]; then
                r=dry
              elif ! nix build --no-link "$d^*"; then
                cur=""
                ${lib.getExe record} gate-step gate=nixos-qa step=nixos-flake-check check="$c" owner="$me" seconds=$((SECONDS - t)) eval_seconds="$ev" eval_with="$with" compiled="$n" fetched="$m" result=fail head="''${NIXOS_QA_HEAD:-}" drv="$d"
                exit 1
              elif [ "$n" -gt 0 ]; then
                r=built
              elif [ "$m" -gt 0 ]; then
                r=fetched
              else
                r=present
              fi
              took "build $c" "$t"
              ${lib.getExe record} gate-step gate=nixos-qa step=nixos-flake-check check="$c" owner="$me" seconds=$((SECONDS - t)) eval_seconds="$ev" eval_with="$with" compiled="$n" fetched="$m" result=$r head="''${NIXOS_QA_HEAD:-}" drv="$d"
              cur=""
              ;;
            foreign)
              owner=''${o#deploy-*-}
              deferred+=("$owner:$c")
              echo "nixos-flake-check: deferred $c to $owner (compiles $n) $d: it would compile against $(grep -E -e "$heavy" <<<"$inputs" | sed 's|^/nix/store/[a-z0-9]*-||' | tr '\n' ' ')" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
              ${lib.getExe record} gate-step gate=nixos-qa step=nixos-flake-check check="$c" owner="$owner" seconds=0 result=deferred head="''${NIXOS_QA_HEAD:-}" drv="$d"
              cur=""
              ;;
            nodeless)
              # a refusal, not this check failing: a fail record would name a rerun that builds and passes
              cur=""
              echo "nixos-flake-check: $c would compile against CUDA on $me, whose system has none, and names no deploy node to defer to: name it deploy-*-<node> or run this gate on a CUDA host" >&2
              exit 1
              ;;
          esac
        }
        listed nixosConfigurations
        hosts=$list
        for k in $(jq -r 'keys[]' <<<'${samExpected}'); do
          cur=sam-expected.$k
          grep -qxF -- "$k" <<<"$hosts" || { echo "nixos-flake-check: samExpected names $k, which is not a nixosConfigurations host" >&2; exit 1; }
          [[ " ''${all[*]} " == *".deploy-activate-$k "* && " ''${all[*]} " == *".deploy-schema-$k "* ]] \
            || { echo "nixos-flake-check: $k expects sam.checks but has no deploy pair (deploy-activate-$k and deploy-schema-$k) to evaluate them with" >&2; exit 1; }
        done
        cur=output-list
        listed formatter
        formatters=$list
        cur=""
        held=()
        for h in $hosts; do
          c=$(covered "$h" "''${all[@]}")
          if [ -n "$c" ]; then held+=("$h:$c"); else
            drv "nixosConfigurations.$h.config.system.build.toplevel"
            echo "$h $got" >>"$toplevels"
            cur=sam-checks.$h
            [ "$(nix eval --json --no-write-lock-file ".#nixosConfigurations.$h.config.sam.checks" --apply builtins.attrNames)" = '[]' ] \
              || { echo "nixos-flake-check: $h declares sam.checks but has no deploy pair to evaluate them with" >&2; exit 1; }
            cur=""
          fi
        done
        for s in $formatters; do drv "formatter.$s"; done
        evaljobs
        for p in "''${all[@]}"; do
          IFS=. read -r kind s o <<<"$p"
          if [ "$kind.$s" = "checks.$here" ]; then
            build_check "checks.$s.$o" "$o"
            case $o in
              deploy-activate-*)
                node=''${o#deploy-activate-}
                for n in ''${samof[$node]:-}; do build_check "sam.$node.$n" "$n"; done
                ;;
            esac
          elif [ "$kind" = checks ]; then
            cur=$p
            t=$SECONDS
            drvpath "$p"
            cur=""
            case $o in
              deploy-activate-*)
                [ -z "''${samof[''${o#deploy-activate-}]:-}" ] \
                  || echo "nixos-flake-check: sam.checks of ''${o#deploy-activate-} [''${samof[''${o#deploy-activate-}]}] evaluated, not built: checks.$s is not this host's system ($here)" >&2
                ;;
            esac
            echo "nixos-flake-check: eval $p took ''${evs[$p]:-$((SECONDS - t))} s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
          else
            drv "$p"
          fi
        done
        for hc in "''${held[@]}"; do
          h=''${hc%%:*}
          c=''${hc#*:}
          k=$(nix-store -qR "''${pre[$c]}" | grep -cE -e '-nixos-system-[^/]*[.]drv$') || k=0
          if [ "$k" -gt 0 ]; then
            echo "nixos-flake-check: eval nixosConfigurations.$h.config.system.build.toplevel: inside $c, whose derivation holds a NixOS system" \
              | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
            # the toplevel is the system deploy-rs's activatable-<system> wraps (its activate-rs and activate-path are not)
            a=$(nix-store -q --references "''${pre[$c]}" | grep -e '-activatable-') || a=""
            n=-''${a#*-activatable-}
            if [ -z "$a" ] || ! nix-store -q --references "$a" \
              | awk -v h="$h" -v n="$n" 'substr($0, length($0) - length(n) + 1) == n { print h, $0; c++ } END { exit c != 1 }' >>"$toplevels"; then
              echo "nixos-flake-check: no one system inside $c's activatable: seventh-host-test evaluates $h's toplevel again" \
                | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
            fi
          else
            echo "nixos-flake-check: $c holds no NixOS system: nixosConfigurations.$h evaluated on its own" >&2
            drv "nixosConfigurations.$h.config.system.build.toplevel"
            echo "$h $got" >>"$toplevels"
          fi
        done
        # every output evaluated: the flake show and the host toplevels go into the tree's record, if still clean
        [ -z "$began" ] || ${lib.getExe evalRecord} put "$began" --flake-kinds "$kinds" --toplevels "$toplevels" || true
        if [ ''${#deferred[@]} -gt 0 ]; then
          echo "nixos-flake-check: not built here, deferred to their own host's gate: ''${deferred[*]}" >&2
          printf '%s\n' "''${deferred[@]}" >>"''${NIXOS_QA_DEFERRED:-/dev/null}"
        fi
      '';

  # light_held CMD...: CMD under the light-work lane where there is one and no caller holds it (WORK_LOCKS_HELD),
  # closed in CMD as flock -o would, within 900 s (the scheduled gate: no cap, never red on a slot's hold). light_wait
  # and light_run: its wait (0 with no lock file, unknown under a caller's hold) and CMD's seconds, for a step's record.
  lightHeld = ''
    light_held() {
      local fd="" rc=0 t=$SECONDS cap=(-w 900)
      [ "''${NIXOS_QA_MODE:-}" != scheduled ] || cap=()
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
  # its own builds only its section. GC_FREE_SPACE_DIVISOR as for flakeCheck: the probe holds acer too. The light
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
        p=$(python3 scripts/gate_probe.py claude-settings)
        CLAUDE_BIN=$(jq -r .package <<<"$p")/bin/claude \
          python3 scripts/test-native-otel-subprocess-env.py "$(jq -r '."home-files"' <<<"$p")/.claude/settings.json"
      '';

  nativeOtelRelayTest =
    gate "native-otel-relay-test"
      (with pkgs; [
        nginx
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-native-otel-relay.py "${pkgs.nginx}/bin/nginx"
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

  coordinatorWiringTest =
    gate "coordinator-wiring-test"
      (with pkgs; [
        nix
        python3
        yq-go
        fish
        bash
        git
        libfaketime
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-coordinator-wiring.py
      '';

  # the report timers' job without Nix: the fortnight rule on a pinned date, devenv stubbed
  coordinatorReportTest =
    gate "coordinator-report-test"
      (with pkgs; [
        python3
        bash
        coreutils
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-coordinator-report.py
      '';

  workerPermissionsTest =
    gate "worker-permissions-test"
      (with pkgs; [
        nix
        python3
        coreutils
        util-linux
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-worker-permissions.py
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

  trashSweepTest =
    gate "trash-sweep-test"
      (with pkgs; [
        bash
        coreutils
        findutils
        gawk
        gnugrep
        gnused
        util-linux
      ])
      ''
        bash scripts/test-trash-sweep.sh
      '';

  hmBackupsTest =
    gate "hm-backups-test"
      (with pkgs; [
        nix
        python3
        bash
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-hm-backups.py
      '';

  guestRecordsTest = gate "guest-records-test" (with pkgs; [ python3 ]) ''
    ${pkgs.python3}/bin/python scripts/test-guest-records.py
  '';
  scheduledGateTest =
    gate "scheduled-gate-test"
      (with pkgs; [
        python3
        git
        coreutils
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-scheduled-gate.py
      '';
  dailyDeployTest =
    gate "daily-deploy-test"
      (with pkgs; [
        nix
        python3
        git
        coreutils
        bash
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-daily-deploy.py
      '';

  # sam.claude.bulkReader: shunt hooks only when on and pinned, appended after the fleet's; guests via a guest module
  bulkReaderTest =
    gate "bulk-reader-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-bulk-reader-hooks.py
      '';

  harnessTelemetryTest =
    gate "harness-telemetry-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-harness-telemetry.py
      '';

  journalCollectorTest =
    gate "journal-collector-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-journal-collector.py
      '';

  fleetEndpointsTest =
    gate "fleet-endpoints-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-fleet-endpoints.py
      '';

  fleetContractTest =
    gate "fleet-contract-test"
      (with pkgs; [
        git
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-fleet-contract.py
      '';

  # pkgs/exec-pool's derivation is its test: cargo test (PostgreSQL fixtures included), clippy and rustfmt run in the build
  execPoolTest = gate "exec-pool-test" [ pkgs.nix ] ''
    nix build --no-link -L .#exec-pool
  '';

  execPoolQuotaTest =
    gate "exec-pool-quota-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        python3 scripts/test-exec-pool-quota.py
      '';

  # In nixos:qa's tests (about 110 s on asus, its on-demand gate-step record, 18 Nov) and on demand. Not named test-*:
  # a docs-only push that edits a host table it reads would run it, and docs-only pushes run on lenovo, which it refuses.
  seventhHostTest =
    gate "seventh-host-test"
      (with pkgs; [
        git
        nix
        python3
      ])
      ''
        # eleven host evals: the memory flake-check spares lenovo, and the same heavy-work lane as nixos:qa (once)
        if [ "$(${pkgs.coreutils}/bin/uname -n)" = lenovo-21CB001PMX ]; then
          echo "seventh-host-test: refused on lenovo: eleven host evaluations (memory); run it on msi, asus or acer" >&2
          exit 1
        fi
        if [ -z "''${NIXOS_QA_LOCKED:-}" ]; then NIXOS_QA_LOCKED=1 exec ${lib.getExe heavyLock} "$0" "$@"; fi
        t=$SECONDS
        if ${pkgs.python3}/bin/python scripts/seventh-host-check.py; then r=pass; else r=fail; fi
        echo "seventh-host-test took $((SECONDS - t)) s"
        # inside nixos:qa its tests loop writes the step's record
        [ -n "''${NIXOS_QA_HEAD:-}" ] || ${lib.getExe record} gate-step gate=on-demand step=seventh-host-test seconds=$((SECONDS - t)) result=$r sha="$(git rev-parse HEAD)"
        [ "$r" = pass ]
      '';

  # acer's Alloy, run flags and fragment from the gate probe, not devenv's packages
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
        bash scripts/test-alloy-otlp-sanitizer.sh
        ${pkgs.python3}/bin/python scripts/test-alloy-otlp-log-loki.py
      '';

  typedInterfacesTest = gate "typed-interfaces-test" (with pkgs; [ python3 ]) ''
    ${pkgs.python3}/bin/python scripts/test-typed-interfaces.py
  '';
  systemChecksTest =
    gate "system-checks-test"
      (with pkgs; [
        python3
        bash
        jq
        coreutils
        gnugrep
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-system-checks.py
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
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-deploy-recipes.py
      '';
  platformRecordsTest =
    gate "platform-records-test"
      (with pkgs; [
        python3
        jq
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
    ${pkgs.python3}/bin/python scripts/test-shipping-metrics.py
  '';
  navMetricsTest = gate "nav-metrics-test" [ pkgs.python3 ] ''
    ${pkgs.python3}/bin/python scripts/test-nav-metrics.py
  '';
  shuntMetricsTest =
    gate "shunt-metrics-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${lib.getExe pkgs.ruff} check --isolated --no-cache --select E4,E7,E9,F,B scripts/shunt-metrics.py scripts/test-shunt-metrics.py
        ${lib.getExe pkgs.mypy} --strict --cache-dir=/dev/null scripts/shunt-metrics.py
        ${pkgs.python3}/bin/python scripts/test-shunt-metrics.py
      '';
  triggerRollbackTest =
    gate "trigger-rollback-test"
      (with pkgs; [
        python3
        bash
        coreutils
        git
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-trigger-rollback.py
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
  # acer's Caddyfile through acer's Caddy, from the gate probe
  caddyEdgeTest =
    gate "caddy-edge-test"
      (with pkgs; [
        nix
        openssl
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-caddy-edge.py
      '';

  # acer's slots' Codex on the ChatGPT login: its Caddy route against a stub, the token and refresh helpers, from the probe
  codexEgressTest =
    gate "codex-egress-test"
      (with pkgs; [
        nix
        python3
        caddy
        bash
        coreutils
        jq
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-codex-egress.py
      '';

  # acer's ak wrapper, from the gate probe
  authentikAkTest =
    gate "authentik-ak-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-authentik-ak.py
      '';

  tailscaleTest =
    gate "tailscale-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-tailscale.py
      '';

  tailscaleGroTest =
    gate "tailscale-gro-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-tailscale-gro.py
      '';

  # ~/.claude.json activation
  switchSafetyTest =
    gate "switch-safety-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-switch-safety.py
      '';

  ollamaPortforwardTest =
    gate "ollama-portforward-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-ollama-portforward.py
      '';

  ollamaPullPinnedTest =
    gate "ollama-pull-pinned-test"
      (with pkgs; [
        python3
        ollama
        curl
        jq
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-ollama-pull-pinned.py
      '';

  ollamaGpuTest =
    gate "ollama-gpu-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        GATE_HEAVY='${gateHeavy}' PLATFORM_RECORD=${lib.getExe record} ${pkgs.python3}/bin/python scripts/test-ollama-gpu.py
      '';

  ollamaCreatedTest =
    gate "ollama-created-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-ollama-created.py
      '';

  piSdImageTest =
    gate "pi-sd-image-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-pi-sd-image.py
      '';

  # the llm-bench harness and #492's G1 bench against the fake Ollama; no nix: the rules and the exporter are flake checks
  llmBenchTest =
    gate "llm-bench-test"
      (with pkgs; [
        python3
        bash
        curl
        jq
        git
        coreutils
      ])
      ''
        ${pkgs.python3}/bin/python -I scripts/test-llm-bench.py
      '';

  # #807's task gate on fixtures: one good and the bad results; no Nix, no model, no pool
  localLaneTest =
    gate "local-lane-test"
      (with pkgs; [
        python3
        git
        coreutils
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-local-lane.py
      '';

  dualBootTest =
    gate "dual-boot-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-dual-boot.py
      '';

  powerRolesTest =
    gate "power-roles-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-power-roles.py
      '';

  rgbOffTest =
    gate "rgb-off-test"
      (with pkgs; [
        nix
        python3
        bash
        coreutils
        gnugrep
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-rgb-off.py
      '';

  knownHostsTest =
    gate "known-hosts-test"
      (with pkgs; [
        nix
        python3
        openssh
        ssh-to-age
        just
        gawk
        coreutils
        gnugrep
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-ssh-known-hosts.py
      '';

  systemdCalendarTest =
    gate "systemd-calendar-test"
      (with pkgs; [
        python3
        systemd
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-systemd-calendar.py
      '';

  systemdVerifyTest =
    gate "systemd-verify-test"
      (with pkgs; [
        python3
        systemd
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-systemd-verify.py
      '';

  powerScheduleTest =
    gate "power-schedule-test"
      (with pkgs; [
        nix
        python3
        bash
        coreutils
        systemd
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-power-schedule.py
        ${pkgs.python3}/bin/python scripts/test-night-quiet.py
      '';

  readabilityTest =
    gate "readability-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-readability.py
      '';

  buildBoundsTest =
    gate "build-bounds-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-lenovo-build-bounds.py
      '';

  # the generated devenv.local.nix against the pinned skills input and its fake gh: approved accepted under the
  # delegation, refused with it off; devenv itself comes from the system profile, as on the coordinator host
  delegationTest =
    gate "delegation-test"
      (with pkgs; [
        nix
        python3
      ])
      ''
        PATH="$PATH:/run/current-system/sw/bin" ${pkgs.python3}/bin/python scripts/test-coordinator-delegation.py
      '';

  drvParityTest =
    gate "drv-parity-test"
      (with pkgs; [
        nix
        python3
        git
        util-linux
      ])
      ''
        ${pkgs.python3}/bin/python scripts/test-drv-parity.py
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
        ${pkgs.python3}/bin/python scripts/test-heavy-lock.py ${lib.getExe heavyLock}
        ${pkgs.python3}/bin/python scripts/test-deferred-checks.py
        ${pkgs.python3}/bin/python scripts/test-pool-merge-check.py
        ${pkgs.python3}/bin/python scripts/test-check-tuning.py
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
    nixRatchet
    glueRatchet
    lintRatchetTest
    lintShell
    deployRsPins
  ];
  # the pre-push hook's fast set; nix fmt costs about 4 s, and a push without it can leave main red on the format step
  pushLints = lints ++ [
    fmtCheck
    secretsVerify
  ];
  # every pkgs/<name> given (none: every one) whose package.nix calls ruff, its lines run as its build runs them, so a
  # line the build refuses fails the push; read at run time, as devenvFresh keys only the devenv files. The ruff is
  # the pushed flake.lock's nixpkgs one, which package.nix takes from pkgs (the overlay does not override it).
  # --isolated: the build sees no repo ruff config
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
        list=$(jq -c --argjson per "$per" \
          'to_entries[] | .key as $system | .value as $names | range(0; $names | length; $per) | { $system, names: $names[.:. + $per] }' \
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
            show "''${singles[c]}" env -u GC_MAXIMUM_HEAP_SIZE >"$dir/out/$b-$c.json" || {
              rc=$?
              echo "nixos-flake-show: the flake show of ''${singles[c]} exited $rc" >&2
              exit "$rc"
            }
          done
        done
        jq -s 'reduce .[] as $o ({}; . * $o)' "$dir"/out/*.json
      '';
  # the push's one evaluation: the flake check's flake show, import-from-derivation off, so an output that needs IFD fails
  # the push (the light lane, per process, as eval-only). flakeShow runs its checks 8 to a nix process under a 3G heap cap,
  # a batch over it one check per process, 3.65 GiB at most measured on 2 Dec. No check's derivation is evaluated,
  # and nothing is built: a check failing only when built waits for the scheduled full gate or a `just full-gate`.
  pushEvalTask = "nixos:push-eval";
  pushEval =
    gate "nixos-push-eval"
      (with pkgs; [
        nix
        jq
      ])
      ''
        began=$(${lib.getExe evalRecord} tree 2>/dev/null) || began=""
        # the show's JSON to a file, not a pipe: the kill's 137 is nix's own status, not jq's on a cut-off stream
        out=$(mktemp)
        trap 'rm -f "$out"' EXIT
        GC_FREE_SPACE_DIVISOR=16 ${lib.getExe flakeShow} >"$out" || {
          rc=$?
          [ "$rc" -ne 137 ] || echo "nixos-push-eval: a nix flake show was killed (SIGKILL) $SECONDS s into the push eval; in a pool slot that is the OOM killer at environments.slice, which all slots share, and its largest process took 3.65 GiB on 2 Dec: push again when the other slots are idle" >&2
          exit "$rc"
        }
        kinds=$(jq -c 'keys' "$out")
        # a pass on a clean tree is recorded for it: the next push, pool-merge-check or flake check of it skips this
        [ -z "$began" ] || ${lib.getExe evalRecord} put "$began" --flake-kinds "$kinds" || true
      '';
  # scripts/eval_record.py as built at devenv entry, under the nix the gates evaluate with (its version keys a record)
  evalRecord =
    gate "nixos-eval-record"
      (with pkgs; [
        git
        nix
        python3
      ])
      ''
        exec python3 ${./scripts/eval_record.py} "$@"
      '';
  heavyLock = pkgs.callPackage ./pkgs/heavy-lock/package.nix { };
  qaGreen = gate "qa-green" (with pkgs; [
    git
    coreutils
  ]) (builtins.readFile ./scripts/qa-green.sh);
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
  # nixos:qa's step outcomes (scripts/test-qa-push.py runs them seeded). A manual run ends at its first red step; a
  # scheduled one (mode) runs every step and is red at the end, naming each red one. Exit 77 from a step that read the
  # probe while it was red (scripts/gate_probe.py) is skipped, not a red of its own for the probe's reason.
  stepOutcomes = ''
    red=()
    step_result() { if [ "$1" = 77 ] && [ "''${GATE_PROBE:-}" = red ]; then echo skipped; else echo fail; fi; }
    step_done() {
      case $2 in
        pass) ;;
        skipped) echo "nixos-qa: $1 skipped: it reads the gate probe, which is red in this run" >&2 ;;
        *) [ "$mode" = scheduled ] || return 1; red+=("$1") ;;
      esac
    }
    steps_end() {
      [ ''${#red[@]} -gt 0 ] || return 0
      echo "nixos-qa: ''${#red[@]} red step(s): ''${red[*]}" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
      return 1
    }
  '';
  # scheduled only, after every step: Check tuning's table (scripts/check-tuning.py, from Loki when LOKI_ADDR is set,
  # else this host's record spool) to check-tuning.md beside NIXOS_QA_TIMES. A failed reading is one line and
  # result=unread, not fail: the scheduled gate lists a step's fail as red, and the gate's result stays its steps'
  checkTuningStep = ''
    if [ "$mode" = scheduled ]; then
      t=$SECONDS r=pass tuning_why=
      tuning_src=()
      [ -n "''${LOKI_ADDR:-}" ] || tuning_src=(--records "''${PLATFORM_RECORD_SPOOL:-}")
      if [ -z "''${NIXOS_QA_TIMES:-}" ]; then
        r=unread tuning_why="no NIXOS_QA_TIMES to write the table beside"
      else
        tuning=$(dirname "$NIXOS_QA_TIMES")/check-tuning.md
        # one deadline over Loki's day-queries (up to 7 of 60 s each): the gate holds the heavy lock through them
        tuning_rc=0 tuning_deadline=90
        tuning_why=$(timeout -k 5 "$tuning_deadline" python3 scripts/check-tuning.py "''${tuning_src[@]}" 2>&1 >"$tuning.tmp") || tuning_rc=$?
        if [ "$tuning_rc" = 124 ] || [ "$tuning_rc" = 137 ]; then
          r=unread tuning_why="no table within $tuning_deadline s"
        elif [ "$tuning_rc" != 0 ]; then
          r=unread
        elif ! tuning_why=$(mv -f "$tuning.tmp" "$tuning" 2>&1); then
          r=unread
        fi
        rm -f "$tuning.tmp" || :
      fi
      if [ "$r" = pass ]; then
        echo "nixos-qa: check-tuning table in $tuning"
      else
        echo "nixos-qa: check-tuning unread, the gate's result is its steps': $(tr '\n' ' ' <<<"''${tuning_why:-no reason given}")" \
          | tee -a "''${NIXOS_QA_TIMES:-/dev/null}" >&2
      fi
      echo "nixos-qa: check-tuning took $((SECONDS - t)) s" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
      ${lib.getExe record} gate-step gate=nixos-qa step=check-tuning seconds=$((SECONDS - t)) result="$r" sha="$sha"
    fi
  '';
  tests = [
    nvimCheck
    nativeOtelRelayTest
    nativeOtelFishTest
    claudeSettingsTest
    coordinatorReportTest
    bulkReaderTest
    harnessTelemetryTest
    ollamaPortforwardTest
    ollamaPullPinnedTest
    ollamaGpuTest
    ollamaCreatedTest
    piSdImageTest
    llmBenchTest
    localLaneTest
    dualBootTest
    powerRolesTest
    rgbOffTest
    knownHostsTest
    powerScheduleTest
    readabilityTest
    buildBoundsTest
    delegationTest
    journalCollectorTest
    fleetEndpointsTest
    fleetContractTest
    execPoolTest
    execPoolQuotaTest
    seventhHostTest
    caddyEdgeTest
    codexEgressTest
    typedInterfacesTest
    systemChecksTest
    deployRecipesTest
    systemdCalendarTest
    systemdVerifyTest
    platformRecordsTest
    measurementTest
    scorecardTest
    trashSweepTest
    hmBackupsTest
    guestRecordsTest
    scheduledGateTest
    dailyDeployTest
    shippingMetricsTest
    navMetricsTest
    shuntMetricsTest
    triggerRollbackTest
    waitMetricsTest
    authentikAkTest
    tailscaleTest
    tailscaleGroTest
    switchSafetyTest
    rfBeaconsTest
    qaPushTest
    drvParityTest
  ];
  # A push runs the tests whose scripts/test-* names a changed file, each gate naming the test run once; one no gate runs
  # fails it. --unrun-owed (code) owes one sideBySide or a flake-modules check runs to the full gate. No whole probe: each
  # test builds only the probe section it reads, under the light lane (scripts/gate_probe.py).
  docTests =
    gate "nixos-doc-tests"
      (with pkgs; [
        coreutils
        git
        gnugrep
      ])
      ''
        unset GATE_PROBE
        owed=
        gates="${lib.concatMapStringsSep " " lib.getExe (sideBySide ++ tests)}"
        [ "''${1:-}" != --unrun-owed ] || { owed=1; shift; gates="${
          lib.concatMapStringsSep " " lib.getExe tests
        }"; }
        full_gate() {
          local n=''${1##*/test-} py
          n=''${n%.*}
          grep -qF "$1" ${lib.concatMapStringsSep " " lib.getExe sideBySide} && return
          grep -rqF "$1" flake-modules && return
          mapfile -t py < <(grep -lF pythonCheck flake-modules/*.nix)
          [ "''${#py[@]}" -gt 0 ] && grep -qE "(^|[ .{])$n = \[" "''${py[@]}"
        }
        run=()
        for f in "$@"; do
          found=
          for g in $gates; do
            if grep -qF "$f" "$g"; then
              found=1
              [[ " ''${run[*]} " == *" $g "* ]] || run+=("$g")
            fi
          done
          if [ -z "$found" ] && grep -qF "$f" ${lib.concatMapStringsSep " " lib.getExe lints}; then
            echo "nixos-doc-tests: $f ran in the lints"
          elif [ -z "$found" ]; then
            if [ -z "$owed" ] || ! full_gate "$f"; then
              echo "nixos-doc-tests: no gate runs $f" >&2
              exit 1
            fi
            echo "nixos-doc-tests: $f is run by no push gate, owed to the full gate"
          fi
        done
        for g in "''${run[@]}"; do
          t=$SECONDS rc=0
          "$g" || rc=$?
          echo "nixos-qa: $(basename "$g") took $((SECONDS - t)) s"
          ${lib.getExe record} gate-step gate=nixos-qa-push step="$(basename "$g")" seconds=$((SECONDS - t)) result="$([ "$rc" = 0 ] && echo pass || echo fail)" sha="$(git rev-parse --short HEAD)" || true
          [ "$rc" = 0 ] || exit "$rc"
        done
      '';
  sideBySide = [
    flakeCheck
    coordinatorWiringTest
    workerPermissionsTest
    workersEvalTest
    alloyOtlpTest
  ];
  # one nixos:qa step by the name its gate-step record gives (NIXOS_STEP), the rerun ScheduledGateRed and
  # RetroDueStepFailsRepeat name: about twenty steps have no task of their own, and the rest not always step's name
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
        # one heavy job per host (pkgs/heavy-lock): the gate takes the heavy-work lane itself, once
        if [ -z "''${NIXOS_QA_LOCKED:-}" ]; then NIXOS_QA_LOCKED=1 exec ${lib.getExe heavyLock} "$0" "$@"; fi
        sha=$(git rev-parse --short HEAD 2>/dev/null || echo none)
        NIXOS_QA_HEAD=$(git rev-parse HEAD 2>/dev/null || echo none)
        # a record with a kind or field metrics/records.json does not list fails the gate, not just the dashboard
        export NIXOS_QA_HEAD PLATFORM_RECORD_STRICT=1
        # scheduled: modules/homelab/scheduled-gate.nix, on a worktree it just added at origin/main
        mode=manual
        [ "''${NIXOS_QA_MODE:-}" != scheduled ] || mode=scheduled
        # devenv tasks prints a failed task's stdout as its last 1000 lines only, its stderr whole as it comes
        exec 1>&2
        # a manual run's green counts for the pre-push hook when the checkout was clean throughout (scripts/qa-green.sh)
        began=
        [ "$mode" != manual ] || began=$(${lib.getExe qaGreen} begin 2>/dev/null) || began=
        # whether head= names what was checked: the scheduled gate's worktree is clean; a manual run may be dirty
        checkout=clean
        [ "$mode" != manual ] || checkout=''${began##* }
        checkout=''${checkout:-unknown}
        start=$SECONDS
        # checks nixos-flake-check left to their own host's gate: in the summary and the gate's record, never silent
        NIXOS_QA_DEFERRED=$(mktemp)
        export NIXOS_QA_DEFERRED
        # the flake check's host toplevels, the tests' unseeded baselines (seventh-host-test): this run's own
        NIXOS_QA_TOPLEVELS=$(mktemp)
        export NIXOS_QA_TOPLEVELS
        on_exit() {
          local rc=$? result=fail n
          [ "$rc" != 0 ] || result=pass
          rm -f "$NIXOS_QA_TOPLEVELS"
          n=$(grep -c . "$NIXOS_QA_DEFERRED" || true)
          deferred=$(paste -sd, "$NIXOS_QA_DEFERRED")
          if [ "$n" -gt 0 ]; then
            echo "nixos-qa: $result, but $n check(s) were not built here, deferred to their own host's gate: $(tr '\n' ' ' <"$NIXOS_QA_DEFERRED")" \
              | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
            # one line a coordinator reads: the head, then owner:check for each check its owning host must build
            echo "nixos-qa: deferred-checks head=$NIXOS_QA_HEAD checkout=$checkout $(tr '\n' ' ' <"$NIXOS_QA_DEFERRED")" | tee -a "''${NIXOS_QA_TIMES:-/dev/null}"
          fi
          ${lib.getExe record} gate gate=nixos-qa seconds=$((SECONDS - start)) result=$result sha="$sha" mode=$mode deferred="$n" head="$NIXOS_QA_HEAD" checkout="$checkout" deferred_checks="$deferred" wait_seconds="''${HEAVY_LOCK_WAIT_SECONDS:-unknown}"
          if [ -n "$began" ]; then
            # shellcheck disable=SC2086 # the state is three words
            ${lib.getExe qaGreen} record "$0" "$result" "$mode" $began || true
          fi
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
        # a scheduled run goes on without it: each test that reads it is skipped (step_result)
        [ "$r" = pass ] || GATE_PROBE=red
        export GATE_PROBE
        if [ "$r" = pass ]; then
          python3 scripts/gate_probe.py coverage | jq -r 'to_entries[] | "\(.key) \(.value.assertions) \(.value.checks)"' \
            | while read -r node assertions checks; do
              ${lib.getExe record} coverage node="$node" assertions="$assertions" system_checks="$checks"
            done
        fi
        # The flake check and the four slowest tests side by side where measured safe, each into its own log,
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
        ${checkTuningStep}
        steps_end
      '';

  # Checks the PUSHED commit in a throwaway worktree, so neither
  # unstaged edits nor a different checked-out branch can make it pass.
  # prek runs it for the first ref that brings new commits only (the shim refuses a push that brings them to
  # two refs), and not at all for a push that brings none. A push that changes only
  # documentation (docs/ or a top-level *.md) since origin/main gets the lints, plus the tests that read a changed doc
  # (a scripts/test-* names it: CLAUDE.md, docs/ssh-host-keys.md). A tree a manual full gate passed (scripts/qa-green.sh
  # records it in the clone's git dir with the gate executable and the system generation, as tests run its tools), or
  # it plus documentation, gets the lints. A push changing a pkgs/<name>/ gets that package's ruff lint
  # (pkgsRuffLint), one with no merge-base or changing flake.lock every package's. Nothing else is keyed: a flaky
  # green, an age key or the caller's PATH are not re-sampled until the record is deleted (nixos-qa-green). Everything else, no merge-base and a nested *.md
  # (deployable config) included, gets the fast set and owes the full gate, which never runs here.
  qaPush =
    gate "nixos-qa-push"
      (with pkgs; [
        git
        coreutils
        gnugrep
      ])
      ''
        rev=''${PRE_COMMIT_TO_REF:-HEAD}
        # where the devenv was entered: its local overrides are untracked, so the pushed worktree has none
        entered=$PWD
        case $rev in 0000000000000000000000000000000000000000) exit 0 ;; esac
        tree=$(mktemp -d)
        trap 'git worktree remove --force "$tree"' EXIT
        git worktree add --quiet --detach "$tree" "$rev"
        cd "$tree"
        # In a linked worktree git hands the hook its GIT_DIR: HEAD, the lints' git ls-files and git under qa
        # would all follow that checkout, not this tree. The siblings are unset for a tool that exports them.
        unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
        # the hook runs the gate evaluated at devenv entry: the pushed tree's devenv files must be what it was built from,
        # or even the lints-only and green paths below would judge it with an old list
        ${lib.getExe devenvFresh} "$entered"
        # --no-renames: a file moved into docs/ still counts on its old side. The list is taken whole first:
        # grep -q quitting early would SIGPIPE git diff, and pipefail would turn that into "docs only".
        docs_only() {
          local changed
          changed=$(git diff --no-renames --name-only "$1" HEAD --) \
            && ! grep -qvE '^docs/|^[^/]+\.md$' <<<"$changed" && ! grep -rqF -f - --include='test-*' scripts <<<"$changed"
        }
        # Two pushes trimming at once can lose a line: a step time, or a record, which only costs a full gate.
        trim() { if tail -n "$2" "$1" > "$1.$$" 2>/dev/null; then mv "$1.$$" "$1"; else rm -f "$1.$$"; fi; }
        # the tests that read a changed doc, when every change since $1 is documentation
        readers() {
          local changed
          changed=$(git diff --no-renames --name-only "$1" HEAD --) \
            && ! grep -qvE '^docs/|^[^/]+\.md$' <<<"$changed" && grep -rlF -f - --include='test-*' scripts <<<"$changed"
        }
        if base=$(git merge-base HEAD origin/main) && docs_only "$base"; then
          echo "nixos-qa: $(git rev-parse --short HEAD) changes only documentation since origin/main, lints only"
          ${timedEach lints}
          exit
        fi
        if [ -n "$base" ] && r=$(readers "$base"); then
          mapfile -t read_by <<<"$r"
          echo "nixos-qa: $(git rev-parse --short HEAD) changes only documentation since origin/main, read by ''${read_by[*]}: the lints and those tests"
          ${timedEach lints}
          ${lib.getExe docTests} "''${read_by[@]}"
          exit
        fi
        gitdir=$(git rev-parse --path-format=absolute --git-common-dir)
        green=$gitdir/nixos-qa-green
        gate="${lib.getExe qa} $(readlink -f /run/current-system)"
        this=$(git rev-parse 'HEAD^{tree}')
        # The hex check keeps a damaged line from reaching git diff as an option; an unreadable record runs the full gate.
        while read -r passed with; do
          if [ "$with" = "$gate" ] && [[ $passed =~ ^[0-9a-f]{40,64}$ ]] \
            && { [ "$passed" = "$this" ] || docs_only "$passed" 2>/dev/null; }; then
            echo "nixos-qa: $(git rev-parse --short HEAD) is tree ''${passed:0:12} green under this gate and generation, or that plus documentation: lints only"
            { ${timedEach lints}; } </dev/null
            exit
          fi
        done < <(tail -n 50 "$green" 2>/dev/null || true)
        # Every other push gets the fast set and the push gates of the tests naming a changed path, and owes the full gate:
        # the scheduled gate runs it on main, `just full-gate` on a branch. result=owed is never a pass, nor a green tree.
        trim "$gitdir/nixos-qa-times" 2000
        t=$SECONDS
        ${timedEach pushLints}
        # every package with no merge-base (the changed paths are unknown) or a flake.lock change (it moves their ruff);
        # -z: a quoted non-ASCII path would not match
        if [ -z "$base" ] || ! git diff --quiet "$base" HEAD -- flake.lock; then
          ${lib.getExe pkgsRuffLint}
        else
          mapfile -d "" -t pkg_dirs < <(git diff -z --no-renames --name-only "$base" HEAD -- pkgs/ | grep -zoE '^pkgs/[^/]+/' | sort -zu || true)
          [ "''${#pkg_dirs[@]}" -eq 0 ] || ${lib.getExe pkgsRuffLint} "''${pkg_dirs[@]}"
        fi
        # a tree whose flake show passed before under this nix (scripts/eval_record.py) is not evaluated again, nor one
        # whose pushed ancestor's did when since then only its UNREAD files were modified: inferred, so its owed line says so
        basis=
        if ${lib.getExe evalRecord} flake-show >/dev/null; then
          r=cached light_run=0 light_wait=0
          echo "nixos-qa: ${pushEval.name} skipped: tree $(git rev-parse --short=12 'HEAD^{tree}') passed it before under this nix (eval record; NIXOS_EVAL_RECORD=0 runs it)" | tee -a "$gitdir/nixos-qa-times"
        elif basis=$(${lib.getExe evalRecord} basis); then
          r=cached light_run=0 light_wait=0
          echo "nixos-qa: ${pushEval.name} skipped: ''${basis:0:8} passed it under this nix and since then only files the flake show never reads as text were modified (eval record; NIXOS_EVAL_RECORD=0 runs it)" | tee -a "$gitdir/nixos-qa-times"
        elif [[ ''${HOME:-} == /session/cur/* ]]; then
          basis=
          r=deferred light_run=0 light_wait=0
          head=$(git rev-parse HEAD)
          submit=(exec-pool check --repo https://github.com/sammasak/nixos-config --rev "$head" --gate ${pushEvalTask} --timeout 3600 --wait 0)
          lane=none
          if command -v exec-pool >/dev/null; then
            lane_rc=0
            "''${submit[@]}" >/dev/null 2>"$gitdir/nixos-qa-lane.err" || lane_rc=$?
            case $lane_rc in 0 | 124) lane=queued ;; *) lane="refused, exit $lane_rc: $(tail -n 1 "$gitdir/nixos-qa-lane.err")" ;; esac
          fi
          if [ "$lane" = queued ]; then
            echo "nixos-qa: ${pushEval.name} submitted to the check lane for $head, not waited for; the merge step reads its gate record" | tee -a "$gitdir/nixos-qa-times"
          else
            echo "nixos-qa: ${pushEval.name} NOT run for $head: this slot cannot reach the queue (''${lane/#none/exec-pool not on PATH}); owed to the check lane, which the coordinator submits with: ''${submit[*]} --wait 1800" | tee -a "$gitdir/nixos-qa-times"
          fi
        else
          basis=
          waits=$(mktemp)
          began_eval=$SECONDS
          if NIXOS_LIGHT_WAITS=$waits ${lib.getExe pushEval}; then r=pass; else r=fail; fi
          light_wait=$(cat "$waits")
          rm -f "$waits"
          light_wait=''${light_wait:-0} light_run=$((SECONDS - began_eval))
          [ "$light_wait" = unknown ] || light_run=$((light_run - light_wait))
          echo "nixos-qa: ${pushEval.name} took $light_run s, after $light_wait s waiting for light-work.lock" | tee -a "$gitdir/nixos-qa-times"
        fi
        ${lib.getExe record} gate-step gate=nixos-qa-push step=${pushEval.name} seconds="$light_run" wait_seconds="$light_wait" result=$r ''${basis:+"basis=''${basis:0:8}"} sha="$(git rev-parse --short HEAD)"
        [ "$r" != fail ] || { echo "nixos-qa: ${pushEval.name} failed for $(git rev-parse HEAD)" >&2; exit 1; }
        changed=
        [ -z "$base" ] || changed=$(git diff --no-renames --name-only "$base" HEAD --)
        if [ -n "$changed" ]; then
          read_rc=0 tests_read=
          [ ! -d scripts ] || tests_read=$(grep -rlF -f - --include='test-*' scripts <<<"$changed") || read_rc=$?
          [ "$read_rc" -le 1 ] || { echo "nixos-qa: grep exited $read_rc reading scripts/test-* for the changed paths" >&2; exit 1; }
          mapfile -t read_by < <(printf '%s\n' "$tests_read" "$changed" | grep -xE 'scripts/test-[^/]+' | sed -E 's/\.[^.]+$//' \
            | sort -u | while read -r f; do for x in "$f.py" "$f.sh"; do [ ! -e "$x" ] || echo "$x"; done; done)
          if [ "''${#read_by[@]}" -gt 0 ]; then
            echo "nixos-qa: $(git rev-parse --short HEAD) changes or names a file of ''${read_by[*]}: their push gates"
            ${lib.getExe docTests} --unrun-owed "''${read_by[@]}"
          fi
        fi
        echo "nixos-qa: full QA not run for $(git rev-parse HEAD)''${basis:+ (push eval inferred from ''${basis:0:8}, not run)}''${lane:+ (push eval deferred to the check lane)}, owed to the scheduled gate on main" | tee -a "$gitdir/nixos-qa-times"
        PLATFORM_RECORD_STRICT=1 ${lib.getExe record} gate gate=nixos-qa-push seconds=$((SECONDS - t)) result=owed sha="$(git rev-parse --short HEAD)" mode=fast ''${basis:+"basis=''${basis:0:8}"} head="$(git rev-parse HEAD)" checkout=clean
      '';

  # Operator side of the naked-pi RF kit. Each SSHes the Pi (the `naked-pi` ssh
  # alias), runs one bounded wrapper there, and keeps analysis on this host.
  # Mostly passive; deauth is limited to our own AP's enrolled stations
  # (rf:ap-kick, rf:ap-kick-hil) — never injection or a third-party network.
  rfBeacons =
    gate "rf-beacons"
      (with pkgs; [
        openssh
        coreutils
        gawk
        gnugrep
        wireshark-cli
      ])
      ''
        exec >&2  # devenv captures task stdout; stream the table instead
        dwell=''${RF_DWELL:-1.2}
        dest="$HOME/rf-lab-captures"; mkdir -p "$dest"
        echo "Passive 2.4 GHz beacon sweep on naked-pi (~$(awk "BEGIN{printf \"%.0f\", 13*$dwell}")s)..."
        out=$(ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "sudo rf-sweep $dwell")
        scp -q "naked-pi:$out" "$dest/"
        f="$dest/$(basename "$out")"
        hdr=$(printf '%-18s %3s %5s %5s  %s' BSSID CH dBm beac SSID)
        # the table, SSIDs escaped (untrusted radio bytes): scripts/rf-beacons-table.sh, tested by rf:beacons-test
        body=$(bash scripts/rf-beacons-table.sh "$f")
        printf '%s\n%s\n' "$hdr" "$body"
        echo "($(printf '%s\n' "$body" | grep -c . || true) APs; pcap: $f)"
      '';

  rfCapture =
    gate "rf-capture"
      (with pkgs; [
        openssh
        coreutils
      ])
      ''
        exec >&2  # devenv captures task stdout; stream progress instead
        ch=''${RF_CHANNEL:?set RF_CHANNEL=1..13 (e.g. RF_CHANNEL=6 devenv tasks run rf:capture)}
        secs=''${RF_SECONDS:-30}
        bssid=''${RF_BSSID:-}
        filt=""; [ -n "$bssid" ] && filt="wlan addr3 $bssid"
        dest="$HOME/rf-lab-captures"; mkdir -p "$dest"
        echo "Capturing ch $ch for ''${secs}s''${bssid:+ (AP $bssid)}..."
        out=$(ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "sudo rf-capture $ch $secs '$filt'")
        scp -q "naked-pi:$out" "$dest/"
        f="$dest/$(basename "$out")"
        echo "pcap: $f"
        echo "open: nix shell nixpkgs#wireshark -c wireshark $f"
      '';

  # Streams to stderr because devenv captures task stdout.
  naked =
    name: preamble: cmd:
    gate name [ pkgs.openssh ] ''
      exec >&2
      ${preamble}
      ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "sudo ${cmd}"
    '';

  rfBtScan = naked "rf-btscan" ''
    secs=''${RF_SECONDS:-15}
    echo "Passive BT/BLE discovery for ''${secs}s (visible devices only)..."
  '' "rf-btscan $secs";

  rfSim = naked "rf-sim" ''
    loss=''${RF_LOSS:-0}; outage=''${RF_OUTAGE:-1}; kick=''${RF_KICK:-0}
    echo "Virtual-radio two-netns Wi-Fi lab on naked-pi (mac80211_hwsim; no physical RF; loss=''${loss}% outage=''${outage}s kick=''${kick})..."
  '' "rf-sim $loss $outage $kick";

  rfApOutage = naked "rf-ap-outage" ''
    secs=''${RF_SECONDS:-10}
    echo "Bounded outage of naked-pi's own lab AP (''${secs}s)..."
  '' "rf-ap-outage $secs";

  rfApKickHil = gate "rf-ap-kick-hil" [ pkgs.openssh ] ''
    exec >&2
    mode=dry-run; arg=""
    [ "''${RF_HIL_COMMIT:-0}" = "1" ] && { mode=commit; arg="--commit"; }
    echo "Two-radio hardware-in-the-loop rf-ap-kick on naked-pi (mode=''${mode}; refuses unless mgmt is Ethernet)..."
    ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
      naked-pi "sudo rf-ap-kick-hil $arg"
  '';

  rfApStatus = naked "rf-ap-status" "" "rf-ap-status";

  rfBtStatus2 = naked "rf-bt-status" "" "rf-bt-status";

  rfBtDisconnect = naked "rf-bt-disconnect" ''
    mac=''${RF_MAC:?set RF_MAC=<enrolled-paired-MAC> (RF_COMMIT=1 to actually disconnect)}
    flag=""; [ "''${RF_COMMIT:-}" = 1 ] && flag="--commit"
    echo "rf-bt-disconnect $mac ''${flag:-(dry-run)} via our own controller..."
  '' "rf-bt-disconnect $mac $flag";

  rfBtOutage = naked "rf-bt-outage" ''
    secs=''${RF_SECONDS:-10}
    echo "rf-bt-adapter-outage ''${secs}s on naked-pi's own controller..."
  '' "rf-bt-adapter-outage $secs";

  rfApKick = naked "rf-ap-kick" ''
    mac=''${RF_MAC:?set RF_MAC=<enrolled-MAC> (RF_COMMIT=1 to actually evict)}
    flag=""; [ "''${RF_COMMIT:-}" = 1 ] && flag="--commit"
    echo "rf-ap-kick $mac ''${flag:-(dry-run)} on naked-pi's own AP..."
  '' "rf-ap-kick $mac $flag";

  rfList =
    gate "rf-list"
      (with pkgs; [
        openssh
        coreutils
      ])
      ''
        exec >&2  # devenv captures task stdout; stream the listing instead
        echo "== naked-pi /var/lib/rf-lab/captures:"
        ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi 'ls -la /var/lib/rf-lab/captures 2>/dev/null || echo "(none)"'
        echo "== local $HOME/rf-lab-captures:"
        ls -la "$HOME/rf-lab-captures" 2>/dev/null || echo "(none)"
      '';

  # Offline pre-deploy gate: the management-safety invariants are modules/roles/rf-lab.nix assertions, so evaluating naked-pi checks them.
  rfPreflight = gate "rf-preflight" (with pkgs; [ nix ]) ''
    exec >&2
    nix eval --raw ".#nixosConfigurations.naked-pi.config.system.build.toplevel.drvPath" >/dev/null
    echo "PREFLIGHT PASS: safe to deploy over Ethernet"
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

  embeddedDiscover = gate "embedded-discover" [ pkgs.openssh ] ''
    exec >&2  # devenv captures task stdout; stream results instead
    port=''${EMBEDDED_PORT:+--port ''${EMBEDDED_PORT}}
    # shellcheck disable=SC2086
    ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "espflash board-info $port"
  '';

  # Flashes the ELF from `cargo build` (espflash flash reads an ELF, not a raw
  # .bin). Dry-run by default like rf:ap-kick, since flashing overwrites device
  # state; EMBEDDED_COMMIT=1 performs it. EMBEDDED_PORT overrides espflash's
  # auto-detect when more than one serial port is present (non-interactive SSH
  # cannot answer espflash's port prompt).
  embeddedFlash =
    gate "embedded-flash"
      (with pkgs; [
        openssh
        coreutils
      ])
      ''
        exec >&2  # devenv captures task stdout; stream results instead
        fw=''${FW_ELF:?set FW_ELF=/path/to/firmware (the ELF from cargo build, not a raw .bin)}
        [ -f "$fw" ] || { echo "no such file: $fw" >&2; exit 1; }
        port=''${EMBEDDED_PORT:+--port ''${EMBEDDED_PORT}}
        if [ "''${EMBEDDED_COMMIT:-}" != 1 ]; then
          echo "dry-run: would copy $fw to naked-pi and run: espflash flash $port <remote-elf>" >&2
          echo "set EMBEDDED_COMMIT=1 to flash for real" >&2
          exit 0
        fi
        remote=$(ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "mktemp /tmp/embedded-fw.XXXXXX")
        # shellcheck disable=SC2064
        trap "ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi 'rm -f $remote'" EXIT
        scp -o BatchMode=yes -o ConnectTimeout=10 "$fw" "naked-pi:$remote"
        # shellcheck disable=SC2086
        ssh -o BatchMode=yes -o ConnectTimeout=10 naked-pi "espflash flash $port $remote"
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
    "nixos:lint-nix-ratchet" =
      task "statix and deadnix findings of each changed .nix file held to its text at the merge base with origin/main; the repo's totals" nixRatchet;
    "nixos:lint-glue-ratchet" =
      task "Python statements, shell commands, writeShellScript, writeShellApplication and inline-shell Exec lines of each changed file held to the merge base with origin/main; the repo's totals" glueRatchet;
    "nixos:lint-ratchet-test" =
      task "lint_ratchet.py nix and glue: the statix, deadnix and glue ratchets in a scratch repo" lintRatchetTest;
    "nixos:lint-shell" = task "shellcheck scripts/*.sh" lintShell;
    "nixos:deploy-rs-pins" =
      task "deploy-rs's rev agrees in devenv.yaml, devenv.lock and flake.lock (seeded: each drift fails with both revs)" deployRsPins;
    "nixos:fmt-check" =
      task "nix fmt -- --ci: the flake's formatter fails on any file it would change (and rewrites it)" fmtCheck;
    "nixos:lint-pkgs-ruff" =
      task "Every pkgs/<name> package.nix's ruff lines, run as its build runs them under the flake.lock's ruff; the push runs it for the pkgs/<name> it changes, for every one when it changes flake.lock" pkgsRuffLint;
    "nixos:secrets-verify" =
      task "Decrypt-check wifi credentials (skips without an age key)" secretsVerify;
    "nixos:nvim-check" = task "Build lenovo's nvim and start the generated config headless" nvimCheck;
    "nixos:flake-show" =
      task "nix flake show --json --all-systems as the push eval runs it: the checks 8 to a nix process under a 3G heap cap, the JSON merged" flakeShow;
    "nixos:flake-check" =
      task "The flake check over all systems, a deploy pair per nix process, the other checks in one nix-eval-jobs run: builds every x86 host, evaluates the Pis" flakeCheck;
    "nixos:claude-settings-test" =
      task "Generated Claude settings: default mode, bypass on request, no OTLP leak, Bash outlives its startup shell path" claudeSettingsTest;
    "nixos:ollama-portforward-test" =
      task "lenovo ollama-portforward: ssh itself to acer's keyless loopback listener, keepalives ending a dead link and Restart=always restarting it" ollamaPortforwardTest;
    "nixos:ollama-pull-pinned-test" =
      task "ollama-pull-pinned: a tag at its pin is left alone, a moved tag is removed again and fails the loader" ollamaPullPinnedTest;
    "nixos:ollama-gpu-test" =
      task "A CUDA Ollama build without hardware.graphics is rejected (it would run on the CPU)" ollamaGpuTest;
    "nixos:ollama-created-test" =
      task "homelab.ollama.createdModels: msi's loader creates factum's tag from its Modelfile after the pulls; a tag on an unpulled model or beside modelDigests fails" ollamaCreatedTest;
    "nixos:pi-sd-image-test" =
      task "black-pi and naked-pi from pi-sd-image.nix: extlinux on the root label, four generations, root locked by store paths, the one set of Pi limits; naked-pi with it off fails" piSdImageTest;
    "nixos:llm-bench-test" =
      task "llm-bench (#493): #492's G1 bench and the capacity run against the fake Ollama, the G1 import and rule, quantile floors, the MSI import, no prompt in an aggregate" llmBenchTest;
    "nixos:local-lane-test" =
      task "The local-model lane's task gate (#807): a good result passes; a weakened check, a file out of scope, a check still failing, a long diff and a reviewer's refusal fail" localLaneTest;
    "nixos:dual-boot-test" =
      task "msi and asus GRUB from windows-dual-boot.nix: the Windows entry chainloads bootmgfw.efi, the ESP is a vfat mount, the seeded ESP breaks fail" dualBootTest;
    "nixos:power-roles-test" =
      task "Power settings as the roles render them: sleep.conf refuses sleep and the watchdog is armed where the roles say, the laptop role's daemons, Wi-Fi and fan control; a sleep hook this repo defines fails" powerRolesTest;
    "nixos:rgb-off-test" =
      task "asus's rgb-off unit: every device OpenRGB 1.0 detects there set to black in a mode it has, a missing device or a refused mode logged per device" rgbOffTest;
    "nixos:coordinator-test" =
      task "Coordinator adapters on lenovo only; Codex agent via config_file, no model pin" coordinatorWiringTest;
    "nixos:coordinator-report-test" =
      task "The coordinator-report job: an even ISO week renders the two weeklies before it, an odd week exits 0 without devenv" coordinatorReportTest;
    "nixos:worker-permissions-test" =
      task "#145/#157/#487: Herdr workers in the nspawn guests start in bypassPermissions, a restored pane too, and switch models on a safeguards flag; every host accepts cross-session messages; plain claude and the Coordinator (dontAsk) keep their modes" workerPermissionsTest;
    "nixos:workers-eval-test" =
      task "The developer-environment module rejects each wrong configuration at eval; agent argv survives the guest shell" workersEvalTest;
    "nixos:bulk-reader-test" =
      task "sam.claude.bulkReader: shunt hooks only when on and the skills pin has them, after the existing Bash hooks; guests via a guest module" bulkReaderTest;
    "nixos:harness-telemetry-test" =
      task "sam.claude.telemetry: Claude exports through the local relay with session and repository attributes; emit-work-ref.sh only when on and pinned" harnessTelemetryTest;
    "nixos:known-hosts-test" =
      task "Verified SSH host keys pinned fleet-wide, clients and deploy-rs fail closed, each declared sops secret encrypted to its host and present in its file" knownHostsTest;
    "nixos:systemd-calendar-test" =
      task "The systemd-calendar check passes parsing NixOS and Home Manager timer specs and fails, naming the timer (and user), on a bad one (fixture trees)" systemdCalendarTest;
    "nixos:systemd-verify-test" =
      task "The systemd-verify check passes a clean tree and fails, printing the line, on an unknown key, unknown section, unparseable value, non-absolute path, removed option or refused unit, in system or Home Manager units (fixture trees)" systemdVerifyTest;
    "nixos:power-schedule-test" =
      task "The fleet's night from the fleet facts: lenovo wakes each window host, each powers itself off, the quiet hosts throttle from the clock (decision tested over the edges and midnight), the seeded breaks fail" powerScheduleTest;
    "nixos:readability-test" =
      task "Docs state the hosts.nix fleet size and README lists every host; every sam.*/homelab.* option leaf has a description (fleet.nix's owed); seeded breaks fail" readabilityTest;
    "nixos:delegation-test" =
      task "lenovo's generated devenv.local.nix delegates approval to an interactive Coordinator (real devenv, fake gh)" delegationTest;
    "nixos:build-bounds-test" =
      task "nix-daemon builds are bounded (cores, jobs, MemoryHigh/Max) on lenovo and the environment hosts; lenovo's user slice has a ceiling" buildBoundsTest;
    "nixos:qa-push-test" =
      task "The pre-push hook without Nix: every push runs the fast set and records the full gate owed, never a green; a clean manual nixos:qa records its tree per gate and generation, lints only for it plus docs; a linked worktree is judged on the pushed commit; the shim refuses new commits to two refs; nixos:qa takes the heavy-work lock once (an ancestor's counts); a deferred check is recorded owner:check per head, and built by its owner; deferred-checks.py says which still wait for their owner; pool-merge-check picks its checks from the changed paths" qaPushTest;
    ${pushEvalTask} =
      task "The push's one evaluation (nix flake show, IFD off), as the check lane runs it for a push from a pool slot: its gate record is what the merge step reads" pushEval;
    "nixos:drv-parity-test" =
      task "drv-parity on a fixture flake (real nix): a one-host change names that host alone and exits 1; one tree evaluates once; heavy, then light, an ancestor's heavy hold counts; TERM, HUP and INT clean up; a host failing on both sides counts once; no toplevel built, the lock as committed" drvParityTest;
    "nixos:journal-collector-test" =
      task "homelab.journalCollector on msi only: journald to Loki, no secret, a local readiness probe" journalCollectorTest;
    "nixos:fleet-endpoints-test" =
      task "Every paging unit pages sam.fleet.pageUrl, also without runtime-host's sam.workers.ntfyUrl; an empty URL, ntfy off its fleet host and a redefined fleet fact fail" fleetEndpointsTest;
    "nixos:fleet-contract-test" =
      task "No file but fleet.nix names the ntfy or Loki port; every host's firewall admits each sam.fleet listener from its callers alone and opens nothing else, no service the probe reads binds off its listener's port; lenovo's machines and jump hosts are hosts.nix's runtime hosts (seeded: an open port, an upstream openFirewall, a stray rule, a trusted interface, a host removed)" fleetContractTest;
    "nixos:exec-pool-test" =
      task "pkgs/exec-pool, the execution pool contract (#649) and queue (#651): versioned records reject an unknown schema, capability, path or field; the state machine rejects a stale epoch and an illegal transition, reconciles an expired lease and bounds retries; against throwaway PostgreSQL clusters, two claimers get one lease, the database refuses a stale write (seeded: the fence dropped), an expired running attempt waits for an operator, and an outage is reported; the exec-pool-queue CLI logs one JSON line per state change and its metrics carry no id and read absent, not zero, without the database; clippy and rustfmt clean" execPoolTest;
    "nixos:exec-pool-quota-test" =
      task "Declarative shared-account quota policy: unknown budgets stay null, provider allowances and operator token proxies keep distinct units, percentage metadata never becomes an allowance, routes default unqualified for low risk, and the queue-role installer is ordered after migrations and before its consumers" execPoolQuotaTest;
    "nixos:seventh-host-test" =
      task "Also on demand (then it records its own gate-step): a seventh host seeded from fixture data (its hosts.nix and fleet.nix entries, hosts/seventh) into a temporary tree: it evaluates, every list derived from the fleet names it, only the hosts rendering one move; the places it still needs edited by hand are listed exactly (seeded: each derived list hard-coded without it)" seventhHostTest;
    "nixos:alloy-otlp-test" =
      task "acer's OTLP fragment, as evaluated, on its own Alloy and run flags: log prompts, identities and trace ids never reach Loki (metric exemplars stop at acer's queue: Prometheus stores none)" alloyOtlpTest;
    "nixos:trash-sweep-test" =
      task "The environments' .trash sweep, its core.nix text run: a week-old entry goes, a fresh one and a live dir stay, a .trash that is a link, a file or another mount is refused; each timer run records its counts, never a name" trashSweepTest;
    "nixos:hm-backups-test" =
      task "Each host's cleanup-hm-backups script run on a fake home: a week-old *.backup goes, a fresh one stays, the unreadable podman store and other sessions' ~/.cache dirs are skipped, an unreadable dir elsewhere and an empty list of Home Manager's ~/.cache dirs still fail the unit" hmBackupsTest;
    "nixos:guest-records-test" =
      task "The host ships guest platform records on a fake Loki: each line once, also after a rewrite; host labels only; label keys, unknown kinds, oversize and too-old lines dropped; 500 per run; a link or FIFO on the spool's path refused; trashOne ships before its rename" guestRecordsTest;
    "nixos:scheduled-gate-test" =
      task "The scheduled full gate on a throwaway origin, devenv stubbed: nixos:qa once per new main head, mode=scheduled, in a clean worktree at it; a red run names its first failed step and the last green head (unrecorded with no record) and lists every failed step; a run killed mid-gate records nothing; the textfile is what --list names" scheduledGateTest;
    "nixos:daily-deploy-test" =
      task "lenovo's daily gated deploy against a throwaway origin, ssh, nix and just stubbed: the head the scheduled gate last passed on, in order, stopping at the first failure, rollback or failed check; down, current and late hosts skipped; then its unit, timer and off switch from the gate probe" dailyDeployTest;
    "nixos:platform-records-test" =
      task "Platform health records: dashboard kinds match the helper and its callers, labels job/kind/host only, a down Loki or unknown kind never fails the caller" platformRecordsTest;
    "nixos:measurement-test" =
      task "Measurement doc and targets: every metric in both with the same fields, a live one with a query, target and a panel reading the same kinds and series, at most six per area or a named exception, a max age per record kind" measurementTest;
    "nixos:scorecard-test" =
      task "The packaged platform scorecard on a fake Prometheus and Loki: pass and fail against the threshold, no query, a failed, empty or non-number reading unknown, a quiet record kind stale, an unreachable or unready backend exits 2; the real targets with no answers: nothing passes" scorecardTest;
    "nixos:shipping-metrics-test" =
      task "Shipping collector on a fake GitHub and Loki: issues split actionable/parked/archived, a failed source leaves no series and keeps its stale timestamp, an undeclared name is refused" shippingMetricsTest;
    "nixos:trigger-rollback-test" =
      task "The rebuild trigger's rollback on stubs: back to the previous generation live, in the system profile and the boot default, without nixos-rebuild; a failed step is audited (seeded: the old nixos-rebuild boot --rollback line fails)" triggerRollbackTest;
    "nixos:wait-metrics-test" =
      task "The dashboards check's exporter wait: a late exporter is waited for; none listening, no expected series or an exited exporter fails as 'exporter did not start' within its bound" waitMetricsTest;
    "nixos:nav-metrics-test" =
      task "Navigation collector on fixture transcripts: counts, misses and repeat reads by role, no prompt, command or path in the textfile, a thin role writes its sample size alone, a failed section is a series" navMetricsTest;
    "nixos:shunt-metrics-test" =
      task "Shunt collector on fixture hook logs: decisions by hook and result, tokens and chars seen versus returned, hook p50/p95, last-record and success timestamps; no session id, path or excerpt in the textfile; a missing log is idle, a failed run keeps its timestamps; ruff and mypy --strict; enabled on no host" shuntMetricsTest;
    "nixos:typed-interfaces-test" =
      task "no types.attrs option and no `or` fallback on a sam.* option read; seeded snippets of both are caught" typedInterfacesTest;
    "nixos:system-checks-test" =
      task "just checks against stub nix/ssh: lists built or substituted, and refuses an empty list, a non-input, an unreachable host, a failed build and a still-invalid check" systemChecksTest;
    "nixos:deploy-recipes-test" =
      task "just deploy and dry-activate against stub nix/ssh/systemctl: a looping unit fails the post-deploy check, a failed dry activation or closure diff fails dry-activate though deploy-rs reports success; prebuild builds the deploy profile on msi with the deploy lock free from the Pi's substituters and refuses an x86 host, an ungated tree, an unreachable msi or Pi, msi's poweroff within the hour, or a failed build before copying" deployRecipesTest;
    "nixos:caddy-edge-test" =
      task "acer's Caddy edge, as caddy adapt reads it: admin off, every name routed, forward auth before chat and grafana, otlp allowlisted, llm-gateway /v1 only" caddyEdgeTest;
    "nixos:codex-egress-test" =
      task "acer's slots' Codex on the ChatGPT login: /v1/responses to the backend with the token and account id per request, client values replaced, nothing added, WebSocket 426, else 403; helpers print no secret and never retry a failed refresh; codex offered only with a login; no slot names the login" codexEgressTest;
    "nixos:authentik-ak-test" =
      task "acer's ak: lifecycle/ak as authentik in the server unit's sandbox and environment, the env file by path; each Authentik unit's multiproc dir is its own RuntimeDirectory entry" authentikAkTest;
    "nixos:tailscale-test" =
      task "lenovo alone runs tailscale, by homelab.tailscale.enable; route and SSH prefs through upstream extraSetFlags, the autoconnect's up repeats them, upstream's key-sending autoconnect off" tailscaleTest;
    "nixos:tailscale-gro-test" =
      task "lenovo's UDP GRO forwarding: a 99-default.link drop-in, no ethtool oneshot, no lenovo .link sorting before 99-default.link" tailscaleGroTest;
    "nixos:switch-safety-test" = task "A switch survives a bad ~/.claude.json" switchSafetyTest;
    "nixos:qa" = task "Every gate above, in order" qa;
    "nixos:step" =
      task "One nixos:qa step by its recorded name, NIXOS_STEP=<step>: the rerun a red gate's alert names" stepRun;
    "platform:scorecard" = {
      description = "Every metric in metrics/targets.json read from Prometheus and Loki: reading, target and pass, fail, stale or unknown per area; exits 2 when a backend is unreachable (SCORECARD_PROMETHEUS_URL, SCORECARD_LOKI_URL override sam.fleet's)";
      exec = "${lib.getExe scorecard} \"$DEVENV_ROOT/metrics/targets.json\"";
    };

    "rf:beacons" = task "naked-pi: passive 2.4 GHz beacon sweep -> AP table" rfBeacons;
    "rf:capture" =
      task "naked-pi: bounded monitor capture (RF_CHANNEL, RF_SECONDS, RF_BSSID)" rfCapture;
    "rf:btscan" = task "naked-pi: passive Bluetooth/BLE discovery (RF_SECONDS)" rfBtScan;
    "rf:list" = task "naked-pi: list captures on the Pi and locally" rfList;
    "rf:analyze" =
      task "offline pcap analysis: mgmt frames + deauth/disassoc reason codes (RF_PCAP)" rfAnalyze;
    "rf:beacons-test" =
      task "offline: rf:beacons' AP table on the crafted fixtures: hidden SSIDs, escaped control bytes (#42)" rfBeaconsTest;
    "rf:analyze-test" =
      task "offline: assert rf:analyze classifies the crafted pcap fixtures" rfAnalyzeTest;
    "rf:sim" =
      task "naked-pi: fully-virtual hwsim Wi-Fi lab (assoc + iperf3 + disconnect/recover)" rfSim;
    "rf:ap-outage" = task "naked-pi: bounded outage of the lab's own AP (RF_SECONDS)" rfApOutage;
    "embedded:discover" =
      task "naked-pi: espflash board-info (chip, revision, flash, MAC)" embeddedDiscover;
    "embedded:flash" =
      task "naked-pi: flash FW_ELF to the board (dry-run; EMBEDDED_COMMIT=1, EMBEDDED_PORT)" embeddedFlash;
    "rf:preflight" = task "naked-pi: offline pre-deploy safety-invariant gate" rfPreflight;
    "rf:ap-status" = task "naked-pi: list stations associated to the lab AP" rfApStatus;
    "rf:ap-kick" =
      task "naked-pi: evict an enrolled station from our own AP (RF_MAC, RF_COMMIT)" rfApKick;
    "rf:ap-kick-hil" =
      task "naked-pi: two-radio hardware-in-the-loop rf-ap-kick (Ethernet-gated; RF_HIL_COMMIT)" rfApKickHil;
    "rf:bt-status" = task "naked-pi: Bluetooth controller + paired-device status" rfBtStatus2;
    "rf:bt-disconnect" =
      task "naked-pi: disconnect an enrolled paired BT device (RF_MAC, RF_COMMIT)" rfBtDisconnect;
    "rf:bt-outage" = task "naked-pi: bounded local BT adapter power-off/on (RF_SECONDS)" rfBtOutage;
  };

  git-hooks.hooks = {
    nixfmt = {
      enable = true;
      package = pkgs.nixfmt;
      excludes = [ "^flake-modules/hosts\\.nix$" ];
    };
    nixos-lint-pointers = hook "Path pointers" "pre-commit" lintPointers;
    nixos-lint-nix-ratchet = hook "statix and deadnix ratchet" "pre-commit" nixRatchet // {
      entry = "env LINT_RATCHET_STAGED=1 ${lib.getExe nixRatchet}";
      files = ''\.nix$'';
      pass_filenames = true;
      require_serial = true;
      always_run = false;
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
    nixos-qa-push = hook "Full QA on the pushed commit" "pre-push" qaPush;
  };
}
