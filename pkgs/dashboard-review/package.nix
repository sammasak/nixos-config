{
  lib,
  runCommand,
  makeWrapper,
  python3,
  playwright-driver,
  arguments,
}:
runCommand "dashboard-review"
  {
    nativeBuildInputs = [ makeWrapper ];
    meta.mainProgram = "dashboard-review";
  }
  ''
    makeWrapper ${python3.withPackages (ps: [ ps.playwright ])}/bin/python3 $out/bin/dashboard-review \
      --set PLAYWRIGHT_BROWSERS_PATH ${playwright-driver.browsers} \
      --add-flags ${lib.escapeShellArg arguments}
  ''
