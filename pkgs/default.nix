# Custom packages overlay
final: _: {
  ollama-portforward = final.callPackage ./ollama-portforward/package.nix { };
}
