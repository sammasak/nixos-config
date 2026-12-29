#!/usr/bin/env python3
"""OpenAI's speech API on loopback for Open WebUI, spoken by piper from the voices in one directory."""

import io
import json
import sys
import wave
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import onnxruntime  # type: ignore[import-untyped]
from piper import PiperConfig, PiperVoice

LIMIT = 65536
RUN = 100


def runs(phonemes: list[str]) -> Iterator[list[str]]:
    while len(phonemes) > RUN:
        cut = next((i + 1 for i in range(RUN - 1, 0, -1) if phonemes[i] == " "), RUN)
        yield phonemes[:cut]
        phonemes = phonemes[cut:]
    if phonemes:
        yield phonemes


class Bounded(PiperVoice):
    def phonemize(self, text: str) -> list[list[str]]:
        return [run for sentence in super().phonemize(text) for run in runs(sentence)]


def load(directory: Path) -> dict[str, Bounded]:
    options = onnxruntime.SessionOptions()
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    return {
        model.name.removesuffix(".onnx"): Bounded(
            config=PiperConfig.from_dict(json.loads(Path(f"{model}.json").read_text())),
            session=onnxruntime.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"]),
        )
        for model in sorted(directory.glob("*.onnx"))
    }


def synthesize(voice: Bounded, text: str) -> bytes:
    with io.BytesIO() as out:
        with wave.open(out, "wb") as wav:
            voice.synthesize_wav(text, wav)
        return out.getvalue()


def handler(voices: dict[str, Bounded], default: str) -> type[BaseHTTPRequestHandler]:
    listings = {
        "/v1/audio/voices": {"voices": [{"id": name, "name": name} for name in voices]},
        "/v1/audio/models": {"models": [{"id": "piper"}]},
    }

    class Speech(BaseHTTPRequestHandler):
        def reply(self, kind: str, body: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path not in listings:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.reply("application/json", json.dumps(listings[self.path]).encode())

        def do_POST(self) -> None:
            if self.path != "/v1/audio/speech":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or not 0 < int(length) <= LIMIT:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            try:
                request = json.loads(self.rfile.read(int(length)))
                text = str(request["input"]).strip()
                voice = voices[str(request.get("voice") or default)]
            except (ValueError, KeyError, TypeError, AttributeError):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            if not text:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            self.reply("audio/wav", synthesize(voice, text))

    return Speech


def main() -> None:
    port, directory, default = sys.argv[1:]
    voices = load(Path(directory))
    if default not in voices:
        sys.exit(f"assistant-speech: no voice {default} in {directory}, only {sorted(voices)}")
    HTTPServer(("127.0.0.1", int(port)), handler(voices, default)).serve_forever()


if __name__ == "__main__":
    main()
