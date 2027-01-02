{ lib, pkgs }:
name: env:
assert lib.assertMsg (
  env.scripts != { }
) "pythonCheck ${name}: no scripts, so it would test nothing";
let
  python = env.python or pkgs.python3;
  mypyPath = lib.optionalString (env ? mypyPath) "MYPYPATH=${env.mypyPath} ";
  lines =
    n: args:
    let
      script = ../scripts + "/${n}.py";
    in
    ''
      ruff check --isolated --no-cache --select E4,E7,E9,F,B ${script} ${../scripts + "/test-${n}.py"}
      ${mypyPath}mypy --strict --cache-dir "$TMPDIR/mypy" ${script}
      python3 -I ${../scripts + "/test-${n}.py"} ${script}${lib.concatMapStrings (a: " ${a}") args}
    '';
in
pkgs.runCommand name (
  removeAttrs env [
    "scripts"
    "after"
    "python"
    "mypyPath"
  ]
  // {
    nativeBuildInputs = [
      python
      pkgs.ruff
      pkgs.mypy
    ]
    ++ env.nativeBuildInputs or [ ];
  }
) (lib.concatStrings (lib.mapAttrsToList lines env.scripts) + env.after or "touch \"$out\"\n")
