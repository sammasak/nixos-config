{
  outputs =
    _:
    let
      host = name: {
        config.system.build.toplevel = derivation {
          name = "nixos-system-${name}";
          system = "x86_64-linux";
          builder = "/bin/sh";
          args = [
            "-c"
            "echo ${name} > $out"
          ];
        };
      };
    in
    {
      nixosConfigurations = {
        black-pi = host "black-pi";
        msi-ms7758 = host "msi-ms7758";
      };
    };
}
