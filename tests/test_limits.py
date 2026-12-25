"""Quantities and delays that the sibling substrate charts accept, YAML types of generated names, and the exact
identities that the stack grants. Helm and PyYAML only."""
import copy
import unittest

import yaml

import test_contract as contract

RUNTIME = contract.ROOT / "charts" / "runtime" / "substrate-stack"
POLICY = contract.ROOT / "charts" / "runtime" / "credential-policy"


def parent_with(runtime):
    values = copy.deepcopy(contract.load("minimal"))
    values["runtime"].update(runtime)
    return contract.template(contract.PARENT, "ai-agents", [values])


def stack_with(runtime):
    given = {"storage": {"endpoint": "http://s3.example.test:9000"}, **runtime}
    return contract.template(RUNTIME, "substrate", [{"runtime": given}])


def values_of(rendered, application):
    return contract.documents(rendered)[("Application", application)]["spec"]["source"]["helm"]["valuesObject"]


class Quantities(unittest.TestCase):
    def assert_refused(self, field, runtime):
        for chart, result in [("parent", parent_with(runtime)), ("stack", stack_with(runtime))]:
            with self.subTest(chart=chart, runtime=runtime):
                self.assertNotEqual(result.returncode, 0, "the chart accepted the value")
                self.assertIn(field, result.stderr)

    def test_memory_that_the_workers_chart_refuses(self):
        for memory in [8589934592, "08Gi", "0", "0Gi", "1.5Gi", "8GiB", ""]:
            self.assert_refused("memory", {"workers": {"memory": memory}})

    def test_cpu_zero_or_not_a_quantity(self):
        for cpu in [0, "0", "0.0", "0m", "00", "04m", "-1", "1k", ""]:
            self.assert_refused("cpu", {"workers": {"cpu": cpu}})

    def test_delay_that_the_install_chart_refuses(self):
        for delay in ["30s", "2m", "4m", "0h", "1h30m", "500ms", "05m", "100000h"]:
            self.assert_refused("snapshotDetachDelay", {"snapshotDetachDelay": delay})

    def test_accepted(self):
        for runtime in [{"workers": {"cpu": 4}}, {"workers": {"cpu": 2.5}}, {"workers": {"cpu": "1500m"}},
                        {"workers": {"cpu": "2.5"}}, {"workers": {"memory": "8589934592"}},
                        {"workers": {"memory": "8G"}}, {"workers": {"memory": "8192Mi"}}]:
            with self.subTest(runtime):
                result = parent_with(runtime)
                self.assertEqual(result.returncode, 0, result.stderr)
                stack = contract.template(RUNTIME, "substrate", [values_of(result.stdout, "substrate")])
                self.assertEqual(stack.returncode, 0, stack.stderr)
                workers = values_of(stack.stdout, "substrate-workers")["workers"]
                for key, value in runtime["workers"].items():
                    self.assertEqual(workers[key], str(value))

    def test_accepted_delays(self):
        for delay in ["5m", "9m", "10m", "90m", "1h", "24h", "99999h"]:
            with self.subTest(delay):
                result = parent_with({"snapshotDetachDelay": delay})
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_worker_memory_must_exceed_the_actor(self):
        # The actor of the minimal values has the default 2147483648 bytes.
        for memory in ["2Gi", "2147483648"]:
            with self.subTest(memory):
                self.assertIn("is not larger than the memory of agents.reviewer",
                              parent_with({"workers": {"memory": memory}}).stderr)
        self.assertEqual(parent_with({"workers": {"memory": "2147483649"}}).returncode, 0)

    def test_https_metrics_endpoint_needs_the_trust_bundle(self):
        https = {"agents": {"reviewer": {"metricsEndpoint": "https://metrics.example.test"}}}
        error = contract.render(contract.load("minimal"), https).error
        self.assertIsNotNone(error)
        self.assertIn("agents.reviewer.egressTrustBundle must be true", error)
        https["agents"]["reviewer"]["egressTrustBundle"] = True
        self.assertIsNone(contract.render(contract.load("minimal"), https).error)


def local_renders(values):
    """Every chart of this repository that the parent leads to, as Argo CD renders them, by (chart, release)."""
    first = contract.template(contract.PARENT, "ai-agents", [values])
    if first.returncode:
        raise AssertionError(first.stderr)
    renders, queue = {("parent", "ai-agents"): first.stdout}, [first.stdout]
    while queue:
        for (kind, name), doc in contract.documents(queue.pop(0)).items():
            if kind != "Application" or not (contract.ROOT / doc["spec"]["source"]["path"] / "Chart.yaml").exists():
                continue
            source = doc["spec"]["source"]
            release = source["helm"].get("releaseName", name)
            if not isinstance(release, str):
                raise AssertionError(f"{name}: releaseName is {release!r}, not a string")
            result = contract.template(contract.ROOT / source["path"], release, [source["helm"]["valuesObject"]])
            if result.returncode:
                raise AssertionError(f"{name}: {result.stderr}")
            renders[(source["path"], release)] = result.stdout
            queue.append(result.stdout)
    return renders


def shape(value):
    """The YAML type of every leaf. A map key that is not a string is an error of its own."""
    if isinstance(value, dict):
        bad = [key for key in value if not isinstance(key, str)]
        return ("keys that are not strings", bad) if bad else [shape(item) for item in value.values()]
    if isinstance(value, list):
        return [shape(item) for item in value]
    return type(value).__name__


def shapes(rendered):
    found = []
    for doc in yaml.safe_load_all(rendered):
        if not doc:
            continue
        nested = [yaml.safe_load(text) for name, text in doc.get("data", {}).items()
                  if doc["kind"] == "ConfigMap" and name.endswith(".yaml")]
        found.append((doc["kind"], shape(doc), shape(nested)))
    return found


