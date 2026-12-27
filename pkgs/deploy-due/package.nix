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
    root = ../.;
    fileset = lib.fileset.unions [
      ./deploy_due.py
      ../factory-machine/factory_machine.py
      ../factory-machine/table.json
    ];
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
    ruff check --no-cache --line-length 120 deploy-due/deploy_due.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B deploy-due/deploy_due.py
    MYPYPATH=factory-machine MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} deploy-due/deploy_due.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 deploy-due/deploy_due.py $out/libexec/deploy-due/deploy_due.py
    install -Dm644 factory-machine/factory_machine.py $out/libexec/deploy-due/factory_machine.py
    install -Dm644 factory-machine/table.json $out/libexec/deploy-due/table.json
    mkdir -p $out/bin
    ln -s $out/libexec/deploy-due/deploy_due.py $out/bin/deploy-due
    runHook postInstall
  '';
  meta = {
    description = "The condition and record of a per-host deploy unit: gate state, last good sha, canary";
    mainProgram = "deploy-due";
  };
}
