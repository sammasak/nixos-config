import http.client
import json
import ssl
import sys
import urllib.parse

who, port = sys.argv[1:3]
cafile = "/etc/ssl/certs/ca-certificates.crt"
jar = {}


def call(conn, path):
    headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in jar.items())} if jar else {}
    conn.request("GET", path, headers=headers)
    response = conn.getresponse()
    response.read()
    for line in response.headers.get_all("Set-Cookie") or []:
        name, _, value = line.split(";", 1)[0].partition("=")
        if value.strip('"'):
            jar[name] = value
        else:
            jar.pop(name, None)
    return response.status, response.getheader("Location", "")


def app():
    return http.client.HTTPConnection("127.0.0.1", int(port))


status, location = call(app(), "/oauth/oidc/login")
authorize = urllib.parse.urlsplit(location)
idp = http.client.HTTPSConnection(authorize.hostname, authorize.port or 443,
                                  context=ssl.create_default_context(cafile=cafile))
idp.request("GET", f"{authorize.path}?{authorize.query}&as={who}")
back = urllib.parse.urlsplit(idp.getresponse().getheader("Location"))
status, location = call(app(), f"{back.path}?{back.query}")
print(json.dumps({"status": status, "location": location, "token": jar.get("token")}))
