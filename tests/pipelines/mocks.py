"""A GitLab over TLS (API, keys and Git), a gate, and stubs of kubectl and kubectl-ate."""

import base64
import datetime
import json
import os
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from support import GIT_ENV

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TOKEN = "glpat-secret"
AUDIENCE = "task-agents:demo"


def certificate(directory):
    """A CA file for the clients and a file with the key for the server."""
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(KEY.public_key())
        .serial_number(1).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(KEY.public_key()), False)
        .sign(KEY, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    key = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    ca, server = os.path.join(directory, "ca.pem"), os.path.join(directory, "server.pem")
    with open(ca, "wb") as file:
        file.write(pem)
    with open(server, "wb") as file:
        file.write(pem + key)
    return ca, server


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, handler, server_file=None):
        super().__init__(("localhost", 0), handler)
        scheme = "http"
        if server_file:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(server_file)
            self.socket = context.wrap_socket(self.socket, server_side=True)
            scheme = "https"
        self.url = f"{scheme}://localhost:{self.server_port}"
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()

    def handle_error(self, *_):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body=b"", kind="application/json", **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def truncate(self, chunked):
        """An answer that stops early."""
        self.close_connection = True
        self.send_response(200)
        self.send_header(*(("Transfer-Encoding", "chunked") if chunked else ("Content-Length", "100")))
        self.end_headers()
        self.wfile.write(b"64\r\nhalf" if chunked else b"half")

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))


