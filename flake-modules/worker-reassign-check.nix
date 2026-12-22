{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  snapshotUnit = acer.systemd.services."worker-snapshot-dev1@";
  resetUnit = acer.systemd.services."worker-reset@dev1";
  stopPost = lib.filter (line: !(lib.hasPrefix "+" line)) (
    lib.toList snapshotUnit.serviceConfig.ExecStopPost
  );
  shellLine =
    line:
    let
      argv =
        lib.replaceStrings
          [ workers.stateDir "%i" " /tmp/sessions" "( " " )" ]
          [ "$state" "t1" " $TMPDIR/sessions" "\\( " " \\)" ]
          line;
    in
    if lib.hasPrefix "-" argv then "  ${lib.removePrefix "-" argv} || true" else "  ${argv} || exit 1";
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      resetter = pkgs.callPackage ../pkgs/worker-reset/package.nix { };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-reassign =
          assert lib.assertMsg
            (lib.hasPrefix "${lib.getExe resetter} ${workers.stateDir}/dev1/home/work ${workers.stateDir}/snapshots/dev1.tar.zst " resetUnit.serviceConfig.ExecStart)
            "worker-reassign: worker-reset@dev1 checks the work dir against the snapshot worker-snapshot-dev1@ writes";
          pkgs.runCommand "worker-reassign"
            {
              nativeBuildInputs = [
                pkgs.git
                pkgs.gnutar
                (lib.getBin pkgs.zstd)
              ];
            }
            ''
              export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t \
                GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_COUNT=1 \
                GIT_CONFIG_KEY_0=maintenance.auto GIT_CONFIG_VALUE_0=false
              state=$TMPDIR/state
              src=$state/dev1/home
              snap=$state/snapshots/dev1.tar.zst
              events=$TMPDIR/cgroup.events
              printf 'populated 0\nfrozen 0\n' > $events
              fail() { echo "worker-reassign: $*" >&2; exit 1; }
              snapshot() {
                set -f
                ( cd $src
              ${lib.concatMapStringsSep "\n" shellLine (lib.toList snapshotUnit.serviceConfig.ExecStart)}
                )
                local rc=$?
              ${lib.concatMapStringsSep "\n" (
                line: "  ${lib.replaceStrings [ workers.stateDir ] [ "$state" ] line}"
              ) stopPost}
                set +f
                return $rc
              }
              reset() { ${lib.getExe resetter} $src/work $snap $events; }
              fresh() {
                rm -rf $state $TMPDIR/remote.git $TMPDIR/dst
                mkdir -p $state/snapshots $src/work/t1 $src/.claude/projects/-home-lukas-work-t1-repo
                git init -q --bare -b main $TMPDIR/remote.git
                git clone -q $TMPDIR/remote.git $src/work/t1/repo 2>/dev/null
                repo=$src/work/t1/repo
                printf 'target/\n' > $repo/.gitignore
                echo one > $repo/a.txt
                echo keep > $repo/b.txt
                git -C $repo add .gitignore a.txt b.txt
                git -C $repo commit -q -m one
                git -C $repo push -q origin HEAD:main
                git -C $repo switch -q -c pool/t1
                echo two > $repo/a.txt
                git -C $repo commit -q -am "unpushed"
                echo staged > $repo/b.txt
                git -C $repo add b.txt
                echo unstaged > $repo/a.txt
                echo notes > $repo/notes.txt
                mkdir -p $repo/target/debug
                echo build > $repo/target/debug/bin
                echo '{"id":"t1"}' > $src/work/t1/task.json
                echo '# t1' > $src/work/t1/HANDOFF.md
                echo s > $src/.claude/projects/-home-lukas-work-t1-repo/s.jsonl
              }
              restored() {
                export GIT_OPTIONAL_LOCKS=0
                mkdir -p $TMPDIR/dst
                tar --zstd -x -C $TMPDIR/dst < $snap
                a=$src/work/t1/repo
                b=$TMPDIR/dst/work/t1/repo
                git -C $a ls-files -z --others --exclude-standard | while IFS= read -r -d "" f; do
                  cmp -s "$a/$f" "$b/$f" || { echo "restored untracked bytes differ: $f"; exit 1; }
                done || return 1
                for q in "rev-parse HEAD" "symbolic-ref HEAD" "for-each-ref" "ls-files --stage" "diff --cached --binary" \
                  "diff --binary" "status --porcelain=v2 --branch --untracked-files=all" "stash list"; do
                  [ "$(git -C $a $q)" = "$(git -C $b $q)" ] || { echo "restored repo differs in: git $q"; return 1; }
                done
                git -C $b fsck --no-progress --strict || { echo "restored repo fails fsck"; return 1; }
                for f in work/t1/task.json work/t1/HANDOFF.md; do
                  cmp -s $src/$f $TMPDIR/dst/$f || { echo "restored $f differs"; return 1; }
                done
              }

              fresh
              reset && fail "dirty work with no snapshot was reset"
              [ -f $repo/notes.txt ] || fail "a refused reset lost notes.txt"
              snapshot || fail "the snapshot of a complete task failed"
              why=$(restored) || fail "a complete snapshot does not restore: $why"
              reset || fail "a task its snapshot fully holds was refused"
              [ -z "$(ls -A $src/work)" ] || fail "the reset left $(ls -A $src/work) for the next task"
              echo "PASS: complete task: restored HEAD, branch, refs, index, staged and unstaged diffs, untracked bytes and fsck equal; reset then emptied work/ for the next task"

              fresh
              echo "print('only copy')" > $repo/result_parser.py
              snapshot || fail "the snapshot failed"
              why=$(restored) && fail "a snapshot without the untracked result_parser.py restored equal"
              case $why in *result_parser.py*) ;; *) fail "the restore compare named $why, not result_parser.py" ;; esac
              reset && fail "a snapshot that left out result_parser.py let the reset discard it"
              [ -f $repo/result_parser.py ] || fail "the refused reset lost result_parser.py"
              echo "PASS: an untracked result_parser.py, left out by --exclude=result*: the restore differs ($why) and the reset refuses, keeping it"

              fresh
              snapshot || fail "the snapshot failed"
              sleep 1
              echo later > $repo/later.txt
              reset && fail "work written after the snapshot was reset"
              [ -f $repo/later.txt ] || fail "the refused reset lost later.txt"
              echo "PASS: a file written after the snapshot makes it incomplete: the reset refuses"

              fresh
              snapshot || fail "the snapshot failed"
              chmod 000 $repo/notes.txt
              cp $snap $TMPDIR/good
              echo changed > $repo/b.txt.new
              snapshot && fail "a snapshot with an unreadable file succeeded"
              cmp -s $snap $TMPDIR/good || fail "a failed snapshot replaced the last good one"
              chmod 644 $repo/notes.txt
              reset && fail "a task changed since its last good snapshot was reset"
              echo "PASS: a failed snapshot keeps the last good one, and the reset refuses the work written since"
              echo "worker-reassign: dev1's snapshot ExecStart and worker-reset@dev1's checker joined on one fixture" > $out
            '';
      };
    };
}
