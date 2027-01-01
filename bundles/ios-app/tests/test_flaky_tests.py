"""Exercise bin/check-ios's report of tests that failed one check and passed another of the same covered files."""

from datetime import datetime, timedelta, timezone
import json
import shutil
import unittest

from ios_fixture import HANG_GUARD
from test_landing_check import LandingFixture
from test_reruns import ASSERTION, STOPPED, Reruns

ADD = "AppUITests/ListTests/testAdd"
FORM = {**ASSERTION, "testIdentifierString": "FormTests/testSave()", "failureText": "XCTAssertEqual failed: 1, 2",
        "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/FormTests/testSave"}
FAILED = {"failures": [ASSERTION]}
REPORT = "are flaky"
# swift test's output with Swift 6.4 on December 29, 2026, cut down from that of a small package.
XCTEST_FAILED = """\
Test Case '-[KitTests.SumXCTests testExpected]' started.
KitTests.swift:8: Expected failure in -[KitTests.SumXCTests testExpected]: failed - expectedReason: (known)
Test Case '-[KitTests.SumXCTests testExpected]' passed (0.079 seconds).
Test Case '-[KitTests.SumXCTests testFails]' started.
/app/KitTests.swift:6: error: -[KitTests.SumXCTests testFails] : XCTAssertEqual failed: ("2") is not equal to ("3") - a
note
/app/KitTests.swift:6: error: -[KitTests.SumXCTests testFails] : failed - second
Test Case '-[KitTests.SumXCTests testFails]' failed (0.001 seconds).
Test Suite 'SumXCTests' failed at 2026-12-29 12:46:35.597.
"""
SWIFT_TESTING_FAILED = """\
◇ Test run started.
◇ Test "Adds values, named" started.
◇ Test adds(value:) started.
◇ Test case passing 1 argument value → 2 to adds(value:) started.
✘ Test "Adds values, named" recorded an issue at KitTests.swift:13:58: Issue recorded
↳ recorded by hand
✘ Test adds(value:) recorded an issue with 1 argument value → 2 at KitTests.swift:14:55: Expectation failed: value != 2
━ Test known() recorded a known issue at KitTests.swift:15:41: Expectation failed: Bool(false)
✘ Test adds(value:) with 3 test cases failed after 0.001 seconds with 1 issue.
✘ Test "Adds values, named" failed after 0.001 seconds with 1 issue.
━ Test known() passed after 0.001 seconds with 1 known issue.
✘ Suite SumTests failed after 0.001 seconds with 6 issues (including 1 known issue).
✘ Test run with 8 tests in 2 suites failed after 0.001 seconds with 8 issues (including 1 known issue).
"""
CRASHED = """\
error: Process 'swiftpm-testing-helper --test-bundle-path /app/BangTests.xctest' exited with unexpected signal code 5
◇ Test run started.
◇ Test bang() started.
◇ Test bystander() started.
◇ Test quick() started.
✔ Test quick() passed after 0.001 seconds.
BangTests/BangTests.swift:4: Fatal error: bang
"""
# Swift Testing names a test without its suite, so tests of two suites can share a name.
SHARED_NAME_FAILED = """\
◇ Test decodes() started.
◇ Test decodes() started.
✘ Test decodes() recorded an issue at KitTests.swift:4:29: Expectation failed: twin == 3
✘ Test decodes() failed after 0.001 seconds with 1 issue.
✔ Test decodes() passed after 0.302 seconds.
"""
SHARED_NAME_CRASHED = """\
◇ Test encodes() started.
◇ Test encodes() started.
✔ Test encodes() passed after 0.001 seconds.
BangTests/BangTests.swift:4: Fatal error: bang
error: Process 'swiftpm-testing-helper --test-bundle-path /app/BangTests.xctest' exited with unexpected signal code 5
"""


class Flaky(Reruns):
    def failures(self):
        """Return each recorded failure of a check."""
        return [json.loads(path.read_text()) for path in self.failure_files()]

    def failure_files(self):
        return sorted((self.repo / ".git/ios-app-checks").glob("*-failed-*.json"))


