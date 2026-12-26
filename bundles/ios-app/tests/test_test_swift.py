"""Check that each run of test-swift tests on a Simulator of its own and leaves none behind.

Copies of test-swift run in checkouts of their own against fake xcrun, xcodebuild, and swift commands, which keep the
Simulators in a JSON file, replaced whole so the tests can read it at any time. The fake xcodebuild boots the
Simulator it tests on and fails when another run has it booted. A fake crash_text.py crashes nothing; test_crash_text.py
tests the real one.
"""

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from ios_fixture import HANG_GUARD, write_tool

ROOT = Path(__file__).resolve().parents[3]
TEST_SWIFT = "bundles/ios-app/tests/test-swift"
STOPS = "bundles/ios-app/files/bin/_ios_stops.py"
CRASH_TEXT = '''
import os


def run(package, cache):
    if "FAKE_LEAK" in os.environ:
        raise RuntimeError("With .drop, the text arrived.")
    print("Crashed " + package.name + ".", flush=True)
'''
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-0"
# A Simulator that no run of test-swift made, which every run must leave alone.
FOREIGN = {"name": "iPhone 18 Pro", "udid": "FOREIGN-UDID", "state": "Shutdown"}
# The Simulator every run shared before each had its own, which a run deletes unless a run of that version is using it.
SHARED = {"name": "Project Starter Swift tests", "udid": "SHARED-UDID", "state": "Shutdown"}

XCRUN = r'''
import fcntl, json, os, sys, time, uuid
path = os.environ["FAKE_SIMULATORS"]
args = sys.argv[1:]
if args[:1] != ["simctl"]:
    sys.exit("unexpected xcrun call: " + " ".join(args))
args = args[1:]


def hold(name):
    # Make the file FAKE_HOLD_<name> names, with .started added, then wait until the test makes the file itself.
    release = os.environ.get("FAKE_HOLD_" + name)
    if release:
        open(release + ".started", "w").close()
        deadline = time.monotonic() + HANG_GUARD
        while not os.path.exists(release) and time.monotonic() < deadline:
            time.sleep(0.05)


if args[0] == "delete":
    hold("delete")
with open(path + ".lock", "w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with open(path) as stream:
        state = json.load(stream)
    devices = state["devices"]
    if args[0] == "list" and "runtimes" in args:
        print(json.dumps({"runtimes": [{
            "platform": "iOS", "version": "27.0", "name": "iOS 27.0", "isAvailable": True,
            "identifier": "''' + RUNTIME + '''", "supportedDeviceTypes": [
                {"productFamily": "iPhone", "name": "iPhone 18 Pro",
                 "identifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro"},
                {"productFamily": "iPad", "name": "iPad Pro 13-inch (M6)",
                 "identifier": "com.apple.CoreSimulator.SimDeviceType.iPad-Pro-13-inch-M6"}]}]}))
    elif args[0] == "list" and "devices" in args:
        print(json.dumps({"devices": {"''' + RUNTIME + '''": [dict(device, isAvailable=True) for device in devices]}}))
    elif args[0] == "create":
        udid = str(uuid.uuid4()).upper()
        devices.append({"name": args[1], "udid": udid, "state": "Shutdown"})
        print(udid)
    elif args[0] in ("shutdown", "delete"):
        found = [device for device in devices if device["udid"] == args[1]]
        if not found:
            sys.exit("Invalid device: " + args[1])
        if args[0] == "delete":
            devices.remove(found[0])
        else:
            found[0]["state"] = "Shutdown"
    else:
        sys.exit("unexpected simctl call: " + " ".join(args))
    with open(path + ".new", "w") as stream:
        json.dump(state, stream)
    os.replace(path + ".new", path)
if args[0] == "create":
    hold("create")
'''

XCODEBUILD = r'''
import fcntl, json, os, signal, sys, time
path = os.environ["FAKE_SIMULATORS"]
args = sys.argv[1:]


def stop(number, frame):
    time.sleep(float(os.environ.get("FAKE_STOP_SECONDS", "0")))
    sys.exit(130)


signal.signal(signal.SIGINT, stop)
udid = args[args.index("-destination") + 1].rpartition("id=")[2]


def update(change):
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path) as stream:
            state = json.load(stream)
        found = [device for device in state["devices"] if device["udid"] == udid]
        problem = change(state, found[0] if found else None)
        with open(path + ".new", "w") as stream:
            json.dump(state, stream)
        os.replace(path + ".new", path)
        return problem


def boot(state, device):
    if device is None:
        return "No Simulator has the UDID " + udid
    if device["state"] == "Booted":
        return "Another test run is using Simulator " + device["name"]
    device["state"] = "Booted"
    state["tested"].append({"name": device["name"], "udid": udid, "package": os.path.basename(os.getcwd())})


# As SwiftPM can, refuse to drop the packages resolved for another package.
packages = args[args.index("-clonedSourcePackagesDirPath") + 1]
if os.path.exists(packages):
    sys.exit("repository in " + packages + " has uncommitted changes")
os.makedirs(packages)
problem = update(boot)
if problem:
    sys.exit(problem)
time.sleep(float(os.environ.get("FAKE_TEST_SECONDS", "0")))
update(lambda state, device: device and device.update(state="Shutdown"))
sys.exit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
'''


