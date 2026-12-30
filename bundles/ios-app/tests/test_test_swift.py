"""Check that each run of test-swift tests on a muted Simulator of its own and leaves none behind.

Copies of test-swift run in checkouts of their own against the fixture's fake xcrun, which keeps the Simulators, and
fake xcodebuild and swift commands, which note each package they test. The fake xcodebuild boots the Simulator it tests
on and fails when another run has it booted. A fake crash_text.py crashes nothing; test_crash_text.py tests the real
one.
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

from ios_fixture import FAKE, HANG_GUARD, MAC_CHMOD, RUNTIMES, TEMPLATE, XCODE, stop_once, write_tool
from test_build_slot import WRAPPER

ROOT = Path(__file__).resolve().parents[3]
TEST_SWIFT = "bundles/ios-app/tests/test-swift"
# What it imports: the bundle's modules, and the foundation's that they import.
MODULES = ("bundles/ios-app/files/bin", "starter/bin")
CRASH_TEXT = '''
import os


def run(package, cache):
    if "FAKE_LEAK" in os.environ:
        raise RuntimeError("With .drop, the text arrived.")
    print("Crashed " + package.name + ".", flush=True)
'''
# A Simulator that no run of test-swift made, which every run must leave alone.
FOREIGN = {"name": "iPhone 18 Pro", "udid": "FOREIGN-UDID", "state": "Shutdown"}
# The Simulator every run shared before each had its own, which a run deletes unless a run of that version is using it.
SHARED = {"name": "Project Starter Swift tests", "udid": "SHARED-UDID", "state": "Shutdown"}

# Reports whether test-swift gave a suite runner its sign of progress since a package's tests last began.
SIGNED = r'''
import os


def signed():
    try:
        os.remove(os.environ.get("RUN_SUITES_PROGRESS", ""))
    except FileNotFoundError:
        return False
    return True


'''
XCODEBUILD = SIGNED + f"XCODE = {XCODE!r}" + r'''
import json, os, signal, subprocess, sys, time
args = sys.argv[1:]
if args == ["-version"]:
    print(XCODE)
    sys.exit()


def stop(number, frame):
    time.sleep(float(os.environ.get("FAKE_STOP_SECONDS", "0")))
    sys.exit(130)


def simctl(*args):
    return subprocess.run(["xcrun", "simctl", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def simulator():
    listed = json.loads(simctl("list", "--json", "devices"))["devices"].values()
    return next(device for devices in listed for device in devices if device["udid"] == udid)


signal.signal(signal.SIGINT, stop)
udid = args[args.index("-destination") + 1].rpartition("id=")[2]
# As SwiftPM can, refuse to drop the packages resolved for another package.
packages = args[args.index("-clonedSourcePackagesDirPath") + 1]
if os.path.exists(packages):
    sys.exit("repository in " + packages + " has uncommitted changes")
os.makedirs(packages)
if simulator()["state"] == "Booted":
    sys.exit("Another test run is using Simulator " + udid)
simctl("bootstatus", udid, "-b")
with open(os.environ["FAKE_TESTED"], "a") as stream:
    stream.write(json.dumps({**simulator(), "package": os.path.basename(os.getcwd()), "signed": signed()}) + "\n")
time.sleep(float(os.environ.get("FAKE_TEST_SECONDS", "0")))
simctl("shutdown", udid)
sys.exit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
'''


# Notes the package tested on the Mac beside those tested on a Simulator.
SWIFT = SIGNED + r'''
import json, os, sys
assert sys.argv[1] == "test", sys.argv
with open(os.environ["FAKE_TESTED"], "a") as stream:
    stream.write(json.dumps({"name": "Mac", "package": os.path.basename(os.getcwd()), "signed": signed()}) + "\n")
sys.exit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
'''


class TestSwiftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ios-app test-swift ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        fake = self.work / "fake"
        fake.mkdir()
        write_tool(fake, "xcrun", FAKE)
        write_tool(fake, "xcodebuild", XCODEBUILD)
        write_tool(fake, "swift", SWIFT)
        self.simulators, self.tests = self.work / "simulators.json", self.work / "tested.jsonl"
        self.set_simulators(TEMPLATE, FOREIGN)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("FAKE_", "IOS_APP_"))}
        self.env.update(PATH=f"{fake}{os.pathsep}{os.environ['PATH']}", HOME=str(self.work / "home"),
                        PYTHONDONTWRITEBYTECODE="1", FAKE_SIMULATORS=str(self.simulators), FAKE_TESTED=str(self.tests),
                        FAKE_EVENTS=str(self.work / "events.jsonl"), FAKE_RUNTIMES=json.dumps(RUNTIMES),
                        IOS_APP_CHECK_TEMPLATE_SETTLE_SECONDS="0")
        if sys.platform != "darwin":
            (fake / "mac-chmod").write_text(MAC_CHMOD)
            (fake / "mac-chmod").chmod(0o755)
            self.env["IOS_APP_CHECK_CHMOD"] = str(fake / "mac-chmod")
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
            if (ROOT / name).is_dir():
                shutil.copytree(ROOT / name, path, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", ".cache"))
            else:
                shutil.copy2(ROOT / name, path)

    def add_package(self, checkout, bundle, name, platforms=".iOS(.v26)"):
        package = self.work / checkout / "bundles" / bundle / "tests" / name / "Package.swift"
        package.parent.mkdir(parents=True)
        package.write_text(f"// swift-tools-version: 6.4\nplatforms: [{platforms}]\n")

    def start(self, checkout, command=TEST_SWIFT, *args, **env):
        """Start test-swift, or a command that runs it, from a checkout of its own that holds one test package."""
        self.copy(checkout, TEST_SWIFT, *MODULES)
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

    def set_simulators(self, *devices):
        """Give the Mac these Simulators, once no package has been tested."""
        self.simulators.write_text(json.dumps({"default": {"runtime-27-0": devices}}))
        self.tests.unlink(missing_ok=True)

    def left(self):
        """Return each Simulator there is but the templates, which stay for later runs, having found no data that a
        deleted one left behind."""
        self.assertEqual(list((self.work / "temporary").glob("Deleting-*")), [])
        return [device for listed in json.loads(self.simulators.read_text()).values() for devices in listed.values()
                for device in devices if not device["name"].startswith("ios-app-template ")]

    def packages_tested(self):
        """Return each package that a run began to test, with the Simulator it was tested on, as that had booted."""
        return [json.loads(line) for line in self.tests.read_text().splitlines()] if self.tests.exists() else []

    def wait_until_testing(self, count, run):
        """Wait until count runs have started testing, the last of them run."""
        deadline = time.monotonic() + HANG_GUARD
        while len(self.packages_tested()) < count:
            if run.poll() is not None:
                self.fail("test-swift ended before testing: " + self.finish(run)[1])
            self.assertLess(time.monotonic(), deadline, "test-swift never started testing")
            time.sleep(0.05)

    def test_concurrent_checkouts_each_test_on_a_simulator_of_their_own_and_delete_it(self):
        runs = [self.start(checkout, FAKE_TEST_SECONDS="1") for checkout in ("first", "second")]
        for run in runs:
            status, output = self.finish(run)
            self.assertEqual(status, 0, output)
        tested = self.packages_tested()
        self.assertEqual(len({simulator["udid"] for simulator in tested}), 2, tested)
        self.assertEqual(sorted(checkout for checkout in ("first", "second") for simulator in tested
                                if checkout in simulator["name"]), ["first", "second"], tested)
        self.assertEqual(self.left(), [FOREIGN])

    def test_a_run_tests_every_bundles_packages_or_only_those_of_the_bundles_named(self):
        self.add_package("checkout", "clip-art", "OtherTests")
        for args, packages, crashes in (((), ["OtherTests", "SomeTests"], 1), (("ios-app",), ["SomeTests"], 1),
                                        (("clip-art",), ["OtherTests"], 0)):
            with self.subTest(args):
                self.set_simulators(TEMPLATE, FOREIGN)
                shutil.rmtree(self.work / "checkout/bundles/ios-app", ignore_errors=True)
                status, output = self.finish(self.start("checkout", TEST_SWIFT, *args))
                self.assertEqual(status, 0, output)
                self.assertEqual([run["package"] for run in self.packages_tested()], packages)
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
        self.assertEqual([(run["package"], run["name"] == "Mac") for run in self.packages_tested()],
                         [("ServerTests", True), ("PhoneTests", False)])
        self.assertIn("Swift package tests passed on the Mac: ServerTests; for iOS in the Simulator: PhoneTests.", output)
        shutil.rmtree(self.work / "checkout/bundles")
        self.add_package("checkout", "app-sync", "ServerTests", ".macOS(.v26)")
        status, output = self.finish(self.start("checkout", TEST_SWIFT, "app-sync", FAKE_TEST_STATUS="1"))
        self.assertEqual(status, 1, output)
        self.assertNotIn("Cloned", output)
        self.assertNotIn("passed", output)

    def test_a_suite_runner_gets_a_sign_as_each_packages_tests_end(self):
        # One such as merge preparation's stops a check that gives none for 45 minutes, as a slow series of packages
        # could (jubishop/zshrc#1189).
        for name, platform in (("OneTests", ".macOS(.v26)"), ("TwoTests", ".macOS(.v26)"),
                               ("ThreeTests", ".iOS(.v26)"), ("TwelveTests", ".iOS(.v26)")):
            self.add_package("checkout", "app-sync", name, platform)
        progress = self.work / "suite.progress"
        status, output = self.finish(self.start("checkout", TEST_SWIFT, "app-sync", RUN_SUITES_PROGRESS=str(progress)))
        self.assertEqual(status, 0, output)
        self.assertEqual([(run["package"], run["signed"]) for run in self.packages_tested()],
                         [("OneTests", False), ("TwoTests", True), ("ThreeTests", True), ("TwelveTests", True)])
        self.assertTrue(progress.exists())

    def test_each_package_starts_without_the_packages_resolved_for_another(self):
        # A killed run leaves its packages, and this run's first package leaves its own for the second.
        self.add_package("checkout", "clip-art", "OtherTests")
        resolved = self.work / "checkout/.cache/swift/SourcePackages"
        resolved.mkdir(parents=True)
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertEqual(len(self.packages_tested()), 2, output)
        self.assertFalse(resolved.exists())

    def test_a_failed_run_deletes_its_simulator(self):
        status, output = self.finish(self.start("checkout", FAKE_TEST_STATUS="65"))
        self.assertNotEqual(status, 0, output)
        self.assertEqual(len(self.packages_tested()), 1)
        self.assertEqual(self.left(), [FOREIGN])

    def test_a_run_fails_when_a_real_crash_sends_its_text(self):
        status, output = self.finish(self.start("checkout", FAKE_LEAK="1"))
        self.assertEqual(status, 1, output)
        self.assertIn("With .drop, the text arrived.", output)
        self.assertEqual(self.left(), [FOREIGN])

    def test_a_run_deletes_the_simulators_of_killed_runs_but_not_of_running_ones(self):
        killed = self.start("killed", FAKE_TEST_SECONDS=str(HANG_GUARD))
        self.wait_until_testing(1, killed)
        os.killpg(killed.pid, signal.SIGKILL)
        killed.communicate(timeout=HANG_GUARD)
        running = self.start("running", FAKE_TEST_SECONDS=str(HANG_GUARD))
        self.wait_until_testing(2, running)
        status, output = self.finish(self.start("finished"))
        self.assertEqual(status, 0, output)
        running_simulator = self.packages_tested()[1]
        self.assertEqual({device["udid"] for device in self.left()},
                         {FOREIGN["udid"], running_simulator["udid"]})
        # A terminated run stops its tests and deletes its Simulator too.
        running.terminate()
        status, output = self.finish(running)
        self.assertNotEqual(status, 0, output)
        self.assertEqual([device["udid"] for device in self.left()], [FOREIGN["udid"]])

    def test_makes_the_template_that_mutes_its_simulator_under_a_build_slot_it_gives_back(self):
        wrappers, slot = self.work / "wrappers", self.work / "build-slot"
        wrappers.mkdir()
        write_tool(wrappers, "build-slots", WRAPPER)
        (wrappers / "xcodebuild").symlink_to("build-slots")
        self.set_simulators(FOREIGN)
        status, output = self.finish(self.start("checkout", FAKE_BUILD_SLOT=str(slot),
                                                PATH=f"{wrappers}{os.pathsep}{self.env['PATH']}"))
        self.assertEqual(status, 0, output)
        self.assertIn(f"Making {TEMPLATE['name']}", output)
        (tested,) = self.packages_tested()
        self.assertEqual((tested["volume"], tested["services"]), (0, []))
        self.assertEqual(self.left(), [FOREIGN])
        # xcodebuild takes a slot of its own, which it would wait for forever if the run still held this one.
        self.assertEqual([json.loads(line)[:2] for line in Path(f"{slot}.taken").read_text().splitlines()],
                         [["xcodebuild", TEST_SWIFT], ["xcodebuild", "test"]])

    def test_a_run_deletes_the_template_that_a_killed_one_was_making(self):
        self.set_simulators(FOREIGN)
        killed = self.start("killed", FAKE_HOLD_boot=str(self.work / "boot"))
        self.wait_for(self.work / "boot.started", killed)
        os.killpg(killed.pid, signal.SIGKILL)
        killed.communicate(timeout=HANG_GUARD)
        self.assertEqual(len(self.left()), 2)
        status, output = self.finish(self.start("finished"))
        self.assertEqual(status, 0, output)
        self.assertEqual(self.left(), [FOREIGN])

    def test_a_closed_terminal_or_ctrl_c_deletes_the_simulator_whatever_stop_follows(self):
        for number in (signal.SIGHUP, signal.SIGINT):
            with self.subTest(number.name):
                self.set_simulators(TEMPLATE, FOREIGN)
                shutdown = self.work / f"{number.name}-shutdown"
                run = self.start(number.name, FAKE_TEST_SECONDS=str(HANG_GUARD), FAKE_HOLD_shutdown=str(shutdown))
                self.wait_until_testing(1, run)
                os.killpg(run.pid, number)
                self.wait_for(f"{shutdown}.started", run)
                for second in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                    os.killpg(run.pid, second)
                    time.sleep(0.2)
                shutdown.touch()
                status, output = self.finish(run)
                self.assertEqual(status, 130, output)
                self.assertEqual(self.left(), [FOREIGN], output)

    def test_a_stop_just_as_either_cleanup_begins_leaves_it_alone(self):
        for number, functions in enumerate((["delete_unfinished"], ["delete_unfinished", "test_in_simulator"])):
            with self.subTest(functions):
                self.set_simulators(TEMPLATE, FOREIGN)
                checkout = f"checkout-{number}"
                status, output = self.finish(self.start(checkout, **stop_once(self.work, *functions)))
                self.assertEqual(status, 130, output)
                self.assertEqual((len(self.packages_tested()), self.left()), (1, [FOREIGN]), output)
                self.assertFalse((self.work / checkout / ".cache/swift/SourcePackages").exists(), output)

    def test_a_stop_while_simctl_clones_the_simulator_deletes_it(self):
        clone = self.work / "clone"
        run = self.start("checkout", FAKE_HOLD_clone=str(clone))
        self.wait_for(f"{clone}.started", run)
        os.killpg(run.pid, signal.SIGINT)
        time.sleep(0.2)
        clone.touch()
        status, output = self.finish(run)
        self.assertEqual(status, 130, output)
        self.assertEqual((self.left(), self.packages_tested()), ([FOREIGN], []), output)

    def test_ctrl_c_on_bin_check_lets_the_swift_tests_delete_their_simulator(self):
        checkout = self.work / "checkout"
        self.copy("checkout", "bin/check", "bin/sync", ".github/workflows/check.yml", "starter", TEST_SWIFT, *MODULES)
        (checkout / "bundles/ios-app/bundle.json").write_text('{"description": "A sample bundle."}\n')
        self.add_package("checkout", "clip-art", "OtherTests")
        (checkout / "bundles/clip-art/bundle.json").write_text(
            '{"description": "Another bundle.", "gitignore": [".build/"]}\n')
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
        self.assertEqual(self.left(), [FOREIGN], output)

    def test_a_run_deletes_the_shared_simulator_of_earlier_versions_but_no_other(self):
        similar = dict(FOREIGN, name="Project Starter Swift tests 2", udid="SIMILAR-UDID")
        self.set_simulators(TEMPLATE, FOREIGN, SHARED, similar)
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertIn("Deleted Simulator Project Starter Swift tests, which an earlier run left behind.", output)
        self.assertEqual(self.left(), [FOREIGN, similar])

    def test_a_run_leaves_the_shared_simulator_while_a_run_of_an_earlier_version_tests_on_it(self):
        booted = dict(SHARED, state="Booted")
        self.set_simulators(TEMPLATE, FOREIGN, booted)
        status, output = self.finish(self.start("checkout"))
        self.assertEqual(status, 0, output)
        self.assertEqual(self.left(), [FOREIGN, booted])


if __name__ == "__main__":
    unittest.main()
