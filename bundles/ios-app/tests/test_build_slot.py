"""Exercise the build slot bin/check-ios holds on a Mac whose xcodebuild and swift are wrappers that limit builds."""

import fcntl
import itertools
import json
import os
from pathlib import Path
import signal
import sys
import time
import unittest

from ios_fixture import Fixture, HANG_GUARD, write_tool
from test_second_mac import ENDS_SOON, HOST, SecondMac

# xcodebuild and swift as links to one script, as on a Mac with such wrappers, that then runs the next tool on PATH. A
# call that builds or tests takes the one slot, a lock on FAKE_BUILD_SLOT that the tool inherits as BUILD_SLOT_FD,
# unless it inherited it already, and records its arguments in FAKE_BUILD_SLOT.taken. It waits for a held one until it
# is free, for up to HANG_GUARD seconds, or with FAKE_BUILD_SLOT_GIVE_UP, fails at once. While it waits, it shares a
# lock on FAKE_BUILD_SLOT.line. With FAKE_BUILD_SLOT_BROKEN, it runs the tool without a slot. While the file
# FAKE_BUILD_SLOT.turn exists, only the run it names, by its FAKE_RUN, may take the slot. Called by its own name with
# part, it prints FAKE_PART, and while the file FAKE_FIRST names exists, that the user put the run first at the time in
# it. Without either variable, it fails as one that can't tell a run's part.
WRAPPER = r'''
import fcntl, json, os, sys, time
name, args, path = os.path.basename(sys.argv[0]), sys.argv[1:], os.environ["FAKE_BUILD_SLOT"]
if name == "build-slots":
    first = os.environ.get("FAKE_FIRST")
    if args != ["part"] or not first and "FAKE_PART" not in os.environ:
        sys.exit(2)
    if first and os.path.exists(first):
        print("first", open(first).read())
    print(os.environ.get("FAKE_PART", ""))
    sys.exit()
tool = next(tool for tool in (os.path.join(folder, name) for folder in os.environ["PATH"].split(os.pathsep))
            if os.access(tool, os.X_OK) and os.path.basename(os.path.realpath(tool)) != "build-slots")


def inherited():
    try:
        return os.path.sameopenfile(int(os.environ["BUILD_SLOT_FD"]), slot.fileno())
    except (KeyError, ValueError, OSError):
        return False


def turn():
    try:
        with open(path + ".turn") as stream:
            return stream.read() == os.environ.get("FAKE_RUN")
    except FileNotFoundError:
        return True


with open(path, "a+") as slot:
    quick = args[0] in ("-version", "-checkFirstLaunchStatus", "--version") or "--show-bin-path" in args
    if not quick and not inherited() and not os.environ.get("FAKE_BUILD_SLOT_BROKEN"):
        waiting, end = False, time.monotonic() + HANG_GUARD
        while True:
            try:
                if not turn():
                    raise BlockingIOError
                fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if os.environ.get("FAKE_BUILD_SLOT_GIVE_UP") or time.monotonic() > end:
                    sys.exit(name + ": gave up after waiting for one of 1 build slots")
            if not waiting:
                line = open(path + ".line", "a")
                fcntl.flock(line, fcntl.LOCK_SH)
                print(name + ": waiting for one of 1 build slots, held by:\n  another job", file=sys.stderr, flush=True)
                waiting = True
            time.sleep(0.05)
        with open(path + ".taken", "a") as taken:
            taken.write(json.dumps([name, *args]) + "\n")
        os.set_inheritable(slot.fileno(), True)
        os.environ["BUILD_SLOT_FD"] = str(slot.fileno())
    os.execv(tool, [tool, *args])
'''

