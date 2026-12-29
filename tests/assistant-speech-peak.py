import io
import json
import resource
import shlex
import subprocess
import sys
import time
import urllib.request
import wave

command, cap = shlex.split(sys.argv[1]), int(sys.argv[2])
port, voices = command[1], ["en_US-ljspeech-medium", "sv_SE-nst-medium"]
base = f"http://127.0.0.1:{port}/v1/audio"
words = ("the small server turns each word of the reply into sound and sends it back to the browser " * 10).strip()
server = subprocess.Popen(command)
try:
    for _ in range(240):
        try:
            urllib.request.urlopen(f"{base}/voices", timeout=2)
            break
        except OSError:
            assert server.poll() is None, f"assistant-speech-peak: the server exited {server.returncode}"
            time.sleep(0.5)
    for voice in voices:
        body = json.dumps({"input": words, "voice": voice}).encode()
        request = urllib.request.Request(f"{base}/speech", body, {"Content-Type": "application/json"})
        with wave.open(io.BytesIO(urllib.request.urlopen(request, timeout=600).read())) as wav:
            seconds = wav.getnframes() / wav.getframerate()
        print(f"assistant-speech-peak: {voice} {seconds:.0f} s")
        assert seconds >= 50, f"assistant-speech-peak: the long reply is short in {voice}: {seconds} s"
finally:
    server.terminate()
    server.wait(timeout=30)
peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
print(f"READING assistant-speech maxrss {peak // 1048576} MiB of {cap // 1048576} MiB after a minute in each voice")
assert peak < cap * 9 // 10, f"assistant-speech-peak: a long reply took the server to {peak} of {cap}"
