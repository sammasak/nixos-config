{
  pkgs,
  asusUid,
}:
let
  inherit (pkgs) lib;
  deployed = lib.mapAttrs (_: lib.mkForce) (
    removeAttrs asusUid.containers.artex [
      "config"
      "pkgs"
      "nixpkgs"
      "specialArgs"
      "flake"
    ]
  );
  vmOnly = {
    virtualisation = {
      memorySize = 2048;
      cores = 2;
      useNixStoreImage = true;
      writableStore = false;
    };
    boot.kernel.sysctl."net.ipv4.ip_forward" = 1;
    systemd.tmpfiles.rules = [ "f /nix/var/nix/db/db.sqlite 0644 root root" ];
    services.openssh = {
      enable = true;
      openFirewall = false;
    };
  };
  asusAddress = "192.168.10.113";
  guest = "10.234.0.2";
  hostEnd = "10.234.0.1";
  coordinatorUid = asusUid.homelab.artex.edgeUserUids.claude-coordinator;
  ownerUid = asusUid.homelab.artex.ownerUid;
  lan = address: {
    virtualisation.vlans = [ 1 ];
    networking = {
      useDHCP = false;
      interfaces.eth1.ipv4.addresses = lib.mkForce address;
    };
  };
in
pkgs.testers.runNixOSTest {
  name = "artex-uid-vm";
  globalTimeout = 900;

  nodes.asus =
    { lib, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/network.nix
        ../modules/homelab/artex.nix
        (lan [
          {
            address = asusAddress;
            prefixLength = 24;
          }
        ])
        vmOnly
      ];
      options.sam = {
        profile.hostname = lib.mkOption { type = lib.types.str; };
        desktop.enable = lib.mkEnableOption "desktop";
      };
      config = {
        sam.profile.hostname = "asus-b460m";
        networking.networkmanager.enable = lib.mkForce false;
        homelab.artex = {
          enable = true;
          ownerUid = ownerUid;
        };
        containers.artex = deployed;
        environment.systemPackages = with pkgs; [
          curl
          jq
        ];
      };
    };

  testScript = ''
    import json
    from datetime import timedelta

    T = timedelta(seconds=60)
    GUEST = "${guest}"
    CURL = "${lib.getExe pkgs.curl}"
    COORD = "${coordinatorUid}"
    OWNER = "${ownerUid}"
    STATUS = f"http://{GUEST}:8787/api/auth/status"


    def inside(cmd, **kw):
        return asus.execute(
            f"nixos-container run artex -- {cmd}", timeout=T, **kw)


    def via_peer(header=None, value=None):
        h = f"-H '{header}: {value}' " if header is not None else ""
        status, out = asus.execute(
            f"{CURL} --silent --max-time 10 {h}{STATUS}", timeout=T)
        assert status == 0, (header, value, status, out)
        return out


    start_all()
    asus.wait_for_unit("container@artex.service", timeout=300)
    asus.wait_until_succeeds(
        f"{CURL} --fail --max-time 5 http://{GUEST}:8787/api/ready", timeout=300)

    with subtest("the unit is on the uid header with the two uids"):
        _, envs = asus.succeed(
            "nixos-container run artex -- "
            "systemctl show artex -p Environment --value")
        assert "ARTEX_EDGE_USER_HEADER=X-Authentik-Uid" in envs, envs
        assert f"ARTEX_EDGE_USERS={COORD},{OWNER}" in envs, envs
        assert "X-Authentik-Username" not in envs, envs
        print("PASS: the unit takes X-Authentik-Uid and the two pinned uids")

    with subtest("a listed uid from the edge peer signs in, a username does not"):
        signed = {uid: json.loads(via_peer("X-Authentik-Uid", uid))
                  for uid in (COORD, OWNER)}
        for uid, got in signed.items():
            assert got.get("initialized") is True and got.get("token"), (uid, got)
        assert (via_peer("X-Authentik-Uid", "0" * 64)
                == '{"error":"This user may not sign in to ARTEX"}\n')
        assert json.loads(
            via_peer("X-Authentik-Username", "claude-coordinator")) == {
            "initialized": False}
        assert json.loads(via_peer()) == {"initialized": False}
        jwt = signed[OWNER]["token"]
        tasks = asus.succeed(
            f"{CURL} --fail --silent --max-time 10 "
            f"-H 'Authorization: Bearer {jwt}' "
            f"http://{GUEST}:8787/api/tasks", timeout=T)
        assert tasks.lstrip().startswith(("[", "{")), tasks
        print("PASS: the coordinator and owner uids sign in from the peer, an "
              "unlisted uid gets the refusal, a bare username no longer signs in")

    with subtest("a listed uid from a non-peer source gets no session"):
        status, out = inside(
            f"{CURL} --fail --silent --max-time 10 "
            f"-H 'X-Authentik-Uid: {COORD}' {STATUS}")
        assert status == 0 and json.loads(out) == {"initialized": False}, out
        _, artex_log = inside("journalctl -u artex -o cat --no-pager")
        for got in signed.values():
            assert got["token"] not in artex_log, "a token reached the journal"
        assert COORD not in artex_log and OWNER not in artex_log, "a uid in the journal"
        print("PASS: a listed uid from inside the container, off the peer, gets "
              "no session; no uid or token in the journal")
  '';
}
