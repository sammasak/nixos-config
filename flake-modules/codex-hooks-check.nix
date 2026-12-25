{
  config,
  lib,
  inputs,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  lenovoFiles =
    hosts.lenovo.config.home-manager.users.${hosts.lenovo.config.sam.profile.username}.home.file;
  codexSkills = lib.unique (
    map (n: lib.head (lib.splitString "/" (lib.removePrefix ".codex/skills/" n))) (
      lib.filter (lib.hasPrefix ".codex/skills/") (lib.attrNames lenovoFiles)
    )
  );
  wantedSkills =
    lib.attrNames (
      lib.filterAttrs (_: type: type == "directory") (builtins.readDir "${inputs.skills}/skills")
    )
    ++ [ "workspace-routing" ];
  missingSkills = lib.subtractLists codexSkills wantedSkills;
  extraSkills = lib.subtractLists wantedSkills codexSkills;
  routingPath = ".codex/skills/workspace-routing";
  routing = lenovoFiles.${routingPath} or null;
  validRoutingSkill =
    routing != null
    && routing.enable
    && routing.target == routingPath
    && !routing.recursive
    && (builtins.readDir routing.source)."SKILL.md" or null == "regular";
  layout =
    c:
    let
      user = c.sam.profile.username;
      files = c.home-manager.users.${user}.home.file;
    in
    {
      home = c.users.users.${user}.home;
      config = files.".codex/config.toml".source;
      userHooks = files.".codex/hooks.json".source or null;
      systemHooks = c.environment.etc."codex/hooks.json".source or null;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        codex-hook-trust = pkgs.runCommand "codex-hook-trust" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          ${lib.optionalString (missingSkills != [ ] || extraSkills != [ ]) ''
            echo "lenovo .codex/skills: ${toString (lib.length codexSkills)} names against ${toString (lib.length wantedSkills)}; missing: ${toString missingSkills}; extra: ${toString extraSkills}" >&2
            exit 1
          ''}
          ${lib.optionalString (!validRoutingSkill) ''
            echo "lenovo ${routingPath}: Codex needs a directory link containing a regular SKILL.md" >&2
            exit 1
          ''}
          cp ${../scripts/gate_probe.py} gate_probe.py
          PYTHONPATH=$PWD python3 ${../scripts/test-codex-hook-trust.py} ${
            pkgs.writeText "codex-hook-trust.json" (
              builtins.toJSON {
                codex = "${hosts.lenovo.pkgs.codex}/bin/codex";
                bwrap = "${pkgs.bubblewrap}/bin/bwrap";
                layouts = {
                  lenovo = layout hosts.lenovo.config;
                  acer-swift-dev1 = layout hosts.acer-swift.config.containers.dev1.config;
                };
              }
            )
          }
          touch $out
        '';
      };
    };
}
