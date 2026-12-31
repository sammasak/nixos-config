import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PLACES = {
    "Synthetic Square": (59.3293, 18.0686),
    "Synthetic Harbour": (59.3326, 18.0649),
    "Synthetic Island": (59.3000, 18.2000),
}
ISLAND = "18.200000,59.300000"


class Provider(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        with open(sys.argv[2], "a") as log:
            log.write(json.dumps({"host": self.headers.get("Host"), "path": url.path, "agent": self.headers.get("User-Agent")}) + "\n")
        if url.path == "/search":
            q = parse_qs(url.query)["q"][0]
            rows = [] if q not in PLACES else [{"name": q, "display_name": f"{q}, Testland", "lat": str(PLACES[q][0]), "lon": str(PLACES[q][1]), "type": "attraction"}]
            return self.reply(200, rows)
        if ISLAND in url.path:
            return self.reply(400, {"code": "NoRoute", "message": "Impossible route"})
        n = url.path.count(";")
        return self.reply(200, {"code": "Ok", "routes": [{"geometry": "_p~iF~ps|U_ulLnnqC", "distance": 3000.0 * n, "duration": 600.0 * n, "legs": [{"distance": 3000.0, "duration": 600.0}] * n}]})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), Provider).serve_forever()
