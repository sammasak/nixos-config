{
  config,
  lib,
  pkgs,
  ...
}:
let
  self = [
    "localhost"
    "127.0.0.1"
    "::1"
  ];
  own = name: names: if config.networking.hostName == name then names ++ self else names;
  addresses =
    name:
    let
      h = config.sam.fleet.hosts.${name};
    in
    lib.optionals (config.sam.fleet.hosts ? ${name}) ([ h.address ] ++ h.extraAddresses);
  nodes = lib.mapAttrsToList (name: h: h.hostDir or name) deployNodes;
  deployNodes =
    (config._module.args.hostsTable or (import ../../flake-modules/hosts.nix)).configurations.nixos;
  dirs = lib.listToAttrs (
    lib.mapAttrsToList (name: h: lib.nameValuePair (h.hostDir or name) (h.dir or null)) deployNodes
  );
  file =
    name:
    (if dirs.${name} != null then dirs.${name} else ../../hosts + "/${name}") + "/ssh_known_hosts";
  pin =
    dir:
    let
      lines = lib.filter (l: l != "" && !lib.hasPrefix "#" l) (
        lib.splitString "\n" (builtins.readFile (file dir))
      );
      line = if builtins.pathExists (file dir) && lib.length lines == 1 then lib.head lines else "";
    in
    builtins.match "([^ ]+) (ssh-ed25519 [A-Za-z0-9+/]+=*)( .*)?" line;
  unpinned = lib.filter (dir: pin dir == null) nodes;
  hosts = {
    # api.github.com/meta; SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU
    github = {
      hostNames = [ "github.com" ];
      publicKey = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl";
    };
  }
  // lib.genAttrs (lib.subtractLists unpinned nodes) (
    dir:
    let
      m = pin dir;
    in
    {
      hostNames = own dir (lib.splitString "," (lib.elemAt m 0) ++ addresses dir);
      publicKey = lib.elemAt m 1;
    }
  );
  pinned = lib.attrNames (removeAttrs config.programs.ssh.knownHosts [ "github" ]);
  facts = {
    inherit (config.networking) hostName;
    ssh = lib.getExe' pkgs.openssh "ssh";
    own = lib.findFirst (d: d == config.networking.hostName) null nodes;
    pins = lib.genAttrs nodes (dir: {
      names = lib.splitString "," (lib.elemAt (pin dir) 0) ++ addresses dir;
      key = lib.elemAt (pin dir) 1;
    });
    knownHosts = builtins.unsafeDiscardStringContext config.environment.etc."ssh/ssh_known_hosts".text;
    sshConfig = builtins.unsafeDiscardStringContext config.environment.etc."ssh/ssh_config".text;
    planted = [ ];
  };
in
{
  assertions = [
    {
      assertion = unpinned == [ ];
      message = "modules/core/ssh-known-hosts.nix: no host key pinned at ${
        lib.concatMapStringsSep ", " (
          d: if dirs.${d} != null then toString (file d) else "hosts/${d}/ssh_known_hosts"
        ) unpinned
      }: each must exist and hold one `<names> ssh-ed25519 <key>` line (docs/ssh-host-keys.md).";
    }
    {
      assertion = unpinned != [ ] || pinned == lib.sort lib.lessThan nodes;
      message = "modules/core/ssh-known-hosts.nix pins ${toString pinned}, not the deploy nodes of flake-modules/hosts.nix (${toString nodes}): another module replaced programs.ssh.knownHosts.";
    }
  ];
  system.checks = lib.optional (unpinned == [ ]) (
    pkgs.runCommand "ssh-pins-check"
      {
        nativeBuildInputs = [ pkgs.python3 ];
        passthru = { inherit facts; };
      }
      ''
        python3 -I ${./test-ssh-pins.py} ${pkgs.writeText "ssh-pins-facts.json" (builtins.toJSON facts)}
        touch $out
      ''
  );
  programs.ssh = {
    knownHosts = hosts;
    systemd-ssh-proxy.enable = false;
    extraConfig = lib.mkMerge [
      (lib.mkOrder 1400 ''
        Host github.com
          ServerAliveInterval 20
          ServerAliveCountMax 60
      '')
      (lib.mkAfter ''
        Host *
          StrictHostKeyChecking yes
          UpdateHostKeys no
      '')
    ];
  };
}
