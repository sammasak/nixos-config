{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  services = acer.systemd.services;
  outer = services."worker-snapshot-dev1@";
  tarSc = services."worker-snapshot-tar-dev1@".serviceConfig;
  resetSc = services."worker-reset@dev1".serviceConfig;
  idle = services."container-idle-restart-dev1";
  wipe = lib.toList idle.serviceConfig.ExecStartPre;
  keepFirst = lib.head (lib.toList outer.serviceConfig.ExecStartPre);
  checker = services."worker-reset-checker@dev1".serviceConfig.ExecStart;
  checkerArgv = lib.splitString " " checker;
  gateArgv = lib.splitString " " (lib.elemAt (lib.toList tarSc.ExecStart) 1);
  events = lib.elemAt gateArgv (lib.lists.findFirstIndex (a: a == "--frozen") (-2) gateArgv + 1);
  lines =
    lib.toList tarSc.ExecStart
    ++ lib.toList tarSc.ExecStopPost
    ++ wipe
    ++ [
      keepFirst
      outer.unitConfig.AssertPathExists
      checker
    ];
  subst = {
    ${builtins.unsafeDiscardStringContext events} = "$events";
    ${workers.stateDir} = "$state";
    "${workers.paths.home}/" = "$src/";
    "/tmp/sessions" = "$TMPDIR/sessions";
    "%i" = "$id";
  };
  word =
    token:
    lib.concatMapStrings (
      p:
      if lib.isList p then
        ''"${subst.${lib.head p}}"''
      else
        lib.optionalString (p != "") (lib.escapeShellArg p)
    ) (builtins.split "(${lib.concatMapStringsSep "|" lib.escapeRegex (lib.attrNames subst)})" token);
  argv = line: lib.concatMapStringsSep " " word (lib.filter (t: t != "") (lib.splitString " " line));
  shellLine =
    line:
    if lib.hasPrefix "-" line then
      "  ${argv (lib.removePrefix "-" line)} || true"
    else
      "  ${argv line} || exit 1";
  plain =
    line:
    builtins.match ".*([\"'\\\\$;`]|%[^i]).*" line == null && builtins.match "[+!@:|].*" line == null;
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
            (
              checkerArgv == [
                (lib.getExe resetter)
                "${workers.paths.home}/work"
                "${workers.stateDir}/snapshots/dev1.tar.zst"
                events
                "${workers.stateDir}/snapshots/dev1.lock"
              ]
              && lib.elem "--frozen" gateArgv
              &&
                keepFirst
                == "-${lib.getExe resetter} --keep ${workers.stateDir}/snapshots/dev1.tar.zst ${workers.stateDir}/snapshots/kept ${workers.stateDir}/snapshots/dev1.lock"
              && lib.hasSuffix "/bin/systemctl freeze container@dev1.service" (
                lib.last (lib.toList outer.serviceConfig.ExecStartPre)
              )
              && lib.hasSuffix "/bin/systemctl freeze container@dev1.service" (
                lib.head (lib.toList resetSc.ExecStartPre)
              )
              && idle.unitConfig.ConditionDirectoryNotEmpty == "!${workers.stateDir}/dev1/home/work"
              &&
                lib.elem "multi-user.target"
                  acer.containers.dev1.config.systemd.services."home-manager-${workers.user}".wantedBy
            )
            "worker-reassign: worker-reset@dev1 freezes the slot and its checker reads the guest's work dir against the snapshot worker-snapshot-dev1@ freezes the slot for and worker-snapshot-tar-dev1@ writes, on the lock and cgroup.events the tar's gate reads, and the guest writes its Home Manager links again at boot after the wipe";
          assert lib.assertMsg (
            !(services."container-idle-restart-pi1".serviceConfig ? ExecStartPre)
          ) "worker-reassign: acer's pi1 keeps its home, only a claude slot's idle restart empties it";
          assert lib.assertMsg (lib.all plain lines)
            "worker-reassign: the replayed lines (${toString lines}) hold only plain words, %i and an optional leading -, which is all the replay models";
          pkgs.runCommand "worker-reassign"
            {
              nativeBuildInputs = [
                pkgs.git
                pkgs.gnutar
                (lib.getBin pkgs.zstd)
              ];
              units = lines;
            }
            ''
              export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t \
                GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z \
                GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_COUNT=1 \
                GIT_CONFIG_KEY_0=maintenance.auto GIT_CONFIG_VALUE_0=false
              state=$TMPDIR/state
              src=$state/dev1/home
              snap=$state/snapshots/dev1.tar.zst
              events=$TMPDIR/cgroup.events
              fail() { echo "worker-reassign: $*" >&2; exit 1; }
              freeze() { printf 'populated 1\nfrozen 1\n' > $events; }
              thaw() { printf 'populated 1\nfrozen 0\n' > $events; }
              snapshot() {
                local id=''${1:-t1}
                test -e ${argv outer.unitConfig.AssertPathExists} || return 1
              ${shellLine keepFirst}
                freeze
                set -f
                ( cd $src
              ${lib.concatMapStringsSep "\n" shellLine (lib.toList tarSc.ExecStart)}
                )
                local rc=$?
              ${lib.concatMapStringsSep "\n" (line: "  ${argv line}") (lib.toList tarSc.ExecStopPost)}
                set +f
                thaw
                return $rc
              }
              reset() {
                freeze
                ${argv checker}
                local rc=$?
                thaw
                return $rc
              }
              free() {
                [ -z "$(ls -A $src/work)" ] || return 0
              ${lib.concatMapStringsSep "\n" shellLine wipe}
              }
              task() {
                mkdir -p $src/work/$1 $src/.claude/projects/-home-lukas-work-$1-repo
                echo "# $1" > $src/work/$1/HANDOFF.md
                echo s > $src/.claude/projects/-home-lukas-work-$1-repo/s.jsonl
              }
              fresh() {
                rm -rf $state $TMPDIR/remote.git $TMPDIR/dst $TMPDIR/moved
                mkdir -p $state/snapshots/kept $src/.cache/nix
                touch $state/snapshots/dev1.lock $state/snapshots/dev1.discarded
                thaw
                task t1
                git init -q --bare -b main $TMPDIR/remote.git
                git clone -q $TMPDIR/remote.git $src/work/t1/repo 2>/dev/null
                repo=$src/work/t1/repo
                printf '/target\n' > $repo/.gitignore
                echo one > $repo/a.txt
                echo keep > $repo/b.txt
                git -C $repo add .gitignore a.txt b.txt
                git -C $repo commit -q -m one
                git -C $repo push -q origin HEAD:main
                git -C $repo switch -q -c pool/t1
                echo two > $repo/a.txt
                git -C $repo commit -q -am "unpushed"
                echo stashed > $repo/a.txt
                git -C $repo stash push -q -m wip
                echo staged > $repo/b.txt
                git -C $repo add b.txt
                echo unstaged > $repo/a.txt
                echo notes > $repo/notes.txt
                mkdir -p $repo/target/debug
                echo build > $repo/target/debug/bin
              }
              restored() {
                export GIT_OPTIONAL_LOCKS=0
                mkdir -p $TMPDIR/dst
                tar --zstd --xattrs -x -C $TMPDIR/dst < $snap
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
                cmp -s $src/work/t1/HANDOFF.md $TMPDIR/dst/work/t1/HANDOFF.md || { echo "restored HANDOFF.md differs"; return 1; }
              }

              fresh
              reset && fail "dirty work with no snapshot was reset"
              [ -f $repo/notes.txt ] || fail "a refused reset lost notes.txt"
              snapshot || fail "the snapshot of a complete task failed"
              why=$(restored) || fail "a complete snapshot does not restore: $why"
              reset || fail "a task its snapshot fully holds was refused"
              [ -z "$(ls -A $src/work)" ] || fail "the reset left $(ls -A $src/work) for the next task"
              echo "PASS: complete task: restored HEAD, branch, refs, stash, index, staged and unstaged diffs, untracked bytes and fsck equal; reset then emptied work/ for the next task"

              fresh
              mkdir -p $repo/src/target
              echo "pub fn only_copy() {}" > $repo/src/target/mod.rs
              echo "mod target;" > $repo/src/lib.rs
              snapshot || fail "the snapshot failed"
              why=$(restored) && fail "a snapshot without the untracked src/target/mod.rs restored equal"
              case $why in *src/target/mod.rs*) ;; *) fail "the restore compare named $why, not src/target/mod.rs" ;; esac
              reset && fail "a snapshot that left out src/target/mod.rs let the reset discard it"
              [ -f $repo/src/target/mod.rs ] || fail "the refused reset lost src/target/mod.rs"
              echo "PASS: an untracked src/target/mod.rs with only /target ignored, which tar's --exclude=target leaves out: the restore differs ($why) and the reset refuses, keeping it"

              fresh
              snapshot || fail "the snapshot failed"
              echo later > $repo/later.txt
              reset && fail "work written after the snapshot was reset"
              [ -f $repo/later.txt ] || fail "the refused reset lost later.txt"
              echo "PASS: a file written after the snapshot makes it incomplete: the reset refuses"

              fresh
              snapshot || fail "the snapshot failed"
              cp $snap $TMPDIR/good
              mode=$(stat -c %a $repo/notes.txt)
              chmod 000 $repo/notes.txt
              echo changed > $repo/b.txt.new
              snapshot && fail "a snapshot with an unreadable file succeeded"
              cmp -s $snap $TMPDIR/good || fail "a failed snapshot replaced the last good one"
              [ ! -e $state/snapshots/dev1.t1.tar.zst.part ] || fail "a failed snapshot left its .part"
              chmod $mode $repo/notes.txt
              reset && fail "a task changed since its last good snapshot was reset"
              [ -f $repo/b.txt.new ] || fail "the refused reset lost b.txt.new"
              rm $repo/b.txt.new
              reset || fail "a task its last good snapshot holds was refused"
              echo "PASS: a failed snapshot keeps the last good one; the reset refuses the work written since, and discards once the task matches that snapshot again"

              fresh
              snapshot || fail "the snapshot of t1 failed"
              reset || fail "a task its snapshot fully holds was refused"
              cp $snap $TMPDIR/t1.tar.zst
              [ "$(grep -v '^$' $state/snapshots/dev1.discarded)" = "$(sha256sum < $snap | cut -d' ' -f1)" ] \
                || fail "the reset did not record t1's snapshot as the only copy of a discarded task"
              task t2
              git init -q -b main $src/work/t2/repo
              kept=$state/snapshots/kept/dev1-$(sha256sum < $snap | cut -d' ' -f1).tar.zst
              touch $kept
              snapshot t2 && fail "the snapshot of t2 replaced the slot's only copy of the discarded t1"
              cmp -s $snap $TMPDIR/t1.tar.zst || fail "a refused snapshot of t2 changed the slot's snapshot"
              rm $kept
              snapshot t2 || fail "the snapshot of t2 failed once its keep could move t1's snapshot off the slot"
              other=work/t2
              tar --zstd -tf $snap | grep -x "$other/repo/.git/HEAD" > /dev/null || fail "the slot's snapshot does not hold t2's checkout"
              cmp -s $kept $TMPDIR/t1.tar.zst || fail "the snapshot of t2 did not first keep t1's snapshot in kept/"
              snapshot t2 || fail "a second snapshot of t2 failed"
              [ "$(ls $state/snapshots/kept)" = "$(basename $kept)" ] || fail "a snapshot kept an archive no reset discarded"
              echo "PASS: reassign order: t1's reset records its snapshot in dev1.discarded; the snapshot of t2's checkout first keeps that archive in kept/, refusing and keeping it on the slot while the keep cannot, then snapshots t2; a snapshot keeps no archive a reset did not discard"
              fresh
              mkdir -p $src/.config/fish/conf.d $src/.cache/prek $src/.claude/projects/-home-lukas-work-t1-repo/memory $src/.local/state/claude-hooks
              for f in .claude/CLAUDE.md .config/fish/conf.d/x.fish .gitconfig.local .cache/prek/hook .claude/projects/-home-lukas-work-t1-repo/memory/MEMORY.md; do echo steer > $src/$f; done
              echo log > $src/.local/state/claude-hooks/shunt.log
              mkdir $src/.claude/projects/-home-lukas-work-t1-repo/x.jsonl
              echo steer > $src/.claude/projects/-home-lukas-work-t1-repo/x.jsonl/CLAUDE.md
              ln -s ../../CLAUDE.md $src/.claude/projects/-home-lukas-work-t1-repo/l.jsonl
              snapshot || fail "the snapshot of t1 failed"
              reset || fail "a task its snapshot fully holds was refused"
              free
              for f in .claude/CLAUDE.md .config/fish/conf.d/x.fish .gitconfig.local .cache/prek/hook .claude/projects/-home-lukas-work-t1-repo/memory; do
                [ ! -e $src/$f ] || fail "job 1's ~/$f outside work survived the free chain into the next job"
              done
              [ -d $src/work ] && [ -z "$(ls -A $src/work)" ] || fail "the free chain left $(ls -A $src/work) in work/, or removed work/"
              for f in x.jsonl l.jsonl; do
                [ ! -e $src/.claude/projects/-home-lukas-work-t1-repo/$f ] && [ ! -L $src/.claude/projects/-home-lukas-work-t1-repo/$f ] \
                  || fail "the free chain kept ~/.claude/projects/*/$f, which is no regular file"
              done
              [ -f $src/.claude/projects/-home-lukas-work-t1-repo/s.jsonl ] && [ ! -L $src/.claude/projects/-home-lukas-work-t1-repo/s.jsonl ] \
                || fail "the free chain removed job 1's transcript, which nav-metrics-guest reads"
              [ -f $src/.local/state/claude-hooks/shunt.log ] || fail "the free chain removed the hook log, which shunt-metrics reads"
              [ -d $src/.cache/nix ] || fail "the free chain removed the nix cache's mount point"
              tar --zstd -tf $snap | grep '\.claude/projects/-home-lukas-work-t1-repo/s\.jsonl$' > /dev/null \
                || fail "the snapshot of job 1 lost its session directory"
              echo "PASS: the free chain leaves nothing of job 1 outside work/ (~/.claude/CLAUDE.md, a project memory, a fish conf.d snippet, ~/.gitconfig.local, ~/.cache/prek, a directory x.jsonl/ and a symlink l.jsonl in a project), keeps ~/.cache/nix, the regular transcripts and the hook log, and job 1's snapshot still holds its session"

              fresh
              rm -rf $src/work/t1
              mkdir -p $src/.config/fish/conf.d $src/.claude/projects/-home-lukas/x.jsonl $TMPDIR/store
              echo s > $src/.claude/projects/-home-lukas/s.jsonl
              echo system > $TMPDIR/store/config.fish
              ln -s $TMPDIR/store/config.fish $src/.config/fish/config.fish
              for f in .claude/CLAUDE.md .config/fish/conf.d/x.fish .gitconfig.local .claude/projects/-home-lukas/x.jsonl/CLAUDE.md; do echo steer > $src/$f; done
              before=$(cd $state && find . -path ./dev1/home -prune -o -type f -exec sha256sum {} + | sort)
              snapshot r-20 && fail "a snapshot started with no task dir: the picker's short chain rests on this refusal"
              free
              for f in .claude/CLAUDE.md .config/fish/conf.d/x.fish .gitconfig.local .claude/projects/-home-lukas/x.jsonl; do
                [ ! -e $src/$f ] || fail "a job that ended with an empty work/ left ~/$f for the next job"
              done
              [ -f $src/.claude/projects/-home-lukas/s.jsonl ] || fail "the free chain of an empty work/ removed the transcript"
              [ -d $src/work ] && [ -z "$(ls -A $src/work)" ] || fail "the free chain of an empty work/ left $(ls -A $src/work) or removed work/"
              [ -d $src/.cache/nix ] || fail "the free chain of an empty work/ removed the nix cache's mount point"
              [ ! -e $src/.config/fish/config.fish ] && [ ! -L $src/.config/fish/config.fish ] || fail "the free chain kept a Home Manager style link"
              [ "$(cat $TMPDIR/store/config.fish)" = system ] || fail "the free chain changed the target of a Home Manager style link"
              [ "$(cd $state && find . -path ./dev1/home -prune -o -type f -exec sha256sum {} + | sort)" = "$before" ] \
                || fail "the free chain of an empty work/ changed the state outside the slot's home"
              listing=$(cd $state && find . | sort)
              free
              [ "$(cd $state && find . | sort)" = "$listing" ] || fail "a second free changed the slot again"
              echo "PASS: a job that ended with an empty work/ (the triage shape): the snapshot refuses with no task dir, the free chain removes ~/.claude/CLAUDE.md, a fish conf.d snippet, ~/.gitconfig.local, a directory x.jsonl/ and a Home Manager style link but not its target, keeps the transcript, work/ and ~/.cache/nix, changes nothing outside the home, and a second free changes nothing"
              echo "worker-reassign: worker-snapshot-tar-dev1@'s ExecStart and ExecStopPost, worker-snapshot-dev1@'s AssertPathExists, freeze and thaw, and worker-reset-checker@dev1's ExecStart between worker-reset@dev1's freeze and thaw, and container-idle-restart-dev1's ExecStartPre on an empty work dir, as evaluated, joined on one fixture" > $out
            '';
      };
    };
}
