"""A Git host, a package repository and a model in one process, for tests of the image task-agent.

It answers 401 to a request without an Authorization header, as a server with a login does, and prints one JSON line for
each request. So a test sees whether a client sends the header on its first request.
"""
import json
import os
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PACKAGES = Path("/srv/packages")
# The archives of a stack, which tests/images/task-agent-stack.sh makes.
DEPS = Path("/srv/stack/deps")
# What the model does in answer to each message. The first two need an approval in the default config of OpenCode.
STEPS = [
    "cat /etc/hostname && cd /tmp && pwd",
    "cat .env.example",
    "echo '# a change of the agent' >>shop/__init__.py && git commit --quiet -am 'feat: a change'",
]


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


def simple_index(path):
    name = path.removesuffix("/").rpartition("/")[2]
    files = [f.name for f in PACKAGES.iterdir() if f.name.split("-")[0].lower().replace("_", "-") == name]
    links = "".join(f'<a href="../../packages/{f}">{f}</a>' for f in files)
    return (200 if files else 404), {"Content-Type": "text/html"}, links.encode()


def completion(body):
    request = json.loads(body)
    tools = [tool["function"]["name"] for tool in request.get("tools", [])] or None
    print(json.dumps({"model_request": {**request, "messages": None, "tools": tools}}))
    done = 0
    for message in request["messages"]:
        done = 0 if message["role"] == "user" else done + (message["role"] == "assistant")
    if request.get("tools") and done < len(STEPS):
        call = {"name": "shell", "arguments": json.dumps({"command": STEPS[done], "description": "a step"})}
        delta, reason = {"tool_calls": [{"index": 0, "id": f"call_{done}", "type": "function", "function": call}]}, "tool_calls"
    else:
        delta, reason = {"content": "The mock model ends the turn."}, "stop"
    chunk = {"id": "1", "object": "chat.completion.chunk", "created": 1, "model": request["model"]}
    chunks = [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}]},
              {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}]
    text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return 200, {"Content-Type": "text/event-stream"}, text.encode()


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

    def answer(self, body):
        if self.path == "/healthz":
            return 200, {}, b""
        authorization = self.headers.get("Authorization")
        print(json.dumps({"method": self.command, "path": self.path, "authorization": authorization,
                          "agent": self.headers.get("User-Agent", "")}))
        if not authorization:
            return 401, {"WWW-Authenticate": 'Basic realm="test"'}, b""
        if ".git/" in self.path:
            return git_backend(self, body)
        if self.path == "/v1/chat/completions":
            return completion(body)
        if self.path.startswith("/repository/shop-pypi/simple/"):
            return simple_index(self.path)
        if self.path.startswith("/repository/shop-pypi/packages/"):
            return 200, {}, (PACKAGES / Path(self.path).name).read_bytes()
        if self.path.startswith("/repository/shop-deps/") and (archive := DEPS / self.path.split("/", 3)[3]).is_file():
            return 200, {}, archive.read_bytes()
        return 404, {}, b""

    def never_end(self, chunk):
        """Sends a chunk each second. An empty one sends nothing, so the transfer stands still."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-git-upload-pack-advertisement")
        self.send_header("Content-Length", str(10**9))
        self.end_headers()
        try:
            while True:
                self.wfile.write(chunk)
                self.wfile.flush()
                time.sleep(1)
        except OSError:
            self.close_connection = True

    def handle_request(self):
        if self.path.startswith("/group/stalled.git/"):
            print(json.dumps({"stalled": True}))
            return self.never_end(b"")
        if self.path.startswith("/group/slow.git/"):
            return self.never_end(b"0" * 5000)
        status, headers, content = self.answer(self.body())
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    do_GET = do_HEAD = do_POST = handle_request

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("", 80), Handler).serve_forever()
