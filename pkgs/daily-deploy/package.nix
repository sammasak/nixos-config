{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "daily-deploy";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./daily_deploy.py;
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
    ruff check --no-cache --line-length 120 daily_deploy.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B daily_deploy.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} daily_deploy.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 daily_deploy.py $out/bin/daily-deploy
    runHook postInstall
  '';
  meta = {
    description = "Deploys the head the scheduled gate last passed on to the fleet, host by host, and checks each after";
    mainProgram = "daily-deploy";
  };
}
