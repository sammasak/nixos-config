{
  lib,
  rustPlatform,
  sqlite,
  src,
}:
let
  manifest = (lib.importTOML "${src}/crates/gateway/Cargo.toml").package;
in
rustPlatform.buildRustPackage {
  pname = manifest.name;
  inherit (manifest) version;
  inherit src;
  cargoLock.lockFile = "${src}/Cargo.lock";
  buildInputs = [ sqlite ];
  cargoBuildFlags = [
    "-p"
    "llm-gateway"
  ];
  cargoTestFlags = [
    "-p"
    "llm-gateway"
  ];

  meta = {
    inherit (manifest) description;
    homepage = "https://github.com/sammasak/llm-gateway";
    license = with lib.licenses; [
      mit
      asl20
    ];
    mainProgram = "llm-gateway";
    platforms = lib.platforms.linux;
  };
}