# Notes the package tested on the Mac beside those tested on a Simulator.
SWIFT = r'''
import json, os, sys
assert sys.argv[1] == "test", sys.argv
path = os.environ["FAKE_SIMULATORS"]
with open(path) as stream:
    state = json.load(stream)
state["tested"].append({"name": "Mac", "package": os.path.basename(os.getcwd())})
with open(path, "w") as stream:
    json.dump(state, stream)
sys.exit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
'''


class TestSwiftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ios-app test-swift ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        fake = self.work / "fake"
        fake.mkdir()
        write_tool(fake, "xcrun", XCRUN)
        write_tool(fake, "xcodebuild", XCODEBUILD)
        write_tool(fake, "swift", SWIFT)
        self.simulators = self.work / "simulators.json"
        self.simulators.write_text(json.dumps({"devices": [FOREIGN], "tested": []}))
        self.env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_SIMULATORS": str(self.simulators), "PYTHONDONTWRITEBYTECODE": "1"}
        self.runs = []
        self.addCleanup(self.stop_runs)
        # A run would inherit a signal this suite ignores, SIGHUP under nohup or SIGINT in a shell's background job; it
        # starts with the default for one handled here.
        for number, handler in ((signal.SIGHUP, lambda *_: None), (signal.SIGINT, signal.default_int_handler)):
            self.addCleanup(signal.signal, number, signal.signal(number, handler))

    def stop_runs(self):
        """Kill each run's process group, which holds any fake xcodebuild a run left running."""
        for run in self.runs:
            try:
                os.killpg(run.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS refuses a group whose processes have all ended.
                pass
            run.communicate()

    def copy(self, checkout, *names):
        for name in names:
            path = self.work / checkout / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, path)

    def add_package(self, checkout, bundle, name, platforms=".iOS(.v26)"):
        package = self.work / checkout / "bundles" / bundle / "tests" / name / "Package.swift"
        package.parent.mkdir(parents=True)
        package.write_text(f"// swift-tools-version: 6.4\nplatforms: [{platforms}]\n")

    def start(self, checkout, command=TEST_SWIFT, *args, **env):
        """Start test-swift, or a command that runs it, from a checkout of its own that holds one test package."""
        self.copy(checkout, TEST_SWIFT, STOPS)
        (self.work / checkout / TEST_SWIFT).with_name("crash_text.py").write_text(CRASH_TEXT)
        self.add_package(checkout, "ios-app", "SomeTests")
        run = subprocess.Popen([sys.executable, str(self.work / checkout / command), *args], env={**self.env, **env},
                               text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.runs.append(run)
        return run

    def wait_for(self, path, run):
        deadline = time.monotonic() + HANG_GUARD
        while not Path(path).exists():
            if run.poll() is not None:
                self.fail(f"test-swift ended before {path}: " + self.finish(run)[1])
            self.assertLess(time.monotonic(), deadline, f"test-swift never made {path}")
            time.sleep(0.05)

    def finish(self, run):
        stdout, stderr = run.communicate(timeout=HANG_GUARD)
        return run.returncode, stdout + stderr

    def state(self):
        return json.loads(self.simulators.read_text())

    def wait_until_testing(self, count, run):
        """Wait until count runs have started testing, the last of them run."""
        deadline = time.monotonic() + HANG_GUARD
        while len(self.state()["tested"]) < count:
            if run.poll() is not None:
                self.fail("test-swift ended before testing: " + self.finish(run)[1])
            self.assertLess(time.monotonic(), deadline, "test-swift never started testing")
            time.sleep(0.05)

    def test_concurrent_checkouts_each_test_on_a_simulator_of_their_own_and_delete_it(self):
        runs = [self.start(checkout, FAKE_TEST_SECONDS="1") for checkout in ("first", "second")]
        for run in runs:
            status, output = self.finish(run)
            self.assertEqual(status, 0, output)
        tested = self.state()["tested"]
        self.assertEqual(len({simulator["udid"] for simulator in tested}), 2, tested)
        self.assertEqual(sorted(checkout for checkout in ("first", "second") for simulator in tested
                                if checkout in simulator["name"]), ["first", "second"], tested)
        self.assertEqual(self.state()["devices"], [FOREIGN])

    def test_a_run_tests_every_bundles_packages_or_only_those_of_the_bundles_named(self):
        self.add_package("checkout", "clip-art", "OtherTests")
        for args, packages, crashes in (((), ["OtherTests", "SomeTests"], 1), (("ios-app",), ["SomeTests"], 1),
                                        (("clip-art",), ["OtherTests"], 0)):
            with self.subTest(args):
                self.simulators.write_text(json.dumps({"devices": [FOREIGN], "tested": []}))
                shutil.rmtree(self.work / "checkout/bundles/ios-app", ignore_errors=True)
                status, output = self.finish(self.start("checkout", TEST_SWIFT, *args))
                self.assertEqual(status, 0, output)
                self.assertEqual([run["package"] for run in self.state()["tested"]], packages)
                self.assertEqual(output.count("Crashed CrashText."), crashes, output)
        shutil.rmtree(self.work / "checkout/bundles/ios-app")
        status, output = self.finish(self.start("checkout", TEST_SWIFT, "vps-service"))
        self.assertEqual(status, 2, output)
        self.assertIn("Bundles with Swift package tests: clip-art, ios-app", output)

    def test_a_package_for_the_mac_alone_runs_there_and_needs_no_simulator(self):
        self.add_package("checkout", "app-sync", "PhoneTests", ".iOS(.v26), .macOS(.v26)")
        self.add_package("checkout", "app-sync", "ServerTests", ".macOS(.v26)")
        status, output = self.finish(self.start("checkout", TEST_SWIFT, "app-sync"))
        self.assertEqual(status, 0, output)
        self.assertEqual([(run["package"], run["name"] == "Mac") for run in self.state()["tested"]],
                         [("ServerTests", True), ("PhoneTests", False)])
        self.assertIn("Swift package tests passed on the Mac: ServerTests; for iOS in the Simulator: PhoneTests.", output)
        shutil.rmtree(self.work / "checkout/bundles")
        self.add_package("checkout", "app-sync", "ServerTests", ".macOS(.v26)")
        status, output = self.finish(self.start("checkout", TEST_SWIFT, "app-sync", FAKE_TEST_STATUS="1"))
        self.assertEqual(status, 1, output)
        self.assertNotIn("Created Simulator", output)
        self.assertNotIn("passed", output)

    def test_each_package_starts_without_the_packages_resolved_for_another(self):
        # A killed run leaves its packages, and this run's first package leaves its own for the second.
        self.add_package("checkout", "clip-art", "OtherTests")
        resolved = self.work / "checkout/.cache/swift/SourcePackages"
        resolved.mkdir(parents=True)
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertEqual(len(self.state()["tested"]), 2, output)
        self.assertFalse(resolved.exists())

    def test_a_failed_run_deletes_its_simulator(self):
        status, output = self.finish(self.start("checkout", FAKE_TEST_STATUS="65"))
        self.assertNotEqual(status, 0, output)
        self.assertEqual(len(self.state()["tested"]), 1)
        self.assertEqual(self.state()["devices"], [FOREIGN])

    def test_a_run_fails_when_a_real_crash_sends_its_text(self):
        status, output = self.finish(self.start("checkout", FAKE_LEAK="1"))
        self.assertEqual(status, 1, output)
        self.assertIn("With .drop, the text arrived.", output)
        self.assertEqual(self.state()["devices"], [FOREIGN])

    def test_a_run_deletes_the_simulators_of_killed_runs_but_not_of_running_ones(self):
        killed = self.start("killed", FAKE_TEST_SECONDS=str(HANG_GUARD))
        self.wait_until_testing(1, killed)
        os.killpg(killed.pid, signal.SIGKILL)
        killed.communicate(timeout=HANG_GUARD)
        running = self.start("running", FAKE_TEST_SECONDS=str(HANG_GUARD))
        self.wait_until_testing(2, running)
        status, output = self.finish(self.start("finished"))
        self.assertEqual(status, 0, output)
        running_simulator = self.state()["tested"][1]
        self.assertEqual({device["udid"] for device in self.state()["devices"]},
                         {FOREIGN["udid"], running_simulator["udid"]})
        # A terminated run stops its tests and deletes its Simulator too.
        running.terminate()
        status, output = self.finish(running)
        self.assertNotEqual(status, 0, output)
        self.assertEqual([device["udid"] for device in self.state()["devices"]], [FOREIGN["udid"]])

    def test_a_closed_terminal_or_ctrl_c_deletes_the_simulator_whatever_stop_follows(self):
        for number in (signal.SIGHUP, signal.SIGINT):
            with self.subTest(number.name):
                self.simulators.write_text(json.dumps({"devices": [FOREIGN], "tested": []}))
                delete = self.work / f"{number.name}-delete"
                run = self.start(number.name, FAKE_TEST_SECONDS=str(HANG_GUARD), FAKE_HOLD_delete=str(delete))
                self.wait_until_testing(1, run)
                os.killpg(run.pid, number)
                self.wait_for(f"{delete}.started", run)
                for second in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                    os.killpg(run.pid, second)
                    time.sleep(0.2)
                delete.touch()
                status, output = self.finish(run)
                self.assertEqual(status, 130, output)
                self.assertEqual(self.state()["devices"], [FOREIGN], output)

    def test_a_stop_while_simctl_creates_the_simulator_deletes_it(self):
        create = self.work / "create"
        run = self.start("checkout", FAKE_HOLD_create=str(create))
        self.wait_for(f"{create}.started", run)
        os.killpg(run.pid, signal.SIGINT)
        time.sleep(0.2)
        create.touch()
        status, output = self.finish(run)
        self.assertEqual(status, 130, output)
        self.assertEqual(self.state(), {"devices": [FOREIGN], "tested": []}, output)

    def test_ctrl_c_on_bin_check_lets_the_swift_tests_delete_their_simulator(self):
        checkout = self.work / "checkout"
        self.copy("checkout", "bin/check", "bin/sync", ".github/workflows/check.yml", TEST_SWIFT, STOPS)
        (checkout / "bundles/ios-app/bundle.json").write_text('{"description": "A sample bundle."}\n')
        self.add_package("checkout", "clip-art", "OtherTests")
        (checkout / "bundles/clip-art/bundle.json").write_text(
            '{"description": "Another bundle.", "gitignore": [".build/"]}\n')
        shutil.copytree(ROOT / "starter", checkout / "starter", ignore=shutil.ignore_patterns("__pycache__", ".cache"))
        (checkout / "docs").mkdir()
        (checkout / "docs/README.md").write_text("# Design\n")
        for tests in ("tests", "bundles/clip-art/tests", "bundles/ios-app/tests"):
            (checkout / tests).mkdir(parents=True, exist_ok=True)
            (checkout / tests / "test_one.py").write_text(
                "import unittest\n\n\nclass OneTests(unittest.TestCase):\n    def test_one(self):\n        pass\n")
        # Only one bundle's test package differs from origin's default branch, so bin/check runs its Swift tests but not
        # the other bundle's or its real-QMD smoke check, and it runs none of them in GitHub Actions.
        self.env = {key: value for key, value in self.env.items() if not key.startswith(("GIT_", "GITHUB_"))}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for args in (("init", "--quiet"), ("add", "--all"),
                     ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet",
                      "--message", "Fixture"), ("update-ref", "refs/remotes/origin/HEAD", "HEAD")):
            subprocess.run(["git", *args], cwd=checkout, env=self.env, check=True)
        run = self.start("checkout", "bin/check", FAKE_TEST_SECONDS=str(HANG_GUARD), FAKE_STOP_SECONDS="2")
        self.wait_until_testing(1, run)
        os.killpg(run.pid, signal.SIGINT)
        status, output = self.finish(run)
        self.assertEqual(status, -signal.SIGINT, output)
        self.assertIn("The Swift packages of ios-app changed", output)
        self.assertIn("test-swift stopped before it finished.", output)
        self.assertEqual(self.state()["devices"], [FOREIGN], output)

    def test_a_run_deletes_the_shared_simulator_of_earlier_versions_but_no_other(self):
        similar = dict(FOREIGN, name="Project Starter Swift tests 2", udid="SIMILAR-UDID")
        self.simulators.write_text(json.dumps({"devices": [FOREIGN, SHARED, similar], "tested": []}))
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertIn("Deleted Simulator Project Starter Swift tests, which an earlier run left behind.", output)
        self.assertEqual(self.state()["devices"], [FOREIGN, similar])

    def test_a_run_leaves_the_shared_simulator_while_a_run_of_an_earlier_version_tests_on_it(self):
        booted = dict(SHARED, state="Booted")
        self.simulators.write_text(json.dumps({"devices": [FOREIGN, booted], "tested": []}))
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertEqual(self.state()["devices"], [FOREIGN, booted])


if __name__ == "__main__":
    unittest.main()
