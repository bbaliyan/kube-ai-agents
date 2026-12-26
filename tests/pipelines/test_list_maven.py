"""The list step for Maven: each row of the table in the README of the pipelines, and hostile files."""

import re

from support import TestCase
from task_tools import maven
from task_tools.errors import Refused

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

    def items(self, listing, kind):
        return [(item["file"], item["name"], item["version"]) for item in listing.items if item["kind"] == kind]

    def test_a_parent_from_the_registry(self):
        parent = f"<parent>{artifact('org.springframework.boot', 'starter', '3.5.0')}<relativePath/></parent>"
        for text in (parent, parent.replace("<relativePath/>", "")):
            listing = self.read(pom(text))
            self.assertEqual(self.items(listing, "parent"), [("pom.xml", "org.springframework.boot:starter", "3.5.0")])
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
        self.assertIn("core/src/test/java/TaskStubTest.java", listing.project)
        self.assertNotIn("src/test/java/TaskStubTest.java", listing.project)
        self.assertEqual(listing.notes, ["other/pom.xml is no module, so its packages are not part of the list"])
        for path in ("../outside", "/etc", "a b", "absent"):
            with self.subTest(path=path):
                self.refused("not in the repo|has no", pom(f"<modules><module>{path}</module></modules>"))
                self.refused("not in the repo|has no", pom(f"<parent>{artifact()}<relativePath>{path}</relativePath></parent>"))

    def test_versions(self):
        for version in ("1.0.0", "[1.0,2.0)", "2.0-rc-1", "1.0.0.Final"):
            self.assertEqual(self.items(self.read(pom(dependency(version=version))), "dependency"), [("pom.xml", "org.example:lib", version)])
        bom = f"<dependencyManagement>{dependency(more='<type>pom</type><scope>import</scope>')}</dependencyManagement>"
        listing = self.read(pom(bom + "<dependencies><dependency><groupId>a</groupId><artifactId>b</artifactId></dependency></dependencies>"))
        self.assertEqual(self.items(listing, "managed"), [("pom.xml", "org.example:lib", "1.0.0 type=pom scope=import")])
        self.assertEqual(self.items(listing, "dependency"), [("pom.xml", "a:b", "")])

    def test_a_property(self):
        body = "<properties><lib.version>${major}.1</lib.version><major>2</major><jackson.version>2.19.0</jackson.version>" \
               "<exec.executable>evil</exec.executable><evil.version>sh -c evil</evil.version></properties>"
        listing = self.read(pom(body + dependency(version="${lib.version}")))
        self.assertEqual(
            self.items(listing, "property"), [("pom.xml", "lib.version", "${major}.1"), ("pom.xml", "major", "2"), ("pom.xml", "jackson.version", "2.19.0")])
        self.assertNotIn("evil", str(listing))
        self.read(pom(dependency("${project.groupId}", version="${project.version}")))
        for name in ("env.HOME", "user.home", "settings.localRepository", "absent"):
            with self.subTest(name=name):
                self.refused("which no POM of the repo sets", pom(dependency(version=f"${{{name}}}")))
        self.refused("which no POM of the repo sets", pom("<properties><a>${env.HOME}</a></properties>" + dependency(version="${a}")))
        self.refused("not a plain value", pom("<properties><a>../x</a></properties>" + dependency(version="${a}")))

    def test_exclusions(self):
        more = "<exclusions><exclusion><groupId>a</groupId><artifactId>*</artifactId></exclusion></exclusions>"
        listing = self.read(pom(dependency(more=more)))
        self.assertEqual(self.items(listing, "exclusion"), [("pom.xml", "a:*", "")])
        self.assertIn("<artifactId>*</artifactId>", listing.project["pom.xml"])

    def test_a_dependency_of_a_plugin(self):
        plugin = f"<plugin><artifactId>maven-x-plugin</artifactId><version>3.6.0</version>{dependency()}</plugin>"
        for body in (f"<build><plugins>{plugin}</plugins></build>",
                     f"<build><pluginManagement><plugins>{plugin}</plugins></pluginManagement></build>"):
            listing = self.read(pom(body))
            self.assertEqual(self.items(listing, "plugin dependency"), [("pom.xml", "org.example:lib", "1.0.0")])
            self.assertEqual(listing.project["task-goals.txt"], "org.apache.maven.plugins:maven-x-plugin:help\n")
        self.refused("a property in its name", pom(
            "<properties><p>x</p></properties><build><plugins>" + plugin.replace("maven-x-plugin", "${p}") + "</plugins></build>"))

    def test_refused(self):
        for body, message in (
            ("<repositories><repository/></repositories>", "<repositories>"),
            ("<pluginRepositories/>", "<pluginRepositories>"),
            ("<build><extensions><extension/></extensions></build>", "<extensions>"),
            (f"<build><plugins><plugin>{artifact(more='<extensions>true</extensions>')}</plugin></plugins></build>", "is an extension"),
            (dependency(more="<scope>system</scope>"), "path of the system"),
            (dependency(more="<systemPath>/etc/passwd</systemPath>"), "path of the system"),
            (dependency(version="2.0-SNAPSHOT"), "SNAPSHOT from outside"),
            ("<properties><v>2.0-SNAPSHOT</v></properties>" + dependency(version="${v}"), "SNAPSHOT from outside"),
            (f"<parent>{artifact(version='2.0-SNAPSHOT')}</parent>", "SNAPSHOT from outside"),
            (dependency(name="a/b"), "not a plain value"), (dependency(group="a:b"), "not a plain value"),
            (dependency(version="1.0.0\n<x/>"), "not a plain value"), (dependency(version=""), "not a plain value"),
            (dependency(more="<classifier>a b</classifier>"), "not a plain value"), (dependency(more="<scope>evil</scope>"), "not a plain value"),
            (dependency(more="<version>2</version>"), "there twice"), ("<dependencyManagement/>" * 2, "there twice"),
            ("<packaging>${evil}</packaging>", "not a plain value"),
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
        self.assertEqual(marks, {f"mark{number}" for number in range(1, 20)})
        self.assertEqual(marks, set(re.findall("mark[0-9]+", str(listing.items))))
