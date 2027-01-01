{
  python3,
  runCommand,
  ruff,
  mypy,
}:
let
  module = python3.pkgs.toPythonModule (
    runCommand "prom-textfile"
      {
        nativeBuildInputs = [
          python3
          ruff
          mypy
        ];
      }
      ''
        cp ${./prom_textfile.py} prom_textfile.py
        cp ${./test_prom_textfile.py} test_prom_textfile.py
        ruff check --isolated --no-cache --select E,F,W,B,UP --line-length 120 prom_textfile.py test_prom_textfile.py
        mypy --strict --no-incremental --cache-dir=/dev/null prom_textfile.py test_prom_textfile.py
        python3 test_prom_textfile.py
        install -Dm644 prom_textfile.py $out/${python3.sitePackages}/prom_textfile.py
      ''
  );
in
python3.withPackages (_: [ module ])
