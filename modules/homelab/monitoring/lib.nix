{ lib }:
{
  jsonFiles =
    dir:
    lib.mapAttrs (
      f: _:
      builtins.addErrorContext "while parsing ${baseNameOf dir}/${f}" (lib.importJSON (dir + "/${f}"))
    ) (lib.filterAttrs (f: t: t == "regular" && lib.hasSuffix ".json" f) (builtins.readDir dir));
}
