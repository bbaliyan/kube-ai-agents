"""The values schemas of the parent chart and of the chart of one instance. Offline: it needs Helm and Python with PyYAML.

helm-unittest cannot assert the path of a schema error, and a render of the real charts would mix template errors into
the result. So each case runs `helm template` on a temporary chart that holds one schema and no template.
"""
import copy
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

CHARTS = pathlib.Path(__file__).resolve().parents[1] / "charts"
PARENT = CHARTS / "stack" / "ai-agents"
CHILD = CHARTS / "instance" / "agent"
DIGEST = "sha256:" + "3" * 64

SENDER = {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "gitlab"}}}
REVIEWER = {"type": "pr-agent", "model": "ollama/example:1b", "modelEndpoint": "http://model.example.test:11434",
            "gitlabUrl": "http://gitlab.example.test"}
DEVELOPER = {"type": "opencode", "model": "openai/example:1b", "modelGateway": {"enabled": True},
             "opencode": {"baseHost": "dev.example.test", "users": [{"name": "alice", "email": "alice@example.test"}],
                          "access": {"forwardAuthUrl": "http://auth.example.test/oauth2/auth"}}}
SECRET = {"name": "s", "key": "k"}
SHOP = {"type": "task", "model": "openai/example:1b", "modelGateway": {"enabled": True},
        "task": {"git": {"url": "https://gitlab.example.test", "project": "group/shop", "secret": SECRET},
                 "packages": {"url": "https://nexus.example.test", "paths": ["/repository/shop/"], "secret": SECRET},
                 "baseHost": "tasks.example.test", "access": {"forwardAuthUrl": "http://auth.example.test/oauth2/auth", "userHeader": "X-User"},
                 "contextLength": 32000, "outputLength": 4000,
                 "accounts": {use: {"namespace": "runner-" + use.lower(), "name": "runner"} for use in ("start", "publish", "cleanUp")}}}
STACK = {
    "sources": {
        "agents": {"repoURL": "https://git.example.test/agents", "revision": "a" * 40},
        "substrate": {"repoURL": "https://git.example.test/substrate", "revision": "b" * 40,
                      "installImageDigest": DIGEST},
    },
    "runtime": {"storage": {"endpoint": "http://s3.example.test:9000"}},
    "agents": {"reviewer": REVIEWER, "developer": DEVELOPER, "shop": SHOP},
}
OMIT = object()


def changed(base, path, value):
    """A copy of base with the value at the dotted path set, or removed with OMIT."""
    doc = copy.deepcopy(base)
    *parents, leaf = path.split(".")
    node = doc
    for step in parents:
        node = node[int(step)] if isinstance(node, list) else node.setdefault(step, {})
    if value is OMIT:
        del node[leaf]
    else:
        node[leaf] = value
    return doc


