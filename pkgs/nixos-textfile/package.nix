{
  stdenvNoCC,
  callPackage,
  ruff,
  mypy,
}:
let
  python = callPackage ../prom-textfile/package.nix { };
in
stdenvNoCC.mkDerivation {
  name = "nixos-textfile";
  src = ./nixos_textfile.py;
  dontUnpack = true;
  nativeBuildInputs = [
    ruff
    mypy
  ];
  buildPhase = ''
    cp $src nixos_textfile.py
    ruff check --no-cache --select E,F,W,B,UP --line-length 120 nixos_textfile.py
    MYPYPATH=${../prom-textfile} mypy --strict --no-incremental --cache-dir=/dev/null --python-executable ${python.interpreter} nixos_textfile.py
  '';
  installPhase = ''
    install -Dm755 nixos_textfile.py $out/bin/nixos-textfile
    substituteInPlace $out/bin/nixos-textfile --replace-fail '#!/usr/bin/env python3' '#!${python.interpreter} -I'
  '';
  meta.mainProgram = "nixos-textfile";
}