class GitLabMock:
    """The state that the tests set and read. `path` is a bare repository, `project` its Project."""

    def __init__(self, project, server_file):
        self.project = project
        self.members = {"42": {"id": 42, "state": "active", "access_level": 30}}
        self.tickets = {7: {"state": "opened", "title": "Fix it", "description": "Please"}, 1: {"state": "opened", "confidential": True}}
        self.notes, self.removed_notes, self.merge_requests, self.calls = {}, [], [], []
        self.fail = {}
        self.policies = {}  # (project, file, commit) -> bytes
        self.git_redirect, self.git_is_public = None, False
        self.on_call = lambda method, path: None
        self.on_fetch = self.before_push = self.on_push = lambda: None
        self.next_id = 100
        project.git("update-ref", "refs/heads/main", project.base)
        project.git("config", "http.receivepack", "true")
        project.git("config", "uploadpack.allowAnySHA1InWant", "true")
        mock = self

        class Requests(Handler):
            def handle_any(self):
                parts = urlsplit(self.path)
                if parts.path == "/oauth/discovery/keys":
                    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())) | {"kid": "k1", "use": "sig", "alg": "RS256"}
                    return self.answer(200, {"keys": [key]})
                if parts.path.startswith("/group/repo.git/"):
                    if mock.git_redirect:
                        return self.answer(302, Location=mock.git_redirect + self.path)
                    return mock.git(self, parts)
                if self.headers.get("PRIVATE-TOKEN") != TOKEN:
                    return self.answer(401, {})
                path = [unquote(part) for part in parts.path.split("/")[3:]]
                body = json.loads(self.body() or b"null")
                mock.calls.append((self.command, "/".join(path)))
                mock.on_call(self.command, "/".join(path[2:]))
                for (method, prefix), status in mock.fail.items():
                    if self.command == method and "/".join(path[2:]).startswith(prefix):
                        if status == "truncated":
                            return self.truncate(chunked=True)
                        return self.answer(status, {}, Location="https://elsewhere.example.test/")
                status, answer = mock.api(self.command, path, parse_qs(parts.query), body)
                return self.answer(status, answer)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

        self.server = Server(Requests, server_file)
        self.url = self.server.url

    def api(self, method, raw_path, query, body):
        path = raw_path[2:]
        git = self.project.git

        def page(items):
            number, size = int(query["page"][0]), int(query["per_page"][0])
            return 200, items[(number - 1) * size:number * size]

        if raw_path == ["user"]:
            return 200, {"id": 900}
        match [method, *path]:
            case ["GET"]:
                return 200, {"id": 101, "default_branch": "main"}
            case ["GET", "repository", "merge_base"]:
                try:
                    return 200, {"id": git("merge-base", *query["refs[]"])}
                except AssertionError:
                    return 404, {}
            case ["GET", "repository", "files", path] if (raw_path[1], path, query["ref"][0]) in self.policies:
                content = self.policies[raw_path[1], path, query["ref"][0]]
                return 200, {"commit_id": query["ref"][0], "content": base64.b64encode(content).decode()}
            case ["GET", "members", "all", person]:
                return (200, self.members[person]) if person in self.members else (404, {})
            case ["GET", "issues", number]:
                ticket = self.tickets.get(int(number))
                return (200, ticket) if ticket else (404, {})
            case ["GET", "issues", number, "notes"]:
                if int(number) not in self.tickets:
                    return 404, {}
                return page([note for note in self.notes.values() if note["issue"] == int(number)])
            case ["POST", "issues", number, "notes"]:
                if int(number) not in self.tickets:
                    return 404, {}
                self.next_id += 1
                created = datetime.datetime.now(datetime.UTC).isoformat()
                self.notes[self.next_id] = {
                    "id": self.next_id, "issue": int(number), "body": body["body"], "created_at": created, "updated_at": created,
                    "author": {"id": 900}}
                return 201, self.notes[self.next_id]
            case ["DELETE", "issues", _, "notes", note]:
                self.removed_notes.append(self.notes.pop(int(note)))
                return 204, b""
            case ["GET", "repository", "branches", branch]:
                try:
                    commit = git("rev-parse", "--verify", f"refs/heads/{branch}")
                except AssertionError:
                    return 404, {}
                author, committer, *parents = git("show", "-s", "--format=%ae %ce %P", commit).split()
                return 200, {"commit": {
                    "id": commit, "author_email": author, "committer_email": committer, "parent_ids": parents}}
            case ["GET", "repository", "files", path]:
                try:
                    git("cat-file", "-e", f"{query['ref'][0]}:{path}")
                except AssertionError:
                    return 404, {}
                return 200, {}
            case ["GET", "merge_requests"]:
                return page([
                    item for item in self.merge_requests
                    if item["source_branch"] == query["source_branch"][0] and query["state"][0] in ("all", item["state"])
                    and query.get("author_id", [str(item["author"]["id"])]) == [str(item["author"]["id"])]])
            case ["POST", "merge_requests"]:
                if any((item["state"], item["source_branch"], item.get("target_branch")) ==
                       ("opened", body["source_branch"], body["target_branch"]) for item in self.merge_requests):
                    return 409, {}
                self.merge_requests.append(body | {
                    "iid": len(self.merge_requests) + 1, "state": "opened", "draft": body["title"].startswith("Draft: "),
                    "author": {"id": 900}, "source_project_id": 1, "target_project_id": 1})
                return 201, self.merge_requests[-1]
            case ["PUT", "merge_requests", _] if len(body["title"]) > 255:
                return 400, {}
            case ["PUT", "merge_requests", iid]:
                item = next(item for item in self.merge_requests if item["iid"] == int(iid))
                item |= body | {"draft": body["title"].startswith("Draft: ")}
                return 200, item
        return 404, {}

    def git(self, request, parts):
        expected = base64.b64encode(f"task-tools:{TOKEN}".encode()).decode()
        if not self.git_is_public and request.headers.get("Authorization") != f"Basic {expected}":
            return request.answer(401, {})
        if parts.query == "service=git-upload-pack":
            self.on_fetch()
        if parts.query == "service=git-receive-pack":
            self.before_push()
        if parts.path.endswith("/git-receive-pack"):
            self.on_push()
        env = GIT_ENV | {
            "GIT_PROJECT_ROOT": self.project.path, "GIT_HTTP_EXPORT_ALL": "1", "PATH_INFO": parts.path.removeprefix("/group/repo.git"),
            "QUERY_STRING": parts.query, "REQUEST_METHOD": request.command, "CONTENT_TYPE": request.headers.get("Content-Type", ""),
            "REMOTE_USER": "bot", "GIT_PROTOCOL": request.headers.get("Git-Protocol", ""),
        }
        if request.headers.get("Transfer-Encoding") == "chunked":
            data = b""
            while size := int(request.rfile.readline(), 16):
                data += request.rfile.read(size)
                request.rfile.readline()
        else:
            data = request.body()
        env["CONTENT_LENGTH"] = str(len(data))
        if request.headers.get("Content-Encoding"):
            env["HTTP_CONTENT_ENCODING"] = request.headers["Content-Encoding"]
        output = subprocess.run(["git", "http-backend"], input=data, env=env, capture_output=True, check=True).stdout
        head, _, body = output.partition(b"\r\n\r\n")
        fields = dict(line.decode().split(": ", 1) for line in head.split(b"\r\n"))
        return request.answer(int(fields.get("Status", "200").split()[0]), body, fields["Content-Type"])


