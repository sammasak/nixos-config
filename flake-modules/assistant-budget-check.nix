{ config, lib, ... }:
let
  budget = import ../lib/assistant-budget.nix lib;
  inherit (budget)
    line
    sum
    report
    fits
    ;
  caps = budget.caps config.flake.nixosConfigurations.acer-swift.config;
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