class FlakyTests(Flaky):
    def test_a_pass_in_another_worktree_reports_once_the_tests_that_failed_on_the_same_files(self):
        failed = self.check_with(1, Tests={"failures": [ASSERTION, FORM]})
        self.assertNotIn(REPORT, failed.stdout + failed.stderr)
        (evidence,) = self.runs()
        other = self.base / "other"
        self.git("worktree", "add", "--quiet", "--detach", str(other))
        # The covered files are the same, though another file differs.
        (other / "README.md").write_text("# Fixture, documented\n")
        self.run_command("git", "commit", "--quiet", "--all", "--message", "Document the app", cwd=other)
        passed = self.run_command(str(other / "bin/check-ios"), cwd=other).stdout
        self.assertIn("iOS checks passed", passed)
        report = passed[passed.index("These tests are flaky"):].splitlines()
        self.assertIn("file an issue", report[0])
        self.assertIn(str(self.repo), report[1])
        self.assertTrue(report[1].endswith(f"evidence: {evidence}"), report[1])
        self.assertEqual(report[2:], [f"  {ADD} on iPhone: XCTAssertTrue failed",
                                      "  AppUITests/FormTests/testSave on iPhone: XCTAssertEqual failed: 1, 2"])
        self.assertEqual(self.failures(), [])
        self.assertNotIn(REPORT, self.check(check=0).stdout)

    def test_reports_each_failed_check_and_says_when_its_evidence_is_gone(self):
        self.check_with(1, Tests=FAILED)
        shutil.rmtree(self.runs()[0])
        self.check_with(1, Tests={"failures": [FORM]})
        report = self.check(check=0).stdout.partition("These tests are flaky")[2]
        self.assertIn(f", since deleted\n  {ADD} on iPhone: XCTAssertTrue failed\n", report)
        self.assertIn(f"evidence: {self.runs()[0]}\n  AppUITests/FormTests/testSave on iPhone", report)

    def test_reports_nothing_once_a_covered_file_a_check_script_or_xcode_changed(self):
        self.check_with(1, Tests=FAILED)
        self.assertNotIn(REPORT, self.check(check=0, FAKE_XCODE="Xcode 27.1\nBuild version 27B1").stdout)
        self.write("ios/App/App.swift", "struct App { let name = 1 }\n")
        self.assertNotIn(REPORT, self.check(check=0).stdout)
        for path, text in (("ios/App/App.swift", "struct App { let name = 2 }\n"),
                           ("bin/check-swift-results", (self.repo / "bin/check-swift-results").read_text() + "\n")):
            self.write(path, text)
            self.commit(f"Change {path}")
            self.assertNotIn(REPORT, self.check(check=0).stdout)
            self.git("revert", "--no-edit", "HEAD")
        self.assertIn(REPORT, self.check(check=0).stdout)

    def test_a_failure_lasts_as_long_as_a_pass(self):
        self.check_with(1, Tests=FAILED)
        (path,) = self.failure_files()
        record = json.loads(path.read_text())
        record["failedAt"] = (datetime.now(timezone.utc) - timedelta(days=7, minutes=1)).isoformat(timespec="seconds")
        path.write_text(json.dumps(record))
        self.assertNotIn(REPORT, self.check(check=0).stdout)

    def test_reports_a_failure_after_the_pass_that_a_check_reuses(self):
        self.check(check=0)
        self.check_with(1, Tests=FAILED)
        self.assertNotIn(REPORT, self.check("--verify", check=0).stdout)
        reused = self.check("--reuse", check=0).stdout
        self.assertIn("already passed", reused)
        self.assertIn(f"  {ADD} on iPhone: XCTAssertTrue failed", reused)

    def test_reports_once_a_failure_from_before_a_change_to_only_the_formatter_or_its_rules(self):
        failure = f"  {ADD} on iPhone: XCTAssertTrue failed"
        self.check(check=0)
        for path in ("bin/format-swift", ".swift-format"):
            for option, ran in (("--reuse", "only its format step runs again"), ("--here", "iOS checks passed")):
                with self.subTest(changed=path, option=option):
                    self.check_with(1, Tests=FAILED)
                    self.write(path, (self.repo / path).read_text() + "\n")
                    self.commit(f"Sync {path}")
                    passed = self.check(option, check=0).stdout
                    self.assertIn(ran, passed)
                    self.assertIn(failure, passed)
                    self.assertNotIn(REPORT, self.check("--reuse", check=0).stdout)

    def test_a_pass_stands_when_a_failure_cannot_be_printed(self):
        self.check_with(1, Tests={"failures": [{**ASSERTION, "failureText": "Failed to tap \u201cAdd\u201d"}]})
        passed = self.check(check=0, PYTHONIOENCODING="ascii").stdout
        self.assertIn("could not be reported: 'ascii' codec can't encode", passed)
        self.assertEqual(len(self.records()), 1)

    def test_reports_package_tests_by_the_names_in_their_log(self):
        for output in (XCTEST_FAILED, SWIFT_TESTING_FAILED, CRASHED, SHARED_NAME_FAILED, SHARED_NAME_CRASHED):
            self.check(check=1, FAKE_STATUS_SWIFT="1", FAKE_OUTPUT_SWIFT=output)
        report = self.check(check=0).stdout.partition("These tests are flaky")[2]
        # These checks can fail within the same second, which leaves their order open.
        checks = report.rstrip().split("\nThe check that failed at ")[1:]
        self.assertCountEqual([check.partition("\n")[2] for check in checks], [
            '  -[KitTests.SumXCTests testFails] in ios/AppKit: XCTAssertEqual failed: ("2") is not equal to ("3") - a\n'
            "    note",
            "  adds(value:) in ios/AppKit: Expectation failed: value != 2\n"
            '  "Adds values, named" in ios/AppKit: Issue recorded\n'
            "    ↳ recorded by hand",
            "  bang() or bystander() in ios/AppKit: BangTests/BangTests.swift:4: Fatal error: bang",
            "  decodes() in ios/AppKit: Expectation failed: twin == 3",
            "  encodes() in ios/AppKit: BangTests/BangTests.swift:4: Fatal error: bang"])