class SchemaCase(unittest.TestCase):
    chart = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = pathlib.Path(cls.tmp.name)
        shutil.copy(cls.chart / "values.schema.json", cls.dir)
        (cls.dir / "Chart.yaml").write_text("apiVersion: v2\nname: schema-only\nversion: 0.0.0\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def validate(self, values):
        # JSON is valid YAML.
        with tempfile.NamedTemporaryFile("w", suffix=".yaml") as f:
            json.dump(values, f)
            f.flush()
            return subprocess.run(["helm", "template", "t", str(self.dir), "-f", f.name], capture_output=True, text=True)

    def accepts(self, values):
        result = self.validate(values)
        self.assertEqual(result.returncode, 0, result.stderr)

    def refuses(self, values, at, message):
        result = self.validate(values)
        self.assertNotEqual(result.returncode, 0, "the schema accepted the values")
        lines = [line.strip() for line in result.stderr.splitlines()]
        self.assertTrue(any(line.startswith(f"- at '{at}':") and message in line for line in lines), result.stderr)


class Parent(SchemaCase):
    chart = PARENT

    def test_parent_defaults_cannot_hide_null_overrides(self):
        # Helm removes nulls over chart defaults before validating the schema.
        # Keep optional defaults in the resolver so explicit nulls remain visible.
        self.assertEqual(yaml.safe_load((PARENT / "values.yaml").read_text()), {"agents": {}})

    def test_valid_stacks(self):
        self.accepts(STACK)
        self.accepts(changed(STACK, "agents", {}))
        for url in ("http://gitlab.gitlab.svc", "http://gitlab.gitlab.svc.cluster.local:8080/gitlab"):
            self.accepts(changed(STACK, "agents.shop.task.git.url", url))

    def test_fields_with_no_default(self):
        for path, at, message in [
            ("sources", "", "missing property 'sources'"),
            ("sources.substrate.installImageDigest", "/sources/substrate", "missing property 'installImageDigest'"),
            ("runtime.storage.endpoint", "/runtime/storage", "missing property 'endpoint'"),
            ("agents.reviewer.type", "/agents/reviewer", "missing property 'type'"),
            ("agents.reviewer.model", "/agents/reviewer", "missing property 'model'"),
            ("agents.reviewer.gitlabUrl", "/agents/reviewer", "missing property 'gitlabUrl'"),
            ("agents.reviewer.modelEndpoint", "/agents/reviewer", "missing property 'modelEndpoint'"),
            ("agents.developer.modelGateway", "/agents/developer", "missing property 'modelGateway'"),
            ("agents.developer.opencode.users", "/agents/developer/opencode", "missing property 'users'"),
            ("agents.developer.opencode.access", "/agents/developer/opencode", "missing property 'access'"),
            ("agents.shop.modelGateway", "/agents/shop", "missing property 'modelGateway'"),
            *((f"agents.shop.task.{field}", "/agents/shop/task", f"missing property '{field}'") for field in SHOP["task"] if field != "packages"),
            ("agents.shop.task.accounts.publish", "/agents/shop/task/accounts", "missing property 'publish'"),
            ("agents.shop.task.packages.secret", "/agents/shop/task/packages", "missing property 'secret'"),
        ]:
            with self.subTest(path):
                self.refuses(changed(STACK, path, OMIT), at, message)

    def test_keys(self):
        for key in ["Upper", "a_b", "a" * 21, "1a", "a-"]:
            with self.subTest(key):
                self.refuses(changed(STACK, "agents", {key: REVIEWER}), "/agents", f"'{key}' not allowed")
        for key in ["argocd", "default", "substrate", "ate-system", "ai-agents", "ai-agents-stack", "kube-x"]:
            with self.subTest(key):
                self.refuses(changed(STACK, "agents", {key: REVIEWER}), f"/agents/{key}", "false schema")

    def test_unknown_generated_and_other_type_fields(self):
        for path in [
            "runtime.install", "runtime.workers.helmValues", "agents.reviewer.helmValues",
            "agents.reviewer.actorHelmValues", "agents.reviewer.atespace", "agents.reviewer.actorName",
            "agents.reviewer.hopToken", "agents.reviewer.image", "agents.reviewer.opencode",
            "agents.reviewer.modelGateway.helmValues", "agents.reviewer.registration.helmValues",
            "agents.reviewer.idleSuspend.helmValues", "agents.developer.webhook",
            "agents.developer.gitlabUrl", "agents.developer.idleSuspend.prometheusUrl",
            "agents.developer.idleSuspend.busySignal", "agents.developer.opencode.serverPassword",
            "agents.developer.opencode.sessionGate", "agents.shop.opencode", "agents.shop.task.serverPassword",
            "agents.shop.task.access.users", "agents.shop.idleSuspend.prometheusUrl", "agents.developer.task",
        ]:
            with self.subTest(path):
                self.refuses(changed(STACK, path, {}), "/" + path.replace(".", "/"), "false schema")
        for key in ["self", "substrate", "clusterResources", "enabled"]:
            with self.subTest(key):
                self.refuses(changed(STACK, key, {}), "", f"'{key}' not allowed")

    def test_null(self):
        for path in ["runtime.workers.cpu", "images.prAgent", "agents.reviewer", "agents.reviewer.namespace",
                     "agents.reviewer.maxWorkers", "agents.developer.modelGateway.timeoutSeconds"]:
            with self.subTest(path):
                self.refuses(changed(STACK, path, None), "/" + path.replace(".", "/"), "got null")

    def test_patterns_and_protections(self):
        webhook = {"allowFrom": [SENDER]}
        user = "agents.developer.opencode.users.0"
        for path, value, at, message in [
            ("sources.agents.revision", "main", None, "does not match pattern"),
            ("images.sessionGate", "example.test/gate:v1", None, "does not match pattern"),
            ("runtime.namespace", "other", None, "must be 'ate-system'"),
            ("agents.reviewer.model", "gemini/x", None, "does not match pattern"),
            ("agents.developer.model", "ollama/x", None, "does not match pattern"),
            ("agents.developer.modelGateway.enabled", False, None, "must be true"),
            ("agents.developer.opencode.users", [], None, "minItems"),
            ("agents.reviewer.gitlabUrl", "gitlab.example.test", None, "does not match pattern"),
            ("agents.reviewer.globalSettingsRepo", "settings.git", None, "'not' failed"),
            ("agents.reviewer.webhook", {}, None, "missing property 'allowFrom'"),
            ("agents.reviewer.webhook", {"allowFrom": []}, "/agents/reviewer/webhook/allowFrom", "minItems"),
            ("agents.reviewer.webhook", {"allowFrom": [{"podSelector": {}}]},
             "/agents/reviewer/webhook/allowFrom/0/podSelector", "minProperties"),
            ("agents.reviewer.webhook", {"allowFrom": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]},
             "/agents/reviewer/webhook/allowFrom/0/ipBlock/cidr", "'not' failed"),
            ("agents.reviewer.webhook", dict(webhook, pipeline={"enabled": True}),
             "/agents/reviewer/webhook/pipeline", "missing properties"),
            ("agents.reviewer.webhook", dict(webhook, ingressRoute={"enabled": True}),
             "/agents/reviewer/webhook/ingressRoute", "missing property 'host'"),
            ("agents.reviewer.idleSuspend", {"enabled": True}, None, "missing property 'prometheusUrl'"),
            ("agents.reviewer.useGroupSettingsFile", True, "/agents/reviewer", "missing property 'globalSettingsRepo'"),
            ("agents.shop.task.git.project", "shop", None, "does not match pattern"),
            *((f"agents.shop.task.{part}.url", url, None, "does not match pattern") for part in ("git", "packages")
              for url in ("http://gitlab.example.test", "http://gitlab.svc.example.test", "http://svc")),
            ("agents.shop.task.packages.paths", ["repository/shop"], "/agents/shop/task/packages/paths/0", "does not match pattern"),
            ("agents.shop.task.stack", "cobol", None, "must be one of"),
            *(("agents.shop.task", {**SHOP["task"], "stack": stack, "packages": {**SHOP["task"]["packages"], "paths": ["/a/", "/b/"]}},
               "/agents/shop/task/packages/paths", "maxItems") for stack in ("node", "java")),
            ("agents.shop.task.baseHost", "tasks", None, "does not match pattern"),
            ("agents.shop.task.access.userHeader", "Authorization", "/agents/shop/task/access/userHeader", "does not match pattern"),
            ("agents.shop.task.maxActiveMinutes", 0, None, "minimum"),
            ("agents.shop.registration", {"unregister": False}, "/agents/shop/registration/unregister", "must be true"),
            ("agents.shop.idleSuspend", {"enabled": False}, "/agents/shop/idleSuspend/enabled", "must be true"),
            ("agents.shop.task.publishFrom", [{"namespaceSelector": {}}], "/agents/shop/task/publishFrom/0/namespaceSelector", "minProperties"),
            ("agents.shop.task.modelTo", [{"ipBlock": {"cidr": "0.0.0.0/0"}}], "/agents/shop/task/modelTo/0/ipBlock/cidr", "'not' failed"),
            (user + ".group", "devs", "/agents/developer/opencode/users/0", "oneOf"),
            (user + ".name", "a" * 21, None, "maxLength"),
        ]:
            with self.subTest(path=path, value=value):
                self.refuses(changed(STACK, path, value), at or "/" + path.replace(".", "/"), message)
        for name in ["NODE_TLS_REJECT_UNAUTHORIZED", "GIT_CONFIG_COUNT", "https_proxy"]:
            with self.subTest(name):
                self.refuses(changed(STACK, user + ".env", {name: "x"}),
                             f"/agents/developer/opencode/users/0/env/{name}", "false schema")


class Instance(SchemaCase):
    chart = CHILD

    def test_envelope(self):
        values = {"project": "ai-agent-reviewer", "agent": dict(REVIEWER, name="reviewer")}
        self.accepts(values)
        self.refuses(changed(values, "project", OMIT), "", "missing property 'project'")
        self.refuses(changed(values, "agent.name", OMIT), "/agent", "missing property 'name'")

    def test_holds_no_field_definitions(self):
        schema = json.loads((CHILD / "values.schema.json").read_text())
        self.assertNotIn("$defs", schema)
        self.assertNotIn("properties", schema["properties"]["agent"])


if __name__ == "__main__":
    unittest.main()
