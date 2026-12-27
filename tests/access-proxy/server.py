"""The key server, a Git server, a package registry and a model server in one process, for run.sh.

It prints each request that arrives as one JSON line, so the test can compare what the proxy sent.
Port 443 has TLS with the certificate in /data. Port 80 is the model server.
"""
import json
import os
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path("/data")


def git_backend(handler, body):
    path, _, query = handler.path.partition("?")
    env = {
        **os.environ,
        "GIT_PROJECT_ROOT": "/srv/git",
        "GIT_HTTP_EXPORT_ALL": "1",
        "REQUEST_METHOD": handler.command,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_TYPE": handler.headers.get("Content-Type", ""),
        "HTTP_CONTENT_ENCODING": handler.headers.get("Content-Encoding", ""),
        "GIT_PROTOCOL": handler.headers.get("Git-Protocol", ""),
    }
    out = subprocess.run(["git", "http-backend"], input=body, env=env, stdout=subprocess.PIPE, check=True).stdout
    head, _, content = out.partition(b"\r\n\r\n")
    headers = dict(line.split(": ", 1) for line in head.decode().splitlines())
    return int(headers.pop("Status", "200").split()[0]), headers, content


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def body(self):
        if self.headers.get("Transfer-Encoding") != "chunked":
            return self.rfile.read(int(self.headers.get("Content-Length", 0)))
        chunks = b""
        while size := int(self.rfile.readline(), 16):
            chunks += self.rfile.read(size)
            self.rfile.readline()
        self.rfile.readline()
        return chunks

    def answer(self):
        host, body = self.headers["Host"], self.body()
        if host == "idp.test":
            return 200, {"Content-Type": "application/json"}, (DATA / "jwks.json").read_bytes()
        print(json.dumps({"host": host, "method": self.command, "path": self.path, "headers": self.headers.items()}))
        if host == "gitlab.test":
            return git_backend(self, body)
        if self.path == "/moved/file":
            return 302, {"Location": "https://gitlab.test/group/other.git/info/refs"}, b""
        return 200, {"Content-Type": "application/json"}, b"{}"

    def handle_request(self):
        status, headers, content = self.answer()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    do_GET = do_HEAD = do_POST = do_PUT = handle_request

    def log_message(self, *args):
        pass


tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
tls.load_cert_chain(DATA / "tls.pem", DATA / "tls.key")
secure = ThreadingHTTPServer(("", 443), Handler)
secure.socket = tls.wrap_socket(secure.socket, server_side=True)
threading.Thread(target=secure.serve_forever, daemon=True).start()
review = ThreadingHTTPServer(("", 4001), Handler)
threading.Thread(target=review.serve_forever, daemon=True).start()
ThreadingHTTPServer(("", 80), Handler).serve_forever()
