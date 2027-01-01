"""Exercise bin/test-ios, on this Mac and in a lane of the second Mac that test_second_mac.py's fake ssh stands in
for."""

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import unittest

from ios_fixture import HANG_GUARD, SETTINGS, stop_once
from test_build_slot import BuildSlots
from test_second_mac import HOST, SIMULATOR, SecondMac

LIST = "AppUITests/ListTests/testList"
ONLY = f"-only-testing:{LIST}"
APP, NEW_TESTS = "ios/App/App.swift", "ios/AppUITests/NewTests.swift"
FAILURE = {"failureText": "XCTAssertTrue failed\nwith a note", "targetName": "AppUITests",
           "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testAdd"}
# Swift Testing functions, with braces and names where Swift has no code, and an XCTest class.
SWIFT_TESTS = r'''import Testing
import XCTest

@Test func launches() {}

/* struct PlayerTests { @Test func closes(at time: Int) {} */
struct PlayerTests {
  let marks = ["{", "\"{", #"a "quoted" {"#]  // {

  @Test("Ends its sound {", arguments: [{ 1 }, { 2 }].map { $0() })
  func closes<Value: Equatable>(
    by hiding: Value, _ rates: [String: Int] = ["a": 1], then: (Int, Int) -> Void = { _, _ in }
  ) async throws {
    func pauses(for time: Int) {}
  }

  @Test func loads() {}
  @Test(arguments: [1]) func loads(from page: Int) {}
  func helps() {}
  @Test func `default`() {}
  @Test func `ends at once`() {}
}

extension PlayerTests {
  enum Slow {
    @Test @MainActor func pauses() async {}
  }
}

final class ListTests: XCTestCase {
  func testList() {}
}
'''
# Suites of the same names in another target.
OTHER_SWIFT_TESTS = '''import Testing

struct PlayerTests {
  @Test(arguments: [1]) func closes(after time: Int) {}
  @Test(arguments: [1]) func loads(at time: Int) {}
  @Test func opens() {}
}

struct ListTests {
  @Test func testList() {}
}
'''

# Hooks for the mirror that make the first two pushes to it receive at once. Each names the folder that holds what it
# received, which goes once the mirror has taken or refused that. The one taken ends only after the other is refused.
MEET = """#!/bin/sh
echo "$GIT_QUARANTINE_PATH" >> received
"""
OUTLAST = """#!/bin/sh
until [ "$(wc -l < received)" -ge 2 ] || [ ! -e HEAD ]; do sleep 0.02; done
head -n 2 received | while read -r folder; do
    while [ -e "$folder" ]; do sleep 0.02; done
done
"""


class TestIOS(SecondMac):
    def prepare(self):
        super().prepare()
        self.tested = self.base / "tested.jsonl"
        self.env["FAKE_TESTED"] = str(self.tested)
        # Whatever runs these tests may pass its own tests such variables.
        for name in [name for name in self.env if name.startswith("TEST_RUNNER_")]:
            del self.env[name]

    def focused(self, *args, check=0, **env):
        """Run bin/test-ios, asserting its exit status."""
        result = self.run_command(str(self.repo / "bin/test-ios"), *args, check=False, env=env)
        self.assertEqual(result.returncode, check, (result.stdout, result.stderr))
        return result

    def start_focused(self, *args, **env):
        return self.start_command(str(self.repo / "bin/test-ios"), *args, **env)

    def seen_runs(self):
        """Return what each test run found, here or there: its checkout, variables, and Swift files."""
        return [json.loads(line) for line in self.tested.read_text().splitlines()] if self.tested.exists() else []

    def evidence(self):
        """Return the folder of each run of the command here."""
        folder = self.repo / ".build/xcode/tests"
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def report(self):
        (run,) = self.evidence()
        return json.loads((run / "run.json").read_text())

    def run_command_of_tests(self, events=None):
        """Return the arguments of the only test run."""
        (command,) = [event for event in self.events("xcodebuild", events) if event[-1] == "test"]
        return command

    def assert_no_records(self):
        self.assertEqual(list((self.repo / ".git").glob("ios-app-checks/*")), [])

    def assert_ended(self, started):
        """Fail while the step that wrote its process ID to this file still runs."""
        with self.assertRaises(ProcessLookupError):
            os.kill(int(Path(started).read_text()), 0)


