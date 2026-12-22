"""Exercise the build slot bin/check-ios holds on a Mac whose xcodebuild and swift are wrappers that limit builds."""

import fcntl
import json
import os
import time
import unittest

from ios_fixture import Fixture, write_tool

# xcodebuild and swift as links to one script, as on a Mac with such wrappers, that then runs the next tool on PATH. A
# call that builds or tests takes the one slot, a lock on FAKE_BUILD_SLOT that the tool inherits as BUILD_SLOT_FD,
# unless it inherited it already, and records its arguments in FAKE_BUILD_SLOT.taken. It waits for a held one until it
# is free, or with FAKE_BUILD_SLOT_GIVE_UP, fails at once. With FAKE_BUILD_SLOT_BROKEN, it runs the tool without a slot.
WRAPPER = r'''
import fcntl, json, os, sys, time
name, args, path = os.path.basename(sys.argv[0]), sys.argv[1:], os.environ["FAKE_BUILD_SLOT"]
tool = next(tool for tool in (os.path.join(folder, name) for folder in os.environ["PATH"].split(os.pathsep))
            if os.access(tool, os.X_OK) and os.path.basename(os.path.realpath(tool)) != "build-slots")


def inherited():
    try:
        return os.path.sameopenfile(int(os.environ["BUILD_SLOT_FD"]), slot.fileno())
    except (KeyError, ValueError, OSError):
        return False


with open(path, "a+") as slot:
    quick = args[0] in ("-version", "-checkFirstLaunchStatus", "--version")
    if not quick and not inherited() and not os.environ.get("FAKE_BUILD_SLOT_BROKEN"):
        waiting = False
        while True:
            try:
                fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if os.environ.get("FAKE_BUILD_SLOT_GIVE_UP"):
                    sys.exit(name + ": gave up after waiting for one of 1 build slots")
            if not waiting:
                print(name + ": waiting for one of 1 build slots, held by:\n  another job", file=sys.stderr, flush=True)
                waiting = True
            time.sleep(0.05)
        with open(path + ".taken", "a") as taken:
            taken.write(json.dumps([name, *args]) + "\n")
        os.set_inheritable(slot.fileno(), True)
        os.environ["BUILD_SLOT_FD"] = str(slot.fileno())
    os.execv(tool, [tool, *args])
'''


class BuildSlotTests(Fixture):
    def prepare(self):
        wrappers = self.base / "wrappers"
        wrappers.mkdir()
        write_tool(wrappers, "build-slots", WRAPPER)
        for name in ("xcodebuild", "swift"):
            (wrappers / name).symlink_to("build-slots")
        self.slot = self.base / "build-slot.lock"
        self.env.update(PATH=os.pathsep.join([str(wrappers), self.env["PATH"]]), FAKE_BUILD_SLOT=str(self.slot))

    def take(self):
        """Hold the build slot as another job would, until the test closes the returned file."""
        lock = self.slot.open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock

    def taken(self):
        path = self.base / "build-slot.lock.taken"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_a_wait_for_the_slot_longer_than_a_step_s_limit_uses_up_none_of_it(self):
        # The limit leaves each fake step time to finish on a loaded Mac.
        minutes = 0.2
        lock = self.take()
        process, output = self.start(IOS_APP_CHECK_BUILD_MINUTES=str(minutes))
        self.wait_for_text(output, "waiting for one of 1 build slots, held by:\n  another job", process)
        time.sleep(minutes * 60 + 0.5)
        self.assertIsNone(process.poll(), output.read_text())
        lock.close()
        self.assertEqual(process.wait(timeout=60), 0, output.read_text())
        # The check waited once, before its first build, for a slot that every step then ran in.
        self.assertEqual(output.read_text().count("waiting for one of 1 build slots"), 1)
        self.assertEqual(len(self.taken()), 1)
        self.assertEqual(self.steps().count("xcodebuild test"), 1)
        self.take()

    def test_a_step_that_hangs_once_it_has_the_slot_is_still_stopped(self):
        lock = self.take()
        never = self.base / "never-tests"
        process, output = self.start("--test-timeout", "0.02", FAKE_HOLD_test=str(never))
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        lock.close()
        self.assertEqual(process.wait(timeout=60), 1, output.read_text())
        self.assertIn("Tests on iPhone: stopped after 0.02 minutes without finishing", output.read_text())
        self.take()

    def test_holds_the_slot_between_its_steps_until_it_ends_even_when_killed(self):
        release = self.base / "release"
        process, output = self.start(FAKE_HOLD_boot=str(release))
        self.wait_for(f"{release}.started", "the Simulator's boot", process)
        with self.assertRaises(BlockingIOError):
            self.take()
        process.kill()
        process.wait()
        deadline = time.monotonic() + 30
        while True:
            try:
                self.take()
                break
            except BlockingIOError:
                self.assertLess(time.monotonic(), deadline, "the killed check still holds its build slot")
                time.sleep(0.05)

    def test_fails_before_building_when_the_wrapper_gives_up_and_stops_waiting_when_terminated(self):
        self.take()
        result = self.check(check=1, FAKE_BUILD_SLOT_GIVE_UP="1")
        self.assertIn("gave up after waiting for one of 1 build slots", result.stderr)
        self.assertIn("bin/check-ios got no build slot", result.stderr)
        (run,) = self.runs()
        self.assertIn("got no build slot", json.loads((run / "run.json").read_text())["error"])
        process, output = self.start()
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        process.terminate()
        self.assertEqual(process.wait(timeout=60), 130, output.read_text())
        self.assertEqual(self.taken(), [])
        self.assertNotIn("swift", self.steps())

    def test_runs_without_a_slot_when_the_wrapper_can_take_none(self):
        self.take()
        result = self.check(check=0, FAKE_BUILD_SLOT_BROKEN="1")
        self.assertNotIn("Took a build slot", result.stdout)

    def test_a_format_difference_fails_without_waiting_for_the_slot(self):
        self.take()
        result = self.check(check=1, FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]")
        self.assertIn("1 difference(s) from .swift-format", result.stderr)
        self.assertNotIn("waiting for", result.stderr)


if __name__ == "__main__":
    unittest.main()
