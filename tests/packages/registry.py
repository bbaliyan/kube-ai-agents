"""A cache of the public registries and a store of archives, for run.sh.

The cache gives the addresses of the registries as its own, as a real one does. The store has the rules of a real one: a read
needs no login, an upload needs the token, and nobody can replace a file.
"""

import http.server
import json
import urllib.error
import urllib.request

OWN = "http://packages.demo.svc:8080"
UPSTREAM = {"node": "https://registry.npmjs.org", "dotnet": "https://api.nuget.org", "java": "https://repo.maven.apache.org/maven2"}
stored = {}


class Requests(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in ({"Content-Length": str(len(body))} | headers).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        _, kind, path = self.path.split("/", 2)
        if self.headers.get("Authorization"):
            return self.answer(400)
        if path == "v3/index.json":
            entry = {"@id": f"{OWN}/dotnet/v3-flatcontainer/", "@type": "PackageBaseAddress/3.0.0"}
            return self.answer(200, json.dumps({"version": "3.0.0", "resources": [entry]}).encode())
        if kind == "store":
            return self.answer(200, stored[path]) if path in stored else self.answer(404)
        request = urllib.request.Request(f"{UPSTREAM[kind]}/{path}", headers={"Accept": self.headers.get("Accept", "*/*")})
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                body, encoding = answer.read(), answer.headers.get("Content-Encoding", "identity")
        except urllib.error.HTTPError as error:
            return self.answer(error.code)
        if not path.endswith((".tgz", ".nupkg", ".jar", ".pom")):
            body = body.replace(UPSTREAM[kind].encode(), f"{OWN}/{kind}".encode())
        self.answer(200, body, **{"Content-Encoding": encoding})

    do_HEAD = do_GET

    def do_PUT(self):
        body, path = self.rfile.read(int(self.headers["Content-Length"])), self.path.removeprefix("/upload/")
        if self.headers.get("Authorization") != "Bearer upload-token":
            return self.answer(401)
        self.answer(201 if stored.setdefault(path, body) is body else 409)

    def log_message(self, *_):
        pass


http.server.ThreadingHTTPServer(("", 8080), Requests).serve_forever()
