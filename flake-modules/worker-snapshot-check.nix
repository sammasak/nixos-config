{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  slots = lib.attrNames workers.instances;
  unit = slot: acer.systemd.services."worker-snapshot-${slot}@" or null;
  sc = slot: (unit slot).serviceConfig;
  snapshots = "${workers.stateDir}/snapshots";
  expect = name: ok: lib.assertMsg ok "worker-snapshot: ${name}";
  every = f: slots != [ ] && lib.all f slots;
  execStart = slot: lib.toList (sc slot).ExecStart;
  flock = slot: "/bin/flock ${snapshots}/${slot}.lock ";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-snapshot =
          assert expect
            "every slot on acer (${toString slots}) has a worker-snapshot-<slot>@<task id> template"
            (every (s: unit s != null));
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
                s: (unit s).unitConfig.AssertPathExists or null == "${workers.stateDir}/${s}/home/work/%i/task.json"
              )
            );
          assert expect
            "ExecStartPre freezes the slot's container and ExecStopPost thaws it under the slot's lock (#1688 PR 6) and drops a failed run's own .part, named per task so two runs never touch each other's"
            (
              every (
                s:
                let
                  post = lib.toList (sc s).ExecStopPost;
                in
                lib.toList (sc s).ExecStartPre
                == [ "+${acer.systemd.package}/bin/systemctl freeze container@${s}.service" ]
                && lib.length post == 2
                && lib.hasInfix (flock s) (lib.head post)
                && lib.hasSuffix " ${acer.systemd.package}/bin/systemctl thaw container@${s}.service" (
                  lib.head post
                )
                && lib.last post == "${pkgs.coreutils}/bin/rm -f ${snapshots}/${s}.%i.tar.zst.part"
              )
            );
          assert expect
            "find, descending only the session dirs' parents and failing on any read error, lists the task's own Claude and Pi session dirs that exist; the tar, under the slot's lock, takes one task dir and those, zstd, with user xattrs, owned by the guest user, failing on any unreadable file, with the build dirs excluded, to a .part file synced to disk and then moved into the slot's one snapshot"
            (
              every (
                s:
                let
                  tar = lib.elemAt (execStart s) 1;
                  part = "${snapshots}/${s}.%i.tar.zst.part";
                in
                lib.length (execStart s) == 4
                && (sc s).PrivateTmp
                && (sc s).WorkingDirectory == "${workers.stateDir}/${s}/home"
                &&
                  lib.head (execStart s)
                  == "${pkgs.findutils}/bin/find . -mindepth 1 -maxdepth 4 ( -path ./.claude/projects/-home-lukas-work-%i-repo -o -path ./.pi/agent/sessions/--home-lukas-work-%i-repo-- ) -fprint0 /tmp/sessions -prune -o ( -path ./.claude -o -path ./.claude/projects -o -path ./.pi -o -path ./.pi/agent -o -path ./.pi/agent/sessions ) -o -prune"
                && lib.hasInfix (flock s) tar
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
                && lib.elemAt (execStart s) 2 == "${pkgs.coreutils}/bin/sync ${part}"
                && lib.last (execStart s) == "${pkgs.coreutils}/bin/mv -f ${part} ${snapshots}/${s}.tar.zst"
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
          pkgs.runCommand "worker-snapshot"
            {
              nativeBuildInputs = [
                pkgs.gnutar
                (lib.getBin pkgs.zstd)
              ];
            }
            ''
              state=$TMPDIR/state
              run() {
                local id=''${1:-t1}
                set -f
                ( cd $src
              ${lib.concatMapStringsSep "\n" (
                line:
                let
                  argv =
                    lib.replaceStrings
                      [ workers.stateDir "%i" " /tmp/sessions" "( " " )" ]
                      [ "$state" "$id" " $TMPDIR/sessions" "\\( " " \\)" ]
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
              test ! -e $state/snapshots/dev1.t1.tar.zst.part
              dst=$TMPDIR/dst
              mkdir $dst
              tar --zstd --xattrs -x -C $dst < $state/snapshots/dev1.tar.zst
              task=work/t1
              want="$task/HANDOFF.md $task/repo/.git/HEAD $task/repo/a.txt $task/repo/result $task/repo/untracked.txt $task/task.json .claude/projects/-home-lukas-work-t1-repo/s.jsonl .pi/agent/sessions/--home-lukas-work-t1-repo--/p.jsonl"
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
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -x "$task/task.json" > /dev/null \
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
              mv $src/work/t1/task.json $TMPDIR/task.json
              if run; then
                echo "worker-snapshot: a task whose task.json went after the start still gave a snapshot" >&2
                exit 1
              fi
              mv $TMPDIR/task.json $src/work/t1/task.json
              echo '{"id":"t2"}' > $src/work/t2/task.json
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
              tar --zstd -tf $state/snapshots/dev1.tar.zst | grep -x "$other/task.json" > /dev/null \
                || { echo "worker-snapshot: t2 did not replace a snapshot of t1, still in work/" >&2; exit 1; }
              echo "worker-snapshot: dev1's ExecStart on a fixture home, extracted with the move recipe's flags: $want equal, a result link kept, build dirs, task t2 and codex left out; again without a Pi session dir and without any session dir; an unreadable file or session dir, or a task.json gone, fails the start, keeps the last good snapshot and leaves no .part; a snapshot of t2 never replaces one of a discarded t1, and does once t1 is back" | tee $out
            '';
      };
    };
}
