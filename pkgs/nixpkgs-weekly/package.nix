{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "nixpkgs-weekly";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./nixpkgs_weekly.py;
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
    ruff check --no-cache --line-length 120 nixpkgs_weekly.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B nixpkgs_weekly.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} nixpkgs_weekly.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 nixpkgs_weekly.py $out/bin/nixpkgs-weekly
    runHook postInstall
  '';
  meta = {
    description = "Every host toplevel and the flake checks at one nixos-config sha, a manifest and GC roots";
    mainProgram = "nixpkgs-weekly";
  };
}
