lastModified:
{ pkgs, ... }:
{
  services.prometheus.exporters.node.extraFlags = [
    "--collector.textfile.directory=${pkgs.writeTextDir "nixpkgs-lock.prom" ''
      # HELP homelab_nixpkgs_last_modified_seconds lastModified of flake.lock's nixpkgs that this generation was built from.
      # TYPE homelab_nixpkgs_last_modified_seconds gauge
      homelab_nixpkgs_last_modified_seconds ${toString lastModified}
    ''}"
  ];
}
