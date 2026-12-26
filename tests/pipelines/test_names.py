"""The names of the manifests and of the lock files."""

from support import Project, TestCase
from task_tools import package_files
from task_tools.errors import Refused
from task_tools.git import Repo

# `task-deps` in the images of the stacks must give the same name for these files. Made with:
#   sha256sum B.csproj a/packages.lock.json a.b/packages.lock.json ... | sha256sum, in the C locale.
EXAMPLE = {"a.b/packages.lock.json": "two\n", "a/packages.lock.json": "one\n", "Z/packages.lock.json": "three\n"}
EXAMPLE_NAME = "9b5e7fe6fa53b7578001004c03f1e10f49555c02905917c5bfec67d9e38bbca5"


class Names(TestCase):
    def files(self, files, stack="dotnet", which=1):
        project = Project(self.file("project"), files)
        repo = Repo(self.file("repo"))
        with open(project.base_pack(self.file("pack")), "rb") as pack:
            repo.import_base(pack, project.base)
        return package_files.read_files(repo, project.base, package_files.STACKS[stack][which], 100)

    def test_the_fixed_example(self):
        self.assertEqual(package_files.name_of(self.files(EXAMPLE | {"a/other.json": "x"})), EXAMPLE_NAME)

    def test_no_file_is_the_hash_of_an_empty_input(self):
        self.assertEqual(
            package_files.name_of(self.files({"README.md": "x"})), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_which_files_count(self):
        everything = [
            "package.json", "a/package.json", "package-lock.json", "a/package-lock.json", "xpackage.json", "pom.xml", "a/pom.xml",
            "a.csproj", "b/a.fsproj", "c/a.vbproj", "Directory.Build.props", "d/Directory.Packages.props", "Directory.Build.targets",
            "packages.lock.json", "a/packages.lock.json", ".mvn/checksums/checksums.sha256", "a/.mvn/checksums/checksums.sha256",
        ]
        wanted = {
            ("node", 0): {"package.json", "a/package.json"}, ("node", 1): {"package-lock.json", "a/package-lock.json"},
            ("java", 0): {"pom.xml", "a/pom.xml"}, ("java", 1): {".mvn/checksums/checksums.sha256"},
            ("dotnet", 0): {"a.csproj", "b/a.fsproj", "c/a.vbproj", "Directory.Build.props", "d/Directory.Packages.props"},
            ("dotnet", 1): {"packages.lock.json", "a/packages.lock.json"},
        }
        for (stack, which), files in wanted.items():
            with self.subTest(stack=stack, which=which):
                self.assertEqual(set(self.files(dict.fromkeys(everything, "x"), stack, which)), files)

    def test_refused(self):
        for files, message in (
            ({"package-lock.json": ("other", "120000")}, "not a regular file"),
            ({"a b/package-lock.json": "x"}, "a character that is not allowed"),
            ({"a\nb/package-lock.json": "x"}, "a character that is not allowed"),
            ({"package-lock.json": "x" * 101}, "too large"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(Refused, message):
                self.files(files, "node")

    def test_a_tar_file_of_lock_files(self):
        files = {"b/package-lock.json": b"b", "package-lock.json": b"a"}
        self.assertEqual(package_files.unpack_locks(package_files.pack(files), "node"), files)
        for bad, message in (
            ({"package.json": b"x"}, "no lock file"), ({"../package-lock.json": b"x"}, "not a plain file"),
            ({"/package-lock.json": b"x"}, "not a plain file"),
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(Refused, message):
                package_files.unpack_locks(package_files.pack(bad), "node")
        with self.assertRaisesRegex(Refused, "not valid"):
            package_files.unpack_locks(b"x" * 2000, "node")
