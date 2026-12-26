{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "guest-probe";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./guest_probe.py;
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
    ruff check --no-cache --line-length 140 --select E,F,W,I,UP,B guest_probe.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} guest_probe.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 guest_probe.py $out/bin/guest-probe
    substituteInPlace $out/bin/guest-probe --replace-fail @allow@ ${../../scripts/guest-probe.allow}
    patchShebangs $out/bin/guest-probe
    runHook postInstall
  '';
  meta = {
    description = "Probe what a worker guest's user can reach, against the allow file of known failures";
    mainProgram = "guest-probe";
  };
}
