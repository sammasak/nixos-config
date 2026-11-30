# scripts/test-sqlite-backup.py: the shared backup's refusal and rotation on fixture databases, never a real one.
_: {
  x86Checks.sqlite-backup =
    { pkgs, ... }:
    pkgs.runCommand "sqlite-backup-test"
      {
        nativeBuildInputs = [
          pkgs.python3
          pkgs.ruff
        ];
      }
      ''
        ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../modules/homelab/sqlite-backup.py} ${../scripts/test-sqlite-backup.py}
        python3 -I ${../scripts/test-sqlite-backup.py} ${../modules/homelab/sqlite-backup.py}
        touch $out
      '';
}
