{
  stdenvNoCC,
  python3,
  ruff,
  mypy,
}:
stdenvNoCC.mkDerivation {
  name = "platform-record";
  src = ./platform_record.py;
  dontUnpack = true;
  nativeBuildInputs = [
    ruff
    mypy
  ];
  buildPhase = ''
    cp $src platform_record.py
    ruff check --no-cache --select E,F,W,B,UP --line-length 120 platform_record.py
    mypy --strict --no-incremental --cache-dir=/dev/null --python-executable ${python3.interpreter} platform_record.py
  '';
  installPhase = ''
    install -Dm755 platform_record.py $out/bin/platform-record
    substituteInPlace $out/bin/platform-record --replace-fail '#!/usr/bin/env python3' '#!${python3.interpreter}'
  '';
  meta.mainProgram = "platform-record";
}