class LaneTests(TestIOS):
    def test_runs_a_commit_in_a_lane_and_brings_its_evidence_back_but_records_no_pass(self):
        result = self.focused(ONLY)
        self.assertIn(f"Testing the working tree, {self.head(self.repo)[:12]} with no uncommitted changes.",
                      result.stdout)
        self.assertIn("Running on the second Mac", result.stderr)
        (run,) = self.evidence()
        self.assertIn(f"Test evidence: {run}\n", result.stdout)
        self.assertIn(f"The tests passed on the second Mac, {HOST}, with no warnings. Only bin/check-ios records a "
                      f"pass. Evidence: {run}\n", result.stdout)
        # The run there leaves these to the one here.
        self.assertEqual((result.stdout.count("Testing "), result.stdout.count("The tests passed")), (1, 1))
        lane = self.lanes / "lane-1"
        self.assertNotIn(str(lane), result.stdout)
        self.assertEqual(self.head(lane), self.head(self.repo))
        self.assertIn(f"nice -n 10 {lane}/bin/test-ios --here {ONLY}\n", self.desktop_events.read_text())
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3")])
        self.assertIn(ONLY, self.run_command_of_tests(self.remote_events))
        self.assertNotIn("xcodebuild test", self.steps())
        self.assertEqual((self.report()["result"], self.report()["only"]), ("passed", [LIST]))
        self.assertTrue((run / "Tests-iPhone.xcresult/summary.json").is_file())
        self.assertTrue((run / "tests-iPhone.log").is_file())
        self.assertEqual(json.loads((self.lane_locks / "lane-1.lock").read_text())["line"].split(", pid")[0],
                         f"app bin/test-ios from {socket.gethostname()} for {self.head(self.repo)[:12]}")
        self.assert_no_records()
        self.check("--verify", check=1)

    def test_runs_of_one_new_commit_started_at_once_each_get_a_lane(self):
        mirror = self.lanes / "mirror.git"
        self.run_command("git", "init", "--quiet", "--bare", str(mirror))
        # Store even this small push as a pack, as git does one of 100 objects, which gets the same name in both runs.
        self.run_command("git", "config", "receive.unpackLimit", "1", cwd=mirror)
        for name, script in (("pre-receive", MEET), ("update", OUTLAST)):
            (mirror / "hooks" / name).write_text(script)
            (mirror / "hooks" / name).chmod(0o755)
        for process, output in [self.start_focused(ONLY) for _ in range(2)]:
            self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
            self.assertIn(f"The tests passed on the second Mac, {HOST}", output.read_text())
            self.assertNotIn("Running on this Mac", output.read_text())

    def test_runs_uncommitted_changes_in_a_lane_and_leaves_the_checkout_as_it_was(self):
        self.write(APP, "struct App { let staged = true }\n")
        self.git("add", APP)
        self.write(APP, "struct App { let changed = true }\n")
        self.write(NEW_TESTS, "final class NewTests: XCTestCase {}\n")
        self.write(".build/ignored.swift", "\n")
        (self.repo / "ios/AppKit/Sources/AppKit/Kit.swift").unlink()
        before = [self.git("status", "--porcelain"), self.head(self.repo), self.git("diff", "--cached"),
                  self.git("for-each-ref")]
        result = self.focused("-only-testing:AppUITests/NewTests/testNew")
        self.assertIn(f"Testing the working tree, {before[1][:12]} with its uncommitted changes.", result.stdout)
        self.assertIn(f"The tests passed on the second Mac, {HOST}", result.stdout)
        (run,) = self.seen_runs()
        self.assertEqual(run["checkout"], str(self.lanes / "lane-1"))
        self.assertEqual(run["files"], {APP: "struct App { let changed = true }\n",
                                        NEW_TESTS: "final class NewTests: XCTestCase {}\n",
                                        "ios/AppKit/Package.swift": "// package\n"})
        self.assertEqual([self.git("status", "--porcelain"), self.head(self.repo), self.git("diff", "--cached"),
                          self.git("for-each-ref")], before)
        self.assert_no_records()

    def test_a_stop_ends_its_run_there_and_frees_the_lane(self):
        release = self.base / "release"
        process, output = self.start_focused(ONLY, REMOTE_FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.wait_for_lanes()
        self.assert_ended(f"{release}.started")
        self.assertNotIn("ios-app-check", (self.base / "remote-simulators.json").read_text())
        (stopped,) = self.lanes.glob("lane-1/.build/xcode/tests/*/run.json")
        self.assertTrue(json.loads(stopped.read_text())["stopped"])
        # The next run gets that lane.
        self.assertIn("in lane 1,", self.focused(ONLY).stderr)

    def test_names_each_test_that_failed_there_with_why_and_records_no_failure(self):
        result = self.focused("-only-testing:AppUITests/ListTests/testAdd", check=1,
                              REMOTE_FAKE_FAILURES=json.dumps({"Tests": {"failures": [FAILURE]}}))
        self.assertIn("AppUITests/ListTests/testAdd failed on iPhone: XCTAssertTrue failed\n    with a note\n",
                      result.stderr)
        (run,) = self.evidence()
        self.assertIn(f"bin/test-ios failed on the second Mac, {HOST}: ", result.stderr)
        self.assertTrue(result.stderr.endswith(f"; its evidence is in {run}\n"), result.stderr)
        self.assertEqual(self.report()["failedTests"][0]["test"], "AppUITests/ListTests/testAdd")
        self.assertNotIn("Swift Testing", result.stderr)
        self.assertNotIn("xcodebuild test", self.steps())
        self.assert_no_records()

    def test_fails_when_a_test_it_names_did_not_run(self):
        result = self.focused(ONLY, check=1, REMOTE_FAKE_FAILURES=json.dumps(
            {"Tests": {"unrun": [f"test://com.apple.xcode/App/{LIST}"]}}))
        self.assertIn(f"If {LIST} is a Swift Testing function, it didn't run, since its name needs its parentheses and "
                      f"argument labels, as in '{LIST}()' or '{LIST}(by:)'.\n", result.stderr)

    def test_completes_the_name_of_a_swift_testing_function_and_no_other(self):
        self.write("ios/AppTests/PlayerTests.swift", SWIFT_TESTS)
        names = {"AppTests/PlayerTests/closes": "AppTests/PlayerTests/closes(by:_:then:)",
                 "AppTests/PlayerTests/Slow/pauses": "AppTests/PlayerTests/Slow/pauses()",
                 "AppTests/PlayerTests/default": "AppTests/PlayerTests/default()",
                 "AppTests/PlayerTests/ends at once": "AppTests/PlayerTests/`ends at once`()",
                 "AppTests/launches": "AppTests/launches()"}
        kept = ["AppTests/PlayerTests/loads(from:)", "AppTests/PlayerTests/helps", "AppTests/PlayerTests/pauses",
                "AppTests/PlayerTests", "AppTests", "AppTests/ListTests/testList"]
        result = self.focused(*(f"-only-testing:{name}" for name in (*names, *kept)),
                              "-skip-testing:AppTests/PlayerTests/closes")
        for name, full in names.items():
            self.assertIn(f"{name} is a Swift Testing function, so this names it in full: {full}\n", result.stdout)
        self.assertEqual(self.report()["only"], [*names.values(), *kept])
        self.assertIn("-skip-testing:AppTests/PlayerTests/closes(by:_:then:)",
                      self.run_command_of_tests(self.remote_events))

    def test_looks_for_a_swift_testing_function_only_in_the_target_it_names(self):
        self.write("ios/AppTests/PlayerTests.swift", SWIFT_TESTS)
        self.write("SyncTests/PlayerTests.swift", OTHER_SWIFT_TESTS)
        names = {"AppTests/PlayerTests/closes": "AppTests/PlayerTests/closes(by:_:then:)",
                 "SyncTests/PlayerTests/closes": "SyncTests/PlayerTests/closes(after:)",
                 "SyncTests/ListTests/testList": "SyncTests/ListTests/testList()",
                 "AppTests/PlayerTests/opens": "AppTests/PlayerTests/opens",
                 # No folder has this target's name, so every source counts.
                 "ElsewhereTests/PlayerTests/opens": "ElsewhereTests/PlayerTests/opens()"}
        self.focused(*(f"-only-testing:{name}" for name in names))
        self.assertEqual(self.report()["only"], list(names.values()))

    def test_refuses_a_name_that_several_swift_testing_functions_share_before_it_waits(self):
        self.write("ios/AppTests/PlayerTests.swift", SWIFT_TESTS)
        self.write("SyncTests/PlayerTests.swift", OTHER_SWIFT_TESTS)
        result = self.focused("-only-testing:AppTests/PlayerTests/loads", check=1)
        self.assertIn("AppTests/PlayerTests/loads could be any of these Swift Testing functions, so name each one you "
                      "mean in full: 'AppTests/PlayerTests/loads()', 'AppTests/PlayerTests/loads(from:)'",
                      result.stderr)
        self.assertFalse(self.ssh_events.exists())

    def test_a_result_there_survives_a_connection_that_fails_before_its_evidence_arrives(self):
        result = self.focused(ONLY, **self.drop_evidence(1))
        self.assertIn("so this Mac asks it for the run's result.", result.stdout)
        self.assertIn(f"The tests passed on the second Mac, {HOST}", result.stdout)
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3")])

    def test_passes_on_its_choices_the_options_of_xcodebuild_and_the_tests_variables(self):
        self.focused("--test-plan", "Slow", "--destination=iPad", "--alone", "--test-timeout", "5",
                     "-skip-testing:AppTests", "-test-iterations", "20", "-run-tests-until-failure",
                     TEST_RUNNER_MODE="fast path=1", OTHER_MODE="slow")
        command = self.run_command_of_tests(self.remote_events)
        for expected in (["-testPlan", "Slow"], ["-parallel-testing-enabled", "NO"],
                         ["-skip-testing:AppTests", "-test-iterations", "20", "-run-tests-until-failure"]):
            self.assertIn(json.dumps(expected)[1:-1], json.dumps(command))
        self.assertIn("simctl bootstatus", self.remote_steps())
        (run,) = self.seen_runs()
        self.assertEqual(run["variables"], {"TEST_RUNNER_MODE": "fast path=1"})
        self.assertEqual(list(self.report()["phases"]), ["tests on iPad"])

    def test_runs_in_a_lane_while_a_check_uses_this_checkout(self):
        release = self.base / "release"
        check, output = self.start("--here", FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "the check's tests", check)
        self.assertIn(f"The tests passed on the second Mac, {HOST}", self.focused(ONLY).stdout)
        release.touch()
        self.assertEqual(check.wait(timeout=HANG_GUARD), 0, output.read_text())


class BuildSlotTests(BuildSlots, TestIOS):
    """A run that held this checkout and waited for a build slot here when a lane took it."""

    def start_in_a_lane(self, release):
        """Return that run, its output, and the build slot's lock, once its tests run there."""
        slot, (lane, _) = self.take(), self.hold_lanes("nightly test runs", "third bin/check-ios")
        process, output = self.start_focused(ONLY, FAKE_RUN="focused", REMOTE_FAKE_HOLD_test=str(release))
        self.wait_for_text(output, "waiting for one of 1 build slots", process)
        lane.close()
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        return process, output, slot

    def test_a_run_in_a_lane_leaves_this_checkout_to_others(self):
        release = self.base / "release"
        process, output, slot = self.start_in_a_lane(release)
        self.wait_until_free(self.repo / ".git/ios-app-check.lock")
        slot.close()
        self.check("--here", check=0)
        release.touch()
        self.finish(process, output)
        self.assertIn(f"The tests passed on the second Mac, {HOST}", output.read_text())

    def test_a_run_that_its_lane_lost_waits_for_this_checkout_without_the_slots(self):
        release, turn = self.base / "release", Path(f"{self.slot}.turn")
        process, output, slot = self.start_in_a_lane(release)
        self.wait_until_free(self.repo / ".git/ios-app-check.lock")
        check, checked = self.start("--here", FAKE_RUN="check")
        self.wait_for_text(checked, "waiting for one of 1 build slots", check)
        turn.write_text("focused")
        slot.close()
        self.signal_commands(f"{self.lanes}/lane-1/bin/test-ios --here", signal.SIGKILL)
        # It gets the build slot, which the check that holds this checkout waits for.
        self.wait_for_text(output, "Waiting for the other run in this checkout to finish", process)
        turn.write_text("check")
        self.finish(check, checked)
        turn.unlink()
        self.finish(process, output)
        self.assertIn("The tests passed with no warnings", output.read_text())


class HereTests(TestIOS):
    def test_runs_the_working_tree_in_place_while_every_lane_is_taken(self):
        self.hold_lanes("other bin/check-ios", "third bin/check-ios")
        self.write(APP, "struct App { let changed = true }\n")
        result = self.focused(ONLY)
        self.assertIn("Running on this Mac: the second Mac is busy with other bin/check-ios; third bin/check-ios, and "
                      "a validation slot here is free.", result.stdout)
        self.assertIn("The tests passed with no warnings. Only bin/check-ios records a pass.", result.stdout)
        (run,) = self.seen_runs()
        self.assertEqual((run["checkout"], run["files"][APP]),
                         (str(self.repo), "struct App { let changed = true }\n"))
        self.assertIn(ONLY, self.run_command_of_tests())
        self.assertEqual((self.left(), self.report()["result"]), ([], "passed"))
        self.assert_no_records()

    def test_waits_for_a_lane_or_the_other_run_in_this_checkout(self):
        release = self.base / "release"
        lanes = self.hold_lanes("other bin/check-ios", "third bin/check-ios")
        check, output = self.start("--here", FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "the check's tests", check)
        process, focused = self.start_focused(ONLY)
        self.wait_for_text(focused, "Waiting for a lane on the second Mac, busy with other bin/check-ios; third "
                                    "bin/check-ios, or for the other run in this checkout to finish.", process)
        release.touch()
        for run, text in ((check, output), (process, focused)):
            self.assertEqual(run.wait(timeout=HANG_GUARD), 0, text.read_text())
        self.assertIn("The tests passed with no warnings", focused.read_text())
        for lane in lanes:
            lane.close()

    def test_says_when_the_working_tree_changed_while_it_waited(self):
        lock = self.hold(self.repo / ".git/ios-app-check.lock")
        process, output = self.start_focused("--here", ONLY)
        self.wait_for_text(output, "Waiting for the other run in this checkout to finish", process)
        self.write(APP, "struct App { let later = true }\n")
        lock.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn("The working tree changed while this waited", output.read_text())

    def test_keeps_the_evidence_of_the_newest_runs_and_of_each_that_goes_on(self):
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        folder = self.repo / ".build/xcode/tests"
        names = [f"p{os.getpid()}-running", "unnamed", *[f"p{ended.pid}-ended{number}" for number in range(3)]]
        older = [folder / f"20200101-00000{number}-{name}" for number, name in enumerate(names)]
        for run in older:
            run.mkdir(parents=True)
        self.focused("--here", ONLY)
        self.assertEqual(self.evidence()[:-1], [older[0], *older[3:]])

    def test_a_stop_deletes_its_simulator(self):
        release = self.base / "release"
        process, output = self.start_focused("--here", ONLY, FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "its tests", process)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assert_ended(f"{release}.started")
        self.assertEqual(self.left(), [])

    def test_refuses_what_it_does_not_take(self):
        for args, reason in ((["-destination", "platform=macOS"], "unknown option -destination"),
                             (["-parallel-testing-worker-count", "8"], "unknown option -parallel-testing-worker-count"),
                             (["-only-testing"], "unknown option -only-testing"),
                             (["AppUITests"], "unknown option AppUITests"),
                             (["-test-iterations"], "-test-iterations needs a value"),
                             (["--with", "ios"], "--with needs --at"),
                             (["--test-timeout", "0"], "--test-timeout must be positive")):
            with self.subTest(args):
                self.assertIn(reason, self.focused(*args, check=2).stderr)
        self.assertEqual(self.events(), [])
        self.assertFalse(self.ssh_events.exists())


class RevisionTests(TestIOS):
    """A revision from before the bundle had this command, then new code and tests."""

    def setUp(self):
        super().setUp()
        tools = {path: path.read_text() for path in (self.repo / "bin/test-ios", self.repo / "bin/_ios_tests.py")}
        for path in tools:
            path.unlink()
        self.old = self.commit("As before the bundle's update")
        for path, text in tools.items():
            path.write_text(text)
        (self.repo / "bin/test-ios").chmod(0o755)
        self.write(APP, "struct App { let fixed = true }\n")
        self.write(NEW_TESTS, "final class NewTests: XCTestCase {}\n")
        self.commit("Fix the app, with a test")
        self.write(NEW_TESTS, "final class NewTests: XCTestCase { func testNew() {} }\n")

    def assert_tested_the_new_test_on_the_old_code(self, checkout):
        (run,) = self.seen_runs()
        self.assertEqual((run["checkout"], run["files"][APP], run["files"][NEW_TESTS]),
                         (str(checkout), "struct App {}\n", "final class NewTests: XCTestCase { func testNew() {} }\n"))
        self.tested.unlink()

    def test_runs_the_working_trees_tests_on_a_revision_in_a_lane(self):
        result = self.focused("--at", "HEAD~1", "--with", "ios/AppUITests", ONLY)
        self.assertIn(f"Testing HEAD~1 ({self.old[:12]}) with this checkout's ios/AppUITests.", result.stdout)
        self.assertIn(f"The tests passed on the second Mac, {HOST}", result.stdout)
        self.assert_tested_the_new_test_on_the_old_code(self.lanes / "lane-1")
        self.focused("--at", "HEAD~1", ONLY)
        self.assertNotIn(NEW_TESTS, self.seen_runs()[0]["files"])

    def test_runs_a_revision_here_in_a_checkout_of_its_own_that_it_deletes(self):
        # As a run that was killed leaves it.
        checkout = self.repo / ".build/xcode/revision"
        self.git("worktree", "add", "--quiet", "--detach", str(checkout))
        changes = self.git("status", "--porcelain")
        result = self.focused("--here", "--at", self.old, "--with", NEW_TESTS, ONLY)
        self.assert_tested_the_new_test_on_the_old_code(checkout)
        (run,) = self.evidence()
        self.assertIn(f"The tests passed with no warnings. Only bin/check-ios records a pass. Evidence: {run}",
                      result.stdout)
        self.assertEqual(result.stdout.count("Test evidence: "), 1)
        self.assertTrue((run / "Tests-iPhone.xcresult/summary.json").is_file())
        self.assertEqual(self.report()["result"], "passed")
        self.assertFalse(checkout.exists())
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertEqual((self.git("status", "--porcelain"), self.left()), (changes, []))

    def test_a_failure_of_a_revision_here_fails_the_run(self):
        result = self.focused("--here", "--at", self.old, ONLY, check=1,
                              FAKE_FAILURES=json.dumps({"Tests": {"failures": [FAILURE]}}))
        self.assertIn("AppUITests/ListTests/testAdd failed on iPhone: XCTAssertTrue failed", result.stderr)
        self.assertIn(f"bin/test-ios failed on {self.old} ({self.old[:12]}); its evidence is in "
                      f"{self.evidence()[0]}", result.stderr)
        self.assertFalse((self.repo / ".build/xcode/revision").exists())

    def test_a_stop_ends_a_revisions_run_here_and_deletes_its_checkout(self):
        release = self.base / "release"
        process, output = self.start_focused("--here", "--at", self.old, ONLY, FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "its tests", process)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assert_ended(f"{release}.started")
        self.assertEqual(self.left(), [])
        self.assertFalse((self.repo / ".build/xcode/revision").exists())

    def test_a_stop_just_after_a_revisions_run_here_deletes_its_checkout(self):
        self.focused("--here", "--at", self.old, ONLY, check=130,
                     **stop_once(self.base, "checked_out", "run_revision", "remove"))
        self.assertIn("xcodebuild test", self.steps())
        self.assertFalse((self.repo / ".build/xcode/revision").exists())
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)

    def test_a_kill_ends_a_revisions_run_here_which_keeps_the_checkout_until_it_has_cleaned_up(self):
        release, shutdown = self.base / "release", self.base / "shutdown"
        process, output = self.start_focused("--here", "--at", self.old, ONLY, FAKE_HOLD_test=str(release),
                                             FAKE_HOLD_shutdown=str(shutdown))
        self.wait_for(f"{release}.started", "its tests", process)
        process.kill()
        process.wait(timeout=HANG_GUARD)
        self.wait_for(f"{shutdown}.started", "its cleanup")
        self.assert_ended(f"{release}.started")
        after, waiting = self.start_focused("--here", "--at", self.old, ONLY)
        self.wait_for_text(waiting, "Waiting for the other run in this checkout to finish", after)
        self.assertTrue((self.repo / ".build/xcode/revision/bin/test-ios").is_file())
        shutdown.touch()
        self.assertEqual(after.wait(timeout=HANG_GUARD), 0, waiting.read_text())
        self.assertFalse((self.repo / ".build/xcode/revision").exists())
        self.assertTrue(json.loads((self.evidence()[0] / "run.json").read_text())["stopped"])
        self.assertEqual(self.left(), [])

    def test_names_a_revision_or_path_it_cannot_find(self):
        self.assertIn("nowhere", self.focused("--at", "nowhere", check=1).stderr)
        self.assertIn("ios/Nothing", self.focused("--at", "HEAD~1", "--with", "ios/Nothing", check=1).stderr)


class FurtherPlanTests(TestIOS):
    settings = {**SETTINGS, "moreTestPlans": [{"name": "Slow", "minutes": 0.02, "alone": True}]}

    def test_runs_a_further_plan_by_its_own_rules(self):
        # With parallel testing off, on a Simulator that booted, within its own time limit.
        release = self.base / "release"
        result = self.focused("--here", "--test-plan", "Slow", check=1, FAKE_HOLD_test=str(release))
        self.assertIn("Tests on iPhone: stopped after 0.02 minutes without finishing", result.stderr)
        self.assertIn('"-parallel-testing-enabled", "NO"', json.dumps(self.run_command_of_tests()))
        self.assertIn("simctl bootstatus", self.steps())
        self.focused("--here", "--test-plan", "Slow", "--test-timeout", "10")


if __name__ == "__main__":
    unittest.main()
