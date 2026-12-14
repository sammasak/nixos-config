let
  arms = {
    stable = {
      name = "stable";
      model = "/var/lib/paddock-models/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf";
      modelSource = "/home/lukas/paddock-runs/models/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf";
      sha256 = [
        "d37d19099ff3c2eebc58c0bea9e0919fb4a1a4697d61e6081660762489b5f433"
        "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"
      ];
    };
    experiment = {
      name = "nail-qwen4";
      model = "/var/lib/paddock-models/Nail-Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf";
      modelSource = "/home/lukas/paddock-runs/models/Nail-Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf";
      sha256 = [
        "30c9600ea7a0106595d31426a4dbcc3f5d330c968261f09360d40be384b598e3"
        "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"
      ];
    };
  };
  stem = arm: builtins.head (builtins.match "(.*)\\.gguf" (baseNameOf arm.model));
  served = if arms.experiment == null then arms.stable else arms.experiment;
in
arms
// {
  inherit stem;
  served = served // {
    stem = stem served;
  };
  stems = map stem (
    [ arms.stable ] ++ (if arms.experiment == null then [ ] else [ arms.experiment ])
  );
}
