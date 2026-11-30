{ lib }:
{
  jsonFiles =
    dir:
    let
      isJsonFile = f: _: lib.hasSuffix ".json" f;
      parse =
        f: _:
        builtins.addErrorContext "while parsing ${baseNameOf dir}/${f}" (lib.importJSON (dir + "/${f}"));
    in
    lib.mapAttrs parse (lib.filterAttrs isJsonFile (builtins.readDir dir));
}