class UncountedFailureTests(Flaky):
    def test_records_no_failure_that_no_test_made(self):
        for label, checked in (
                ("a failed build", lambda: self.check(check=1, FAKE_STATUS_build="65")),
                ("a failed package build", lambda: self.check(
                    check=1, FAKE_STATUS_SWIFT="1", FAKE_OUTPUT_SWIFT="Kit.swift:1:1: error: expected '}'")),
                ("package tests that something killed", lambda: self.check(
                    check=1, FAKE_STATUS_SWIFT="1", FAKE_OUTPUT_SWIFT=CRASHED.replace("code 5", "code 9"))),
                ("a warning", lambda: self.check(check=1, FAKE_OUTPUT_test="ld: warning: too new")),
                ("a failure from outside the tests, twice", lambda: self.check_with(
                    1, Tests={"failures": [STOPPED]}, Rerun={"failures": [STOPPED]})),
                ("a test run that something interrupted", lambda: self.check_with(
                    1, Tests=FAILED, env={"FAKE_STATUS_test": "73"}))):
            with self.subTest(label):
                checked()
                self.assertEqual(self.failures(), [])

    def test_records_no_failure_of_files_that_differ_from_head(self):
        self.write("ios/App/App.swift", "struct App { let name = 1 }\n")
        self.check_with(1, Tests=FAILED)
        self.assertEqual(self.failures(), [])

    def test_records_no_failure_once_a_check_script_but_the_formatter_changed_during_the_check(self):
        for path, recorded in (("bin/check-swift-results", 0), ("bin/format-swift", 1)):
            with self.subTest(path):
                release = self.base / f"release-{recorded}"
                process, output = self.start(FAKE_HOLD_build=str(release),
                                             FAKE_FAILURES=json.dumps({"Tests": FAILED}))
                self.wait_for(f"{release}.started", "the build", process)
                self.write(path, (self.repo / path).read_text() + "\n")
                release.touch()
                self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
                self.assertEqual(len(self.failures()), recorded)


class LandingFlakyTests(LandingFixture, Flaky):
    def test_a_landing_check_reports_only_the_tests_it_ran_and_leaves_the_rest(self):
        self.write("ios/App/List/Row.swift", "struct Row { let name = 1 }\n")
        self.commit("Name the row")
        self.check_with(1, Tests={"failures": [FORM]})
        self.assertNotIn(REPORT, self.check("--landing", check=0).stdout)
        self.assertNotIn(REPORT, self.check("--landing", "--reuse", check=0).stdout)
        self.check_with(1, Tests={"failures": [ASSERTION, FORM]})
        landing = self.check("--landing", check=0).stdout
        self.assertIn(f"  {ADD} on iPhone: XCTAssertTrue failed", landing)
        self.assertNotIn("FormTests", landing.partition("These tests are flaky")[2])
        full = self.check(check=0).stdout.partition("These tests are flaky")[2]
        self.assertEqual(full.count("  AppUITests/FormTests/testSave on iPhone: XCTAssertEqual failed: 1, 2"), 2)
        self.assertNotIn(ADD, full)
        self.assertEqual(self.failures(), [])


if __name__ == "__main__":
    unittest.main()
