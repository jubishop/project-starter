"""Run bin/build-server with stand-ins for Swift and the network, and bin/smoke-server on a stand-in for an app's server.
The app-sync workflow runs both on real ones, as smoke-samples says. test_check_server.py runs bin/check-server, which
needs the ios-app bundle that these adopters lack."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_run_swift import CRASH, CRASHES, PLANNING

ROOT = Path(__file__).resolve().parents[3]
BUNDLE = ROOT / "bundles/app-sync"
RELEASE = "Swift version 6.4.4 (swift-6.4.4-RELEASE)\nTarget: x86_64-unknown-linux-gnu\n"
XCODE = "Apple Swift version 6.4.4 (swiftlang-6.4.4.3.6 clang-2100.5.3.3)\nTarget: arm64-apple-macosx27.0.0\n"
SWIFT = """#!{python}
import json, os, pathlib, signal, sys
arguments, scratch = sys.argv[1:], pathlib.Path(".build/server-static")
installed, crashes = (pathlib.Path(__file__).with_name(name) for name in ("installed.json", "crashes.json"))
# How many more times to crash, by the last argument of the command that does, and the text to print first.
left = json.loads(crashes.read_text()) if crashes.exists() else {{}}
if arguments == ["--version"]:
    print(os.environ["FAKE_SWIFT_VERSION"], end="")
elif arguments == ["sdk", "list"]:
    print(os.environ.get("FAKE_SWIFT_SDKS", "swift-6.4.4-RELEASE_static-linux-0.1.0"))
elif arguments[:2] == ["sdk", "install"]:
    # It can't download, so a URL fails here.
    installed.write_text(json.dumps([arguments[2], pathlib.Path(arguments[2]).read_text()]))
elif left.get(arguments[-1]):
    left[arguments[-1]] -= 1
    crashes.write_text(json.dumps(left))
    print(left["text"], flush=True)
    os.kill(os.getpid(), signal.SIGSEGV)
elif "--show-bin-path" in arguments:
    print(scratch.resolve() / "release")
else:
    (scratch / "release").mkdir(parents=True, exist_ok=True)
    (scratch / "release" / arguments[arguments.index("--product") + 1]).write_text(json.dumps(arguments))
    print(os.environ.get("FAKE_SWIFT_SAYS", "Build complete!"))
    sys.exit(int(os.environ.get("FAKE_SWIFT_STATUS", 0)))
"""
# Python loads this as it starts, so that build-server gets the replies of network.json, by URL, and nothing else. The
# connection of a null reply closes before its end.
NETWORK = """import http.client, io, json, pathlib, urllib.error, urllib.request

class CutShort(io.BytesIO):
    def read(self, *_):
        raise http.client.IncompleteRead(b"", 5)

def urlopen(url, timeout=None):
    replies = json.loads(pathlib.Path(__file__).with_name("network.json").read_text())
    if url not in replies:
        raise urllib.error.URLError("the test has no reply for " + url)
    return CutShort() if replies[url] is None else io.BytesIO(replies[url].encode())

