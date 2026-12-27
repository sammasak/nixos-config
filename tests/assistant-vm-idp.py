import json
import secrets
import ssl
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from joserfc import jwt
from joserfc.jwk import RSAKey

issuer, port, cert, keyfile, peoplefile = sys.argv[1:6]
people = json.load(open(peoplefile))
key = RSAKey.generate_key(2048, parameters={"kid": "vm", "use": "sig", "alg": "RS256"})
codes = {}
tokens = {}


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body=None, location=None):
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        data = json.dumps(body).encode() if body is not None else b""
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path.endswith("/.well-known/openid-configuration"):
            self.send(200, {
                "issuer": issuer,
                "authorization_endpoint": issuer + "authorize",
                "token_endpoint": issuer + "token",
                "userinfo_endpoint": issuer + "userinfo",
                "jwks_uri": issuer + "jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
            })
        elif url.path.endswith("/authorize"):
            code = secrets.token_urlsafe(16)
            codes[code] = (people[query["as"]], query.get("nonce"))
            back = urllib.parse.urlencode({"code": code, "state": query["state"]})
            self.send(302, location=f"{query['redirect_uri']}?{back}")
        elif url.path.endswith("/jwks"):
            self.send(200, {"keys": [key.as_dict(private=False)]})
        elif url.path.endswith("/userinfo"):
            person = tokens.get(self.headers.get("Authorization", "").removeprefix("Bearer "))
            self.send(200 if person else 401, person or {})
        else:
            self.send(404, {})

    def do_POST(self):
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        person, nonce = codes.pop(form.get("code"), (None, None))
        if not person:
            self.send(400, {"error": "invalid_grant"})
            return
        now = int(time.time())
        claims = {**person, "iss": issuer, "aud": "open-webui", "iat": now, "exp": now + 300, "auth_time": now}
        if nonce:
            claims["nonce"] = nonce
        access = secrets.token_urlsafe(16)
        tokens[access] = person
        self.send(200, {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": 300,
            "scope": "openid email profile",
            "id_token": jwt.encode({"alg": "RS256", "kid": "vm"}, claims, key),
        })


server = ThreadingHTTPServer(("127.0.0.1", int(port)), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, keyfile)
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
