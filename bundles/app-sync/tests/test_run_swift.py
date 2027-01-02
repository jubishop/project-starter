"""Run bin/run-swift on a stand-in for Swift whose SwiftPM crashes, and check that Linux's own Swift still needs it."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest

COMMAND = Path(__file__).resolve().parents[1] / "files/bin/run-swift"
# What SwiftPM prints before it starts to build, and after, when it may leave out "[Starting]". Its counts have thin
# spaces.
PLANNING = ("[1/1614] Fetching swift-log\nBuilding for debugging...\n[Computing dependencies]\n"
            "[Pre-planning 1\u2009/\u20092330]\n[Planning 259\u2009/\u20092330]\n")
STARTING = PLANNING + "[Planning deferred tasks]\n[Constructing 695\u2009/\u20095423]\n[Starting]\n"
BUILDING = PLANNING + "[208\u2009/\u20091494] Logging\n"
# Frames from the crash in https://github.com/jubishop/honeydo/actions/runs/53252591141/attempts/1: of the thread that
# crashed, which waits for events, and of one at work.
EVENTS = """0      0x00007f9f1f49596a _dispatch_event_loop_drain + 1130 in libdispatch.so
1 [ra] 0x00007f9f1f48b022 _dispatch_mgr_invoke + 129 in libdispatch.so
"""
WORK = """0                         0x00007f9f1fc59d30 swift_isUniquelyReferenced_nonNull_native in libswiftCore.so
1 [ra]                    0x00007f9f1f639778 Compiler.ByteCodeGen.emitNode(_:) + 1911 in libswift_StringProcessing.so
"""
REPORT = """
*** Signal 11: Backtracing from 0x7f9f1f49596a... done ***

*** Program crashed: Bad pointer dereference at 0xffffaa2c4ba504b2 ***

Thread 2 "DispatchWorker" crashed:

{crashed}
Thread 0 "swift-test":

{other}
Registers:
"""
CRASH = REPORT.format(crashed=EVENTS, other=WORK)
OTHER_CRASH = REPORT.format(crashed=WORK, other=EVENTS)
# For a test whose stand-in dies of SIGSEGV or SIGABRT.
CRASHES = unittest.skipUnless(sys.platform == "linux", "macOS would write a crash report at each run")
# A swift that adds its arguments to the file calls.json, and then does the next of runs.json, or its last one again:
# prints its text and ends with its status, by a signal if that is negative.
SWIFT = """#!{python}
import json, os, pathlib, sys
calls, runs = (pathlib.Path(__file__).with_name(name) for name in ("calls.json", "runs.json"))
made = [*json.loads(calls.read_text()), sys.argv[1:]] if calls.exists() else [sys.argv[1:]]
calls.write_text(json.dumps(made))
text, status = (json.loads(runs.read_text())[:len(made)])[-1]
print(text, file=sys.stderr, flush=True)
if status < 0:
    os.kill(os.getpid(), -status)
