{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "nixpkgs-weekly-lane";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./nixpkgs_weekly_lane.py;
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
    ruff check --no-cache --line-length 120 nixpkgs_weekly_lane.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B nixpkgs_weekly_lane.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} nixpkgs_weekly_lane.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 nixpkgs_weekly_lane.py $out/bin/nixpkgs-weekly-lane
    runHook postInstall
  '';
  meta = {
    description = "The weekly nixpkgs lane on the deployer: lock, build on the builder, pull, and a PR with the table";
    mainProgram = "nixpkgs-weekly-lane";
  };
}
