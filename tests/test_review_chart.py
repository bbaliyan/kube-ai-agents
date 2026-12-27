import json
import os
from pathlib import Path
import unittest

import yaml

from test_contract import ROOT, documents, render, template
from test_examples import render_tree


class ReviewChart(unittest.TestCase):
    base = ROOT / "examples/task.yaml"
    overlay = ROOT / "tests/review/overlay.yaml"

    def test_review_is_optional_and_closed(self):
        base = yaml.safe_load(self.base.read_text())
        default = documents(render(base).children["shop"])
        self.assertNotIn(("Role", "shop-task-review"), default)
        for change in ({"routes": {"restricted": {"location": "cloud", "model": "test", "url": "https://model.example.test"}}},
                       {"routes": {"unclassified": {}}}, {"projectId": 0}, {"policyRevision": "stale"}):
            overlay = yaml.safe_load(self.overlay.read_text())
            overlay["agents"]["shop"]["task"]["review"].update(change)
            self.assertTrue(render(base, overlay).error)
        overlay = yaml.safe_load(self.overlay.read_text())
        overlay["agents"]["shop"]["task"]["accounts"]["review"]["namespace"] = "runner-start"
        self.assertIn("dedicated namespace", render(base, overlay).error)
        overlay = yaml.safe_load(self.overlay.read_text())
        del overlay["images"]["reviewAgent"]
        self.assertTrue(render(base, overlay).error)

    @unittest.skipUnless(os.environ.get("REVIEW_SUBSTRATE_ROOT"), "needs the pinned Substrate charts")
    def test_review_with_external_charts(self):
        root = Path(os.environ["REVIEW_SUBSTRATE_ROOT"])
        overlay = yaml.safe_load(self.overlay.read_text())
        result = render(yaml.safe_load(self.base.read_text()), overlay)
        docs = documents(result.children["shop"])
        for app in ("shop-actor", "shop-registration"):
            source = docs["Application", app]["spec"]["source"]
            self.assertEqual(source["targetRevision"], overlay["sources"]["substrate"]["revision"])
            rendered = template(root / source["path"], app, [source["helm"]["valuesObject"]])
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            if app == "shop-actor":
                config = documents(rendered.stdout)["ConfigMap", "shop-review"]["data"]
                self.assertIn("template", config)
                self.assertIn("egress-policy.yaml", config)
                self.assertEqual(json.loads(config["policy"]), overlay["agents"]["shop"]["task"]["review"])

    def test_review_template_matches_gateway_and_grants(self):
        render_tree(self.base, self.overlay)
        result = render(yaml.safe_load(self.base.read_text()), yaml.safe_load(self.overlay.read_text()))
        docs = documents(result.children["shop"])

        def values(name):
            return docs["Application", "shop-" + name]["spec"]["source"]["helm"]["valuesObject"]

        def service(name):
            rendered = template(ROOT / "charts/services" / name, name, [values(name)])
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            return documents(rendered.stdout)

        actors = values("actor")["actors"]
        self.assertEqual(actors, values("registration")["actors"])
        task, review = actors
        self.assertNotEqual(task["image"], review["image"])
        self.assertTrue(review["templateOnly"])
        self.assertFalse(review["goldenSnapshot"])
        self.assertEqual(list(review["env"]), ["ACCESS_PROXY"])
        rule, = review["egress"]
        self.assertEqual(rule["hostnames"], ["access-proxy.shop.svc.cluster.local"])
        self.assertEqual(rule["credential"]["actorJwt"]["audiences"], [review["env"]["ACCESS_PROXY"] + "/review"])
        self.assertEqual(review["client"]["configMap"], "shop-review")
        role, = docs["Role", "shop-task-review"]["rules"]
        self.assertEqual((role["resourceNames"], role["verbs"]), (["shop-review"], ["get"]))
        self.assertTrue(values("access-proxy")["reviews"])
        gateway = service("model-gateway")["Deployment", "model-gateway"]
        container = gateway["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(container["image"], review["image"])
        policy = container["env"][0]["value"]
        self.assertEqual(policy, review["client"]["data"]["policy"])
        self.assertEqual(json.loads(policy)["routes"]["restricted"]["location"], "local")
        gate = service("task-gate")["NetworkPolicy", "shop-task-gate"]
        rule, = [item for item in gate["spec"]["ingress"] if item["ports"][0]["port"] == 8084]
        self.assertEqual(rule["from"], [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "runner-review"}}}])