sys.exit(status)
"""


def install(folder, runs):
    """Put the stand-in for Swift in the folder."""
    (folder / "runs.json").write_text(json.dumps(runs))
    swift = folder / "swift"
    swift.write_text(SWIFT.format(python=sys.executable))
    swift.chmod(0o755)


class RunSwiftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="run swift ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.env = {**os.environ, "PATH": f"{self.work}{os.pathsep}{os.environ['PATH']}"}

    def run_swift(self, *runs):
        """Return the result of a command whose swift makes these runs, and each run's arguments."""
        install(self.work, runs)
        (self.work / "calls.json").unlink(missing_ok=True)
        result = subprocess.run([sys.executable, str(COMMAND), "test", "--package-path", "a server"], env=self.env,
                                text=True, capture_output=True)
        return result, json.loads((self.work / "calls.json").read_text())

    def assert_fail_at_once(self, *failures):
        for name, text, status in failures:
            with self.subTest(name):
                result, calls = self.run_swift((text, status))
                self.assertEqual((result.returncode, len(calls)), (128 - status if status < 0 else status, 1))
                self.assertIn(text, result.stdout)

    @CRASHES
    def test_it_runs_swift_again_when_swiftpm_crashes_as_it_plans_a_build(self):
        result, calls = self.run_swift((PLANNING + CRASH, -signal.SIGSEGV), (BUILDING + "Build complete!", 0))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(calls, [["test", "--package-path", "a server"]] * 2)
        before, again, after = result.stdout.partition("Running it again (2 of 3).\n")
        self.assertIn(CRASH, before)
        self.assertTrue(again and after.startswith(BUILDING), result.stdout)
        # Callers that fail on warnings look for this.
        self.assertNotIn("warning:", result.stdout)

    @CRASHES
    def test_it_gives_up_after_three_crashes(self):
        result, calls = self.run_swift((PLANNING + CRASH, -signal.SIGSEGV))
        self.assertEqual((result.returncode, len(calls)), (128 + signal.SIGSEGV, 3), result.stdout)

    def test_a_failed_build_or_test_fails_at_once(self):
        self.assert_fail_at_once(
            ("a compile error", BUILDING + "main.swift:1:1: error: cannot find 'x' in scope", 1),
            ("a failed test", BUILDING + "Build complete!\nExecuted 3 tests, with 1 failure", 1),
            ("a crash in the tests", BUILDING + "Build complete!\n" + CRASH
             + "error: Exited with unexpected signal code 11", 1))

    @CRASHES
    def test_any_other_crash_of_swiftpm_fails_at_once(self):
        self.assert_fail_at_once(
            ("another crash as it plans", PLANNING + OTHER_CRASH, -signal.SIGSEGV),
            ("another signal as it plans", PLANNING + CRASH, -signal.SIGABRT),
            ("a crash as the build starts", STARTING + CRASH, -signal.SIGSEGV),
            ("a crash as it builds", BUILDING + CRASH, -signal.SIGSEGV))

    def stop(self, script):
        """Stop a command once its swift, which runs this shell script, prints "Building". Return what it prints after
        that, and its status."""
        swift = self.work / "swift"
        swift.write_text("#!/bin/sh\n" + script)
        swift.chmod(0o755)
        with subprocess.Popen([sys.executable, str(COMMAND), "build"], env=self.env, stdout=subprocess.PIPE,
                              text=True) as command:
            for line in command.stdout:
                if line == "Building\n":
                    break
            command.terminate()
            return command.communicate(timeout=60)[0], command.returncode

    def test_a_stop_lets_swift_clean_up_and_print_as_it_does(self):
        self.assertEqual(self.stop("trap 'echo Stopping; echo Stopped; exit 7' TERM\necho Building\n"
                                   "while :; do sleep 0.1; done\n"), ("Stopping\nStopped\n", 7))

    @CRASHES
    def test_it_runs_swift_no_more_after_a_stop_that_comes_as_swiftpm_crashes(self):
        (self.work / "swift.crash").write_text(PLANNING + CRASH)
        # A second run would pass.
        self.assertEqual(self.stop("[ ! -e \"$0.ran\" ] || exit 0\n: > \"$0.ran\"\ntrap 'kill -s SEGV $$' TERM\n"
                                   "cat \"$0.crash\"\necho Building\nwhile :; do sleep 0.1; done\n"),
                         ("", 128 + signal.SIGSEGV))

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("swift"), "only Linux's Swift crashes so")
    def test_linuxs_swift_still_needs_it(self):
        version = subprocess.run(["swift", "--version"], check=True, text=True, capture_output=True).stdout
        found = tuple(map(int, re.search(r"Swift version (\d+(?:\.\d+)*)", version)[1].split(".")))
        self.assertLess(found, runpy.run_path(str(COMMAND))["FIXED_IN"],
                        "Linux's Swift should no longer crash as it plans a build. If src/event/event_epoll.c at its "
                        "release's tag in swiftlang/swift-corelibs-libdispatch has pull request 971's change, remove "
                        "bin/run-swift and this test, and have what runs it, in this repository and its adopters, run "
                        "swift itself. If not, raise FIXED_IN.")


if __name__ == "__main__":
    unittest.main()
