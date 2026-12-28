{
  acerPkgs,
  seed ? { },
}:
let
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
    acerPkgs.runCommand "assistant-code-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
      ''
        mkdir $out
        openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=${idp} \
          -addext subjectAltName=DNS:${idp} -keyout $out/key.pem -out $out/cert.pem
      '';
  issuer = acerPkgs.writers.writePython3 "assistant-code-vm-idp" {
    libraries = [ acerPkgs.python3Packages.joserfc ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-idp.py);
  signin = acerPkgs.writers.writePython3Bin "assistant-vm-signin" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-signin.py);
  probe = builtins.toFile "assistant-code-vm-probe.py" ''
    import json
    import socket

    out = {}
    for name, family, address in TARGETS:
        s = socket.socket(getattr(socket, family), socket.SOCK_STREAM)
        s.settimeout(3)
        try:
            s.connect(tuple(address) if family == "AF_INET" else address)
            out[name] = "connected"
        except OSError as e:
            out[name] = type(e).__name__
        finally:
            s.close()
    for path in PATHS:
        try:
            with open(path) as f:
                f.read()
            out[path] = "read"
        except OSError as e:
            out[path] = type(e).__name__
    print(json.dumps(out))
  '';
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-code-vm";
  globalTimeout = 1500;

  nodes.machine =
    { config, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/memory-budget.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-code.nix
        seed
      ];
      virtualisation = {
        memorySize = 3584;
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
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-code-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-code-vm-client-secret\\n"
          "d /run/secrets 0755 root root -"
          "f /run/secrets/assistant-code-probe 0444 root root - probe"
          "f /var/lib/assistant-code-probe 0444 root root - probe"
        ];
        services = {
          assistant = {
            after = [ "assistant-vm-idp.service" ];
            requires = [ "assistant-vm-idp.service" ];
            environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
          };
          assistant-vm-idp = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
          };
          assistant-code-vm-gateway = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${acerPkgs.lib.getExe acerPkgs.python3} -m http.server --bind 0.0.0.0 --directory /var/empty ${toString config.sam.fleet.listeners.gateway-api.port}";
          };
        };
      };
      homelab.assistant = {
        enable = true;
        secretsFile = "/run/assistant-vm.env";
        jupyter.enable = true;
      };
      environment.systemPackages = [ signin ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };

  testScript =
    { nodes, ... }:
    let
      node = nodes.machine;
    in
    ''
      import json
      import shlex
      import urllib.parse

      PORT = ${toString node.homelab.assistant.port}
      GATEWAY = ${toString node.sam.fleet.listeners.gateway-api.port}
      JUPYTER = urllib.parse.urlsplit("${node.systemd.services.assistant.environment.CODE_EXECUTION_JUPYTER_URL}")
      BASE = f"http://127.0.0.1:{PORT}"
      ORIGIN = "https://chat.sammasak.dev"
      PROBE = open("${probe}").read()
      PATHS = ["/var/lib/assistant-code-probe", "/run/secrets/assistant-code-probe", "/run/assistant-code/jupyter.env"]


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def execute(token, code):
          status, text = api("POST", "/api/v1/utils/code/execute", token, {"code": code})
          assert status == 200, f"assistant-code-vm: code execution through Jupyter failed: {status} {text}"
          return json.loads(text)


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("assistant-code-vm-gateway.service")
      machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)

      with subtest("Jupyter starts on the first connection, and that connection is answered"):
          machine.fail("systemctl is-active assistant-jupyter.service")
          machine.succeed(f"curl -sS -m 180 -o /dev/null {JUPYTER.geturl()}/api/status")
          machine.succeed("systemctl is-active assistant-jupyter.service")

      with subtest("the token is a root-only runtime file, and Jupyter refuses a request without it"):
          stat = machine.succeed("stat -c '%U %a' /run/assistant-code /run/assistant-code/jupyter.env").split()
          assert stat == ["root", "700", "root", "600"], f"assistant-code-vm: the token file is not root-only: {stat}"
          token = machine.succeed("cut -d= -f2 /run/assistant-code/jupyter.env").strip()
          assert len(token) == 64, "assistant-code-vm: the token is not 32 random bytes in hex"
          shown = machine.succeed("systemctl show -p Environment assistant.service assistant-jupyter.service")
          assert token not in shown, "assistant-code-vm: the token is in a unit's environment"
          refused = machine.succeed(f"curl -s -o /dev/null -w '%{{http_code}}' {JUPYTER.geturl()}/api/kernels").strip()
          assert refused == "403", f"assistant-code-vm: Jupyter answered without the token: {refused}"

      owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
      stranger = json.loads(machine.succeed(f"assistant-vm-signin stranger {PORT}"))["token"]

      with subtest("declared: code execution and the interpreter on, both on pyodide, the interpreter admin-only"):
          status, text = api("GET", "/api/config", owner)
          config = json.loads(text)
          got = {
              "execution": config["features"]["enable_code_execution"],
              "interpreter": config["features"]["enable_code_interpreter"],
              "code": config["code"],
          }
          want = {"execution": True, "interpreter": True, "code": {"engine": "pyodide", "interpreter_engine": "pyodide"}}
          assert status == 200 and got == want, f"assistant-code-vm: code execution is not as declared: {got}"
          status, text = api("GET", "/api/v1/users/default/permissions", owner)
          assert status == 200 and json.loads(text)["features"]["code_interpreter"] is False, (
              f"assistant-code-vm: a non-admin may use the code interpreter: {status} {text}")
          status, text = api("POST", "/api/v1/utils/code/execute", owner, {"code": "print(1)"})
          assert status == 400, f"assistant-code-vm: the server ran code while the engine is pyodide: {status} {text}"
          status, text = api("POST", "/api/v1/utils/code/execute", stranger, {"code": "print(1)"})
          assert status == 401, f"assistant-code-vm: a pending account reached code execution: {status} {text}"

      with subtest("the admin selects the jupyter engine and runs a snippet"):
          status, text = api("GET", "/api/v1/configs/code_execution", owner)
          form = json.loads(text)
          assert status == 200 and form["CODE_EXECUTION_JUPYTER_URL"] == JUPYTER.geturl(), (status, form.get("CODE_EXECUTION_JUPYTER_URL"))
          status, text = api("POST", "/api/v1/configs/code_execution", owner, {**form, "CODE_EXECUTION_ENGINE": "jupyter"})
          assert status == 200 and json.loads(text)["CODE_EXECUTION_ENGINE"] == "jupyter", (status, text)
          got = execute(owner, "print(6 * 7)")
          assert got["stdout"] == "42", f"assistant-code-vm: the snippet's output is wrong: {got}"
          got = execute(owner, "import numpy as np\nimport pandas as pd\nimport matplotlib.pyplot as plt\n"
                               "df = pd.DataFrame({'x': np.arange(5), 'y': np.arange(5) ** 2})\n"
                               "print(int(df['y'].sum()))\ndf.plot(x='x', y='y')\nplt.show()")
          assert got["stdout"] == "30" and got["result"].startswith("data:image/png;base64,"), (
              f"assistant-code-vm: numpy, pandas or matplotlib failed: {dict(got, result=got['result'][:80])}")

      with subtest("the kernel reaches no service and no path outside its sandbox"):
          outside = machine.succeed("ip -4 -o addr show dev eth1").split()[3].split("/")[0]
          targets = [
              ("assistant", "AF_INET", ["127.0.0.1", PORT]),
              ("gateway", "AF_INET", ["127.0.0.1", GATEWAY]),
              ("jupyter-port", "AF_INET", ["127.0.0.1", JUPYTER.port]),
              ("lan", "AF_INET", [outside, GATEWAY]),
              ("internet", "AF_INET", ["1.1.1.1", 443]),
              ("nix-daemon", "AF_UNIX", "/nix/var/nix/daemon-socket/socket"),
          ]
          machine.succeed(f"curl -sS -o /dev/null http://{outside}:{GATEWAY}/")
          code = f"TARGETS = {json.dumps(targets)}\nPATHS = {json.dumps(PATHS)}\n{PROBE}"
          got = json.loads(execute(owner, code)["stdout"])
          print(f"assistant-code-vm: kernel probe {got}")
          assert set(got) == {t[0] for t in targets} | set(PATHS) and not any(v in ("connected", "read") for v in got.values()), (
              f"assistant-code-vm: the kernel reached a service or a path outside its sandbox: {got}")

      with subtest("only the proxy listens on the host, on loopback"):
          listen = machine.succeed("ss -Htln").split()
          assert f"127.0.0.1:{JUPYTER.port}" in listen, listen
          inner = machine.succeed("ss -Htlnp | grep -c jupyter || true").strip()
          assert inner == "0", f"assistant-code-vm: Jupyter listens in the host's network namespace: {listen}"

      with subtest("measured: memory and task peaks of the Jupyter slice, under its cap"):
          cg = "/sys/fs/cgroup" + machine.succeed("systemctl show -P ControlGroup assistant-jupyter.slice").strip()
          memory = int(machine.succeed(f"cat {cg}/memory.peak"))
          tasks = machine.succeed(f"cat {cg}/pids.peak 2>/dev/null || echo unknown").strip()
          cap = int(machine.succeed("systemctl show -P MemoryMax assistant-jupyter.slice"))
          limits = machine.succeed("systemctl show -p CPUQuotaPerSecUSec -p TasksMax -p OOMScoreAdjust assistant-jupyter.service")
          print(f"READING assistant-jupyter.slice MemoryPeak {memory // 2**20} MiB of MemoryMax {cap // 2**20} MiB, pids.peak {tasks}, {limits.split()}")
          assert memory < cap, f"assistant-code-vm: Jupyter reached its memory cap: {memory} of {cap}"

      with subtest("without the proxy Jupyter stops, and the next run starts it again"):
          machine.succeed("systemctl stop assistant-jupyter-proxy.service")
          machine.wait_until_fails("systemctl is-active assistant-jupyter.service", timeout=60)
          got = execute(owner, "print(6 * 7)")
          assert got["stdout"] == "42", f"assistant-code-vm: the run after an idle stop failed: {got}"
    '';
}
