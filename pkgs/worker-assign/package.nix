{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "worker-assign";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./worker_assign.py;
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
    ruff check --no-cache --line-length 120 worker_assign.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B worker_assign.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} worker_assign.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 worker_assign.py $out/bin/worker-assign
    runHook postInstall
  '';
  meta = {
    description = "Write a task.json into a worker slot, one live task per slot";
    mainProgram = "worker-assign";
  };
}
