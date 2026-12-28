{
  acerPkgs,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  keys = import "${acerPkgs.path}/nixos/tests/ssh-keys.nix" acerPkgs;
  machine = "lenovo-21CB001PMX";
  addresses = {
    acer-swift = "192.168.10.110";
    ${machine} = "192.168.10.154";
    black-pi = "192.168.10.137";
  };
  idp = "auth.sammasak.dev";
  people = {
    owner = {
      sub = "0b1c5a8e-6f0d-4d47-9a51-1f7a2c3d4e5f";
      email = "owner@sammasak.dev";
      name = "Owner";
      preferred_username = "owner";
      groups = [ "assistant-owners" ];
    };
    stranger = {
      sub = "c4f8a2b6-3d5e-4f70-9182-a3b4c5d6e7f8";
      email = "stranger@example.test";
      name = "Stranger";
      preferred_username = "stranger";
      groups = [ ];
    };
  };
  tls =
    acerPkgs.runCommand "assistant-machines-vm-idp-tls"
      {
        nativeBuildInputs = [ acerPkgs.openssl ];
      }
      "mkdir $out && openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=${idp} -addext subjectAltName=DNS:${idp} -keyout $out/key.pem -out $out/cert.pem";
  issuer = acerPkgs.writers.writePython3 "assistant-vm-idp" {
    libraries = [ acerPkgs.python3Packages.joserfc ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-idp.py);
  signin = acerPkgs.writers.writePython3Bin "assistant-vm-signin" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-signin.py);
  node = name: extra: {
    imports = [
      ../modules/core/fleet.nix
      extra
    ];
    networking = {
      hostName = name;
      interfaces.eth1.ipv4.addresses = lib.mkForce [
        {
          address = addresses.${name};
          prefixLength = 24;
        }
      ];
    };
    environment.etc."ssh/ssh_host_ed25519_key" = {
      source = keys.snakeOilEd25519PrivateKey;
      mode = "0400";
    };
    services.openssh = {
      enable = true;
      hostKeys = [
        {
          path = "/etc/ssh/ssh_host_ed25519_key";
          type = "ed25519";
        }
      ];
    };
    programs.ssh.knownHosts = lib.mapAttrs (_: a: {
      hostNames = [ a ];
      publicKey = keys.snakeOilEd25519PublicKey;
    }) addresses;
  };
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-machines-vm";
  globalTimeout = 1800;

  nodes = {
    acer = node "acer-swift" {
      imports = [
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-machines.nix
      ];
      virtualisation = {
        memorySize = 3072;
        cores = 2;
        diskSize = 4096;
      };
      services.prometheus.exporters.node = {
        enable = true;
        extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
      };
      systemd = {
        tmpfiles.rules = [
          "d /run/node-exporter-textfile 0755 root root -"
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
          "d /var/lib/assistant-machines 0711 root root -"
          "C /var/lib/assistant-machines/id_ed25519 - - - - ${keys.snakeOilEd25519PrivateKey}"
          "z /var/lib/assistant-machines/id_ed25519 0600 root root -"
        ];
        services.assistant = {
          after = [ "assistant-vm-idp.service" ];
          requires = [ "assistant-vm-idp.service" ];
          environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
        };
        services.assistant-vm-idp = {
          wantedBy = [ "multi-user.target" ];
          serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
        };
      };
      homelab.assistant = {
        enable = true;
        secretsFile = "/run/assistant-vm.env";
        machines.hosts = [ machine ];
      };
      homelab.openTerminal.callerKey = keys.snakeOilEd25519PublicKey;
      users.users.owner.isNormalUser = true;
      environment.systemPackages = [
        acerPkgs.sqlite
        acerPkgs.nftables
        signin
      ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };
    lenovo = node machine {
      imports = [
        ../modules/homelab/open-terminal.nix
        seed
      ];
      virtualisation.memorySize = 1536;
      homelab.openTerminal = {
        enable = true;
        callerKey = keys.snakeOilEd25519PublicKey;
      };
      systemd.tmpfiles.rules = [
        "d /run/secrets.d/1 0755 root root -"
        "f /run/secrets.d/1/probe 0444 root root - secret-sentinel"
        "L+ /run/secrets - - - - /run/secrets.d/1"
        "d /var/lib/othersvc 0755 root root -"
        "f /var/lib/othersvc/state 0644 root root - state-sentinel"
        "d /home/lukas/.ssh 0755 root root -"
        "f /home/lukas/.ssh/id_ed25519 0644 root root - home-sentinel"
        "f /var/cache/probe 0644 root root - cache-sentinel"
      ];
    };
    intruder = node "black-pi" { };
  };

  testScript =
    { nodes, ... }:
    ''
      import json
      import re
      import shlex

      MACHINE = "${machine}"
      LENOVO = "${addresses.${machine}}"
      MSI = "${nodes.acer.sam.fleet.hosts.msi-ms7758.address}"
      FORWARD = ${toString nodes.acer.homelab.assistant.machines.ports.${machine}}
      BASE = "http://127.0.0.1:${toString nodes.acer.homelab.assistant.port}"
      ORIGIN = "https://chat.sammasak.dev"
      DB = "/var/lib/assistant/data/webui.db"
      SSH = ("timeout 20 ssh -F none -i /etc/ssh/ssh_host_ed25519_key -o BatchMode=yes -o IdentitiesOnly=yes "
             "-o StrictHostKeyChecking=yes -o UserKnownHostsFile=/dev/null -o GlobalKnownHostsFile=/etc/ssh/ssh_known_hosts")
      SENTINELS = ("secret-sentinel", "state-sentinel", "home-sentinel", "cache-sentinel", "OPENSSH PRIVATE KEY")
      WRITABLE = re.compile(r"/(var/lib/open-terminal|tmp|var/tmp|run/open-terminal|dev/shm|dev/(null|zero|full|random|urandom|tty|ptmx)|dev/pts(/.*)?)(/.*)?")


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = acer.succeed(f"curl -s -m 120 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}'{BASE}{path}'")
          text, _, status = out.rpartition("\n")
          return int(status), text


      def run(token, command):
          status, text = api("POST", f"/api/v1/machines/{MACHINE}/execute?wait=60", token, {"command": command})
          assert status == 200, f"assistant-machines-vm: the admin's command did not run: {status} {text}"
          body = json.loads(text)
          output = "".join(str(e.get("data", "")) for e in body.get("output", [])).replace("\r\n", "\n")
          return body.get("exit_code"), output


      start_all()
      lenovo.wait_for_unit("open-terminal.service")
      for m in (acer, lenovo, intruder):
          m.wait_for_unit("sshd.service")
      acer.wait_for_unit("assistant-port-firewall.service")
      acer.succeed(
          "nft add table inet probe",
          "nft add chain inet probe out '{ type filter hook output priority 0; }'",
          f"nft add rule inet probe out ip daddr {MSI} counter",
      )
      acer.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
      owner = json.loads(acer.succeed(f"assistant-vm-signin owner {nodes.acer.homelab.assistant.port}"))["token"]
      stranger = json.loads(acer.succeed(f"assistant-vm-signin stranger {nodes.acer.homelab.assistant.port}"))["token"]
      acer.succeed(f"runuser -u assistant -- sqlite3 {DB} \"UPDATE user SET role='user' WHERE email='stranger@example.test'\"")

      with subtest("the admin lists the machine and runs id as the dedicated user with no extra group"):
          status, text = api("GET", "/api/v1/machines/", owner)
          assert status == 200 and [m["id"] for m in json.loads(text)] == [MACHINE], (status, text)
          status, text = api("GET", "/api/v1/configs/machines", owner)
          connections = json.loads(text)["MACHINE_CONNECTIONS"]
          assert status == 200 and [c["config"] for c in connections] == [{}], f"assistant-machines-vm: a connection has grants or a tunnel: {text}"
          code, out = run(owner, "id")
          match = re.fullmatch(r"uid=(\d+)\(open-terminal\) gid=(\d+)\(open-terminal\) groups=\2\(open-terminal\)\n?", out)
          assert code == 0 and match, f"assistant-machines-vm: id is not the dedicated user alone: {code} {out!r}"
          status, text = api("POST", f"/api/v1/machines/{MACHINE}/api/terminals", owner, {})
          assert status == 200 and json.loads(text).get("id"), f"assistant-machines-vm: no terminal session opened: {status} {text}"
          print(f"PASS: the admin ran id through Open WebUI: {out.strip()}; a terminal session opened")

      with subtest("the shell reads no secret, no other service's state, no home and no host key; no sudo, no network, no nix daemon"):
          for path in ("/run/secrets/probe", "/run/secrets.d/1/probe", "/var/lib/othersvc/state", "/home/lukas/.ssh/id_ed25519",
                       "/etc/ssh/ssh_host_ed25519_key", "/var/cache/probe"):
              code, out = run(owner, f"cat {path}")
              assert code != 0 and not any(s in out for s in SENTINELS), f"assistant-machines-vm: the shell read a secret or another service's state: {path} {out!r}"
          code, out = run(owner, "ls -A /var/lib")
          assert code == 0 and out.split() == ["open-terminal"], f"assistant-machines-vm: the shell read a secret or another service's state: /var/lib lists {out!r}"
          code, out = run(owner, "/run/wrappers/bin/sudo -n true")
          assert code != 0, f"assistant-machines-vm: sudo ran: {out!r}"
          code, out = run(owner, f"exec 3<>/dev/tcp/{LENOVO}/22")
          assert code != 0, f"assistant-machines-vm: the shell opened a TCP connection: {out!r}"
          code, out = run(owner, "test -S /nix/var/nix/daemon-socket/socket")
          assert code != 0, "assistant-machines-vm: the shell reaches the nix daemon"
          sudo = lenovo.succeed("sudo -l -U open-terminal 2>&1 || true")
          assert "not allowed" in sudo, f"assistant-machines-vm: open-terminal has sudo: {sudo}"
          code, out = run(owner, "find / \\( -path /proc -o -path /sys \\) -prune -o -writable ! -type s ! -type l -print 2>/dev/null; true")
          writable = sorted(set(out.split()))
          extra = [p for p in writable if not WRITABLE.fullmatch(p)]
          assert extra == [], f"assistant-machines-vm: the shell writes outside its state, runtime and private tmp: {extra}"
          print(f"PASS: six seeded world-readable files unread, sudo refused, no TCP, no nix daemon; writable: {writable}")

      with subtest("a non-admin account has no machine"):
          status, text = api("GET", "/api/v1/machines/", stranger)
          assert status == 200 and json.loads(text) == [], f"assistant-machines-vm: a non-admin lists a machine: {status} {text}"
          status, text = api("POST", f"/api/v1/machines/{MACHINE}/execute?wait=10", stranger, {"command": "id"})
          assert status in (403, 404) and "open-terminal" not in text, f"assistant-machines-vm: a non-admin ran a command: {status} {text}"
          assert api("GET", "/api/v1/configs/machines", stranger)[0] == 401
          print("PASS: a role=user account lists no machine and its command is refused")

      with subtest("only the assistant's key from acer reaches the shell; no TCP listener on the machine"):
          status, out = intruder.execute(f"printf 'GET /openapi.json HTTP/1.0\\r\\n\\r\\n' | {SSH} open-terminal@{LENOVO} 2>&1")
          assert status == 255 and "Permission denied" in out and "openapi" not in out, f"assistant-machines-vm: a host outside the from list reached the shell: {status} {out}"
          status, out = acer.execute(f"{SSH} -tt open-terminal@{LENOVO} 2>&1 </dev/null")
          assert "PTY allocation request failed" in out or status != 0, out
          status, out = acer.execute(f"{SSH} -W 127.0.0.1:22 open-terminal@{LENOVO} 2>&1 </dev/null")
          assert status != 0 and "SSH-2.0" not in out, f"assistant-machines-vm: a port was forwarded: {out}"
          listeners = lenovo.succeed("ss -Htlnp").strip().splitlines()
          assert listeners and all('"sshd' in line for line in listeners), f"assistant-machines-vm: the machine listens beyond sshd: {listeners}"
          status, out = acer.execute(f"runuser -u owner -- curl -sS -m 10 http://127.0.0.1:{FORWARD}/openapi.json 2>&1")
          assert status == 7, f"assistant-machines-vm: a non-assistant user on acer reached the forward: {status} {out}"
          print("PASS: black-pi's address is refused, no pty or -W, only sshd listens, acer's owner user gets a reset")

      with subtest("the key is generated on the host, root-only, never in the store"):
          acer.succeed("mv /var/lib/assistant-machines/id_ed25519 /root/snakeoil && rm -f /var/lib/assistant-machines/id_ed25519.pub")
          acer.succeed("systemctl start assistant-machines-key.service")
          got = acer.succeed("stat -c '%a %U' /var/lib/assistant-machines /var/lib/assistant-machines/id_ed25519 /var/lib/assistant-machines/id_ed25519.pub").split("\n")
          assert got[:3] == ["711 root", "600 root", "644 root"], f"assistant-machines-vm: the key's modes: {got}"
          acer.succeed("mv /root/snakeoil /var/lib/assistant-machines/id_ed25519")
          print("PASS: assistant-machines-key wrote a fresh 0600 key in a 0711 directory")

      with subtest("memory, and a sleeping host is never contacted"):
          print("assistant-machines-vm: MemoryPeak system-openterminal.slice " + lenovo.succeed("systemctl show -p MemoryPeak --value system-openterminal.slice").strip()
                + ", system-assistantmachines.slice " + acer.succeed("systemctl show -p MemoryPeak --value system-assistantmachines.slice").strip())
          counter = acer.succeed("nft list chain inet probe out")
          assert "packets 0 " in counter, f"assistant-machines-vm: a packet went to msi: {counter}"
          print("PASS: no packet went to msi-ms7758")
    '';
}