# An adopter's own script, which takes a validation slot, then runs its later arguments. As its first says, it takes the
# build slot too before that: "keep" keeps the validation slot while it waits, as bin/check-ios did through 4.26.2, and
# "lend" gives it back meanwhile, as bin/check-ios does. "leave" keeps it too, but gives the build slot back before it
# runs its command, and "become" becomes its command with the build slot in hand. Its clock is FAKE_MINUTES ahead.
SCRIPT = '''
import os, subprocess, sys, time
clock, ahead = time.time, 60 * float(os.environ.get("FAKE_MINUTES", 0))
time.time = lambda: clock() + ahead
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.getcwd(), "bin"))
import _ios_build_slot as build_slot, _ios_slots as slots
mode, *command = sys.argv[1:]
holder = "bin/a-script Driver.swift in " + os.getcwd()
place = slots.Place(holder)
with slots.validation_slot(holder, place):
    if mode == "none":
        sys.exit(subprocess.run(command).returncode)
    with build_slot.held(os.environ, os.getcwd(), *([place] if mode == "lend" else [])) as slot:
        if mode == "become":
            os.execvp(command[0], command)
        if mode != "leave":
            sys.exit(subprocess.run(command, pass_fds=(slot,)).returncode)
    sys.exit(subprocess.run(command).returncode)
'''
# Runs until the test makes the file it names, once it wrote .started beside it, or for about HANG_GUARD seconds.
HOLD = f'touch "$0.started"; n=0; until [ -e "$0" ] || [ $((n += 1)) -gt {HANG_GUARD * 20} ]; do sleep 0.05; done'


class BuildSlots(Fixture):
    """The fixture adopter on a Mac with the wrappers, for the tests below."""

    def prepare(self):
        super().prepare()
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

    def wait_until_free(self, *paths):
        """Wait until a check has given back each of these locks. They share one limit, shorter than a fake holds a step,
        so a check that keeps a lock until that step ends fails."""
        deadline = time.monotonic() + HANG_GUARD - 10
        for path in paths:
            with path.open("a") as lock:
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        self.assertLess(time.monotonic(), deadline, f"the check still holds {path.name}")
                        time.sleep(0.05)

    def taken(self):
        path = self.base / "build-slot.lock.taken"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def script(self, mode, *command, cwd=None, **env):
        return self.start_command(sys.executable, "-c", SCRIPT, mode, *command, cwd=cwd, **env)

    def put_first(self, name, when=None):
        """Return the setting by which the wrapper can say that the user put a run first, and, if given, when."""
        path = self.base / f"first-{name}"
        if when is not None:
            # In one step, since a waiting run's wrapper may look at any time.
            written = path.with_suffix(".new")
            written.write_text(str(when))
            written.rename(path)
        return {"FAKE_FIRST": str(path)}

    def validation_slot(self, number):
        return self.home / f".cache/ios-app/validation-slot-{number}.lock"

    def finish(self, process, output):
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())