class Types(unittest.TestCase):
    def test_names_that_yaml_reads_as_another_type_stay_strings(self):
        plain = contract.load("mixed")
        plain["agents"]["reviewer"]["metricsApiKeySecret"] = {"name": "metrics-key", "key": "token"}
        tricky = copy.deepcopy(plain)
        # The new keys sort as the old ones do, so the documents keep their order.
        agents = tricky["agents"]
        tricky["agents"] = {"null": agents["developer"], "on": agents["reviewer"], "yes": agents["reviewer-docs"]}
        for key, namespace in [("null", "123"), ("on", "456"), ("yes", "789")]:
            tricky["agents"][key]["namespace"] = namespace
        tricky["agents"]["yes"]["modelGateway"]["routes"][0]["apiKeySecret"] = {"name": "123", "key": "on"}
        tricky["agents"]["on"]["metricsApiKeySecret"] = {"name": "null", "key": "true"}
        tricky["agents"]["on"]["webhook"]["pipeline"]["jwksCa"] = {"name": "123", "key": "off"}
        users = tricky["agents"]["null"]["opencode"]["users"]
        users[0]["name"], users[1]["name"] = "on", "null"

        before, after = local_renders(plain), local_renders(tricky)
        self.assertEqual([chart for chart, _ in before], [chart for chart, _ in after])
        for (key, rendered), other in zip(before.items(), after.values()):
            with self.subTest(key):
                self.assertEqual(shapes(other), shapes(rendered))

    def test_credential_policy_alone(self):
        result = contract.template(POLICY, "policy", [{"controlPlaneNamespace": "123", "agents": [
            {"atespace": "on", "namespace": "123"}, {"atespace": "null", "namespace": "true"}]}])
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = yaml.safe_load(result.stdout)
        self.assertEqual(doc["metadata"]["namespace"], "123")
        self.assertEqual(yaml.safe_load(doc["data"]["namespace-policy.yaml"]), {"policies": [
            {"atespace": "null", "allowedNamespaces": ["true"]}, {"atespace": "on", "allowedNamespaces": ["123"]}]})


class Grants(unittest.TestCase):
    """What the mixed values grant, in full."""

    @classmethod
    def setUpClass(cls):
        cls.mixed = contract.load("mixed")
        cls.renders = local_renders(cls.mixed)
        stack = cls.renders[("charts/runtime/substrate-stack", "substrate")]
        cls.install = values_of(stack, "substrate-install")
        cls.workers = values_of(stack, "substrate-workers")
        cls.atespaces = values_of(stack, "substrate-atespaces")

    def test_control_plane_owners_and_callers(self):
        config = self.install["config"]
        self.assertEqual(config["ateapi"]["authz"]["bootstrapOwners"], "system:serviceaccount:ate-system:substrate-operator")
        self.assertEqual(self.atespaces["serviceAccount"], {"name": "substrate-operator"})
        self.assertEqual(self.atespaces["accessBindings"], [
            {"atespace": key, "role": "owner", "members": [f"user:system:serviceaccount:{namespace}:{key}-registration"]}
            for key, namespace in (("developer", "developer"), ("reviewer", "reviewer"), ("reviewer-docs", "docs-reviewer"))])
        self.assertEqual(config["ingressAllowedSPIFFEIDs"].split(","), [
            "spiffe://cluster.local/ns/developer/sa/developer-session-gate",
            "spiffe://cluster.local/ns/reviewer/sa/reviewer-webhook",
            "spiffe://cluster.local/ns/docs-reviewer/sa/reviewer-docs-webhook"])
        self.assertEqual(config["atenet"]["egress"]["upstreamCABundleConfigMap"], "agent-trust-roots/roots.pem")

    def test_credential_policy(self):
        policy = next(text for (chart, _), text in self.renders.items() if chart.endswith("credential-policy"))
        data = yaml.safe_load(policy)["data"]["namespace-policy.yaml"]
        self.assertEqual(yaml.safe_load(data), {"policies": [
            {"atespace": "developer", "allowedNamespaces": ["developer"]},
            {"atespace": "reviewer", "allowedNamespaces": ["reviewer"]},
            {"atespace": "reviewer-docs", "allowedNamespaces": ["docs-reviewer"]}]})

    def test_worker_headroom(self):
        self.assertEqual(self.workers["workers"], {"replicas": 2, "cpu": "4", "memory": "8Gi"})

    def test_pins_and_service_accounts(self):
        parent = contract.documents(self.renders[("parent", "ai-agents")])
        for name in self.mixed["agents"]:
            with self.subTest(name):
                project = parent[("AppProject", f"ai-agent-{name}")]["spec"]
                self.assertEqual(project["destinationServiceAccounts"], [
                    {"server": "*", "namespace": "*", "defaultServiceAccount": f"argocd:{name}-deployer"}])
                child = self.renders[("charts/instance/agent", name)]
                registration = values_of(child, f"{name}-registration")
                self.assertEqual(registration["serviceAccount"], {"name": f"{name}-registration"})
                defaults = parent[("Application", name)]["spec"]["source"]["helm"]["valuesObject"]["images"]
                self.assertEqual(registration["image"], {"digest": defaults["registration"]})
                self.assertEqual(self.atespaces["image"], registration["image"])
        developer = self.renders[("charts/instance/agent", "developer")]
        images = self.mixed["images"]
        self.assertEqual(values_of(developer, "developer-session-gate")["image"], images["sessionGate"])
        for actor in values_of(developer, "developer-actor")["actors"]:
            self.assertEqual(actor["image"], images["opencodeAgent"])
        self.assertEqual(self.install["image"], {"digest": self.mixed["sources"]["substrate"]["installImageDigest"]})


if __name__ == "__main__":
    unittest.main()
