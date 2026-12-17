"""Check that each run of test-swift tests on a Simulator of its own and leaves none behind.

Copies of test-swift run in checkouts of their own against fake xcrun and xcodebuild commands, which keep the
Simulators in a JSON file, replaced whole so the tests can read it at any time. The fake xcodebuild boots the
Simulator it tests on and fails when another run has it booted.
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

TEST_SWIFT = Path(__file__).resolve().parent / "test-swift"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-0"
# A Simulator that no run of test-swift made, which every run must leave alone.
FOREIGN = {"name": "iPhone 18 Pro", "udid": "FOREIGN-UDID", "state": "Shutdown"}
# The Simulator every run shared before each had its own, which a run deletes unless a run of that version is using it.
SHARED = {"name": "Project Starter Swift tests", "udid": "SHARED-UDID", "state": "Shutdown"}

XCRUN = r'''
import fcntl, json, os, sys, uuid
path = os.environ["FAKE_SIMULATORS"]
args = sys.argv[1:]
if args[:1] != ["simctl"]:
    sys.exit("unexpected xcrun call: " + " ".join(args))
args = args[1:]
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
'''

XCODEBUILD = r'''
import fcntl, json, os, sys, time
path = os.environ["FAKE_SIMULATORS"]
args = sys.argv[1:]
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
    state["tested"].append({"name": device["name"], "udid": udid})


problem = update(boot)
if problem:
    sys.exit(problem)
time.sleep(float(os.environ.get("FAKE_TEST_SECONDS", "0")))
update(lambda state, device: device and device.update(state="Shutdown"))
sys.exit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
'''


def make_fake(directory, name, source):
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{source}")
    path.chmod(0o755)


class TestSwiftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ios-app test-swift ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        fake = self.work / "fake"
        fake.mkdir()
        make_fake(fake, "xcrun", XCRUN)
        make_fake(fake, "xcodebuild", XCODEBUILD)
        self.simulators = self.work / "simulators.json"
        self.simulators.write_text(json.dumps({"devices": [FOREIGN], "tested": []}))
        self.env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_SIMULATORS": str(self.simulators), "PYTHONDONTWRITEBYTECODE": "1"}
        self.runs = []
        self.addCleanup(self.stop_runs)

    def stop_runs(self):
        """Kill each run's process group, which holds any fake xcodebuild a run left running."""
        for run in self.runs:
            try:
                os.killpg(run.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            run.communicate()

    def start(self, checkout, **env):
        """Start test-swift from a checkout of its own that holds one test package."""
        tests = self.work / checkout / "bundles/ios-app/tests"
        (tests / "SomeTests").mkdir(parents=True)
        (tests / "SomeTests/Package.swift").write_text("// swift-tools-version: 6.4\n")
        shutil.copy2(TEST_SWIFT, tests / "test-swift")
        run = subprocess.Popen([sys.executable, str(tests / "test-swift")], env={**self.env, **env}, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.runs.append(run)
        return run

    def finish(self, run):
        stdout, stderr = run.communicate(timeout=60)
        return run.returncode, stdout + stderr

    def state(self):
        return json.loads(self.simulators.read_text())

    def wait_until_testing(self, count, run):
        """Wait until count runs have started testing, the last of them run."""
        deadline = time.monotonic() + 30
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

    def test_a_failed_run_deletes_its_simulator(self):
        status, output = self.finish(self.start("checkout", FAKE_TEST_STATUS="65"))
        self.assertNotEqual(status, 0, output)
        self.assertEqual(len(self.state()["tested"]), 1)
        self.assertEqual(self.state()["devices"], [FOREIGN])

    def test_a_run_deletes_the_simulators_of_killed_runs_but_not_of_running_ones(self):
        killed = self.start("killed", FAKE_TEST_SECONDS="60")
        self.wait_until_testing(1, killed)
        os.killpg(killed.pid, signal.SIGKILL)
        killed.communicate(timeout=60)
        running = self.start("running", FAKE_TEST_SECONDS="60")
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
