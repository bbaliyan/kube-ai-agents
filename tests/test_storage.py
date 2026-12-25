"""The storage profiles of the snapshot store, through the parent, the stack and the agents. Helm and PyYAML only."""
import unittest

import yaml

import test_contract as contract

RUNTIME = contract.ROOT / "charts" / "runtime" / "substrate-stack"
ENDPOINT = "http://s3.example.test:9000"
AWS = {"profile": "aws", "bucket": "example-snapshots", "region": "eu-west-1"}


def values_of(rendered, application):
    return contract.documents(rendered)[("Application", application)]["spec"]["source"]["helm"]["valuesObject"]


class Storage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.minimal = contract.load("minimal")

    def parent(self, storage):
        values = dict(self.minimal, runtime={"storage": storage})
        return contract.render(values)

    def installed(self, storage):
        result = self.parent(storage)
        self.assertIsNone(result.error)
        stack = contract.template(RUNTIME, "substrate", [values_of(result.parent, "substrate")])
        self.assertEqual(stack.returncode, 0, stack.stderr)
        return result, values_of(stack.stdout, "substrate-install")["storage"]

    def assert_snapshots(self, result, bucket):
        documents = [d for child in result.children.values() for d in yaml.safe_load_all(child) if d]
        inputs = {doc["spec"]["source"]["path"]: doc["spec"]["source"]["helm"]["valuesObject"]
                  for doc in documents if doc["kind"] == "Application" and
                  doc["spec"]["source"]["path"] in ("charts/substrate-actor", "charts/substrate-registration")}
        actor = inputs["charts/substrate-actor"]
        registration = inputs["charts/substrate-registration"]
        self.assertEqual(actor["snapshotStorageLocation"], f"s3://{bucket}/actors")
        for key in ("actors", "snapshotStorageLocation"):
            self.assertEqual(actor[key], registration[key])

    def test_s3_compatible(self):
        for given, region in [({}, "us-east-1"),
                              ({"profile": "s3-compatible"}, "us-east-1"),
                              ({"profile": "s3-compatible", "region": "eu-west-1"}, "eu-west-1"),
                              ({"region": "eu-west-1"}, "eu-west-1")]:
            with self.subTest(given):
                result, storage = self.installed(dict(given, endpoint=ENDPOINT))
                self.assertEqual(storage, {
                    "profile": "s3-compatible", "bucket": "substrate-snapshots", "region": region,
                    "s3Compatible": {"endpoint": ENDPOINT, "pathStyle": True,
                                     "credentials": {"secretName": "snapshot-store-keys"}}})
                self.assert_snapshots(result, "substrate-snapshots")

    def test_aws(self):
        result, storage = self.installed(AWS)
        self.assertEqual(storage, AWS)
        self.assert_snapshots(result, AWS["bucket"])

    def test_parent_refuses(self):
        without = lambda key: {k: v for k, v in AWS.items() if k != key}
        for name, storage in [
            ("implicit profile with no endpoint", {}),
            ("explicit profile with no endpoint", {"profile": "s3-compatible"}),
            ("aws with no region", without("region")),
            ("aws with no bucket", without("bucket")),
            ("aws with an empty region", dict(AWS, region="")),
            ("aws with an endpoint", dict(AWS, endpoint=ENDPOINT)),
            ("aws with an empty endpoint", dict(AWS, endpoint="")),
            ("aws with static keys", dict(AWS, credentials={"secretName": "keys"})),
            ("aws with S3-compatible fields", dict(AWS, s3Compatible={"pathStyle": True})),
            ("unknown profile", {"profile": "gcs", "endpoint": ENDPOINT}),
        ]:
            with self.subTest(name):
                error = self.parent(storage).error
                self.assertIsNotNone(error, "the chart accepted the values")
                self.assertIn("/runtime/storage", error)

    def test_stack_alone(self):
        for name, storage in [
            ("aws with no region", {"profile": "aws"}),
            ("aws with an endpoint", dict(AWS, endpoint=ENDPOINT)),
            ("aws with static keys", dict(AWS, credentials={"secretName": "keys"})),
            ("explicit profile with no endpoint", {"profile": "s3-compatible"}),
            ("unknown profile", {"profile": "gcs"}),
        ]:
            with self.subTest(name):
                stack = contract.template(RUNTIME, "substrate", [{"runtime": {"storage": storage}}])
                self.assertNotEqual(stack.returncode, 0, "the chart accepted the values")
                self.assertIn("/runtime/storage", stack.stderr)

        stack = contract.template(RUNTIME, "substrate", [{"runtime": {"storage": AWS}, "substrate": {"registrationImageDigest": "sha256:0"}}])
        self.assertEqual(stack.returncode, 0, stack.stderr)
        self.assertEqual(values_of(stack.stdout, "substrate-install")["storage"], AWS)


if __name__ == "__main__":
    unittest.main()
