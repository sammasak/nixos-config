import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port, log = int(sys.argv[1]), sys.argv[2]
MARK = sys.argv[3].encode() if len(sys.argv) > 3 else None
REPLY = "assistant-github-vm-reply"


class Gateway(BaseHTTPRequestHandler):
    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "assistant-github-vm"}]})

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        request = json.loads(body)
        tools = [t.get("function", {}).get("name") for t in request.get("tools") or []]
        with open(log, "a") as f:
            f.write(json.dumps({"bytes": len(body), "tools": tools, "marked": MARK is not None and MARK in body}) + "\n")
        self.reply({
            "id": "assistant-github-vm",
            "object": "chat.completion",
            "created": 0,
            "model": "fake",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": REPLY}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", port), Gateway).serve_forever()
