"""The list step for Maven: each row of the table in the README of the pipelines, and hostile files."""

import re

from support import TestCase
from task_tools import maven
from task_tools.errors import Refused
from task_tools.listing import rows

HEAD = "<groupId>shop</groupId><artifactId>shop</artifactId><version>1.0.0-SNAPSHOT</version>"


def pom(body="", head=HEAD):
    return f'<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>{head}{body}</project>'


def artifact(group="org.example", name="lib", version="1.0.0", more=""):
    return f"<groupId>{group}</groupId><artifactId>{name}</artifactId><version>{version}</version>{more}"


def dependency(*args, **values):
    return f"<dependencies><dependency>{artifact(*args, **values)}</dependency></dependencies>"


class Maven(TestCase):
    def read(self, files):
        files = files if isinstance(files, dict) else {"pom.xml": files}
        return maven.read({path: text.encode() for path, text in files.items()})

    def refused(self, message, files):
        with self.assertRaisesRegex(Refused, message):
            self.read(files)

    def items(self, listing, place):
        return [value for _, found, value in rows(listing.project) if found == place]

    def test_a_parent_from_the_registry(self):
        parent = f"<parent>{artifact('org.springframework.boot', 'starter', '3.5.0')}<relativePath/></parent>"
        for text in (parent, parent.replace("<relativePath/>", "")):
            listing = self.read(pom(text))
            self.assertEqual(self.items(listing, "parent"), ["org.springframework.boot:starter:3.5.0 relativePath="])
            self.assertIn("<relativePath />", listing.project["pom.xml"])

    def test_modules_and_a_parent_in_the_repo(self):
        child = "<parent>" + artifact("shop", "shop", "1.0.0-SNAPSHOT") + "{}</parent><artifactId>{}</artifactId>"
        listing = self.read({
            "pom.xml": pom("<packaging>pom</packaging><modules><module>core</module><module>app</module></modules>"),
            "core/pom.xml": pom(head=child.format("", "core")),
            "app/pom.xml": pom(dependency("shop", "core", "1.0.0-SNAPSHOT"), child.format("<relativePath>../build</relativePath>", "app")),
            "build/pom.xml": pom(dependency()), "other/pom.xml": pom()})
        self.assertEqual({path for path in listing.project if path.endswith(".xml")}, {"pom.xml", "core/pom.xml", "app/pom.xml", "build/pom.xml"})
        self.assertIn("<relativePath>../pom.xml</relativePath>", listing.project["core/pom.xml"])
        self.assertIn("<relativePath>../build/pom.xml</relativePath>", listing.project["app/pom.xml"])
        self.assertIn("<module>core/pom.xml</module>", listing.project["pom.xml"])
        extra = maven.extra_files(listing.project)
        self.assertIn("core/src/test/java/TaskStubTest.java", extra)
        self.assertNotIn("src/test/java/TaskStubTest.java", extra)
        self.assertEqual(listing.notes, ["other/pom.xml is no module, so its packages are not part of the list"])
        for path in ("../outside", "/etc", "a b", "absent"):
            with self.subTest(path=path):
                self.refused("not in the repo|has no", pom(f"<modules><module>{path}</module></modules>"))
                self.refused("not in the repo|has no", pom(f"<parent>{artifact()}<relativePath>{path}</relativePath></parent>"))

    def test_versions(self):
        for version in ("1.0.0", "[1.0,2.0)", "[1.0, )", "(,2.0]", "2.0-rc-1", "1.0.0.Final"):
            self.assertEqual(self.items(self.read(pom(dependency(version=version))), "dependencies / dependency"), [f"org.example:lib:{version}"])
        bom = f"<dependencyManagement>{dependency(more='<type>pom</type><scope>import</scope>')}</dependencyManagement>"
        listing = self.read(pom(bom + "<dependencies><dependency><groupId>a</groupId><artifactId>b</artifactId></dependency></dependencies>"))
        self.assertEqual(self.items(listing, "dependencyManagement / dependencies / dependency"), ["org.example:lib:1.0.0 type=pom scope=import"])
        self.assertEqual(self.items(listing, "dependencies / dependency"), ["a:b"])

    def test_a_property_becomes_its_value(self):
        body = "<properties><lib.version>${major}.1</lib.version><major>2</major><x.version>${env.HOME}</x.version>" \
               "<exec.executable>evil</exec.executable><evil.version>sh -c evil</evil.version><old.version>1-SNAPSHOT</old.version></properties>"
        listing = self.read(pom(body + dependency("${project.groupId}.a", version="${lib.version}")))
        self.assertEqual(self.items(listing, "dependencies / dependency"), ["shop.a:lib:2.1"])
        # A parent from the registry can read these, so each one is a row of its own.
        self.assertEqual([row for row in rows(listing.project) if "properties" in row[1]], [("pom.xml", "properties / lib.version", "2.1")])
        self.assertEqual(listing.notes, [
            "the property x.version is not part of the list. "
            "pom.xml: the property env.HOME, which neither this POM nor its parents in the repo set",
            "the property evil.version is not part of the list. pom.xml: it is not a number",
            "the property old.version is not part of the list. pom.xml: it is a SNAPSHOT"])
        self.assertNotIn("sh -c", str(listing))
        self.read(pom(dependency("shop", "shop", "${project.version}")))
        self.read({"pom.xml": pom(f"<parent>{artifact('a', 'b', '3')}</parent>" + dependency(version="${project.parent.version}"))})

    def test_a_property_of_a_parent_in_the_repo(self):
        parent = "<packaging>pom</packaging><modules><module>a</module></modules><properties><v>1</v><w>${v}</w></properties>"
        child = "<parent>" + artifact("shop", "shop", "1.0.0-SNAPSHOT") + "</parent><artifactId>a</artifactId>"
        for own, wanted in (("", "1"), ("<properties><v>2</v></properties>", "2")):
            listing = self.read({"pom.xml": pom(parent), "a/pom.xml": pom(own + dependency(version="${w}"), child)})
            self.assertEqual(self.items(listing, "dependencies / dependency"), [f"org.example:lib:{wanted}"])
        # Another module is not a parent.
        self.refused("nor its parents", {
            "pom.xml": pom("<packaging>pom</packaging><modules><module>a</module><module>b</module></modules>"),
            "a/pom.xml": pom("<properties><v>1</v></properties>", child), "b/pom.xml": pom(dependency(version="${v}"), child.replace(">a<", ">b<"))})
        # Two parents of each other.
        loop = f"<parent>{artifact('shop', 'shop', '1.0.0-SNAPSHOT')}<relativePath>{{}}</relativePath></parent>"
        self.refused("nor its parents", {"pom.xml": pom(loop.format("a") + dependency(version="${v}")), "a/pom.xml": pom(loop.format(".."))})

    def test_a_file_is_the_parent_only_with_its_coordinates(self):
        """A module below an aggregator can have a parent from the registry. Maven then reads nothing of the aggregator."""
        aggregator = pom("<packaging>pom</packaging><modules><module>a</module></modules><properties><v>1</v></properties>")

        def module(parent, more=""):
            return {"pom.xml": aggregator, "a/pom.xml": pom(more, f"<parent>{parent}</parent><artifactId>a</artifactId>")}

        ours, use = ("shop", "shop", "1.0.0-SNAPSHOT"), dependency(version="${v}")
        listing = self.read(module(artifact(*ours), use))
        self.assertEqual(self.items(listing, "parent"), ["shop:shop:1.0.0-SNAPSHOT relativePath=../pom.xml"])
        for other in (("other", "shop", "1.0.0"), ("shop", "other", "1.0.0"), ("shop", "shop", "1.0.1")):
            for path in ("", "<relativePath>../pom.xml</relativePath>"):
                with self.subTest(other=other, path=path):
                    aggregator = aggregator.replace("1.0.0-SNAPSHOT", "1.0.0")
                    listing = self.read(module(artifact(*other, more=path)))
                    self.assertEqual(self.items(listing, "parent"), [":".join(other) + " relativePath="])
                    self.refused("nor its parents", module(artifact(*other, more=path), use))
        aggregator = aggregator.replace("1.0.0", "1.0.0-SNAPSHOT")
        # These are the coordinates of the aggregator, but Maven gets this parent from the registry.
        self.refused("shop:shop is a SNAPSHOT from outside", module(artifact(*ours, more="<relativePath/>")))
        # Both sides have the same text, and it is a property.
        listing = self.read({path: text.replace("1.0.0-SNAPSHOT", "${v}") for path, text in module(artifact(*ours), use).items()})
        self.assertEqual(self.items(listing, "parent"), ["shop:shop:1 relativePath=../pom.xml"])

    def test_an_entry_without_a_name(self):
        for entry in ("dependency", "exclusion", "plugin", "parent"):
            for tag in ("groupId", "artifactId"):
                whole = artifact().replace(f"<{tag}>", "<other>").replace(f"</{tag}>", "</other>")
                body = {"dependency": f"<dependencies><dependency>{whole}</dependency></dependencies>", "parent": f"<parent>{whole}</parent>",
                        "exclusion": dependency(more=f"<exclusions><exclusion>{whole}</exclusion></exclusions>"),
                        "plugin": f"<build><plugins><plugin>{whole}</plugin></plugins></build>"}[entry]
                with self.subTest(entry=entry, tag=tag):
                    if (entry, tag) == ("plugin", "groupId"):
                        self.assertEqual(self.items(self.read(pom(body)), "build / plugins / plugin"), [":lib:1.0.0"])
                    else:
                        self.refused(f"a <{entry}> without <{tag}>", pom(body))

    def test_a_property_that_is_refused(self):
        for name in ("env.CI_JOB_TOKEN", "env.HOME", "user.home", "settings.localRepository", "absent"):
            with self.subTest(name=name):
                self.refused("nor its parents", pom(dependency(version=f"${{{name}}}")))
                self.refused("nor its parents", pom(f"<properties><a>${{{name}}}</a></properties>" + dependency(version="${a}")))
        self.refused("not a plain value", pom("<properties><a>../x</a></properties>" + dependency(version="${a}")))
        self.refused("too many steps", pom("<properties><a>${b}</a><b>${a}</b></properties>" + dependency(version="${a}")))
        self.refused("not a plain value", pom("<properties><a>${a}${a}</a></properties>" + dependency(version="${a}")))
        # Another POM sets this name. It is still no value for a name of an artifact.
        for name in ("env.CI_JOB_TOKEN", "x"):
            use, properties = f"${{{name}}}", f"<properties><{name}>1</{name}></properties>"
            for text in (dependency(use), dependency("${project.groupId}" + use), dependency(name=use), dependency(more=f"<type>{use}</type>"),
                         dependency(more=f"<classifier>{use}</classifier>"),
                         dependency(more=f"<exclusions><exclusion>{artifact(use)}</exclusion></exclusions>"),
                         f"<build><plugins><plugin>{artifact(name=use)}{dependency()}</plugin></plugins></build>"):
                with self.subTest(text=text):
                    self.refused("not a plain value", pom(properties + text))

    def test_a_version_that_moves(self):
        for version in ("2.0-SNAPSHOT", "2.0-snapshot", "2.0-20260102.030405-6", "[1.0,2.0-SNAPSHOT]"):
            for text in (dependency(version=version), f"<parent>{artifact(version=version)}</parent>",
                         f"<build><plugins><plugin>{artifact(version=version)}</plugin></plugins></build>",
                         f"<properties><a>{version}</a><b>${{a}}</b></properties>" + dependency(version="${b}")):
                with self.subTest(text=text):
                    self.refused("SNAPSHOT from outside", pom(text))
        # The module has another version.
        self.refused("SNAPSHOT from outside", pom(dependency("shop", "shop", "2.0.0-SNAPSHOT")))

    def test_exclusions(self):
        more = "<exclusions><exclusion><groupId>a</groupId><artifactId>*</artifactId></exclusion></exclusions>"
        listing = self.read(pom(dependency(more=more)))
        self.assertEqual(self.items(listing, "dependencies / dependency org.example:lib:1.0.0 / exclusions / exclusion"), ["a:*"])
        self.assertIn("<artifactId>*</artifactId>", listing.project["pom.xml"])

    def test_a_dependency_of_a_plugin(self):
        plugin = f"<plugin><artifactId>maven-x-plugin</artifactId><version>3.6.0</version>{dependency()}</plugin>"
        for place, body in (("build", f"<build><plugins>{plugin}</plugins></build>"),
                            ("build / pluginManagement", f"<build><pluginManagement><plugins>{plugin}</plugins></pluginManagement></build>")):
            project = self.read(pom(body)).project
            self.assertIn(("pom.xml", f"{place} / plugins / plugin :maven-x-plugin:3.6.0 / dependencies / dependency", "org.example:lib:1.0.0"), rows(project))
            self.assertEqual(maven.extra_files(project)["task-goals.txt"], "org.apache.maven.plugins:maven-x-plugin:help\n")

    def test_refused(self):
        for body, message in (
            ("<repositories><repository/></repositories>", "<repositories>"),
            ("<pluginRepositories/>", "<pluginRepositories>"),
            ("<build><extensions><extension/></extensions></build>", "<extensions>"),
            (f"<build><plugins><plugin>{artifact(more='<extensions>true</extensions>')}</plugin></plugins></build>", "is an extension"),
            (dependency(more="<scope>system</scope>"), "path of the system"),
            (dependency(more="<systemPath>/etc/passwd</systemPath>"), "path of the system"),
            (dependency(name="a/b"), "not a plain value"), (dependency(group="a:b"), "not a plain value"),
            (dependency(version="1.0.0\n<x/>"), "not a plain value"), (dependency(version=""), "not a plain value"),
            (dependency(more="<classifier>a b</classifier>"), "not a plain value"), (dependency(more="<scope>evil</scope>"), "not a plain value"),
            (dependency(more="<version>2</version>"), "there twice"), ("<dependencyManagement/>" * 2, "there twice"),
            ("<packaging>${evil}</packaging>", "not a plain value"),
            (dependency("-Dx"), "not a plain value"), (dependency(version="-1"), "not a plain value"),
        ):
            with self.subTest(message=message, body=body):
                self.refused(message, pom(body))
        self.refused("has no pom.xml", {"a/pom.xml": pom()})
        self.refused("not a POM", "<other/>")

    def test_what_is_not_copied(self):
        listing = self.read(pom(
            "<name>evil</name><distributionManagement><repository><url>evil</url></repository></distributionManagement>"
            f"<build><directory>evil</directory><plugins><plugin>{artifact()}<configuration><executable>evil</executable></configuration>"
            "<executions><execution><goals><goal>evil</goal></goals></execution></executions></plugin></plugins></build>"
            f"<profiles><profile><id>evil</id>{dependency('evil')}</profile></profiles>"))
        self.assertNotIn("evil", str(listing))
        self.assertIn("profiles", listing.notes[0])

    def test_all_text_of_the_project_is_in_the_list(self):
        more = "<type>mark4</type><classifier>mark5</classifier><exclusions><exclusion><groupId>mark6</groupId><artifactId>mark7</artifactId>" \
               "</exclusion></exclusions>"
        head = "<groupId>mark8</groupId><artifactId>mark9</artifactId><version>mark10</version><packaging>mark11</packaging>"
        listing = self.read(pom(
            "<properties><mark12>mark13</mark12></properties>" + dependency("mark1", "mark2", "mark3.${mark12}", more)
            + f"<build><plugins><plugin>{artifact('mark14', 'mark15', 'mark16')}{dependency('mark17', 'mark18', 'mark19')}</plugin></plugins></build>",
            head))
        marks = set(re.findall("mark[0-9]+", str(listing.project)))
        self.assertEqual(marks, {f"mark{number}" for number in range(1, 20)} - {"mark12"})
        self.assertEqual(marks, set(re.findall("mark[0-9]+", str(rows(listing.project)))))
