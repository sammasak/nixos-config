{ pkgs, ... }:
{
  home.packages = [ pkgs.pi-coding-agent ];

  home.file.".pi/agent/extensions/pi-harness.ts".source = "${pkgs.piHarness}/pi-harness.bundle.mjs";
}
