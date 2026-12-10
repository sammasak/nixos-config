# Takes the skills flake input as its first argument, so it is
# imported applied:  import .../skills.nix inputs.skills
skillsSrc:
{ lib, ... }:
let
  skillEntries = builtins.readDir "${skillsSrc}/skills";
  skillDirs = lib.filterAttrs (_: type: type == "directory") skillEntries;

  agentEntries = builtins.readDir "${skillsSrc}/agents";
  agentFiles = lib.filterAttrs (
    name: type: type == "regular" && lib.hasSuffix ".md" name
  ) agentEntries;

  # An adapter names its contract and jq files relative to a skills checkout, which a worker guest lacks and another
  # host may hold at a different revision; point them at the pinned source the adapter itself comes from.
  pinAdapter =
    name:
    builtins.replaceStrings
      [ "`agents/" "~/claude-code-skills/agents/" ]
      [ "`${skillsSrc}/agents/" "${skillsSrc}/agents/" ]
      (builtins.readFile "${skillsSrc}/agents/${name}");
in
{
  home.file = {
    ".claude/CLAUDE.md".source = "${skillsSrc}/global-context.md";
  }
  // (lib.mapAttrs' (
    name: _:
    lib.nameValuePair ".claude/skills/${name}" {
      source = "${skillsSrc}/skills/${name}";
      recursive = true;
    }
  ) skillDirs)
  // (lib.mapAttrs' (
    name: _:
    lib.nameValuePair ".claude/agents/${name}" {
      text = pinAdapter name;
    }
  ) agentFiles);
}
