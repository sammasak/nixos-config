{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "factory-outcomes";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./factory_outcomes.py;
  };
  nativeBuildInputs = [
    ruff
    mypy
  ];
  buildInputs = [ python3 ];
  dontConfigure = true;
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ruff check --no-cache --line-length 120 factory_outcomes.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B factory_outcomes.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} factory_outcomes.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 factory_outcomes.py $out/bin/factory-outcomes
    runHook postInstall
  '';
  meta = {
    description = "The dark factory's PR, review, merge, deploy and live outcomes as a node-exporter textfile";
    mainProgram = "factory-outcomes";
  };
}