class BuildSlotTests(BuildSlots):
    def test_a_wait_for_the_slot_longer_than_a_step_s_limit_uses_up_none_of_it(self):
        # The limit leaves each fake step time to finish on a loaded Mac.
        minutes = 0.2
        lock = self.take()
        process, output = self.start(IOS_APP_CHECK_BUILD_MINUTES=str(minutes))
        self.wait_for_text(output, "waiting for one of 1 build slots, held by:\n  another job", process)
        time.sleep(minutes * 60 + 0.5)
        self.assertIsNone(process.poll(), output.read_text())
        lock.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        # The check waited once, before its first build, for a slot that every step then ran in.
        self.assertEqual(output.read_text().count("waiting for one of 1 build slots"), 1)
        self.assertEqual(len(self.taken()), 1)
        self.assertEqual(self.steps().count("xcodebuild test"), 1)
        # Waits under half a minute, as a slow start of the wrapper could take, leave its validation slot alone.
        self.assertNotIn("validation slot", output.read_text())
        self.take()

    def test_a_step_that_hangs_once_it_has_the_slot_is_still_stopped(self):
        lock = self.take()
        never = self.base / "never-tests"
        process, output = self.start("--test-timeout", "0.02", FAKE_HOLD_test=str(never))
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        lock.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertIn("Tests on iPhone: stopped after 0.02 minutes without finishing", output.read_text())
        self.take()

    def test_holds_the_slot_between_its_steps_until_it_ends_even_when_killed(self):
        release = self.base / "release"
        # With one Simulator, the check boots its own.
        process, output = self.start(FAKE_HOLD_boot=str(release), IOS_APP_SIMULATORS_ALONE="1")
        self.wait_for(f"{release}.started", "the Simulator's boot", process)
        with self.assertRaises(BlockingIOError):
            self.take()
        process.kill()
        process.wait()
        self.wait_until_free(self.slot)

    def test_a_run_killed_while_it_waits_for_or_holds_the_slot_leaves_no_temporary_folder(self):
        temporary, release = self.base / "temporary", self.base / "release"
        temporary.mkdir()
        lock = self.take()
        waiting, output = self.script("lend", "true", TMPDIR=str(temporary))
        self.wait_for_text(output, "waiting for one of 1 build slots", waiting)
        waiting.kill()
        waiting.wait()
        # The killed run's wrapper could still take the slot until its supervisor has stopped it.
        self.wait_until_free(Path(f"{self.slot}.line"))
        lock.close()
        holding, _ = self.script("lend", "sh", "-c", HOLD, str(release), TMPDIR=str(temporary))
        self.wait_for(f"{release}.started", "the script's work", holding)
        holding.kill()
        holding.wait()
        release.touch()
        self.wait_until_free(self.slot)
        self.assertEqual(list(temporary.iterdir()), [])
        # What they shared works on once the checkout has moved.
        self.repo = self.repo.rename(self.base / "moved")
        self.finish(*self.script("lend", "true"))
        self.assertEqual(len(self.taken()), 2)

    def test_a_script_that_goes_on_without_the_slot_or_becomes_its_command_gives_it_back(self):
        for mode in ("leave", "become"):
            with self.subTest(mode=mode):
                release = self.base / mode
                process, output = self.script(mode, "sh", "-c", HOLD, str(release))
                self.wait_for(f"{release}.started", "the script's later work", process)
                self.wait_until_free(self.slot)
                release.touch()
                self.finish(process, output)

    def test_a_run_that_builds_nothing_takes_the_validation_slot_of_a_check_that_waits_for_the_build_slot(self):
        lock = self.take()
        env = {"IOS_APP_VALIDATION_SLOTS": "1", "IOS_APP_CHECK_LEND_SECONDS": "0.2"}
        check, output = self.start(**env)
        self.wait_for_text(output, "waiting for one of 1 build slots", check)
        release = self.base / "release"
        script, script_output = self.script("none", "sh", "-c", HOLD, str(release), **env)
        self.wait_for(f"{release}.started", "the script's work", script)
        self.assertIsNone(check.poll(), output.read_text())
        # The check never waits for a validation slot while it holds the build slot, so it adds one.
        lock.close()
        self.finish(check, output)
        self.assertIsNone(script.poll(), script_output.read_text())
        self.assertIn("Gave back validation slot 1", output.read_text())
        self.assertIn("Took validation slot 2", output.read_text())
        # Its Simulators make room for the script, which still works.
        test = next(event for event in self.events("xcodebuild") if event[-1] == "test")
        self.assertEqual(test[test.index("-parallel-testing-worker-count") + 1], "2")
        release.touch()
        self.finish(script, script_output)

    def test_runs_that_take_both_slots_finish_in_any_order_they_get_the_build_slot(self):
        # Two runs hold the validation slots while they wait for the build slot: one keeps its own, and one nested in a
        # slot's holder can't give that one back. A third lent its slot, so waiting for one with the build slot in hand
        # would be for good. A script that builds nothing waits for a validation slot meanwhile. The scripts take their
        # slots with the calls bin/check-ios makes, for less time.
        turn = Path(f"{self.slot}.turn")
        env = {"IOS_APP_CHECK_LEND_SECONDS": "0"}
        nested = [sys.executable, "-c", SCRIPT, "lend", "true"]
        for order in itertools.permutations(("lend", "keep", "nested")):
            with self.subTest(order):
                turn.write_text("nobody")
                runs = {"lend": self.script("lend", "true", FAKE_RUN="lend", **env)}
                self.wait_for_text(runs["lend"][1], "Gave back validation slot 1", runs["lend"][0])
                runs["keep"] = self.script("keep", "true", FAKE_RUN="keep", **env)
                runs["nested"] = self.script("none", *nested, FAKE_RUN="nested", **env)
                for name in ("keep", "nested"):
                    self.wait_for_text(runs[name][1], "waiting for one of 1 build slots", runs[name][0])
                tooling = self.script("none", "true", **env)
                self.wait_for_text(tooling[1], "Waiting for a validation slot", tooling[0])
                for name in order:
                    turn.write_text(name)
                    self.finish(*runs[name])
                self.finish(*tooling)

    def test_a_check_nested_in_a_holder_of_both_slots_reuses_them(self):
        lock = self.take()
        release = self.base / "release"
        env = {"IOS_APP_VALIDATION_SLOTS": "1", "IOS_APP_CHECK_LEND_SECONDS": "0"}
        script, output = self.script("lend", "bin/check-ios", **env)
        self.wait_for_text(output, "Gave back validation slot 1", script)
        other, other_output = self.script("none", "sh", "-c", HOLD, str(release), **env)
        self.wait_for(f"{release}.started", "the other script's work", other)
        lock.close()
        self.finish(script, output)
        self.assertIn("Took validation slot 2", output.read_text())
        self.assertNotIn("Waiting for a validation slot", output.read_text())
        self.assertEqual(len(self.taken()), 1)
        release.touch()
        self.finish(other, other_output)

    def test_a_build_slot_named_without_its_descriptor_leaves_the_wait_supervised(self):
        # As when a script between the slot's holder and this run closed the descriptor, whose number then names a file
        # this run opened, or one it opens next. A supervisor that failed would leave a stopped run's wait in line.
        for number in range(3, 9):
            with self.subTest(number):
                script, output = self.script("lend", "true", BUILD_SLOT_FD=str(number))
                self.finish(script, output)
                self.assertNotIn("Traceback", output.read_text())
                self.assertEqual(len(self.taken()), number - 2)

    def test_leaves_a_free_validation_slot_to_a_run_that_waits_for_one_and_holds_its_own_until_it_ends(self):
        lock = self.take()
        release = self.base / "release"
        check, output = self.start(IOS_APP_CHECK_LEND_SECONDS="0", IOS_APP_VALIDATION_SLOTS="1",
                                   IOS_APP_SIMULATORS_ALONE="1", FAKE_HOLD_boot=str(release))
        self.wait_for_text(output, "Gave back validation slot 1", check)
        # A run in line for the slot that has yet to look again since it came free.
        with (self.home / ".cache/ios-app/validation-queue/1.lock").open("w") as ticket:
            fcntl.flock(ticket, fcntl.LOCK_EX)
            lock.close()
            self.wait_for(f"{release}.started", "the Simulator's boot", check)
        self.assertRegex(self.validation_slot(2).read_text(), rf"^pid {check.pid} since .+: bin/check-ios in ")
        with self.validation_slot(1).open() as free, self.validation_slot(2).open() as held:
            fcntl.flock(free, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release.touch()
            self.finish(check, output)
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(self.validation_slot(2).read_text(), "")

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
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assertEqual(self.taken(), [])
        self.assertNotIn("swift", self.steps())

    def test_the_wrapper_s_record_and_its_failure_name_the_command_that_asked_for_the_slot(self):
        # The wrapper adds the checkout to its record itself.
        self.finish(*self.script("lend", "true"))
        self.check(check=0)
        self.assertEqual(self.taken(), [["xcodebuild", "bin/a-script Driver.swift"], ["xcodebuild", "bin/check-ios"]])
        self.take()
        script, output = self.script("lend", "true", FAKE_BUILD_SLOT_GIVE_UP="1")
        self.assertEqual(script.wait(timeout=HANG_GUARD), 1)
        self.assertIn("NoBuildSlot: bin/a-script Driver.swift got no build slot: ", output.read_text())

    def test_runs_without_a_slot_when_the_wrapper_can_take_none(self):
        self.take()
        result = self.check(check=0, FAKE_BUILD_SLOT_BROKEN="1")
        self.assertNotIn("Took a build slot", result.stdout)

    def test_a_format_difference_fails_without_waiting_for_the_slot(self):
        self.take()
        result = self.check(check=1, FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]")
        self.assertIn("1 difference(s) from .swift-format", result.stderr)
        self.assertNotIn("waiting for", result.stderr)


class BuildSlotOrLaneTests(BuildSlots, SecondMac):
    """A check that waits for a build slot while every lane on the second Mac is busy."""

    def wait_for_both(self, **env):
        """Hold the build slot and both lanes, start a check, wait until it stands in the wrapper's line, and return the
        check, its output, the build slot's lock, and a lane's."""
        slot, (lane, _) = self.take(), self.hold_lanes("nightly test runs", "third bin/check-ios")
        # However long a loaded Mac takes, the check lends its validation slot only as it leaves the wrapper's line.
        process, output = self.start(IOS_APP_VALIDATION_SLOTS="1", IOS_APP_CHECK_LEND_SECONDS=str(HANG_GUARD), **env)
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        return process, output, slot, lane

    def report(self):
        """The report of the only run whose evidence is here."""
        (run,) = self.runs()
        return json.loads((run / "run.json").read_text())

    def test_runs_in_a_lane_that_frees_first_and_leaves_both_lines_here(self):
        release = self.base / "release"
        process, output, slot, lane = self.wait_for_both(REMOTE_FAKE_HOLD_test=str(release))
        lane.close()
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        self.wait_until_free(self.validation_slot(1))
        # A check still in the wrapper's line would take the build slot now.
        slot.close()
        time.sleep(1)
        self.take()
        release.touch()
        self.finish(process, output)
        self.assertEqual(self.taken(), [])
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", output.read_text())
        self.assertNotIn("xcodebuild test", self.steps())
        # Its evidence replaced what the check had here, and its pass counts here.
        self.assertEqual(self.report()["result"], "passed")
        self.assertEqual([record["host"] for record in self.records()], [HOST])

    def test_runs_here_when_the_build_slot_frees_first(self):
        process, output, slot, _ = self.wait_for_both()
        self.wait_for_text(output, "Waiting for a build slot here or a lane on the second Mac, busy with nightly test "
                                   "runs; third bin/check-ios, whichever frees first.", process)
        slot.close()
        self.finish(process, output)
        self.assertIn("iOS checks passed with no warnings", output.read_text())
        self.assertEqual(self.steps().count("xcodebuild test"), 1)
        self.assertEqual(self.remote_tests(), [])

    def test_gives_back_a_build_slot_it_gets_just_as_a_lane_takes_it(self):
        started, release = self.base / "started", self.base / "release"
        process, output, slot, lane = self.wait_for_both(REMOTE_FAKE_HOLD_LANE=str(started),
                                                         REMOTE_FAKE_HOLD_test=str(release))
        lane.close()
        self.wait_for(f"{started}.started", "the lane to take the check", process)
        slot.close()
        self.wait_for(f"{self.slot}.taken", "the wrapper to take the slot", process)
        started.touch()
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        self.wait_until_free(self.slot, self.validation_slot(1))
        release.touch()
        self.finish(process, output)
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}", output.read_text())

    def test_joins_the_line_again_when_the_run_there_ends_without_a_result(self):
        release = self.base / "release"
        process, output, slot, lane = self.wait_for_both(REMOTE_FAKE_HOLD_test=str(release))
        lane.close()
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        self.signal_commands(f"{self.lanes}/lane-1/bin/check-ios --here", signal.SIGKILL)
        deadline = time.monotonic() + HANG_GUARD
        while output.read_text().count("waiting for one of 1 build slots") < 2:
            self.assertIsNone(process.poll(), output.read_text())
            self.assertLess(time.monotonic(), deadline, output.read_text())
            time.sleep(0.05)
        slot.close()
        self.finish(process, output)
        self.assertIn(f"Running on this Mac: the second Mac, {HOST}, ended its run with exit status 3 and no result.",
                      output.read_text())
        self.assertIn("iOS checks passed with no warnings", output.read_text())
        self.assertEqual(self.steps().count("xcodebuild test"), 1)
        self.assertEqual(self.report()["result"], "passed")

    def test_keeps_its_place_in_line_when_the_second_mac_can_no_longer_take_it(self):
        process, output, slot, _ = self.wait_for_both()
        self.lose_host(self.tools)
        self.wait_for_text(output, f"Running on this Mac: the second Mac, {HOST}, can't run it: sending the commit to it "
                                   "failed: ssh: connect to host mini port 22: Host is down", process)
        slot.close()
        self.finish(process, output)
        self.assertEqual(output.read_text().count("waiting for one of 1 build slots"), 1)
        self.assertEqual(self.steps().count("xcodebuild test"), 1)

    def test_keeps_its_place_in_line_when_the_lane_it_gets_refuses_it(self):
        # Before the check asks for a lane, it goes by the fullest one's build output, but it gets the empty one.
        self.fill_lane(2, DerivedData=9)
        process, output, slot, lane = self.wait_for_both(REMOTE_FAKE_FREE_GB="33")
        lane.close()
        self.wait_for_text(output, "The second Mac can't run the check in lane 1: its disk has 33.0 GB free", process)
        self.wait_for_text(output, f"Running on this Mac: the second Mac, {HOST}, ended its run with exit status 3",
                           process)
        slot.close()
        self.finish(process, output)
        # It gives that back as it leaves the wrapper's line.
        self.assertNotIn("Gave back validation slot", output.read_text())
        self.assertEqual(self.steps().count("xcodebuild test"), 1)

    def test_fails_when_the_run_there_fails(self):
        process, output, _, lane = self.wait_for_both(**ENDS_SOON)
        lane.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", output.read_text())
        # The report is the second Mac's own.
        self.assertIn(str(self.lanes), self.report()["error"])
        self.assertEqual(self.records(), [])


