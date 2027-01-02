{
  lib,
  stdenvNoCC,
  callPackage,
  ruff,
  mypy,
}:
let
  python = callPackage ../prom-textfile/package.nix { };
in
stdenvNoCC.mkDerivation {
  pname = "journal-metrics";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./journal_metrics.py;
  };
  nativeBuildInputs = [
    ruff
    mypy
  ];
  buildInputs = [ python ];
  dontConfigure = true;
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ruff check --no-cache --line-length 120 journal_metrics.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B journal_metrics.py
    MYPYPATH=${../prom-textfile} MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python} journal_metrics.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 journal_metrics.py $out/bin/journal-metrics
    runHook postInstall
  '';
  meta = {
    description = "Alloy's journal delivery counters as a node-exporter textfile";
    mainProgram = "journal-metrics";
  };
}
