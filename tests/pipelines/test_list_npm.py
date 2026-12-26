"""The list step for npm: each row of the table in the README of the pipelines, and hostile files."""

import json
import re
import time

from support import TestCase
from task_tools import npm
from task_tools.errors import Refused
from task_tools.listing import rows


class Npm(TestCase):
    def read(self, root, **others):
        files = {"package.json": root} | {f"{path}/package.json": value for path, value in others.items()}
        return npm.read({path: value if isinstance(value, bytes) else json.dumps(value).encode() for path, value in files.items()})

    def refused(self, message, root, **others):
        with self.assertRaisesRegex(Refused, message):
            self.read(root, **others)

    def test_versions(self):
        for wanted in ("1.2.3", "^3.0.0", "~5.8.0", ">=1 <2", ">= 1.2 < 2", "3.x", "*", "1.2.3-rc.1", "1.x || >=2.5.0 || 5.0.0 - 7.2.3", "=1.0.0", "v1"):
            with self.subTest(wanted=wanted):
                listing = self.read({"dependencies": {"left-pad": wanted}})
                self.assertEqual(rows(listing.project), [("package.json", "dependencies / left-pad", wanted)])
                self.assertEqual(json.loads(listing.project["package.json"]), {"dependencies": {"left-pad": wanted}})

    def test_more_spaces_are_one(self):
        listing = self.read({"dependencies": {"a": " >=1   <2  "}, "overrides": {"b": {"c": ">=1  <2"}}})
        self.assertEqual(rows(listing.project), [("package.json", "dependencies / a", ">=1 <2"), ("package.json", "overrides / b / c", ">=1 <2")])

    def test_the_four_kinds_and_scoped_names(self):
        for kind in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            listing = self.read({kind: {"@scope/a.b": "1.0.0"}})
            self.assertEqual(rows(listing.project), [("package.json", f"{kind} / @scope/a.b", "1.0.0")])

    def test_overrides(self):
        overrides = {"a": "1.1.1", "b@^2": {".": "2.0.1", "c": {"d": "6.x"}}, "e": "$e"}
        listing = self.read({"dependencies": {"e": "1"}, "overrides": overrides})
        self.assertEqual(json.loads(listing.project["package.json"])["overrides"], overrides)
        self.assertEqual(
            [(place.removeprefix("overrides / "), value) for _, place, value in rows(listing.project)][1:],
            [("a", "1.1.1"), ("b@^2 / .", "2.0.1"), ("b@^2 / c / d", "6.x"), ("e", "$e")])
        for bad in ({"a": "git+https://x.test/a"}, {"a": {"b": "file:../x"}}, {"a b": "1"}, {"a@latest": "1"}, {"a": "$b c"}, {"a": 1}):
            with self.subTest(bad=bad):
                self.refused("package.json", {"overrides": bad})
        deep = "1"
        for _ in range(11):
            deep = {"a": deep}
        self.refused("too deep", {"overrides": deep})

    def test_workspaces(self):
        lib = {"name": "@shop/lib", "version": "1.2.0", "dependencies": {"zod": "^3"}}
        for workspaces in (["packages/*", "apps/web"], {"packages": ["./packages/*", "./apps/web"]}):
            listing = self.read({"workspaces": workspaces, "dependencies": {"@shop/lib": "*"}},
                                **{"packages/lib": lib, "apps/web": {"name": "web"}, "packages/lib/deep": {}, "other": {}})
            self.assertEqual(set(listing.project), {"package.json", "packages/lib/package.json", "apps/web/package.json"})
            self.assertEqual(json.loads(listing.project["packages/lib/package.json"]), lib)
            self.assertIn(("packages/lib/package.json", "dependencies / zod", "^3"), rows(listing.project))
            self.assertEqual([note.split()[0] for note in listing.notes], ["other/package.json", "packages/lib/deep/package.json"])

    def test_a_workspace_that_is_refused(self):
        for workspace in ("../*", "/etc", "a/../../b", "packages/**", "!packages/a", "{a,b}", "*", ""):
            with self.subTest(workspace=workspace):
                self.refused("is not a path in the repo", {"workspaces": [workspace]})
        self.refused("has no package.json", {"workspaces": ["absent"]})
        self.refused("not a list of paths", {"workspaces": [1]})

    def test_a_source_that_is_refused(self):
        for source in (
            "git+https://example.test/evil.git", "git@example.test:a/b.git", "someone/evil", "github:someone/evil",
            "https://example.test/evil.tgz", "file:../evil", "link:../evil", "npm:other@1.0.0", "workspace:*", "latest", "", "1.0.0 evil",
            "1.0.0\n", ">=1\t<2", "$(id)", "../evil", None, 1, ["1.0.0"], "1" * 300,
        ):
            with self.subTest(source=source):
                self.refused("is not a version of the registry", {"dependencies": {"evil": source}})

    def test_a_name_that_is_refused(self):
        for name in ("", ".", "../a", "a/b", "@a", "@a/b/c", "a b", "-a", "@-a/b", "http://x", "a\n", "ä", "a" * 215):
            with self.subTest(name=name):
                self.refused("is not a name of the registry", {"dependencies": {name: "1.0.0"}})

    def test_what_is_not_copied(self):
        listing = self.read({
            "name": "shop", "version": "1.0.0", "private": True, "scripts": {"preinstall": "evil"}, "config": {"registry": "evil"}, "bin": "evil",
            "publishConfig": {"registry": "evil"}, "engines": {"node": "evil"}, "bundleDependencies": ["evil"], "gypfile": "evil"})
        self.assertEqual(json.loads(listing.project["package.json"]), {"name": "shop", "version": "1.0.0", "private": True})
        self.assertNotIn("evil", str(listing))

    def test_all_text_of_the_project_is_in_the_list(self):
        listing = self.read({
            "name": "mark1", "version": "1.0.0-mark2", "private": "mark3", "dependencies": {"mark4": "1.0.0-mark5"},
            "overrides": {"mark6@1.0.0-mark7": {"mark8": "1.0.0-mark9"}}, "workspaces": ["mark10/*"]})
        marks = set(re.findall("mark[0-9]+", str(listing.project)))
        self.assertEqual(marks, {f"mark{number}" for number in range(1, 11)} - {"mark3"})
        self.assertEqual(marks, set(re.findall("mark[0-9]+", str(rows(listing.project)))))

    def test_a_file_that_is_not_plain_json(self):
        for data in (b'{"dependencies": {"a": "1"}, "dependencies": {"b": "2"}}', b"[" * 200_000, b'{"a": NaN}', b"\xff", b"", b"[]", b"{} x"):
            with self.subTest(data=data[:20]):
                self.refused("not valid JSON|not an object", data)
        for data in ({"dependencies": []}, {"overrides": "x"}, {"name": 1}, {"name": "a b"}, {"version": "evil"}):
            with self.subTest(data=data):
                self.refused("package.json", data)
        with self.assertRaisesRegex(Refused, "no package.json"):
            npm.read({"a/package.json": b"{}"})

    def test_a_long_range_takes_no_time(self):
        started = time.process_time()
        for text in ("1" + "  1" * 70 + "!", "=1 " * 70 + "!", "1 - " * 50 + "!", "1||" * 70 + "!", "1.1.1-" + "a.-" * 60 + "!"):
            self.refused("is not a version", {"dependencies": {"a": text}})
        self.assertLess(time.process_time() - started, 10)
