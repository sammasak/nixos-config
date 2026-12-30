{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  line = 1536;
  mib =
    name: v:
    let
      m = builtins.match "([0-9]+)([MG])" (toString v);
    in
    if m == null then
      throw "assistant-expendable-budget: ${name} has MemoryMax ${toString v}, not a whole number of M or G"
    else
      lib.toInt (lib.head m) * (if lib.last m == "G" then 1024 else 1);
  slices = lib.filter (lib.hasPrefix "assistant-") (lib.attrNames acer.sam.memory.expendable);
  caps = map (n: {
    inherit n;
    cap = acer.systemd.slices.${lib.removeSuffix ".slice" n}.sliceConfig.MemoryMax or null;
  }) slices;
  sum = l: lib.foldl' (s: c: s + mib c.n c.cap) 0 l;
  report =
    l: "${lib.concatMapStringsSep ", " (c: "${c.n} ${toString c.cap}") l}; sum ${toString (sum l)}M";
  fits = l: sum l <= line;
  over = caps ++ [
    {
      n = "assistant-seed.slice";
      cap = "200M";
    }
  ];
  unparsed = builtins.tryEval (sum [
    {
      n = "assistant-seed.slice";
      cap = "200MB";
    }
  ]);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-expendable-budget =
          assert lib.assertMsg (fits caps)
            "assistant-expendable-budget: acer's expendable assistant backends cap more than ${toString line}M: ${report caps}";
          pkgs.writeText "assistant-expendable-budget" (report caps);
        assistant-expendable-budget-seed =
          assert lib.assertMsg (!fits over && !unparsed.success)
            "assistant-expendable-budget-seed: a further 200M expendable slice (${report over}) or an unparseable MemoryMax passes";
          pkgs.writeText "assistant-expendable-budget-seed" "ok";
      };
    };
}
