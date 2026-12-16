{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "flake-check";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./flake_check.py;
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
    ruff check --no-cache --line-length 120 flake_check.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B flake_check.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} flake_check.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 flake_check.py $out/bin/flake-check
    runHook postInstall
  '';
  meta = {
    description = "The scheduled full gate on main as one capped systemd unit per check, host and devenv task";
    mainProgram = "flake-check";
  };
}
