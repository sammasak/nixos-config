{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  slots = lib.attrNames workers.instances;
  outer = slot: acer.systemd.services."worker-snapshot-${slot}@" or null;
  unit = slot: acer.systemd.services."worker-snapshot-tar-${slot}@" or null;
  sc = slot: (unit slot).serviceConfig;
  oc = slot: (outer slot).serviceConfig;
  snapshots = "${workers.stateDir}/snapshots";
  expect = name: ok: lib.assertMsg ok "worker-snapshot: ${name}";
  every = f: slots != [ ] && lib.all f slots;
  execStart = slot: lib.toList (sc slot).ExecStart;
  gate = slot: lib.splitString " " (lib.elemAt (execStart slot) 1);
  events =
    slot: lib.elemAt (gate slot) (lib.lists.findFirstIndex (a: a == "--frozen") (-2) (gate slot) + 1);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-snapshot =
          assert expect
            "every slot on acer (${toString slots}) has a worker-snapshot-<slot>@<task id> template and its worker-snapshot-tar-<slot>@ unit"
            (every (s: outer s != null && unit s != null));
          assert expect "a oneshot with no script: plain argv, no shell" (
            every (
              s:
              (sc s).Type == "oneshot"
              && (unit s).script or "" == ""
              && !(lib.any (lib.hasInfix "sh -c") (execStart s))
            )
          );
          assert expect
            "a task id with no work/<id>/repo checkout fails the start before the freeze, so it never replaces the slot's snapshot with an empty tar"
            (
              every (
                s:
                lib.all
                  (u: u.unitConfig.AssertPathExists or null == "${workers.stateDir}/${s}/home/work/%i/repo/.git/HEAD")
                  [
                    (outer s)
                    (unit s)
                  ]
              )
            );
          assert expect
            "the unsandboxed worker-snapshot-<slot>@ first runs worker-reset --keep on the slot's archive, kept/ and lock, its refusal ignored, so an archive of a task a reset discarded moves to kept/ instead of blocking every later snapshot (#2176), then freezes the slot's container, runs the tar unit through scripts/worker-snapshot.py, and in ExecStopPost stops the tar unit (a stopped or timed-out snapshot never finishes after the thaw) and then thaws under the slot's lock, so its thaw never lands inside a reset's check; the sandboxed tar unit only drops a failed run's own .part, named per task (worker-snapshot-vm proves the freeze and the locked thaw)"
            (
              every (
                s:
                let
                  run = builtins.unsafeDiscardStringContext "worker-snapshot.py ${acer.systemd.package}/bin/systemctl ${s} %i acer-swift ${snapshots}/${s}.tar.zst /run/node-exporter-textfile";
                in
                lib.toList (oc s).ExecStartPre == [
                  "-${
                    lib.getExe (pkgs.callPackage ../pkgs/worker-reset/package.nix { })
                  } --keep ${snapshots}/${s}.tar.zst ${snapshots}/kept ${snapshots}/${s}.lock"
                  "${acer.systemd.package}/bin/systemctl freeze container@${s}.service"
                ]
                &&
                  lib.toList (oc s).ExecStopPost == [
                    "-${acer.systemd.package}/bin/systemctl stop worker-snapshot-tar-${s}@%i.service"
                    "${lib.getExe' pkgs.util-linux "flock"} ${snapshots}/${s}.lock ${acer.systemd.package}/bin/systemctl thaw container@${s}.service"
                  ]
                && lib.hasInfix run (oc s).ExecStart
                && !((oc s) ? TemporaryFileSystem)
                && (sc s) ? TemporaryFileSystem
                && !((sc s) ? ExecStartPre)
                &&
                  lib.toList (sc s).ExecStopPost
                  == [ "${pkgs.coreutils}/bin/rm -f ${snapshots}/${s}.%i.tar.zst.part" ]
              )
            );
          assert expect
            "find, descending only the session dirs' parents and failing on any read error, lists the task's own Claude and Pi session dirs that exist; the tar, behind the slot's lock and worker-reset's --frozen gate, takes one task dir and those, zstd, with user xattrs, owned by the guest user, failing on any unreadable file, with the build dirs excluded, to a per-task .part file; no later line moves it, since the gate syncs and renames it into the slot's one snapshot and syncs the dir while it still holds the lock"
            (
              every (
                s:
                let
                  tar = lib.elemAt (execStart s) 1;
                  part = "${snapshots}/${s}.%i.tar.zst.part";
                in
                lib.length (execStart s) == 2
                && (sc s).PrivateTmp
                && (sc s).WorkingDirectory == "${workers.stateDir}/${s}/home"
                &&
                  lib.head (execStart s)
                  == "${pkgs.findutils}/bin/find . -mindepth 1 -maxdepth 4 ( -path ./.claude/projects/-home-lukas-work-%i-repo -o -path ./.pi/agent/sessions/--home-lukas-work-%i-repo-- ) -fprint0 /tmp/sessions -prune -o ( -path ./.claude -o -path ./.claude/projects -o -path ./.pi -o -path ./.pi/agent -o -path ./.pi/agent/sessions ) -o -prune"
                && lib.hasPrefix "${lib.getExe' pkgs.util-linux "flock"} ${snapshots}/${s}.lock " tar
                && lib.hasInfix " --frozen " tar
                && !(lib.hasInfix "ignore-failed-read" tar)
                && !(lib.hasInfix "result" tar)
                && lib.all (f: lib.hasInfix " ${f}" tar) [
                  "--zstd"
                  "--xattrs"
                  "--numeric-owner"
                  "--owner=${toString workers.uid}"
                  "--group=${toString acer.users.groups.users.gid}"
                  "--exclude=target"
                  "--exclude=.devenv"
                  "--exclude=.direnv"
                  "--exclude=node_modules"
                  "-C ${workers.stateDir}/${s}/home"
                ]
                && lib.hasInfix " -cf ${part} " tar
                && lib.hasSuffix " work/%i --null -T /tmp/sessions" tar
                && !(lib.hasInfix ".codex" tar)
                && lib.hasInfix (builtins.unsafeDiscardStringContext " ${part} ${snapshots}/${s}.tar.zst ${pkgs.gnutar}/bin/tar ") tar
              )
            );
          assert expect
            "a root tar sees only the store, /bin/sh (tar runs zstd through it), the slot's home, the snapshots and, read-only, the environments' cgroups its gate reads: no guest symlink leads out"
            (
              every (
                s:
                (sc s).TemporaryFileSystem == "/"
                &&
                  lib.sort lib.lessThan (sc s).BindReadOnlyPaths == [
                    "-${workers.paths.cgroup}"
                    "/bin/sh"
                    "/nix/store"
                    "${workers.stateDir}/${s}/home"
                  ]
                && (sc s).PrivateDevices
                && (sc s).BindPaths == [ snapshots ]
              )
            );
          assert expect
            "a refusal by the tar unit's gate (exit 3, the archive kept) and the outer unit's report of it (exit 3) count as success, so a refused snapshot leaves no failed unit and no degraded host, as a refused reset does (#1879); a failed tar or an unfrozen guest still exits 1 and fails both"
            (every (s: (sc s).SuccessExitStatus or null == "3" && (oc s).SuccessExitStatus or null == "3"));
          pkgs.runCommand "worker-snapshot"
            {
              nativeBuildInputs = [
                pkgs.gnutar
                (lib.getBin pkgs.zstd)
                pkgs.ruff
                pkgs.mypy
              ];
            }
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../scripts/worker-snapshot.py}
              MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${../scripts/worker-snapshot.py}
              printf '#!%s\nexit 3\n' ${pkgs.runtimeShell} > $TMPDIR/systemctl
              chmod +x $TMPDIR/systemctl
              rc=0
              snapshotPython=${lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })}
              $snapshotPython -I ${../scripts/worker-snapshot.py} $TMPDIR/systemctl dev1 t1 acer-swift \
                $TMPDIR/absent.tar.zst $TMPDIR || rc=$?
              [ $rc = 1 ] || { echo "worker-snapshot: systemctl's own exit 3 gave $rc, not 1, so a failed start read as a refused snapshot" >&2; exit 1; }
              printf '#!%s\nprintf abc > %s\n' ${pkgs.runtimeShell} $TMPDIR/made.tar.zst > $TMPDIR/systemctl
              mkdir $TMPDIR/textfiles
              (umask 077; $snapshotPython -I ${../scripts/worker-snapshot.py} $TMPDIR/systemctl dev1 t1 acer-swift \
                $TMPDIR/made.tar.zst $TMPDIR/textfiles) \
                || { echo "worker-snapshot: a good snapshot exited non-zero" >&2; exit 1; }
              grep -qx 'worker_snapshot_bytes{slot="dev1",host="acer-swift"} 3' $TMPDIR/textfiles/worker-snapshot-dev1.prom \
                && [ "$(stat -c %a $TMPDIR/textfiles/worker-snapshot-dev1.prom)" = 644 ] \
                && [ "$(ls -A $TMPDIR/textfiles)" = worker-snapshot-dev1.prom ] \
                || { echo "worker-snapshot: a good snapshot left no 0644 textfile with its size, or a temp file beside it" >&2; exit 1; }
              state=$TMPDIR/state
              events=$TMPDIR/cgroup.events
              printf 'populated 1\nfrozen 1\n' > $events
              run() {
                local id=''${1:-t1}
                set -f
                ( cd $src
              ${lib.concatMapStringsSep "\n" (
                line:
                let
                  argv =
                    lib.replaceStrings
                      [ (events "dev1") workers.stateDir "%i" " /tmp/sessions" "( " " )" ]
                      [ "$events" "$state" "$id" " $TMPDIR/sessions" "\\( " " \\)" ]
                      line;
                in
                if lib.hasPrefix "-" argv then "  ${lib.removePrefix "-" argv} || true" else "  ${argv} || exit 1"
              ) (execStart "dev1")}
                )
                local rc=$?
              ${lib.concatMapStringsSep "\n" (
                line: "  ${lib.replaceStrings [ workers.stateDir "%i" ] [ "$state" "$id" ] line}"
              ) (lib.filter (line: !(lib.hasPrefix "+" line)) (lib.toList (sc "dev1").ExecStopPost))}
                set +f
                return $rc
              }
              src=$state/dev1/home
              mkdir -p $state/snapshots $src/work/t1/repo/.git $src/work/t1/repo/target $src/work/t1/repo/node_modules/m \
                $src/work/t1/repo/sub/.direnv $src/work/t2 $src/.claude/projects/-home-lukas-work-t1-repo \
                $src/.claude/projects/-home-lukas-work-t2-repo $src/.pi/agent/sessions/--home-lukas-work-t1-repo-- \
                $src/.codex/sessions/2026
              touch $state/snapshots/dev1.discarded
              echo head > $src/work/t1/repo/.git/HEAD
              echo tracked > $src/work/t1/repo/a.txt
              echo untracked > $src/work/t1/repo/untracked.txt
              echo build > $src/work/t1/repo/target/big
              echo dep > $src/work/t1/repo/node_modules/m/x
              echo env > $src/work/t1/repo/sub/.direnv/e
              ln -s /nix/store $src/work/t1/repo/result
              echo other > $src/work/t2/other
              echo claude > $src/.claude/projects/-home-lukas-work-t1-repo/s.jsonl
              echo claude-other > $src/.claude/projects/-home-lukas-work-t2-repo/o.jsonl
              echo pi > $src/.pi/agent/sessions/--home-lukas-work-t1-repo--/p.jsonl
              echo codex > $src/.codex/sessions/2026/c.jsonl
              run
              test ! -e $state/snapshots/dev1.t1.tar.zst.part
              dst=$TMPDIR/dst
              mkdir $dst
              tar --zstd --xattrs -x -C $dst < $state/snapshots/dev1.tar.zst
              task=work/t1
              want="$task/repo/.git/HEAD $task/repo/a.txt $task/repo/result $task/repo/untracked.txt .claude/projects/-home-lukas-work-t1-repo/s.jsonl .pi/agent/sessions/--home-lukas-work-t1-repo--/p.jsonl"
              got=$(cd $dst && find . \( -type f -o -type l \) | sed 's|^\./||' | sort | tr '\n' ' ')
              exp=$(printf '%s\n' $want | sort | tr '\n' ' ')
              if [ "$got" != "$exp" ]; then
                echo "worker-snapshot: extracted $got, want $exp (no build dirs, no other task, no codex)" >&2
                exit 1
              fi
              for f in $want; do
                if [ -L $src/$f ]; then
                  [ "$(readlink $src/$f)" = "$(readlink $dst/$f)" ]
                else
                  cmp $src/$f $dst/$f
                fi || { echo "worker-snapshot: $f differs after the round trip" >&2; exit 1; }
              done
              tar --zstd -tvf $state/snapshots/dev1.tar.zst | awk '$2 != "${toString workers.uid}/${toString acer.users.groups.users.gid}" { print; bad = 1 } END { exit bad }' \
                || { echo "worker-snapshot: an entry not owned by the guest user" >&2; exit 1; }
              rm -r $src/.pi
              run
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -x "$task/repo/.git/HEAD" > /dev/null \
                || { echo "worker-snapshot: a slot without Pi sessions gave no snapshot" >&2; exit 1; }
              cp $state/snapshots/dev1.tar.zst $TMPDIR/good.tar.zst
              chmod 000 $src/work/t1/repo/a.txt
              if run; then
                echo "worker-snapshot: an unreadable file still gave a snapshot" >&2
                exit 1
              fi
              chmod 644 $src/work/t1/repo/a.txt
              cmp $TMPDIR/good.tar.zst $state/snapshots/dev1.tar.zst \
                || { echo "worker-snapshot: a failed tar replaced the last good snapshot" >&2; exit 1; }
              test ! -e $state/snapshots/dev1.t1.tar.zst.part \
                || { echo "worker-snapshot: a failed run left its .part" >&2; exit 1; }
              chmod 000 $src/.claude/projects
              if run; then
                echo "worker-snapshot: a session dir find cannot read still gave a snapshot" >&2
                exit 1
              fi
              chmod 755 $src/.claude/projects
              cmp $TMPDIR/good.tar.zst $state/snapshots/dev1.tar.zst \
                || { echo "worker-snapshot: a failed find replaced the last good snapshot" >&2; exit 1; }
              rm -r $src/.claude
              run
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep '\.claude' > /dev/null \
                && { echo "worker-snapshot: a slot without sessions archived a .claude entry" >&2; exit 1; }
              cp $state/snapshots/dev1.tar.zst $TMPDIR/good.tar.zst
              printf 'populated 1\nfrozen 0\n' > $events
              if run; then
                echo "worker-snapshot: a guest running unfrozen still gave a snapshot" >&2
                exit 1
              fi
              printf 'populated 1\nfrozen 1\n' > $events
              cmp $TMPDIR/good.tar.zst $state/snapshots/dev1.tar.zst \
                || { echo "worker-snapshot: a refused snapshot of a running guest replaced the slot's snapshot" >&2; exit 1; }
              mv $src/work/t1/repo/.git/HEAD $TMPDIR/HEAD
              if run; then
                echo "worker-snapshot: a task whose repo/.git/HEAD went after the start still gave a snapshot" >&2
                exit 1
              fi
              mv $TMPDIR/HEAD $src/work/t1/repo/.git/HEAD
              mkdir -p $src/work/t2/repo/.git
              echo head > $src/work/t2/repo/.git/HEAD
              mv $src/work/t1 $TMPDIR/t1
              if run t2; then
                echo "worker-snapshot: a snapshot of t2 replaced the only copy of the discarded t1" >&2
                exit 1
              fi
              cmp $TMPDIR/good.tar.zst $state/snapshots/dev1.tar.zst \
                || { echo "worker-snapshot: a refused snapshot replaced the slot's snapshot" >&2; exit 1; }
              mv $TMPDIR/t1 $src/work/t1
              run t2
              other=work/t2
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -x "$other/repo/.git/HEAD" > /dev/null \
                || { echo "worker-snapshot: t2 did not replace a snapshot of t1, still in work/" >&2; exit 1; }
              echo "worker-snapshot: dev1's ExecStart on a fixture home, extracted with the move recipe's flags: $want equal, a result link kept, build dirs, task t2 and codex left out; again without a Pi session dir and without any session dir; an unreadable file or session dir, a guest running unfrozen or a repo/.git/HEAD gone fails the start, keeps the last good snapshot and leaves no .part; a snapshot of t2 never replaces one of a discarded t1, and does once t1 is back; systemctl's own exit 3 exits 1, never a refusal"
              touch $out
            '';
      };
    };
}
