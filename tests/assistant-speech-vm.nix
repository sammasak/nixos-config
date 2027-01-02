{
  acerPkgs,
  seed ? { },
}:
let
  port = 8095;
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
    acerPkgs.runCommand "assistant-speech-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
      ''
        mkdir $out
        openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=${idp} \
          -addext subjectAltName=DNS:${idp} -keyout $out/key.pem -out $out/cert.pem
      '';
  issuer = acerPkgs.writers.writePython3 "assistant-vm-idp" {
    libraries = [ acerPkgs.python3Packages.joserfc ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-idp.py);
  signin = acerPkgs.writers.writePython3Bin "assistant-vm-signin" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-signin.py);
in
acerPkgs.testers.runNixOSTest (
  { nodes, ... }:
  {
    name = "assistant-speech-vm";
    globalTimeout = 1200;

    nodes.machine = {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/memory-budget.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-speech.nix
        ../modules/homelab/assistant-settings.nix
        seed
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
        inherit port;
        secretsFile = "/run/assistant-vm.env";
      };
      environment.systemPackages = [
        acerPkgs.ffmpeg-headless
        acerPkgs.sqlite
        signin
      ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };

    testScript = ''
      import json
      import shlex

      BASE = "http://127.0.0.1:${toString port}"
      SPEECH = ${toString nodes.machine.homelab.assistant.speech.port}
      ORIGIN = "https://chat.sammasak.dev"
      VOICES = ["en_US-ljspeech-medium", "sv_SE-nst-medium"]


      def show(unit: str, *props: str) -> dict[str, str]:
          out = machine.succeed(f"systemctl show {unit} " + " ".join(f"-p {p}" for p in props))
          return dict(line.split("=", 1) for line in out.strip().splitlines())


      def signin(who: str) -> str:
          token = json.loads(machine.succeed(f"assistant-vm-signin {who} ${toString port}"))["token"]
          assert isinstance(token, str), f"assistant-speech-vm: {who} did not sign in"
          return token


      def api(method: str, path: str, token: str | None, body: object = None) -> tuple[int, str]:
          auth = f"-H 'Cookie: token={token}' " if token else ""
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(f"curl -s -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' {auth}{data}{BASE}{path}")
          text, _, status = out.rpartition("\n")
          return int(status), text


      def speak(token: str, body: dict[str, str], out: str) -> dict[str, object]:
          got = machine.succeed(
              f"curl -s -o {out} -w '%{{http_code}}|%{{content_type}}|%{{size_download}}' -X POST "
              f"-H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' -H 'Content-Type: application/json' "
              f"-d {shlex.quote(json.dumps(body))} {BASE}/api/v1/audio/speech"
          )
          status, kind, size = got.split("|")
          _, probe = machine.execute(f"ffprobe -v error -show_entries format=format_name,duration -of json {out}")
          fmt = json.loads(probe or "{}").get("format", {})
          return {
              "status": int(status),
              "type": kind,
              "bytes": int(size),
              "format": fmt.get("format_name"),
              "seconds": float(fmt.get("duration", 0)),
          }


      def plausible(got: dict[str, object]) -> bool:
          seconds = got["seconds"]
          size = got["bytes"]
          return (
              got["status"] == 200
              and str(got["type"]).startswith("audio/mpeg")
              and got["format"] == "mp3"
              and isinstance(seconds, float) and 1.0 <= seconds <= 10.0
              and isinstance(size, int) and 4000 <= size <= 1000000
          )


      machine.start()
      machine.wait_for_unit("multi-user.target")

      with subtest("the speech unit is its own sandboxed unit, on loopback only"):
          machine.wait_until_succeeds(f"ss -Htln 'sport = :{SPEECH}' | grep -q .", timeout=300)
          listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{SPEECH}'").strip().splitlines()]
          assert listen == [f"127.0.0.1:{SPEECH}"], f"assistant-speech-vm: the speech unit is not on loopback only: {listen}"
          unit = show("assistant-speech.service", "DynamicUser", "Slice", "IPAddressDeny", "OOMScoreAdjust")
          assert unit["DynamicUser"] == "yes" and unit["Slice"] == "assistant-speech.slice" and unit["IPAddressDeny"], (
              f"assistant-speech-vm: the speech unit is not DynamicUser in its slice with egress denied: {unit}")

      with subtest("the owner hears a sentence in English and in Swedish, with no network"):
          machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          owner = signin("owner")
          english = speak(owner, {"input": "Hello, this is the assistant speaking."}, "/tmp/en.mp3")
          peak = int(show("assistant-speech.service", "MemoryPeak")["MemoryPeak"])
          cap = int(show("assistant-speech.slice", "MemoryMax")["MemoryMax"])
          print(f"assistant-speech-vm: English {english}, MemoryPeak after one sentence {peak // 1048576} MiB of {cap // 1048576} MiB")
          assert plausible(english), f"assistant-speech-vm: speech failed: {english}"
          swedish = speak(owner, {"input": "Hej, det här är assistenten.", "voice": VOICES[1]}, "/tmp/sv.mp3")
          peak = int(show("assistant-speech.service", "MemoryPeak")["MemoryPeak"])
          print(f"assistant-speech-vm: Swedish {swedish}, MemoryPeak {peak // 1048576} MiB")
          assert plausible(swedish), f"assistant-speech-vm: speech failed in Swedish: {swedish}"
          assert peak < cap, f"assistant-speech-vm: the speech unit peaked at its cap: {peak} of {cap}"
          slice_peak = int(show("assistant-speech.slice", "MemoryPeak")["MemoryPeak"])
          assistant_peak = int(show("assistant.service", "MemoryPeak")["MemoryPeak"])
          print(f"READING assistant-speech.slice MemoryPeak {slice_peak // 1048576} MiB of {cap // 1048576} MiB after two sentences")
          print(f"READING assistant.service MemoryPeak {assistant_peak // 1048576} MiB with speech used")

      with subtest("the declared engine and both voices show, and only a signed-in admin is served"):
          status, text = api("GET", "/api/config", owner)
          engine = json.loads(text)["audio"]["tts"]["engine"]
          assert status == 200 and engine == "openai", f"assistant-speech-vm: the engine is not openai: {status} {engine}"
          status, text = api("GET", "/api/v1/audio/voices", owner)
          assert status == 200 and all(v in text for v in VOICES), f"assistant-speech-vm: voices missing: {status} {text}"
          stranger = signin("stranger")
          for token in (stranger, None):
              status, text = api("POST", "/api/v1/audio/speech", token, {"input": "Hello."})
              assert status == 401, f"assistant-speech-vm: a non-admin is served speech: {status} {text}"
          machine.succeed(
              "runuser -u assistant -- sqlite3 /var/lib/assistant/data/webui.db "
              "\"UPDATE user SET role='user' WHERE email='stranger@example.test'\""
          )
          status, text = api("POST", "/api/v1/audio/speech", stranger, {"input": "Hello, member."})
          assert status == 403, f"assistant-speech-vm: a user-role account is served speech: {status} {text}"

      with subtest("an admin save that changes a Nix-managed speech setting is refused and changes nothing"):
          managed = json.loads(machine.succeed("cat ${nodes.machine.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG}"))
          print(f"assistant-speech-vm: managed keys {managed}")
          speech = ["audio.tts.engine", "audio.tts.model", "audio.tts.openai.api_base_url", "audio.tts.split_on", "audio.tts.voice"]
          assert set(speech) <= set(managed), f"assistant-speech-vm: the managed list lacks a speech key: {managed}"
          status, text = api("GET", "/api/v1/audio/config", owner)
          assert status == 200, f"assistant-speech-vm: the owner cannot read the audio configuration: {status}"
          before = json.loads(text)
          form = {"tts": dict(before["tts"], VOICE=VOICES[1]), "stt": before["stt"]}
          status, text = api("POST", "/api/v1/audio/config/update", owner, form)
          print(f"assistant-speech-vm: admin save of tts.VOICE={VOICES[1]}: {status} {text[:300]}")
          assert status == 403 and "audio.tts.voice" in text, f"assistant-speech-vm: an admin changed a Nix-managed speech setting: {status} {text[:300]}"
          status, text = api("GET", "/api/v1/audio/config", owner)
          after = json.loads(text)
          assert status == 200 and after == before and after["tts"]["VOICE"] == VOICES[0], (
              f"assistant-speech-vm: the refused save changed the effective voice: {status} {after['tts'].get('VOICE')}")
          again = speak(owner, {"input": "Hello again, after a refused save."}, "/tmp/again.mp3")
          assert plausible(again), f"assistant-speech-vm: speech failed after a refused save: {again}"

      with subtest("the speech unit refuses a body without a length or over its limit"):
          speech = f"http://127.0.0.1:{SPEECH}/v1/audio/speech"
          got = [
              machine.succeed(f"curl -s -o /dev/null -w '%{{http_code}}' -X POST {header} {speech}").strip()
              for header in ("", "-H 'Content-Length: -1'", "-H 'Content-Length: 70000'")
          ]
          assert got == ["413", "413", "413"], f"assistant-speech-vm: the speech unit reads an unbounded body: {got}"

      with subtest("a minute of speech in one unpunctuated sentence, in each voice, stays under 90 % of the slice's cap"):
          words = ("the small server turns each word of the reply into sound and sends it back to the browser " * 10).strip()
          for voice in VOICES:
              body = shlex.quote(json.dumps({"input": words, "voice": voice}))
              machine.succeed(f"curl -fsS -m 300 -o /tmp/long.wav -H 'Content-Type: application/json' -d {body} {speech}")
              seconds = float(machine.succeed("ffprobe -v error -show_entries format=duration -of csv=p=0 /tmp/long.wav"))
              slice_peak = int(show("assistant-speech.slice", "MemoryPeak")["MemoryPeak"])
              print(f"READING assistant-speech.slice MemoryPeak {slice_peak // 1048576} MiB of {cap // 1048576} MiB after {seconds:.0f} s in {voice}")
              assert seconds >= 45, f"assistant-speech-vm: the long reply is short in {voice}: {seconds} s"
              assert slice_peak < cap * 9 // 10, f"assistant-speech-vm: a long reply took the speech slice to {slice_peak} of {cap}"

      with subtest("the spoken English reads back through speech to text, with ffmpeg on the assistant's path"):
          out = machine.succeed(
              f"curl -s -w '\\n%{{http_code}}' -X POST -H 'Origin: {ORIGIN}' -H 'Cookie: token={owner}' "
              f"-F 'file=@/tmp/en.mp3;type=audio/mpeg' {BASE}/api/v1/audio/transcriptions"
          )
          text, _, status = out.rpartition("\n")
          heard = str(json.loads(text).get("text", "")) if text.startswith("{") else text
          print(f"assistant-speech-vm: speech to text of the English reply: {status} {heard!r}")
          assert status == "200" and "speaking" in heard.lower(), (
              f"assistant-speech-vm: the spoken reply does not read back: {status} {heard}")
    '';
  }
)
