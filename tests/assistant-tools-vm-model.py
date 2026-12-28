import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port, log = int(sys.argv[1]), sys.argv[2]


def record(entry):
    with open(log, "a") as f:
        f.write(json.dumps(entry) + "\n")


def completion(model, content):
    return {
        "id": "stub",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def send(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        record({"method": "GET", "path": self.path})
        if self.path.rstrip("/").endswith("/models"):
            self.send(200, {"object": "list", "data": [{"id": "stub", "object": "model", "owned_by": "stub"}]})
        else:
            self.send(200, b"canary-reached", "text/plain")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        record({"method": "POST", "path": self.path, "body": body})
        messages = body.get("messages") or []
        first = messages[0].get("content") if messages else ""
        if isinstance(first, str) and first.startswith("Available Tools:"):
            names = re.findall(r'"name":\s*"(\w+)"', first)
            content = json.dumps({"tool_calls": [{"name": n, "parameters": {}} for n in names]})
        else:
            content = "stub-done"
        reply = completion(body.get("model", "stub"), content)
        if not body.get("stream"):
            self.send(200, reply)
            return
        delta = {"index": 0, "delta": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        chunk = {**reply, "object": "chat.completion.chunk", "choices": [delta]}
        self.send(200, f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")


ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