class PackagesMock:
    """A registry with fixed files, and a store that refuses a second upload under one name."""

    def __init__(self, server_file):
        self.files, self.stored, self.requests = {}, {}, []
        self.fail = {}
        self.login = "Bearer upload-token"
        mock = self

        class Requests(Handler):
            def handle_any(self):
                body = self.body()
                mock.requests.append((self.command, self.path))
                if self.path in mock.fail:
                    return self.answer(mock.fail[self.path])
                if self.command == "PUT":
                    path = self.path.replace("/upload/", "/store/", 1)
                    if self.headers.get("Authorization") != mock.login:
                        return self.answer(401)
                    if path == self.path or path in mock.stored:
                        return self.answer(409)
                    mock.stored[path] = body
                    return self.answer(201)
                # The token goes to no other address than that of an upload.
                if self.headers.get("Authorization"):
                    return self.answer(400)
                found = (mock.stored | mock.files).get(self.path)
                return self.answer(404) if found is None else self.answer(200, found)

            do_GET = do_PUT = handle_any

            def do_HEAD(self):
                mock.requests.append((self.command, self.path))
                self.answer(400 if self.headers.get("Authorization") else 200 if self.path in mock.stored else 404)

        self.server = Server(Requests, server_file)
        self.url = self.server.url


class GateMock:
    """`answers` is a list of (status, body) that the gate gives one after the other. The last one stays."""

    def __init__(self):
        self.answers, self.requests = [(200, b"bundle")], []
        mock = self

        class Requests(Handler):
            def do_GET(self):
                mock.requests.append((self.path, dict(self.headers)))
                status, body = mock.answers.pop(0) if len(mock.answers) > 1 else mock.answers[0]
                if status == "truncated":
                    return self.truncate(chunked=body)
                self.answer(status, body, Location="https://elsewhere.example.test/")

        self.server = Server(Requests)
        self.url = self.server.url


