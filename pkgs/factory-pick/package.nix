{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "factory-pick";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./factory_pick.py;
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
    ruff check --no-cache --line-length 120 factory_pick.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B factory_pick.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} factory_pick.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 factory_pick.py $out/bin/factory-pick
    runHook postInstall
  '';
  meta = {
    description = "One pass of the label-driven picker: reap finished worker slots and claim the next GitHub item for each free one";
    mainProgram = "factory-pick";
  };
}
