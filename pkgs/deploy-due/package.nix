{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "deploy-due";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./deploy_due.py;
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
    ruff check --no-cache --line-length 120 deploy_due.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B deploy_due.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} deploy_due.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 deploy_due.py $out/bin/deploy-due
    runHook postInstall
  '';
  meta = {
    description = "The condition and record of a per-host deploy unit: gate state, last good sha, canary";
    mainProgram = "deploy-due";
  };
}