CLUSTER_STUB = r'''#!/usr/bin/env python3
"""Stands in for kubectl and kubectl-ate. Its state is a JSON file, and it writes each call to a log."""
import datetime, json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
state_file = os.environ["STUB_STATE"]
state = json.load(open(state_file))
words = [word for word in args if not word.startswith("--")]
flags = dict(word[2:].partition("=")[::2] for word in args if word.startswith("--"))
data = sys.stdin.read() if flags.get("filename") == "-" else ""
call = " ".join([name, *words])
state["calls"].append([name, args, data])
def done(output=None, error=None):
    json.dump(state, open(state_file, "w"))
    if error:
        sys.exit(error)
    print(json.dumps(output) if output is not None else "")
    sys.exit(0)
for prefix, error in state["fail"].items():
    if call.startswith(prefix) and not error.startswith("after:"):
        done(error=error)
late = next((error[6:] for prefix, error in state["fail"].items() if call.startswith(prefix)), None)
now = datetime.datetime.now(datetime.UTC).isoformat()
if name == "kubectl":
    if flags["namespace"] != "demo-ns":
        done(error="Error from server (NotFound): namespace")
    match words:
        case ["get", "configmap", config]:
            done({"data": state[{"demo-task": "config", "demo-review": "review"}[config]]})
        case ["get", "agenttasks.bbaliyan.github.io"]:
            done({"items": list(state["tasks"].values())})
        case ["get", "agenttasks.bbaliyan.github.io", task]:
            done(state["tasks"].get(task), None if task in state["tasks"] else "Error from server (NotFound): x")
        case ["create"]:
            record = json.loads(data)
            state["tasks"][record["metadata"]["name"]] = record
            done(error=late)
        case ["delete", "agenttasks.bbaliyan.github.io", task]:
            state["tasks"].pop(task, None)
            done({}, None if "ignore-not-found" in flags else "Error from server (NotFound): x")
        case ["patch", "lease", lease]:
            state["lease"] = [lease, json.loads(flags["patch"])]
            done({})
else:
    if flags["atespace"] != "demo" or "preview" not in flags or not flags.get("token-file") \
            or flags.get("endpoint") != "dns:///api.ate-system.svc:443":
        done(error="rpc error: code = PermissionDenied desc = x")
    match words:
        case ["create", "actor", actor]:
            state["actors"][actor] = {
                "metadata": {"name": actor, "atespace": "demo", "uid": "0b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c", "createTime": now, "updateTime": now},
                "status": {"state": state.get("new_state", "ACTOR_STATE_SUSPENDED")}, "template": flags["template"]}
            done(state["actors"][actor], late)
        case ["create", "egress-policy", actor]:
            state["policies"][actor] = data
            done({}, late)
        case ["get", "actors"]:
            done({"actors": list(state["actors"].values())} if state["actors"] else {})
        case ["get", "actor", actor]:
            done(state["actors"].get(actor), None if actor in state["actors"] else "Error: rpc error: code = NotFound desc = x")
        case ["delete", "actor", actor]:
            state["policies"].pop(actor, None)
            done(error=None if state["actors"].pop(actor, None) else "Error: rpc error: code = NotFound desc = x")
done(error="unexpected: " + call)
'''


class ClusterStub:
    def __init__(self, directory):
        self.bin, self.file = os.path.join(directory, "bin"), os.path.join(directory, "state.json")
        os.makedirs(self.bin)
        for name in ("kubectl", "kubectl-ate"):
            path = os.path.join(self.bin, name)
            with open(path, "w") as file:
                file.write(CLUSTER_STUB)
            os.chmod(path, 0o755)
        self.write({
            "config": {
                "template": "demo-template", "egress-policy.yaml": "rules: []\n", "model": "mock",
                "image": "registry.example.test/task-agent@sha256:" + "0" * 64},
            "review": {}, "tasks": {}, "actors": {}, "policies": {}, "calls": [], "fail": {}, "lease": None})

    def read(self):
        with open(self.file) as file:
            return json.load(file)

    def write(self, state):
        with open(self.file, "w") as file:
            json.dump(state, file)

    def change(self, **fields):
        self.write(self.read() | fields)


def id_token(url, key=KEY, kid="k1", algorithm="RS256", drop=(), **changes):
    now = int(time.time())
    claims = {
        "iss": url, "aud": AUDIENCE, "exp": now + 600, "nbf": now - 5, "iat": now, "sub": "x", "project_id": "20", "ref": "main",
        "ref_type": "branch", "ref_protected": "true", "user_id": "42", "user_login": "ann", "user_email": "ann@example.test",
    } | changes
    return jwt.encode({name: value for name, value in claims.items() if name not in drop}, key, algorithm, headers={"kid": kid})
