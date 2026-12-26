"""The list step for NuGet: each row of the table in the README of the pipelines, and hostile files."""

import re

from support import TestCase
from task_tools import nuget
from task_tools.errors import Refused
from task_tools.listing import rows


def project(items="", properties="<TargetFramework>net10.0</TargetFramework>", sdk="Microsoft.NET.Sdk", more=""):
    return f'<Project Sdk="{sdk}"><PropertyGroup>{properties}</PropertyGroup><ItemGroup>{items}</ItemGroup>{more}</Project>'


def package(name="xunit", version="2.9.3", more=""):
    return f'<PackageReference Include="{name}" Version="{version}" {more}/>'


class NuGet(TestCase):
    def read(self, files):
        files = files if isinstance(files, dict) else {"App.csproj": files}
        return nuget.read({path: text if isinstance(text, bytes) else text.encode() for path, text in files.items()})

    def refused(self, message, files):
        with self.assertRaisesRegex(Refused, message):
            self.read(files)

    def items(self, listing, kind):
        return [(file, value) for file, place, value in rows(listing.project) if place == f"ItemGroup / {kind}"]

    def test_a_reference(self):
        for version in ("2.9.3", "1.0.0-beta.1", "1.0.0.4", "[1.0,2.0)", "[1.0.0]", "(,2.0]", "[1.0, )", "1.2.*", "*"):
            with self.subTest(version=version):
                listing = self.read(project(package(version=version)))
                self.assertEqual(self.items(listing, "PackageReference"), [("App.csproj", f"xunit {version}")])
                self.assertIn(f'<PackageReference Include="xunit" Version="{version}" />', listing.project["App.csproj"])
        element = "<PackageReference Include='xunit'><Version>2.9.3</Version><PrivateAssets>all</PrivateAssets></PackageReference>"
        self.assertIn('Include="xunit" Version="2.9.3" PrivateAssets="all"', self.read(project(element)).project["App.csproj"])

    def test_central_versions_and_shared_properties(self):
        listing = self.read({
            "src/A/A.csproj": project(
                '<PackageReference Include="Dapper" /><PackageReference Include="Npgsql" VersionOverride="9.0.1" />', properties=""),
            "Directory.Build.props": '<Project><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup><ItemGroup>'
                                     '<PackageReference Include="Analyzers" PrivateAssets="all" /></ItemGroup></Project>',
            "Directory.Packages.props": "<Project><PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>"
                                        '</PropertyGroup><ItemGroup><PackageVersion Include="Dapper" Version="2.1.66" /></ItemGroup></Project>'})
        self.assertEqual(self.items(listing, "PackageVersion"), [("Directory.Packages.props", "Dapper 2.1.66")])
        self.assertEqual(self.items(listing, "PackageReference"), [
            ("Directory.Build.props", "Analyzers PrivateAssets=all"),
            ("src/A/A.csproj", "Dapper"), ("src/A/A.csproj", "Npgsql VersionOverride=9.0.1")])
        self.assertIn("<ManagePackageVersionsCentrally>true<", listing.project["Directory.Packages.props"])
        self.assertIn("<TargetFramework>net10.0<", listing.project["Directory.Build.props"])
        self.assertIn('<Project Path="src/A/A.csproj" />', nuget.extra_files(listing.project)["task.slnx"])

    def test_analyzers_and_test_packages(self):
        assets = 'PrivateAssets="all" IncludeAssets="runtime; build; native; contentfiles; analyzers"'
        self.assertIn(assets, self.read(project(package(more=assets))).project["App.csproj"])
        self.refused("PrivateAssets is evil", project(package(more='PrivateAssets="evil"')))

    def test_a_project_reference(self):
        reference = '<ProjectReference Include="..\\Core\\Core.csproj" />'
        listing = self.read({"src/Api/Api.csproj": project(reference), "src/Core/Core.csproj": project()})
        self.assertEqual(self.items(listing, "ProjectReference"), [("src/Api/Api.csproj", "../Core/Core.csproj")])
        self.assertIn('Include="../Core/Core.csproj"', listing.project["src/Api/Api.csproj"])
        for target in ("../../../etc/x.csproj", "/etc/x.csproj", "Absent.csproj", "$(Evil).csproj", ""):
            with self.subTest(target=target):
                self.refused("is not in the repo", project(f'<ProjectReference Include="{target}" />'))

    def test_the_sdks(self):
        for sdk in ("Microsoft.NET.Sdk", "Microsoft.NET.Sdk.Web", "Microsoft.NET.Sdk.Razor", "Microsoft.NET.Sdk.Worker"):
            self.assertIn(f'Sdk="{sdk}"', self.read(project(sdk=sdk)).project["App.csproj"])
        for sdk in ("Evil.Sdk/1.0.0", "Microsoft.NET.Sdk;Evil", "Microsoft.NET.Sdk/9.0.0", ""):
            with self.subTest(sdk=sdk):
                self.refused("the SDK", project(sdk=sdk))
        self.refused("the SDK None", "<Project />")
        self.refused("an SDK from a package", project(more='<Sdk Name="Evil" Version="1.0.0" />'))

    def test_a_condition(self):
        condition = "Condition=\"Exists('/etc/passwd')\""
        for text in (
            project(package(more=condition)), project(properties=f"<TargetFramework {condition}>net10.0</TargetFramework>"),
            project(more=f"<ItemGroup {condition}>{package()}</ItemGroup>"),
            project(more=f"<PropertyGroup {condition}><TargetFramework>net9.0</TargetFramework></PropertyGroup>"),
            project(more=f"<Choose><When {condition}><ItemGroup>{package()}</ItemGroup></When></Choose>"),
            project(f"<PackageReference Include='x'><Version {condition}>1.0.0</Version></PackageReference>"),
        ):
            with self.subTest(text=text):
                self.refused("condition", text)
        self.read(project(properties=f"<TargetFramework>net10.0</TargetFramework><Optimize {condition}>true</Optimize>"))

    def test_a_property_or_a_function(self):
        for value in ("$(Version)", "$([System.IO.File]::ReadAllText('/etc/passwd'))", "@(Items)", "%(Meta)", "", "evil", "1.0;2.0"):
            with self.subTest(value=value):
                self.refused("not a plain value", project(package(version=value)))
        for name in ("$(Name)", "a;b", "", "../a", "a b", "-a", "_a"):
            with self.subTest(name=name):
                self.refused("not a plain value", project(package(name=name)))
        self.refused("not a plain value", project(properties="<TargetFramework>$(Evil)</TargetFramework>"))
        self.refused("not a plain value", project('<PackageReference Update="xunit" Version="1.0.0" />'))

    def test_what_it_does_not_know(self):
        self.refused("Evil is not supported", project(package(more='Evil="1"')))
        for tag in ("GlobalPackageReference", "PackageDownload", "DotNetCliToolReference"):
            self.refused("is not supported", project(f'<{tag} Include="x" Version="1.0.0" />'))
        self.read(project(package(more='NoWarn="NU1701" GeneratePathProperty="true"')))

    def test_what_is_not_copied(self):
        listing = self.read(project(
            package() + '<Compile Include="evil" /><None Update="evil" />', "<TargetFramework>net10.0</TargetFramework><Evil>evil</Evil>",
            more='<Target Name="evil"><Exec Command="evil" /></Target><Import Project="evil" /><UsingTask TaskName="evil" />'))
        self.assertNotIn("evil", str(listing).lower())

    def test_all_text_of_the_project_is_in_the_list(self):
        listing = self.read(project(
            package("mark1", "1.0.0-mark2", 'VersionOverride="1.0.0-mark3" NoWarn="mark4"'),
            "<TargetFramework>mark5</TargetFramework><RuntimeIdentifiers>mark6;mark7</RuntimeIdentifiers>"))
        marks = set(re.findall("mark[0-9]", str(listing.project)))
        self.assertEqual(marks, {f"mark{number}" for number in (1, 2, 3, 5, 6, 7)})
        self.assertEqual(marks, set(re.findall("mark[0-9]", str(rows(listing.project)))))

    def test_two_projects_in_one_directory(self):
        self.refused("share a lock file", {"A.csproj": project(), "B.csproj": project()})
        self.refused("no project file", {"Directory.Build.props": "<Project />"})

    def test_a_file_that_is_not_plain_xml(self):
        bomb = '<!DOCTYPE a [<!ENTITY b "bbbbbbbbbb"><!ENTITY c "&b;&b;&b;">]><Project Sdk="&c;" />'
        for text, message in (
            (bomb, "a DTD"), (bomb.encode("utf-16"), "a DTD"), ('<!DOCTYPE a SYSTEM "file:///etc/passwd"><Project />', "a DTD"),
            ("<Project", "not valid XML"), (b"\xff\xfe\x00", "not valid XML"), ("", "not valid XML"),
            ('<?xml version="1.0" encoding="evil"?><Project />', "not valid XML"),
            ("<a>" * 100 + "</a>" * 100, "too many elements"), ("<Project>" + "<a/>" * 100_001 + "</Project>", "too many elements"),
            ('<m:Project xmlns:m="x" />', "a prefix"), ("<Other />", "not a project"),
        ):
            with self.subTest(message=message, text=text[:40]):
                self.refused(message, text)
        self.read(b"\xef\xbb\xbf" + project(package()).encode())