class LaneOrderTests(BuildSlots, SecondMac):
    """Which of the checks that wait for a lane on the second Mac tries for the next, once the user put one first."""

    KEPT = "a lane on the second Mac, kept for pid {} since "
    BUSY = "a lane on the second Mac, busy with nightly test runs; third bin/check-ios, "

    def test_a_check_put_first_takes_the_next_free_lane_and_then_the_others_go_on(self):
        self.hold(self.validation_slot(1), text="pid 1: bin/check-ios in /elsewhere\n")
        lanes, release = self.hold_lanes("nightly test runs", "third bin/check-ios"), self.base / "release"
        other, other_output = self.start(IOS_APP_VALIDATION_SLOTS="1")
        self.wait_for_text(other_output, self.BUSY, other)
        first, output = self.start(checkout=self.second_checkout(), IOS_APP_VALIDATION_SLOTS="1",
                                   REMOTE_FAKE_HOLD_test=str(release), **self.put_first("check", 100))
        self.wait_for_text(other_output, self.KEPT.format(first.pid), other)
        lanes[0].close()
        self.wait_for(f"{release}.started", "the second Mac's tests", first)
        # The other one now tries again, and runs beside it once the second lane frees.
        self.wait_for_text(other_output, "busy with app bin/check-ios from ", other)
        lanes[1].close()
        self.finish(other, other_output)
        self.assertIsNone(first.poll(), output.read_text())
        release.touch()
        self.finish(first, output)
        for path in (output, other_output):
            self.assertIn(f"iOS checks passed on the second Mac, {HOST}", path.read_text())

    def put_first_while_others_wait(self):
        """Start two checks that wait for a build slot or a lane, have the user put the second first, and wait until the
        other, which they put first later, leaves lanes to it. Return the second check, its output, and a function that
        waits until the other tries for lanes again."""
        self.take()
        self.hold_lanes("nightly test runs", "third bin/check-ios")
        other, other_output = self.start(**self.put_first("other", 200))
        self.wait_for_text(other_output, self.BUSY, other)
        # The second check's own ssh, once a test makes one, and a build slot that no other job takes.
        self.own_tools, own_slot = self.base / "own-tools", self.base / "own-slot.lock"
        self.own_tools.mkdir()
        self.turn = Path(f"{own_slot}.turn")
        self.turn.write_text("nobody")
        first, output = self.start(checkout=self.second_checkout(), FAKE_RUN="first", FAKE_BUILD_SLOT=str(own_slot),
                                   PATH=os.pathsep.join([str(self.own_tools), self.env["PATH"]]),
                                   FAKE_HOLD_build=str(self.base / "build"), **self.put_first("check"))
        self.addCleanup(self.end, first, other)
        self.wait_for_text(output, self.KEPT.format(other.pid), first)
        self.put_first("check", 100)
        self.wait_for_text(other_output, self.KEPT.format(first.pid), other)
        tries = other_output.read_text().count(self.BUSY)

        def wait_for_the_other():
            deadline = time.monotonic() + HANG_GUARD
            while other_output.read_text().count(self.BUSY) == tries:
                self.assertIsNone(other.poll(), other_output.read_text())
                self.assertLess(time.monotonic(), deadline, other_output.read_text())
                time.sleep(0.05)
        return first, output, wait_for_the_other

    def test_others_try_for_lanes_again_once_a_check_put_first_can_use_none(self):
        first, output, wait_for_the_other = self.put_first_while_others_wait()
        self.lose_host(self.own_tools)
        wait_for_the_other()
        self.assertIsNone(first.poll(), output.read_text())
        self.assertIn(f"Running on this Mac: the second Mac, {HOST}, can't run it", output.read_text())

    def test_others_try_for_lanes_again_once_a_check_put_first_runs_here(self):
        first, output, wait_for_the_other = self.put_first_while_others_wait()
        self.turn.write_text("first")
        wait_for_the_other()
        self.assertIsNone(first.poll(), output.read_text())
        self.assertIn("Took a build slot for the rest of the check", output.read_text())

    def test_others_try_for_lanes_again_once_a_check_put_first_is_killed(self):
        first, _, wait_for_the_other = self.put_first_while_others_wait()
        first.kill()
        wait_for_the_other()


if __name__ == "__main__":
    unittest.main()
