{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "factory-outcomes";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ./factory_outcomes.py
      ./pr_tokens.py
      ../factory-machine/factory_machine.py
      ../factory-machine/table.json
      ../factory-pick/factory_pick.py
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
    ruff check --no-cache --line-length 120 factory-outcomes/factory_outcomes.py factory-outcomes/pr_tokens.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B factory-outcomes/factory_outcomes.py factory-outcomes/pr_tokens.py
    MYPYPATH=factory-machine:factory-pick MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} factory-outcomes/factory_outcomes.py factory-outcomes/pr_tokens.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 factory-outcomes/factory_outcomes.py $out/libexec/factory-outcomes/factory_outcomes.py
    install -Dm644 factory-outcomes/pr_tokens.py $out/libexec/factory-outcomes/pr_tokens.py
    install -Dm644 factory-machine/factory_machine.py $out/libexec/factory-outcomes/factory_machine.py
    install -Dm644 factory-machine/table.json $out/libexec/factory-outcomes/table.json
    install -Dm644 factory-pick/factory_pick.py $out/libexec/factory-outcomes/factory_pick.py
    mkdir -p $out/bin
    ln -s $out/libexec/factory-outcomes/factory_outcomes.py $out/bin/factory-outcomes
    runHook postInstall
  '';
  meta = {
    description = "The dark factory's PR, review, merge, deploy and live outcomes as a node-exporter textfile";
    mainProgram = "factory-outcomes";
  };
}
