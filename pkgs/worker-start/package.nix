{
  lib,
  stdenvNoCC,
  python3,
  git,
  makeWrapper,
  ruff,
  mypy,
  workPrompt,
}:
stdenvNoCC.mkDerivation {
  pname = "worker-start";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = ./worker_start.py;
  };
  nativeBuildInputs = [
    makeWrapper
    ruff
    mypy
  ];
  buildInputs = [ python3 ];
  dontConfigure = true;
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ruff check --no-cache --line-length 120 worker_start.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B worker_start.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe python3} worker_start.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 worker_start.py $out/bin/worker-start
    substituteInPlace $out/bin/worker-start --replace-fail @workPrompt@ ${workPrompt}
    wrapProgram $out/bin/worker-start --prefix PATH : ${lib.makeBinPath [ git ]}
    runHook postInstall
  '';
  meta = {
    description = "Put a worker slot session in its pool/<repo>-<N> checkout, trusted for Claude Code";
    mainProgram = "worker-start";
  };
}
