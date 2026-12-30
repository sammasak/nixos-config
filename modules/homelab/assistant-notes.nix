sources:
{ lib, pkgs, ... }:
let
  markdown =
    name: src: top:
    builtins.path {
      name = "assistant-notes-${name}";
      path = src;
      filter =
        path: type:
        let
          rel = lib.removePrefix "${toString src}/" (toString path);
        in
        if lib.hasInfix "artex" (lib.toLower rel) then
          false
        else if type == "directory" then
          rel == "docs" || lib.hasPrefix "docs/" rel
        else
          lib.hasSuffix ".md" rel && (lib.hasPrefix "docs/" rel || top rel);
    };
  notes = pkgs.runCommand "assistant-notes" { } (
    ''
      mkdir $out
    ''
    + lib.concatStrings (
      lib.mapAttrsToList (name: s: ''
        cp -r --no-preserve=mode ${markdown name s.src s.top} $out/${name}
      '') sources
    )
  );
in
{
  options.homelab.assistant.notes.directory = lib.mkOption {
    type = lib.types.package;
    default = notes;
    readOnly = true;
    defaultText = lib.literalMD "the Markdown under `docs/` and the top-level files of each source, one directory per source, without any path naming ARTEX";
    description = "The assistant's notes, built from this flake and the owner's pinned inputs at each deploy (docs/adr/0105-assistant-notes-and-calendar.md, slice 1); declared on every host because only fleetModules has the inputs, and read only by modules/homelab/assistant-notes-server.nix on the host serving sam.fleet.listeners.assistant-notes. A test sets it once.";
  };
}
