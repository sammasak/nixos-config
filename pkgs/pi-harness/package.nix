{
  buildNpmPackage,
  src,
  rev,
}:
buildNpmPackage {
  pname = "pi-harness";
  version = builtins.substring 0 7 rev;
  inherit src;
  patches = [ ./lock-integrity.patch ];
  npmDepsFetcherVersion = 2;
  npmDepsHash = "sha256-eGA+j413Do1P/lA+zEioGbum2Mzr7D3m77TayQoc7sM=";
  npmBuildScript = "bundle";
  installPhase = ''
    runHook preInstall
    install -Dm644 -t $out dist/pi-harness.bundle.mjs dist/ticket.mjs
    runHook postInstall
  '';
}
