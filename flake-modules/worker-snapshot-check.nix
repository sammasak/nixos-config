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
            "a task id with no work/<id>/task.json fails the start before the freeze, so it never replaces the slot's snapshot with an empty tar"
            (
              every (
                s:
                lib.all
                  (u: u.unitConfig.AssertPathExists or null == "${workers.stateDir}/${s}/home/work/%i/task.json")
                  [
                    (outer s)
                    (unit s)
                  ]
              )
            );
          assert expect
            "the unsandboxed worker-snapshot-<slot>@ freezes the slot's container, runs the tar unit through scripts/worker-snapshot.py, and in ExecStopPost stops the tar unit (a stopped or timed-out snapshot never finishes after the thaw) and then thaws; the sandboxed tar unit only drops a failed run's .part (worker-snapshot-vm proves the freeze)"
            (
              every (
                s:
                let
                  run = builtins.unsafeDiscardStringContext "worker-snapshot.py ${acer.systemd.package}/bin/systemctl ${s} %i acer-swift ${snapshots}/${s}.tar.zst /run/node-exporter-textfile";
                in
                lib.toList (oc s).ExecStartPre
                == [ "${acer.systemd.package}/bin/systemctl freeze container@${s}.service" ]
                &&
                  lib.toList (oc s).ExecStopPost == [
                    "-${acer.systemd.package}/bin/systemctl stop worker-snapshot-tar-${s}@%i.service"
                    "${acer.systemd.package}/bin/systemctl thaw container@${s}.service"
                  ]
                && lib.hasInfix run (oc s).ExecStart
                && !((oc s) ? TemporaryFileSystem)
                && (sc s) ? TemporaryFileSystem
                && !((sc s) ? ExecStartPre)
                &&
                  lib.toList (sc s).ExecStopPost == [ "${pkgs.coreutils}/bin/rm -f ${snapshots}/${s}.tar.zst.part" ]
              )
            );
          assert expect
            "find, descending only the session dirs' parents and failing on any read error, lists the task's own Claude and Pi session dirs that exist; the tar takes one task dir and those, zstd, owned by the guest user, failing on any unreadable file, with the build dirs excluded, to a .part file moved into the slot's one snapshot"
            (
              every (
                s:
                let
                  tar = lib.elemAt (execStart s) 1;
                  part = "${snapshots}/${s}.tar.zst.part";
                in
                lib.length (execStart s) == 3
                && (sc s).PrivateTmp
                && (sc s).WorkingDirectory == "${workers.stateDir}/${s}/home"
                &&
                  lib.head (execStart s)
                  == "${pkgs.findutils}/bin/find . -mindepth 1 -maxdepth 4 ( -path ./.claude/projects/-home-lukas-work-%i-repo -o -path ./.pi/agent/sessions/--home-lukas-work-%i-repo-- ) -fprint0 /tmp/sessions -prune -o ( -path ./.claude -o -path ./.claude/projects -o -path ./.pi -o -path ./.pi/agent -o -path ./.pi/agent/sessions ) -o -prune"
                && !(lib.hasInfix "ignore-failed-read" tar)
                && lib.all (f: lib.hasInfix " ${f}" tar) [
                  "--zstd"
                  "--numeric-owner"
                  "--owner=${toString workers.uid}"
                  "--group=${toString acer.users.groups.users.gid}"
                  "--exclude=target"
                  "--exclude=.devenv"
                  "--exclude=.direnv"
                  "--exclude=node_modules"
                  "--exclude=result*"
                  "-C ${workers.stateDir}/${s}/home"
                ]
                && lib.hasInfix " -cf ${part} " tar
                && lib.hasSuffix " work/%i --null -T /tmp/sessions" tar
                && !(lib.hasInfix ".codex" tar)
                && lib.last (execStart s) == "${pkgs.coreutils}/bin/mv -f ${part} ${snapshots}/${s}.tar.zst"
              )
            );
          assert expect
            "a root tar sees only the store, /bin/sh (tar runs zstd through it), the slot's home and the snapshots: no guest symlink leads out"
            (
              every (
                s:
                (sc s).TemporaryFileSystem == "/"
                &&
                  lib.sort lib.lessThan (sc s).BindReadOnlyPaths == [
                    "/bin/sh"
                    "/nix/store"
                    "${workers.stateDir}/${s}/home"
                  ]
                && (sc s).PrivateDevices
                && (sc s).BindPaths == [ snapshots ]
              )
            );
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
              mypy --strict --cache-dir="$TMPDIR/mypy" ${../scripts/worker-snapshot.py}
              state=$TMPDIR/state
              run() {
                set -f
                ( cd $src
              ${lib.concatMapStringsSep "\n" (
                line:
                let
                  argv =
                    lib.replaceStrings
                      [ workers.stateDir "%i" " /tmp/sessions" "( " " )" ]
                      [ "$state" "t1" " $TMPDIR/sessions" "\\( " " \\)" ]
                      line;
                in
                if lib.hasPrefix "-" argv then "  ${lib.removePrefix "-" argv} || true" else "  ${argv} || exit 1"
              ) (execStart "dev1")}
                )
                local rc=$?
              ${lib.concatMapStringsSep "\n" (
                line: "  ${lib.replaceStrings [ workers.stateDir ] [ "$state" ] line}"
              ) (lib.filter (line: !(lib.hasPrefix "+" line)) (lib.toList (sc "dev1").ExecStopPost))}
                set +f
                return $rc
              }
              src=$state/dev1/home
              mkdir -p $state/snapshots $src/work/t1/repo/.git $src/work/t1/repo/target $src/work/t1/repo/node_modules/m \
                $src/work/t1/repo/sub/.direnv $src/work/t2 $src/.claude/projects/-home-lukas-work-t1-repo \
                $src/.claude/projects/-home-lukas-work-t2-repo $src/.pi/agent/sessions/--home-lukas-work-t1-repo-- \
                $src/.codex/sessions/2026
              echo head > $src/work/t1/repo/.git/HEAD
              echo tracked > $src/work/t1/repo/a.txt
              echo untracked > $src/work/t1/repo/untracked.txt
              echo '{"id":"t1"}' > $src/work/t1/task.json
              echo '# t1' > $src/work/t1/HANDOFF.md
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
              test ! -e $state/snapshots/dev1.tar.zst.part
              dst=$TMPDIR/dst
              mkdir $dst
              tar --zstd -x -C $dst < $state/snapshots/dev1.tar.zst
              task=work/t1
              want="$task/HANDOFF.md $task/repo/.git/HEAD $task/repo/a.txt $task/repo/untracked.txt $task/task.json .claude/projects/-home-lukas-work-t1-repo/s.jsonl .pi/agent/sessions/--home-lukas-work-t1-repo--/p.jsonl"
              got=$(cd $dst && find . \( -type f -o -type l \) | sed 's|^\./||' | sort | tr '\n' ' ')
              exp=$(printf '%s\n' $want | sort | tr '\n' ' ')
              if [ "$got" != "$exp" ]; then
                echo "worker-snapshot: extracted $got, want $exp (no build dirs, no other task, no codex)" >&2
                exit 1
              fi
              for f in $want; do
                cmp $src/$f $dst/$f || { echo "worker-snapshot: $f differs after the round trip" >&2; exit 1; }
              done
              tar --zstd -tvf $state/snapshots/dev1.tar.zst | awk '$2 != "${toString workers.uid}/${toString acer.users.groups.users.gid}" { print; bad = 1 } END { exit bad }' \
                || { echo "worker-snapshot: an entry not owned by the guest user" >&2; exit 1; }
              rm -r $src/.pi
              run
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -qx "$task/task.json" \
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
              test ! -e $state/snapshots/dev1.tar.zst.part \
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
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -q '\.claude' \
                && { echo "worker-snapshot: a slot without sessions archived a .claude entry" >&2; exit 1; }
              echo "worker-snapshot: dev1's ExecStart on a fixture home, extracted with the move recipe's flags: $want equal, build dirs, task t2 and codex left out; again without a Pi session dir and without any session dir; an unreadable file or session dir fails the start, keeps the last good snapshot and leaves no .part" | tee $out
            '';
      };
    };
}
