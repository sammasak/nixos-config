{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "worker-reset";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./worker_reset.py;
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
    ruff check --no-cache --line-length 120 worker_reset.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B worker_reset.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} worker_reset.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 worker_reset.py $out/bin/worker-reset
    runHook postInstall
  '';
  meta = {
    description = "Discard a worker slot's task dirs only when each is pushed and clean or in its snapshot";
    mainProgram = "worker-reset";
  };
}
