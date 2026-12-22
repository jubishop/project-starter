"""Stop bin/check-ios, alone and as the gate of a release, by each signal that can stop it, and find no Simulator left.

bin/version stands in for the release commands, which all run their gate and stop the same way: it needs no App Store
Connect or Sentry, only an origin to push its version change to.
"""

import json
import os
import signal
import subprocess
import sys
import time
import unittest

from ios_fixture import Fixture, SETTINGS, write_tool

VERSION_FILE = "ios/Config/Version.xcconfig"


class Stops(Fixture):
    def setUp(self):
        super().setUp()
        # A check would inherit a signal this suite ignores, SIGHUP under nohup or SIGINT in a shell's background job; it
        # starts with the default for one handled here.
        for number, handler in ((signal.SIGHUP, lambda *_: None), (signal.SIGINT, signal.default_int_handler)):
            self.addCleanup(signal.signal, number, signal.signal(number, handler))

    def start_held(self, step, *args, **env):
        """Start a check, wait until its step holds, and return the check, its output, and the file that lets the step
        go on."""
        release = self.base / f"release-{step}"
        process, output = self.start(*args, **{f"FAKE_HOLD_{step}": str(release)}, **env)
        self.wait_for(f"{release}.started", f"its {step} step", process)
        return process, output, release

    def assert_stopped(self, process, output):
        self.assertEqual(process.wait(timeout=60), 130, output.read_text())
        self.assert_no_simulators(output.read_text())

    def assert_no_simulators(self, output):
        self.assertIn("simctl create", self.steps())
        left = [device for listed in self.simulators().values() for devices in listed.values() for device in devices]
        self.assertEqual(left, [], output)


class CheckStops(Stops):
    def test_a_closed_terminal_stops_the_check_and_deletes_its_simulators(self):
        process, output, _ = self.start_held("test")
        process.send_signal(signal.SIGHUP)
        self.assert_stopped(process, output)

    def test_output_that_has_nowhere_to_go_keeps_no_clone(self):
        release = self.base / "release"
        with subprocess.Popen([str(self.repo / "bin/check-ios")], cwd=self.repo, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,
                              env={**self.env, "FAKE_HOLD_test": str(release)}) as process:
            self.wait_for(f"{release}.started", "its tests")
            # As xcodebuild leaves its clones when a check stops its tests.
            state = self.simulators()
            state["testing"] = {"runtime-27-0": [
                {"name": f"Clone {number} of ios-app-check-app-{process.pid}", "udid": f"CLONE-{number}",
                 "state": "Booted"} for number in (1, 2)]}
            (self.base / "simulators.json").write_text(json.dumps(state))
            # Whatever read the check's output, such as the terminal, is gone before the check reports the cleanup.
            process.stdout.close()
            process.send_signal(signal.SIGHUP)
            process.wait(timeout=60)
        self.assert_no_simulators("")

    def test_a_second_stop_leaves_the_cleanup_alone(self):
        shutdown = self.base / "shutdown"
        process, output, _ = self.start_held("test", FAKE_HOLD_shutdown=str(shutdown))
        process.terminate()
        self.wait_for(f"{shutdown}.started", "the cleanup", process)
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            process.send_signal(number)
            time.sleep(0.2)
        shutdown.touch()
        self.assert_stopped(process, output)

    def test_a_stop_during_the_cleanup_that_follows_the_tests_leaves_it_alone(self):
        process, output, release = self.start_held("shutdown")
        process.terminate()
        time.sleep(0.2)
        release.touch()
        self.assert_stopped(process, output)

    def test_a_stop_while_simctl_creates_the_simulator_deletes_it(self):
        process, output, release = self.start_held("create")
        process.terminate()
        time.sleep(0.2)
        release.touch()
        self.assert_stopped(process, output)

    def test_a_stop_during_a_rerun_deletes_its_simulator(self):
        stopped = {"failureText": "Test crashed with signal term.", "targetName": "AppUITests",
                   "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testList"}
        process, output, _ = self.start_held("Rerun", FAKE_FAILURES=json.dumps({"Tests": {"failures": [stopped]}}))
        process.terminate()
        self.assert_stopped(process, output)

    def test_nohup_keeps_a_check_running_past_its_closed_terminal(self):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        process, output, release = self.start_held("test")
        process.send_signal(signal.SIGHUP)
        release.touch()
        self.assertEqual(process.wait(timeout=60), 0, output.read_text())