urllib.request.urlopen = urlopen
"""
RELEASES = "https://www.swift.org/api/v1/install/releases.json"
SDK = "swift-6.4.4-RELEASE_static-linux-0.1.0.artifactbundle.tar.gz"
SETTINGS = {
    "name": "Chores", "serverPackage": "backend", "serverProduct": "chores-server",
    "smokeTest": {
        "member": "1A000000-0000-4000-8000-000000000000",
        "record": {"type": "task", "id": "3c000000-0000-4000-8000-000000000000",
                   "fields": {"title": "Call the plumber", "list": "1A000000-0000-4000-8000-000000000000",
                              "private": True}},
        "photoField": "photo",
    },
}
# What the stand-in server gets wrong, and what the smoke test says of it, beginning with the three that take longest.
FAULTS = {
    "never answers": "The server didn't answer within 30 seconds of its start.\nThe server's log:\nStarting.",
    "keeps waiting": "The server didn't stop within 10 seconds of SIGTERM.",
    "wakes no one": "A held pull that a push should answer answered 200 after ",
    "doesn't start": "The server exited with status 1 as it started.\nThe server's log:\nCHORES_OWNER is required.",
    "crashes": "The server was ended by SIGKILL as it started.\nThe server's log:\n",
    "takes any key": "GET /v1/changes answered 200, not 401",
    "takes any member": "GET /v1/changes answered 200, not 403",
    "rejects records": "The push was rejected: ",
    "loses photos": " answered 404, not 200",
    "cuts photos": "The downloaded photo differs from the upload.",
    "breaks off": "IncompleteRead(0 bytes read, 5 more expected)\nThe server's log:\n",
    "repeats itself": " answered 200, not 304",
    "never waits": "A pull held for a second answered 304 after ",
    "stops badly": "The server exited with status 3.",
    "can't rotate": "rotate-feed exited with status 1:\nthere is no database",
    "keeps its feeds": " answered 200, not 410",
    "loses records": "A pull should hold the task 3C000000-0000-4000-8000-000000000000 alone, but returned ",
}


class ServerCommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="app sync ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1",
                        PATH=f"{self.work}{os.pathsep}{os.environ['PATH']}", FAKE_SWIFT_VERSION=RELEASE)
        self.repo = self.adopter("adopter", SETTINGS)

    def adopter(self, name, settings):
        """Return a folder holding what an adopter's commands need: themselves, and the bundle's settings."""
        repo = self.work / name
        shutil.copytree(BUNDLE / "files/bin", repo / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        for module in ("_checks.py", "_knowledge.py"):
            shutil.copy2(ROOT / "starter/bin" / module, repo / "bin")
        (repo / ".project-starter.json").write_text(json.dumps({"bundles": {"app-sync": settings}}))
        return repo

    def executable(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
        return path

    def server(self, repo):
        """Put the stand-in server where bin/build-server puts the real one, with this repository's tests to import."""
        return self.executable(repo / ".build/server/chores-server",
                               f"#!{sys.executable}\nimport sys\nsys.path.append({str(ROOT / 'tests')!r})\n"
                               + (BUNDLE / "tests/fake_server.py").read_text())

    def run_command(self, name, *arguments, repo=None, **env):
        repo = repo or self.repo
        return subprocess.run([sys.executable, str(repo / "bin" / name), *arguments], cwd=self.work,
                              env={**self.env, **env}, text=True, capture_output=True)

    def git(self, *arguments):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *arguments],
                              cwd=self.repo, env=self.env, check=True, text=True, capture_output=True).stdout

    def commit(self):
        """Give the adopter's checkout the revision that a finished build names."""
        self.git("init", "--quiet")
        (self.repo / ".gitignore").write_text(".build/\n")
        self.git("add", ".")
        self.git("commit", "--quiet", "--message", "Start")

    def build(self, network=None, **env):
        self.executable(self.work / "swift", SWIFT.format(python=sys.executable))
        python = self.work / "python"
        python.mkdir(exist_ok=True)
        (python / "sitecustomize.py").write_text(NETWORK)
        (python / "network.json").write_text(json.dumps(network or {}))
        return self.run_command("build-server", PYTHONPATH=str(python), **env)

    def build_without_sdk(self, archive):
        """Build with no SDK installed, where swift.org lists one whose archive holds "the SDK" and serves `archive`."""
        release = {"tag": "swift-6.4.4-RELEASE", "platforms": [
            {"platform": "static-sdk", "version": "0.1.0", "checksum": hashlib.sha256(b"the SDK").hexdigest()}]}
        return self.build(FAKE_SWIFT_SDKS="swift-6.4.3-RELEASE_static-linux-0.1.0", network={
            RELEASES: json.dumps([release]),
            f"https://download.swift.org/swift-6.4.4-release/static-sdk/swift-6.4.4-RELEASE/{SDK}": archive})

    def test_it_builds_the_settings_product_and_names_its_revision(self):
        self.commit()
        built = self.build()
        self.assertEqual(built.returncode, 0, built.stderr)
        output = self.repo / ".build/server"
        self.assertEqual({path.name for path in output.iterdir()}, {"chores-server", "REVISION"})
        arguments = json.loads((output / "chores-server").read_text())
        for option, value in (("--package-path", "backend"), ("--swift-sdk", "x86_64-swift-linux-musl"),
                              ("--configuration", "release")):
            self.assertEqual(arguments[arguments.index(option) + 1], value)
        revision = self.git("rev-parse", "HEAD")
        self.assertEqual((output / "REVISION").read_text(), revision)
        (self.repo / "backend").mkdir()
        (self.repo / "backend/new.swift").touch()
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual((output / "REVISION").read_text(), revision.strip() + "-dirty\n")

    def test_a_build_that_fails_or_warns_leaves_no_binary(self):
        output = self.server(self.repo).parent
        failed = self.build(FAKE_SWIFT_SAYS="error: no such module", FAKE_SWIFT_STATUS="1")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("The build failed with status 1.", failed.stderr)
        self.assertFalse(output.exists())
        warned = self.build(FAKE_SWIFT_SAYS="main.swift:1:1: warning: unused")
        self.assertEqual(warned.returncode, 1)
        self.assertIn("The build reported 1 warning(s).", warned.stderr)
        self.assertFalse(output.exists())
        # Or the next build would reuse its output, say nothing, and pass.
        scratch = self.repo / ".build/server-static"
        self.assertFalse(scratch.exists())
        both = self.build(FAKE_SWIFT_SAYS="main.swift:1:1: warning: unused\nerror: no such module",
                          FAKE_SWIFT_STATUS="1")
        self.assertIn("The build failed with status 1.", both.stderr)
        self.assertFalse(scratch.exists())

    @CRASHES
    def test_it_builds_though_swiftpm_crashes_once_as_it_plans_and_once_as_it_names_the_folder(self):
        self.commit()
        crashes = self.work / "crashes.json"
        crashes.write_text(json.dumps({"text": PLANNING + CRASH, "--strip-debug": 1, "--show-bin-path": 1}))
        built = self.build()
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertEqual(built.stdout.count("Running it again (2 of 3)."), 2, built.stdout)
        self.assertTrue((self.repo / ".build/server/chores-server").exists())
        crashes.write_text(json.dumps({"text": PLANNING + CRASH, "--show-bin-path": 3}))
        failed = self.build()
        self.assertEqual(failed.returncode, 1)
        self.assertIn(CRASH, failed.stderr)

    def test_it_downloads_a_missing_sdk_for_swift_to_install(self):
        self.commit()
        built = self.build_without_sdk("the SDK")
        self.assertEqual(built.returncode, 0, built.stderr)
        path, archive = json.loads((self.work / "installed.json").read_text())
        # Swift unpacks it by its name.
        self.assertEqual((Path(path).name, archive), (SDK, "the SDK"))
        self.assertFalse(Path(path).exists())
        self.assertTrue((self.repo / ".build/server/chores-server").exists())

    def test_it_refuses_an_sdk_whose_checksum_differs(self):
        refused = self.build_without_sdk("half the S")
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"not the {hashlib.sha256(b'the SDK').hexdigest()} that swift.org lists", refused.stderr)
        self.assertFalse((self.work / "installed.json").exists())

    def test_a_list_of_sdks_that_breaks_off_fails_the_build_with_one_line(self):
        broken = self.build(FAKE_SWIFT_SDKS="", network={RELEASES: None})
        self.assertEqual((broken.returncode, broken.stderr), (1, "IncompleteRead(0 bytes read, 5 more expected)\n"))

    def test_it_refuses_xcodes_toolchain(self):
        refused = self.build(FAKE_SWIFT_VERSION=XCODE)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("not Xcode's", refused.stderr)

    def test_each_command_names_the_settings_it_lacks(self):
        bare = self.adopter("bare", {})
        self.assertIn("serverPackage, serverProduct", self.run_command("build-server", repo=bare).stderr)
        self.assertIn("name, serverProduct, smokeTest", self.run_command("smoke-server", repo=bare).stderr)
        partial = self.adopter("partial", {**SETTINGS, "smokeTest": {"member": "1A", "record": {"type": "task"}}})
        refused = self.run_command("smoke-server", repo=partial)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("needs a member and a record with its type, id, and fields", refused.stderr)

    def test_the_mac_check_names_the_bundle_it_needs(self):
        refused = self.run_command("check-server")
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(refused.stderr, "bin/check-server needs Project Starter's ios-app bundle, which has "
                                         "_ios_app.py; enable it with bin/sync --bundle ios-app.\n")

    def test_a_server_whose_feeds_differ_passes(self):
        unbuilt = self.run_command("smoke-server")
        self.assertEqual(unbuilt.returncode, 1)
        self.assertIn("build it with bin/build-server", unbuilt.stderr)
        self.server(self.repo)
        passed = self.run_command("smoke-server")
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("held pulls, and a photo.", passed.stdout)
        # Another binary, such as one built for this machine.
        moved = (self.repo / ".build/server/chores-server").rename(self.work / "native")
        self.assertEqual(self.run_command("smoke-server", str(moved)).returncode, 0)

    def test_it_catches_each_fault(self):
        def smoke(fault):
            index = list(FAULTS).index(fault)
            test = {**SETTINGS["smokeTest"], "environment": {"CHORES_FAULT": fault}}
            repo = self.adopter(f"fault {index}", {**SETTINGS, "smokeTest": test})
            self.server(repo)
            return self.run_command("smoke-server", repo=repo)

        # Three take half a minute, nearly all of it waiting, and the rest fit beside them. More at once would end no
        # sooner, and more often have two servers start at one time on the same free port.
        with ThreadPoolExecutor(4) as pool:
            results = dict(zip(FAULTS, pool.map(smoke, FAULTS)))
        for fault, message in FAULTS.items():
            with self.subTest(fault):
                self.assertEqual(results[fault].returncode, 1, results[fault].stdout)
                self.assertIn(message, results[fault].stderr)
                self.assertNotIn("Traceback", results[fault].stderr)


if __name__ == "__main__":
    unittest.main()
