import http.server
import pathlib
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import urllib.error
import urllib.request

import json


token = "synthetic-test-token-123456789"
body = b'{"resourceMetrics":[]}'
received = []
received_lock = threading.Lock()


class Receiver(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        request_body = self.rfile.read(size)
        with received_lock:
            received.append((self.path, dict(self.headers), request_body))
        response = b'{"partialSuccess":{}}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, *_):
        pass


def request_status(url, data=None, headers=None):
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except urllib.error.URLError:
        return None


def main():
    nginx = sys.argv[1]
    relay = json.loads(pathlib.Path(sys.argv[2]).read_text())
    argv = shlex.split(relay["execStart"])
    deployed, prefix = argv[argv.index("-c") + 1], argv[argv.index("-p") + 1].rstrip("/")
    if not deployed.startswith("/nix/store/") or relay["execStartPre"] is not None:
        raise AssertionError(f"the relay's nginx.conf is rendered at start, not a store file ({relay['execStartPre']})")
    credential = dict(entry.split(":", 1) for entry in relay["loadCredential"])
    if set(credential) != {"auth.conf"} or not credential["auth.conf"].startswith("/run/secrets/rendered/"):
        raise AssertionError(f"the relay's one credential is not the sops-rendered auth.conf ({credential})")
    if not re.fullmatch(r'proxy_set_header Authorization "Bearer [^"\s;]+";\n', relay["authTemplate"] or ""):
        raise AssertionError("the auth.conf template is not the one Authorization header around the token")
    if relay["authRestartUnits"] != ["native-otel-relay.service"]:
        raise AssertionError(f"a rotated token does not restart the relay ({relay['authRestartUnits']})")
    if {f"{prefix[len('/run/'):]}/{d}" for d in ("client_body_temp", "proxy_temp")} - set(relay["runtimeDirectory"]):
        raise AssertionError(f"nginx's temp dirs are not RuntimeDirectory entries ({relay['runtimeDirectory']})")
    credentials_dir = "/run/credentials/native-otel-relay.service"
    deployed_text = pathlib.Path(deployed).read_text(encoding="utf-8")
    if f"include {credentials_dir}/auth.conf;" not in deployed_text or "Bearer" in deployed_text:
        raise AssertionError("the store nginx.conf holds a bearer token, or does not include the credential")
    # the upstream comes up only after the relay has started, as on a host booting before the edge or the LAN
    # held bound (not listening, so a connection is refused) until the receiver binds it too: no other process takes it
    reserve = socket.socket()
    reserve.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    reserve.bind(("127.0.0.1", 0))
    upstream_port = reserve.getsockname()[1]
    receiver = receiver_thread = None
    nginx_process = None

    try:
        with tempfile.TemporaryDirectory(prefix="native-otel-relay-test-") as directory:
            root = pathlib.Path(directory)
            credentials = root / "credentials"
            runtime = root / "runtime"
            credentials.mkdir(mode=0o700)
            runtime.mkdir(mode=0o700)
            (credentials / "auth.conf").write_text(f'proxy_set_header Authorization "Bearer {token}";\n', encoding="utf-8")
            for d in ("client_body_temp", "proxy_temp"):
                (runtime / d).mkdir()
            config = root / "nginx.conf"
            config.write_text(deployed_text.replace(prefix, str(runtime)).replace(credentials_dir, str(credentials)),
                              encoding="utf-8")

            # held bound until nginx listens on it too (nginx sets SO_REUSEADDR): no other process takes it first
            relay_reserve = socket.socket()
            relay_reserve.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            relay_reserve.bind(("127.0.0.1", 0))
            relay_port = relay_reserve.getsockname()[1]

            config_text = config.read_text(encoding="utf-8")
            if "proxy_ssl_verify on;" not in config_text:
                raise AssertionError("relay does not verify the upstream certificate")
            if "proxy_ssl_verify_depth 3;" not in config_text:
                raise AssertionError("relay TLS verification depth is not explicit")
            if "proxy_connect_timeout 3s;" not in config_text:
                raise AssertionError("relay waits nginx's default 60 s for an unreachable edge")
            # nixos-config#454: a host name in proxy_pass is resolved when nginx parses the config, so a start without
            # DNS fails (and with `resolver` every request needs DNS); the upstream is the edge host's address
            upstreams = set(re.findall(r"proxy_pass https://(\d+\.\d+\.\d+\.\d+)/v1/(?:metrics|logs);", config_text))
            if len(upstreams) != 1 or len(re.findall(r"proxy_pass ", config_text)) != 2 or re.search(r"^\s*resolver ", config_text, re.M):
                raise AssertionError(f"relay proxy_pass is not one IPv4 address for both paths, or it uses a resolver ({upstreams})")
            config_text = config_text.replace(
                "127.0.0.1:4319", f"127.0.0.1:{relay_port}"
            ).replace(
                f"https://{upstreams.pop()}/",
                f"http://127.0.0.1:{upstream_port}/",
            )
            config_text = "\n".join(
                line
                for line in config_text.splitlines()
                if "proxy_ssl_" not in line and "proxy_set_header Host" not in line
            ) + "\n"
            config.write_text(config_text, encoding="utf-8")

            # the old shape, a literal host nothing resolves (.invalid, RFC 6761), must not even start
            literal = runtime / "literal.conf"
            literal.write_text(config_text.replace("http://127.0.0.1:", "http://otlp.invalid:"), encoding="utf-8")
            old = subprocess.run([nginx, "-t", "-c", str(literal), "-p", f"{runtime}/"], capture_output=True, text=True)
            if old.returncode == 0 or "host not found" not in old.stderr:
                raise AssertionError(f"a literal unresolvable upstream did not fail nginx -t ({old.returncode}: {old.stderr[-200:]})")

            subprocess.run(
                [nginx, "-t", "-c", str(config), "-p", f"{runtime}/"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            nginx_process = subprocess.Popen(
                [nginx, "-c", str(config), "-p", f"{runtime}/"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            endpoint = f"http://127.0.0.1:{relay_port}"
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if request_status(f"{endpoint}/") == 404:
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("local relay did not become ready with its upstream down")
            relay_reserve.close()

            if request_status(f"{endpoint}/v1/metrics", data=body) != 502:
                raise AssertionError("relay did not answer 502 while its upstream is down")
            receiver = http.server.ThreadingHTTPServer(("127.0.0.1", upstream_port), Receiver)
            reserve.close()
            receiver_thread = threading.Thread(target=receiver.serve_forever, daemon=True)
            receiver_thread.start()

            if request_status(f"{endpoint}/v1/metrics") != 405:
                raise AssertionError("relay accepted a non-POST metrics request")
            if request_status(f"{endpoint}/v1/logs") != 405:
                raise AssertionError("relay accepted a non-POST logs request")
            for other in ("/not-metrics", "/v1/traces", "/v1/metrics/x"):
                if request_status(f"{endpoint}{other}", data=body) != 404:
                    raise AssertionError(f"relay accepted {other}")
            if request_status(
                f"{endpoint}/v1/metrics",
                data=body,
                headers={
                    "Authorization": "Bearer caller-supplied",
                    "Content-Type": "application/json",
                    "X-Sentinel": "must-not-forward",
                },
            ) != 200:
                raise AssertionError("relay did not forward the synthetic metrics body")
            if request_status(f"{endpoint}/v1/logs", data=body, headers={"Content-Type": "application/x-protobuf", "X-Otel-Worker": ""}) != 200:
                raise AssertionError("relay did not forward the synthetic logs body")
            if request_status(f"{endpoint}/v1/logs", data=body, headers={"Content-Type": "application/x-protobuf", "X-Otel-Worker": "tel"}) != 200:
                raise AssertionError("relay did not forward an environment's logs body")

            with received_lock:
                forwarded = list(received)
            if [path for path, _, _ in forwarded] != ["/v1/metrics", "/v1/logs", "/v1/logs"]:
                raise AssertionError("relay forwarded requests outside the metrics and logs POSTs")
            workers = [[v for k, v in headers.items() if k.lower() == "x-otel-worker"] for _, headers, _ in forwarded]
            if workers != [[], [], ["tel"]]:
                raise AssertionError(f"relay forwarded X-Otel-Worker other than as sent, or an empty one ({workers})")
            want_types = ["application/json", "application/x-protobuf", "application/x-protobuf"]
            for (path, headers, forwarded_body), want_type in zip(forwarded, want_types):
                if headers.get("Authorization") != f"Bearer {token}":
                    raise AssertionError(f"relay did not replace authorization with its credential on {path}")
                if headers.get("Content-Type") != want_type:
                    raise AssertionError(f"relay did not preserve the OTLP content type on {path}")
                if any(key.lower() == "x-sentinel" for key in headers):
                    raise AssertionError("relay forwarded an unrelated caller header")
                if forwarded_body != body:
                    raise AssertionError(f"relay changed the {path} payload")
            with ThreadPoolExecutor(12) as pool:
                flood = list(pool.map(lambda _: request_status(f"{endpoint}/v1/metrics", data=body, headers={"X-Otel-Worker": "flood"}), range(120)))
            if 429 not in flood or flood.count(200) < 50 or set(flood) - {200, 429}:
                raise AssertionError(f"one environment is not limited to its burst of 50, then 429 ({flood.count(200)} passed)")
            if request_status(f"{endpoint}/v1/metrics", data=body) != 200:
                raise AssertionError("an environment's flood starved the host's own clients")
            if request_status(f"{endpoint}/v1/metrics", data=body, headers={"X-Otel-Worker": "calm"}) != 200:
                raise AssertionError("an environment's flood starved another environment")
            print("native OTLP relay: needs no DNS (the upstream is an address; a host name fails nginx -t), starts with its "
                  "upstream down (502, then forwards once it is up), metrics and logs POST only, header filtering, X-Otel-Worker passed through, "
                  "per-environment rate limit, and fake auth passed")
    finally:
        if nginx_process and nginx_process.poll() is None:
            nginx_process.terminate()
            nginx_process.wait(timeout=5)
        reserve.close()
        if receiver:
            receiver.shutdown()
            receiver.server_close()
            receiver_thread.join(timeout=2)


if __name__ == "__main__":
    main()
