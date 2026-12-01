# The Claude settings scripts/test-bulk-reader-hooks.py asserts on, from a flake's hosts: gate-probe.nix reads it with
# the pinned skills input, the test again with an overridden one (`nix eval --apply`).
hosts:
let
  settingsOf = c: { inherit (c.home-manager.users.lukas.programs.claude-code.settings) hooks env; };
  extend = host: modules: (hosts.${host}.extendModules { inherit modules; }).config;
  acer = extend "acer-swift" [
    ({ lib, ... }: {
      services.devEnvironments.instances = lib.mkForce {
        probe = { };
        other = { };
      };
      services.devEnvironments.guestModules = [
        # mkForce: acer's own guest module sets it for every guest
        ({ devEnvironment, ... }: {
          sam.claude.bulkReader.enable = lib.mkForce (devEnvironment.name == "probe");
        })
      ];
    })
  ];
in
{
  off = settingsOf (
    extend "lenovo" [ ({ lib, ... }: { sam.claude.bulkReader.enable = lib.mkForce false; }) ]
  );
  on = settingsOf (
    extend "lenovo" [
      {
        sam.claude.bulkReader = {
          enable = true;
          minTokens = 9000;
          model = "sonnet";
        };
      }
    ]
  );
  noSpill = settingsOf (
    extend "lenovo" [
      {
        sam.claude.bulkReader = {
          enable = true;
          spillOutput = false;
        };
      }
    ]
  );
  guestOn = settingsOf acer.containers.probe.config;
  guestOff = settingsOf acer.containers.other.config;
}
