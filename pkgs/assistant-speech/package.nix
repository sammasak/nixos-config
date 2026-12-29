{
  stdenvNoCC,
  python3,
  piper-tts,
  ruff,
  mypy,
}:
let
  piper = python3.pkgs.toPythonModule (
    (piper-tts.override {
      python3Packages = python3.pkgs;
      withAlignment = false;
      withHTTP = false;
      withJapanese = false;
      withTrain = false;
    }).overridePythonAttrs
      {
        doCheck = false;
        pythonImportsCheck = [ "piper" ];
      }
  );
  python = python3.withPackages (_: [ piper ]);
in
stdenvNoCC.mkDerivation {
  pname = "assistant-speech";
  version = "0.1.0";
  src = ./assistant_speech.py;
  dontUnpack = true;
  nativeBuildInputs = [
    ruff
    mypy
  ];
  buildInputs = [ python ];
  dontConfigure = true;
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    cp $src assistant_speech.py
    ruff check --no-cache --line-length 120 --select E,F,W,I,UP,B assistant_speech.py
    MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${python}/bin/python3 assistant_speech.py
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    install -Dm755 $src $out/bin/assistant-speech
    runHook postInstall
  '';
  meta = {
    description = "OpenAI's /v1/audio/speech on loopback, spoken by piper, for Open WebUI's openai TTS engine";
    mainProgram = "assistant-speech";
  };
}