class ReleaseStops(Stops):
    settings = {**SETTINGS, "bundleId": "com.example.App", "versionFile": VERSION_FILE, "appBinary": "App",
                "releaseGate": ["bin/check-ios", "--reuse"], "tagPrefix": "v", "testflightGroup": "Everyone",
                "buildSecrets": "", "versionTrailers": {}}

    def prepare(self):
        self.write(VERSION_FILE, "MARKETING_VERSION = 1.0\n")

    def test_a_stopped_release_lets_its_gate_delete_its_simulator(self):
        origin = self.base / "origin.git"
        self.run_command("git", "init", "--quiet", "--bare", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "--quiet", "origin", "main")
        # A SIGTERM to the release alone, then what a closed terminal and Ctrl-C send to its whole process group.
        for number, send in ((signal.SIGTERM, os.kill), (signal.SIGHUP, os.killpg), (signal.SIGINT, os.killpg)):
            with self.subTest(number.name):
                self.git("reset", "--quiet", "--hard", "origin/main")
                self.clear_events()
                tests, shutdown = self.base / f"{number.name}-tests", self.base / f"{number.name}-shutdown"
                output = self.base / f"{number.name}.log"
                with output.open("w") as stream, subprocess.Popen(
                        [str(self.repo / "bin/version"), "1.0.1"], cwd=self.repo, stdin=subprocess.DEVNULL,
                        stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
                        env={**self.env, "FAKE_HOLD_test": str(tests), "FAKE_HOLD_shutdown": str(shutdown)}) as release:
                    self.wait_for(f"{tests}.started", "the gate's tests", release)
                    send(release.pid, number)
                    # simctl can take many seconds to shut a Simulator down, and a second stop doesn't end the wait.
                    self.wait_for(f"{shutdown}.started", "the gate's cleanup")
                    os.killpg(release.pid, signal.SIGHUP)
                    time.sleep(1)
                    self.assertIsNone(release.poll(), output.read_text())
                    shutdown.touch()
                    self.assertEqual(release.wait(timeout=60), 130, output.read_text())
                self.assert_no_simulators(output.read_text())
                self.assertIn("bin/check-ios stopped before it finished.", output.read_text())
                self.assertIn("error: stopped before the command finished.", output.read_text())


class CtrlCOnlyGate(Stops):
    def test_ctrl_c_sends_a_release_gate_no_second_signal(self):
        # A Python gate that handles only Ctrl-C, which reaches it from the terminal: a SIGTERM would end its cleanup.
        started = self.base / "started"
        gate = ("import pathlib, sys, time\n"
                "try:\n"
                "    pathlib.Path(sys.argv[1]).touch()\n"
                "    time.sleep(30)\n"
                "except KeyboardInterrupt:\n"
                "    time.sleep(1)\n"
                "    print('cleaned up', flush=True)\n")
        runner = ("import os, sys\n"
                  "sys.path.insert(0, 'bin')\n"
                  "import _ios_release as release\n"
                  "release.run(lambda: release.run_tool([sys.executable, '-c', *sys.argv[1:]], 'The gate failed', "
                  "os.environ))\n")
        process, output = self.start_command(sys.executable, "-c", runner, gate, str(started))
        self.wait_for(started, "the gate", process)
        os.killpg(process.pid, signal.SIGINT)
        self.assertEqual(process.wait(timeout=60), 130, output.read_text())
        self.assertIn("cleaned up\n", output.read_text())


class FullCheckReleaseStops(ReleaseStops):
    """The same stops of a release that bin/check --full gates, with the adopter page's bin/check-application."""

    settings = {**ReleaseStops.settings, "releaseGate": ["bin/check", "--full"]}

    def prepare(self):
        super().prepare()
        application = self.repo / "bin/check-application"
        application.write_text("#!/bin/sh\nexec bin/check-ios --reuse\n")
        application.chmod(0o755)
        index = self.repo / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")
        write_tool(self.tools, "shellcheck", "")


if __name__ == "__main__":
    unittest.main()
