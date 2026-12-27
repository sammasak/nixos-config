{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "factory-pick";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ./factory_pick.py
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
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B factory-pick/factory_pick.py factory-machine/factory_machine.py
    MYPYPATH=factory-machine MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} factory-pick/factory_pick.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 factory-pick/factory_pick.py $out/libexec/factory-pick/factory_pick.py
    install -Dm644 factory-machine/factory_machine.py $out/libexec/factory-pick/factory_machine.py
    install -Dm644 factory-machine/table.json $out/libexec/factory-pick/table.json
    mkdir -p $out/bin
    ln -s $out/libexec/factory-pick/factory_pick.py $out/bin/factory-pick
    runHook postInstall
  '';
  meta = {
    description = "One stateless pass of the label-driven picker: reap finished worker slots and launch the next GitHub job in each free one";
    mainProgram = "factory-pick";
  };
}
