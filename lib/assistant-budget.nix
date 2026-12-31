lib:
let
  mib =
    name: v:
    let
      m = builtins.match "([0-9]+)([MG])" (toString v);
    in
    if m == null then
      throw "assistant-expendable-budget: ${name} has MemoryMax ${toString v}, not a whole number of M or G"
    else
      lib.toInt (lib.head m) * (if lib.last m == "G" then 1024 else 1);
  sum = l: lib.foldl' (s: c: s + mib c.n c.cap) 0 l;
  line = 1536;
in
{
  inherit sum line;
  caps =
    c:
    map (n: {
      inherit n;
      cap = c.systemd.slices.${lib.removeSuffix ".slice" n}.sliceConfig.MemoryMax or null;
    }) (lib.filter (lib.hasPrefix "assistant-") (lib.attrNames c.sam.memory.expendable));
  report =
    l: "${lib.concatMapStringsSep ", " (c: "${c.n} ${toString c.cap}") l}; sum ${toString (sum l)}M";
  fits = l: sum l <= line;
}
