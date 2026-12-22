{
  lib,
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  pname = "worker-task-pane";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./worker_task_pane.py;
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
    ruff check --no-cache --line-length 120 worker_task_pane.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B worker_task_pane.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} worker_task_pane.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 worker_task_pane.py $out/bin/worker-task-pane
    runHook postInstall
  '';
  meta = {
    description = "Show each worker slot's task (issue, branch, session, HANDOFF head) on its Herdr pane";
    mainProgram = "worker-task-pane";
  };
}
