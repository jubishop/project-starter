"""Check that the bundle syncs into an adopter as the code it is, that neither side builds what only the other needs,
and that test-linux sends the container the sources alone."""

import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
BUNDLE = ROOT / "bundles/app-sync"
PACKAGES = BUNDLE / "files/Packages"
PAGE = "docs/app-sync/README.md"
DOCKER = """#!{python}
import json, os, pathlib, sys
record = pathlib.Path(os.environ["FAKE_DOCKER"])
record.with_suffix(".tar").write_bytes(sys.stdin.buffer.read())
record.write_text(json.dumps(sys.argv[1:]))
sys.exit(3)
"""


def sources(package):
    """Return a package's files, without what SwiftPM makes."""
    made = {".build", ".swiftpm", "Package.resolved"}
    return {path.relative_to(PACKAGES).as_posix() for path in (PACKAGES / package).rglob("*")
            if path.is_file() and not made.intersection(path.relative_to(PACKAGES).parts)}


def dependencies(package):
    """Return the names of the packages a manifest depends on."""
    manifest = (PACKAGES / package / "Package.swift").read_text()
    return {re.sub(r"\.git$", "", found.rpartition("/")[2])
            for found in re.findall(r'\.package\((?:path|url): "([^"]+)"', manifest)}


class AppSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="app sync ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()

    def test_it_syncs_each_side_as_production_code_and_the_harness_and_commands_as_checked(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        repo = self.work / "adopter"

        def run(*command, check=True):
            return subprocess.run(command, cwd=repo, env=env, check=check, text=True, capture_output=True)

        repo.mkdir()
        run("git", "init", "--quiet")
        run(str(ROOT / "bin/sync"), "--init", "--bundle", "app-sync", "--ref", "WORKTREE", str(repo))
        manifest = json.loads((repo / ".project-starter.json").read_text())
        production = {"Packages/" + path for package in ("AppSync", "AppSyncServer", "AppSyncPhone")
                      for path in sources(package)}
        self.assertEqual(set(manifest["production"]), production)
        self.assertEqual(set(manifest["checked"]), {"Packages/" + path for path in sources("AppSyncHarness")}
                         | {"bin/build-server", "bin/check-server", "bin/run-swift", "bin/smoke-server"})
        # What building the packages in place makes stays out of the adopter's commits.
        for made in ("Packages/AppSync/Package.resolved", "Packages/AppSyncServer/.build/debug.yaml"):
            run("git", "check-ignore", "--quiet", made)
        # The bundle's page, whose steps an adopter takes, is what its docs index must link.
        unlinked = run("bin/check", "--documents-only", check=False)
        self.assertIn(PAGE + ": active page missing from docs/README.md", unlinked.stderr)
        index = repo / "docs/README.md"
        index.write_text(index.read_text() + "- [Sync](app-sync/README.md): the shared code.\n")
        run("bin/check", "--documents-only")

    def test_neither_side_builds_what_only_the_other_needs(self):
        self.assertEqual(dependencies("AppSync"), set())
        self.assertEqual(dependencies("AppSyncPhone"), {"AppSync", "GRDB.swift"})
        server = dependencies("AppSyncServer")
        self.assertIn("hummingbird", server)
        self.assertFalse(server & {"AppSyncPhone", "AppSyncHarness", "GRDB.swift"}, server)

    def test_linux_gets_the_sources_alone_and_the_containers_status_comes_back(self):
        fake = self.work / "docker"
        fake.write_text(DOCKER.format(python=sys.executable))
        fake.chmod(0o755)
        record = self.work / "call.json"
        env = {**os.environ, "PATH": f"{self.work}{os.pathsep}{os.environ['PATH']}", "FAKE_DOCKER": str(record)}
        result = subprocess.run([sys.executable, "-B", str(BUNDLE / "tests/test-linux")], env=env)
        self.assertEqual(result.returncode, 3)
        call = json.loads(record.read_text())
        self.assertIn("swift:latest", call)
        self.assertIn("--rm", call)
        with tarfile.open(fileobj=io.BytesIO(record.with_suffix(".tar").read_bytes())) as archive:
            names = {entry.name for entry in archive if entry.isfile()}
        for name in ("bundles/app-sync/files/Packages/AppSyncServer/Package.swift",
                     "bundles/app-sync/files/bin/run-swift", "bundles/app-sync/files/bin/smoke-server",
                     "bundles/app-sync/tests/AppSyncServerTests/Package.swift",
                     "bundles/app-sync/tests/smoke-samples", "starter/bin/_checks.py"):
            self.assertIn(name, names)
        self.assertFalse([name for name in names if ".build/" in name or name.endswith("Package.resolved")])


if __name__ == "__main__":
    unittest.main()
