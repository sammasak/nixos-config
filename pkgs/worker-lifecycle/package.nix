{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "worker-lifecycle";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./worker_lifecycle.py;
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
    ruff check --no-cache --line-length 120 worker_lifecycle.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B worker_lifecycle.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} worker_lifecycle.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 worker_lifecycle.py $out/bin/worker-lifecycle
    runHook postInstall
  '';
  meta = {
    description = "The worker lifecycle policy on the deployer: Herdr pane, freezer, PR, power window and deploy in, one action out";
    mainProgram = "worker-lifecycle";
  };
}
