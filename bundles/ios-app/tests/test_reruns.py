"""Exercise bin/check-ios's reruns of what failed only from outside the tests, with the results that a fake xcodebuild
gives each run.

The failures are as Xcode 27.3 reported them on December 22, 2026, from a small app whose parallel tests ran on clones
of a Simulator: one clone was shut down during a UI test, and a UI test runner lost its executable. The logs of queries
that timed out are cut down from Screenr's that day (jubishop/screenr#981), and those of a small app that deadlocked.
"""

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import unittest

from ios_fixture import PS, Fixture

STOPPED = {"testName": "testList()", "targetName": "AppUITests", "failureText": "Test crashed with signal term.",
           "testIdentifierString": "ListTests/testList()",
           "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testList"}
KILLED = {"testName": "adds(value:)", "targetName": "AppTests", "failureText": "Test crashed with signal kill.",
          "testIdentifierString": "SumTests/adds(value:)",
          "testIdentifierURL": "test://com.apple.xcode/App/AppTests/SumTests/adds(value:)"}
STOPPED_NAME, KILLED_NAME = "AppUITests/ListTests/testList", "AppTests/SumTests/adds(value:)"
UNLAUNCHED = {"testName": "AppUITests-Runner encountered an error", "targetName": "AppUITests",
              "failureText": "Failed to install or launch the test runner. (Underlying Error: Simulator device failed "
                             "to launch com.example.AppUITests.xctrunner.)",
              "testIdentifierString": "AppUITests-Runner encountered an error"}
UNLAUNCHED_HOST = {**UNLAUNCHED, "testName": "App encountered an error", "targetName": "AppTests"}
ASSERTION = {**STOPPED, "testName": "testAdd()", "failureText": "XCTAssertTrue failed",
             "testIdentifierString": "ListTests/testAdd()",
             "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testAdd"}
LATE = {**STOPPED, "failureText": "Failed to resolve query: Timed out while evaluating UI query."}
BUSY = {**STOPPED, "failureText": "Failed to get matching snapshots: Unable to perform work on main run loop, process "
                                  "main thread busy for 30.0s"}
LATE_TAP = {**STOPPED, "failureText": 'Failed to tap "Add" Button: Timed out while evaluating UI query.'}
LATE_ERROR = {**STOPPED, "failureText": 'failed: caught error: "Error Domain=com.apple.dt.XCTest.XCTFuture Code=1000 '
                                        '"Timed out while evaluating UI query.""'}
BUSY_TAP = {**STOPPED, "failureText": "Failed to unable to perform work on main run loop, process main thread busy for "
                                      "30.0s"}
# How a UI test fails when an audit runs out of time, by XCTest's limit of 65 seconds and by the audit's own of 15.
GAVE_UP = ('failed: caught error: "Error Domain=com.apple.dt.XCTest.XCTFuture Code=1000 "Timed out while running '
           'accessibility audit with config: <XCAXAuditConfiguration: 0x1060e6b20>." UserInfo={NSLocalizedDescription='
           'Timed out while running accessibility audit with config: <XCAXAuditConfiguration: 0x1060e6b20>.}"')
OUT_OF_TIME = ('failed: caught error: "Error Domain=com.apple.xcode.xctest.accessibilityAudit Code=-56 "Audit failed to '
               'complete in time" UserInfo={NSLocalizedDescription=Audit failed to complete in time}"')
# How a UI test fails when VoiceOver isn't ready, as one of Honeydo's did on December 28, 2026.
UNREADY = {**STOPPED, "failureText": 'failed: caught error: "Error Domain=AXVoiceOverAutomationErrorDomain Code=3 '
                                     '"Failed to send moveForward command" UserInfo={NSLocalizedDescription=Failed to '
                                     'send moveForward command}"'}
# How a UI test fails when VoiceOver took none of its double taps, beginning as the adopter page asks.
LOST_TAPS = {**STOPPED, "failureText": "failed - VoiceOver failed to double tap: nothing changed in 6 minutes."}
# How a UI test fails when the Simulator hasn't said within 60 seconds that the app it launched runs.
UNREPORTED = {**STOPPED, "failureText": "Application 'com.example.App' does not have a process ID"}
# How a UI test fails when the Simulator hasn't granted its app a background assertion within 10 seconds.
UNGRANTED = {**STOPPED, "failureText": "Failed to get background assertion for target app with pid 97401: Timed out "
                                       "while acquiring background assertion."}
# How a UI test fails when the Simulator hasn't said within 60 seconds that the app the last launch left running ended.
UNENDED = {**STOPPED, "failureText": "Failed to terminate com.example.App:97401: Failed to terminate com.example.App:0"}
RUNNER_LOG, APP_LOG = "StandardOutputAndStandardError.txt", "StandardOutputAndStandardError-com.example.App.txt"
SESSION_LOG = "Session-AppUITests-2026-12-27_160535-HZ7txM.log"
SERIAL = ["-parallel-testing-enabled", "NO"]
CLONES = ["-parallel-testing-worker-count", "3"]


# The steps of a query that XCTest asks for again, 31 seconds after each time, before the test fails.
ASKED = [f'    Find the "Add" Button{again}' for again in ("", " (retry 1)", " (retry 2)")]
ASKED_BEFORE = f"    t =     8.73s {ASKED[0]}\n    t =    39.76s {ASKED[1]}\n"


def runner_log(*texts, before="", step="Get all elements bound by index for: Descendants matching type Button"):
    """Return a UI test runner's output for a test that began at 12:03:02 and failed with these texts 153 seconds
    later, in this step, at 12:04:13.297, after these before it."""
    test = "-[AppUITests.ListTests testList]"
    errors = "".join(f"/app/ListTests.swift:21: error: {test} : {text}\n" for text in texts)
    return (f"Test Case '{test}' started.\n    t =     0.35s Start Test at 2026-12-22 12:03:02.857\n{before}"
            f"    t =    70.79s {step}\n{errors}"
            f"    t =   150.98s Tear Down\nTest Case '{test}' failed (153.238 seconds).\n")


def app_log(*steps, reply=None, error="(null)", process=56972, start="2026-12-22 12:04:13.295494"):
    """Return an app's log of one query: what it began to evaluate at start; the main thread's work, at each of these
    seconds after that; and its reply, with this error, unless there is none."""
    def line(seconds, thread, text):
        at = datetime.fromisoformat(start) + timedelta(seconds=seconds)
        return f"{at.isoformat(' ', 'microseconds')}-0800 App[{process}:{thread}] [Default] {text}\n"

    query = "↪︎ Descendants matching type CollectionView (First Match)\n    ↪︎ Descendants matching type Button"
    log = line(0, 388932, f"Evaluating query:\n    {query}")
    log += line(0.8, 295790, "XCTPerformOnMainRunLoop[MT]: inside CFRunLoopPerform")
    log += "".join(line(step, 295790, "Got attributes, transferring to dictionary for return.") for step in steps)
    if reply:
        log += line(reply, 388932, f"Replying to query {query} with results: <XCTElementQueryResults: 0x11c923d20> "
                                   f"(error: {error})")
    return log


def audit_failure(check, first=None, reason="Audit failed to complete in time"):
    """Return the failure of a test whose audit helper names the check that ran out of time, and what failed the first
    attempt, if there was one."""
    first = f" Its first attempt, before the screen settled, {first}." if first else ""
    return {**STOPPED, "failureText": f'failed: caught error: "The audit at AppUITests/ListTests.swift:21 failed in its '
                                      f'{check} check: {reason}.{first}"'}


def session_log(*events, test="testList"):
    """Return a UI test runner's session log, cut down from Honeydo's of December 27 and 28, 2026, Screenr's of December
    31, and PodHaven's of January 1, 2027, of a test that failed after these events of its audits, launches, background
    assertions, and ends of the app, and of the next test's start, or of what an event after "ended" says came later. An
    event that isn't among those below is the rest of a line."""
    audit = "running accessibility audit with config: <XCAXAuditConfiguration: 0x1060e6b20>"
    response = "Got accessibility audit response <XCAXAuditResultCollection: 0x10630f300>, error: "
    said = {"asked": f"Creating future for '{audit}' with timeout 65.00",
            "gave up": f"<XCTWaiter: 0x1072172a0> reporting timed out failure with {audit}",
            "answered": response + "(null)",
            "answered with an error": response + "Error Domain=com.apple.xcode.xctest.accessibilityAudit Code=-56 "
                                                 '"Audit failed to complete in time"',
            "launching": "D5339896-608A: Launching app with identifier: com.example.App and options: {",
            "launched": "D5339896-608A: Launched app with identifier: com.example.App (pid = 97401)",
            "unreported": "<XCTWaiter: 0x105c3ebe0> reporting timed out failure with Expect value of "
                          "'isProcessIDValid' of com.example.App (pid:0) to be '1'",
            "reported": "com.example.App (pid:97401) application state Not Running (1) -> Running Foreground (4)",
            "requested": "Acquiring background assertion for com.example.App (pid:97401)",
            "ungranted": "<XCTWaiter: 0x1066f95f0> reporting timed out failure with acquiring background assertion",
            "granted": "Got reply for background assertion for 97401, acquired: YES.",
            "ending": "Monitor: termination is being tracked for com.example.App (pid:97401)",
            "exited": "Automation session connection to pid 97401 interrupted",
            "unended": "Failed to terminate com.example.App:97401 after 60.0s; state is still `Running Foreground`."}
    case = f"Test Case '-[AppUITests.ListTests {test}]'"
    lines = [f"{case} started."]
    for event in events:
        lines += ([f"{case} failed (141.799 seconds).", "Test Case '-[AppUITests.ListTests testNext]' started."]
                  if event == "ended" else
                  [f"16:15:37.743 AppUITests-Runner[25774:104606443] {said.get(event, event)}"])
    if "ended" not in events:
        lines.append(f"{case} failed (141.799 seconds).")
    return "\n".join(lines) + "\n"


class Reruns(Fixture):
    def check_with(self, check, *args, env=None, **runs):
        """Run a check whose test runs, Tests, Rerun, and Last_rerun, give these results."""
        self.clear_events()
        runs = {name.replace("_", "-"): run for name, run in runs.items()}
        return self.check(*args, check=check, FAKE_FAILURES=json.dumps(runs), **(env or {}))

    def ran_tests(self):
        """Return each test run's action, its options for Simulators, and the tests it names."""
        return [(args[-1], args[args.index("-destination") + 2:args.index("-collect-test-diagnostics")],
                 [arg.removeprefix("-only-testing:") for arg in args if arg.startswith("-only-testing:")])
                for args in self.events("xcodebuild") if args[-1].startswith("test")]

    def boots_before(self, run):
        """Return whether the check waited for its Simulator to boot right before a test run, counting from 0."""
        steps = [step for step in self.steps() if step.startswith(("simctl boot", "xcodebuild test"))]
        runs = [index for index, step in enumerate(steps) if step.startswith("xcodebuild test")]
        return steps[runs[run] - 1] == "simctl bootstatus"


class RerunTests(Reruns):
    def test_reruns_stopped_tests_one_at_a_time_on_its_booted_simulator_and_records_that(self):
        result = self.check_with(0, Tests={"failures": [STOPPED, KILLED]})
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME, KILLED_NAME])])
        self.assertTrue(self.boots_before(1))
        self.assertIn("The tests on iPhone failed only from outside them, so these run again:\n"
                      f"  {STOPPED_NAME}: Test crashed with signal term.\n"
                      f"  {KILLED_NAME}: Test crashed with signal kill.\n==>", result.stdout)
        ran_again = f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}, {KILLED_NAME}"
        self.assertIn(f"iOS checks passed with no warnings, {ran_again}. Evidence:", result.stdout)
        reruns = [{"destination": "iPhone", "run": "Rerun", "failures": {
            STOPPED_NAME: "Test crashed with signal term.", KILLED_NAME: "Test crashed with signal kill."}}]
        self.assertEqual(json.loads((self.runs()[0] / "run.json").read_text())["reruns"], reruns)
        self.assertEqual(self.records()[0]["reruns"], reruns)
        self.assertIn(ran_again, self.check("--reuse", check=0).stdout)
        self.assertEqual(self.left(), [])

    def test_a_test_that_fails_as_expected_counts_as_run(self):
        stopped, expected = {"failures": [STOPPED, KILLED]}, [STOPPED["testIdentifierURL"]]
        for case, first, again in (("one of the tests", stopped, {"expected": expected}),
                                   ("the only test", {"failures": [STOPPED]}, {"expected": expected, "passed": 0})):
            with self.subTest(case):
                self.check_with(0, Tests=first, Rerun=again)
                self.assertEqual(len(self.ran_tests()), 2)
        result = self.check_with(1, Tests=stopped, Rerun={"expected": expected,
                                                          "unrun": [KILLED["testIdentifierURL"]]})
        self.assertEqual(result.stderr.splitlines()[0], f"{KILLED_NAME} did not pass")
        self.assertIn("Rerun-iPhone.xcresult has 1 problem(s)", result.stderr)

    def test_reruns_a_ui_test_whose_app_was_at_work_on_a_query_until_it_answered_late(self):
        # The app was silent for 12 seconds at most, and answered others in time, in this process and an earlier one.
        # The export cut a line short, so the query begins amid it.
        log = "".join([app_log(process=43709, reply=0.1, start="2026-12-22 12:02:50.280321"),
                       app_log(1, 4, reply=5, start="2026-12-22 12:03:40.112233"), "    Button, 0x10a9",
                       app_log(1.9, 8, 14.7, 26.7, reply=31.5)])
        late = {"failures": [LATE], "logs": {RUNNER_LOG: runner_log(LATE["failureText"]), APP_LOG: log}}
        result = self.check_with(0, Tests=late)
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {LATE['failureText']}\n==>", result.stdout)
        self.assertIn(f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}. Evidence:",
                      result.stdout)
        with self.subTest("with what XCTest gathers before it reports the failure"):
            gathered = ("    t =   100.80s     Collecting debug information to assist test failure triage\n"
                        "    t =   100.80s         Requesting snapshot of accessibility hierarchy for app with pid 5\n"
                        "    t =   105.12s     Find: Descendants matching type Button\n")
            runner = runner_log(LATE["failureText"]).replace("/app/ListTests.swift", gathered + "/app/ListTests.swift")
            self.check_with(0, Tests={**late, "logs": {RUNNER_LOG: runner, APP_LOG: log}})
            self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("at a tap, whose query XCTest asked for three times"):
            # The app answers one query at a time, so it began each later than XCTest asked for it, the last by 18 seconds.
            asked = "".join(app_log(8, 16, 24, 32, reply=39.9, start=f"2026-12-22 12:{start}.300000")
                            for start in ("03:11", "03:51", "04:31"))
            self.check_with(0, Tests={"failures": [LATE_TAP], "logs": {
                RUNNER_LOG: runner_log(LATE_TAP["failureText"], before=ASKED_BEFORE, step=ASKED[2]), APP_LOG: asked}})
            self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        with self.subTest("beside a stopped test"):
            self.check_with(0, Tests={**late, "failures": [LATE, KILLED]})
            self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME, KILLED_NAME])])
        with self.subTest("late again"):
            result = self.check_with(1, Tests=late, Rerun=late)
            self.assertIn(f"Rerun on iPhone failed from outside the tests too: {STOPPED_NAME}: {LATE['failureText']}",
                          result.stderr)
            self.assertEqual(len(self.ran_tests()), 2)
        launch = "Simulator device failed to launch com.example.App."
        for case, extra, problem in (("an assertion", {"failures": [LATE, ASSERTION]}, "2 failed test(s)"),
                                     ("a launch that failed", {"errors": [launch]}, "counts errorCount 1")):
            with self.subTest(case):
                self.assertIn(problem, self.check_with(1, Tests={**late, **extra}).stderr)
                self.assertEqual(len(self.ran_tests()), 1)

    def test_a_ui_test_whose_app_may_have_hung_fails_the_check_with_the_end_of_its_log(self):
        text, late = LATE["failureText"], app_log(8, 16, 24, reply=31.5)
        # What another thread logs doesn't show the main thread at work.
        polling = "".join(f"2026-12-22 12:04:{second}.000000-0800 App[56972:417] Polling\n" for second in range(16, 44))
        # Nor does what the app itself logs on the main thread, which its own work can keep from the query.
        working = "".join(f"2026-12-22 12:04:{second}.000000-0800 App[56972:295790] {text}\n" for second in range(16, 44)
                          for text in ("[api] Request finished", "A line of NSLog"))
        begun, *rest = app_log(1, reply=31.5).splitlines(keepends=True)
        timed_out = "Error Domain=com.apple.dt.xctest.automation-support.error Code=7"
        cases = {
            "a deadlock": ("Its app answered a query with an error.", [LATE], runner_log(text),
                           app_log(1, reply=60, error=timed_out)),
            "no answer": ("Its app never answered a query.", [LATE], runner_log(text), app_log(1, 8)),
            "a silence": ("Its app did nothing on a query for 16 seconds before it answered.", [LATE], runner_log(text),
                          app_log(8, 24, reply=31.5)),
            "a silent main thread": ("Its app did nothing on a query for 30 seconds before it answered.", [LATE],
                                     runner_log(text), begun + "".join(rest[:-2]) + polling + "".join(rest[-2:])),
            "a main thread at the app's own work": (
                "Its app did nothing on a query for 30 seconds before it answered.", [LATE], runner_log(text),
                begun + "".join(rest[:-2]) + working + "".join(rest[-2:])),
            "a busy main thread": ("No log shows its app at work until it answered late.", [BUSY],
                                   runner_log(BUSY["failureText"]), late),
            "a busy main thread at a tap": ("Its app answered a query with an error.", [BUSY_TAP],
                                            runner_log(BUSY_TAP["failureText"]), app_log(reply=30.1, error=timed_out)),
            "an answer in time": ("No log shows its app at work until it answered late.", [LATE], runner_log(text),
                                  app_log(8, 16, 24, reply=29.9)),
            # XCTest tries some queries again, so one answered late can do no harm. The app then hung before it began
            # the query that failed, as one that has used up its dispatch threads does.
            "a hang after a late answer": (
                "No log shows its app at work until it answered late.", [LATE],
                runner_log(text, before="    t =    10.12s Checking existence of `\"Add\" Button`\n"
                                        "    t =    41.15s Checking existence of `\"Add\" Button` (retry 1)\n"),
                app_log(8, 16, 24, reply=31.5, start="2026-12-22 12:03:12.630211")),
            # An app that hangs so can recover, and then be late with the query too.
            "a hang before it began the query": (
                "No log shows its app at work until it answered late.", [LATE], runner_log(text),
                app_log(8, 16, 24, reply=31.5, start="2026-12-22 12:04:30.295494")),
            "a hang the first times XCTest asked": (
                "No log shows its app at work until it answered late.", [LATE],
                runner_log(text, before=ASKED_BEFORE, step=ASKED[2]), late),
            "a tap": ("Its app never answered a query.", [LATE_TAP], runner_log(LATE_TAP["failureText"]), app_log(1, 8)),
            "an error that the test threw": ("Its app never answered a query.", [LATE_ERROR],
                                             runner_log(LATE_ERROR["failureText"]), app_log(1, 8)),
            "a second query": ("No log shows its app at work until it answered late.", [LATE], runner_log(text, text),
                               late),
            "no output of the runner": ("No log shows its app at work until it answered late.", [LATE], None, late),
            "no log of the app": ("No log shows its app at work until it answered late.", [LATE], runner_log(text),
                                  None)}
        for case, (problem, failures, runner, log) in cases.items():
            with self.subTest(case):
                logs = {name: text for name, text in ((RUNNER_LOG, runner), (APP_LOG, log)) if text is not None}
                result = self.check_with(1, Tests={"failures": failures, "logs": logs})
                self.assertIn(f"{STOPPED_NAME} failed: {failures[0]['failureText'].rstrip('.')}. {problem}\n",
                              result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
                if runner and log:
                    self.assertRegex(result.stderr, rf"The end of its log in that test, from .+/{APP_LOG}:\n")
                    last = [line for line in log.splitlines() if line.startswith("2026-")][-1]
                    # A release files this in the app's repository, which may be public, so it only names that log.
                    run = Path(re.search(r"^Check evidence: (.+)$", result.stdout, re.MULTILINE)[1])
                    detail = json.loads((run / "run.json").read_text())["detail"]
                    self.assertNotIn(last, detail)
                    self.assertIn(problem, detail)
                    self.assertRegex(detail, rf"/{APP_LOG}:\ncheck-swift-results:")
                    self.assertIn(f"\n  | {last}\ncheck-swift-results:", result.stderr)
        for case, failures in (("alone", [LATE]), ("in a bundle that runs again whole", [LATE, UNLAUNCHED])):
            with self.subTest("a failure that only the summary gives", case=case):
                hung = {"failures": failures, "silent": [STOPPED["testIdentifierURL"]],
                        "logs": {RUNNER_LOG: runner_log(text), APP_LOG: app_log(1, 8)}}
                self.assertIn("Its app never answered a query.\n", self.check_with(1, Tests=hung).stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        self.assertEqual(self.records(), [])

    def test_reruns_a_ui_test_for_which_voiceover_was_not_ready_once_the_simulator_has_settled(self):
        self.starve_simulators(3)
        result = self.check_with(0, Tests={"failures": [UNREADY]})
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {UNREADY['failureText']}\n==>", result.stdout)
        self.assertRegex(result.stdout, r"==> iPhone Simulator boot before the rerun;.*\n"
                                        r"Waiting for the Simulator to finish setting itself up\.\n==> Rerun on iPhone")
        self.assertEqual(self.starved_looks(), 0)
        with self.subTest("a Simulator that takes a while to settle"):
            # The pauses between its looks alone outlast the 0.3 seconds until a progress line, however long each look
            # takes.
            self.starve_simulators(5)
            result = self.check_with(0, Tests={"failures": [UNREADY]}, env={"IOS_APP_CHECK_LOOK_SECONDS": "0.1",
                                                                            "IOS_APP_CHECK_PROGRESS_MINUTES": "0.005"})
            self.assertRegex(result.stdout, r"\nWaiting for the Simulator to finish setting itself up\.\n"
                                            r"(The Simulator is still setting itself up after \d+ minutes\.\n)+"
                                            r"==> Rerun on")
        with self.subTest("a Simulator that never settles"):
            self.starve_simulators(10_000)
            result = self.check_with(0, Tests={"failures": [UNREADY]},
                                     env={"IOS_APP_CHECK_SETTLE_LIMIT_SECONDS": "0.6"})
            self.assertRegex(result.stdout, r"\nWaiting for the Simulator to finish setting itself up\.\n"
                                            r"It hasn't finished within 0\.01 minutes, so this goes on\.\n==> Rerun on")
        self.starve_simulators(0)
        with self.subTest("a Simulator that something shuts down meanwhile"):
            shut_down = 'perl -pi -e s/Booted/Shutdown/ "$FAKE_SIMULATORS"; '
            (self.tools / "ps").write_text(PS.replace("*pri=*) ", f"*pri=*) {shut_down}"))
            result = self.check_with(1, Tests={"failures": [UNREADY]})
            self.assertIn("shut down while it was setting itself up", result.stderr)
            (self.tools / "ps").write_text(PS)
        with self.subTest("not ready again"):
            result = self.check_with(1, Tests={"failures": [UNREADY]}, Rerun={"failures": [UNREADY]})
            self.assertIn(f"Rerun on iPhone failed from outside the tests too: {STOPPED_NAME}", result.stderr)
        other = {**UNREADY, "failureText": UNREADY["failureText"].replace("Code=3", "Code=4")}
        for case, failures in (("beside an assertion", [UNREADY, ASSERTION]),
                               ("another error of VoiceOver's", [other])):
            with self.subTest(case):
                self.check_with(1, Tests={"failures": failures})
                self.assertEqual(len(self.ran_tests()), 1)

    def test_reruns_a_ui_test_that_voiceover_failed_to_double_tap_in(self):
        result = self.check_with(0, Tests={"failures": [LOST_TAPS]})
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {LOST_TAPS['failureText']}\n==>", result.stdout)
        with self.subTest("a reason of several lines"):
            lines = {**LOST_TAPS, "failureText": LOST_TAPS["failureText"] + "\nButton, label: 'Add'"}
            self.check_with(0, Tests={"failures": [lines]})
            self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("failed again, as when the app takes no double tap"):
            result = self.check_with(1, Tests={"failures": [LOST_TAPS]}, Rerun={"failures": [LOST_TAPS]})
            self.assertIn(f"Rerun on iPhone failed from outside the tests too: {STOPPED_NAME}", result.stderr)
        other = {**LOST_TAPS, "failureText": "failed - The list lost a task. VoiceOver failed to double tap: nothing changed."}
        for case, failures in (("beside an assertion", [LOST_TAPS, ASSERTION]),
                               ("other words before it", [other])):
            with self.subTest(case):
                self.check_with(1, Tests={"failures": failures})
                self.assertEqual(len(self.ran_tests()), 1)

    def test_reruns_a_ui_test_whose_audit_only_ran_out_of_time(self):
        gave_up, late = {**STOPPED, "failureText": GAVE_UP}, session_log("asked", "answered", "asked", "gave up",
                                                                         "answered")
        result = self.check_with(0, Tests={"failures": [gave_up], "logs": {SESSION_LOG: late}})
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {GAVE_UP}\n==>", result.stdout)
        self.assertIn(f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}. Evidence:",
                      result.stdout)
        after = session_log("asked", "gave up", "ended", "answered", "asked", "answered")
        slow = audit_failure("clipped-text")
        cases = {
            "an answer after the test ended": ([gave_up], after),
            "beside a stopped test": ([gave_up, KILLED], late),
            "a named check": ([slow], None),
            "a named check past XCTest's own limit": (
                [audit_failure("Dynamic Type", reason="Timed out while running accessibility audit with config: "
                                                      "<XCAXAuditConfiguration: 0x1060e6b20>.")], None),
            "a named check twice": ([audit_failure("hit-region", "failed in its Dynamic Type check: Audit failed to "
                                                                 "complete in time")], None),
            "a named check after an issue that didn't last": (
                [audit_failure("clipped-text", "found an unexpected contrast issue")], None)}
        for case, (failures, session) in cases.items():
            with self.subTest(case):
                self.check_with(0, Tests={"failures": failures, "logs": {SESSION_LOG: session} if session else {}})
                self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("out of time again"):
            result = self.check_with(1, Tests={"failures": [slow]}, Rerun={"failures": [slow]})
            self.assertIn(f"Rerun on iPhone failed from outside the tests too: {STOPPED_NAME}: {slow['failureText']}",
                          result.stderr)
            self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("beside an assertion"):
            self.assertIn("2 failed test(s)", self.check_with(1, Tests={"failures": [slow, ASSERTION]}).stderr)
            self.assertEqual(len(self.ran_tests()), 1)

    def test_a_ui_test_whose_audit_may_never_finish_fails_the_check(self):
        gave_up, unnamed = {**STOPPED, "failureText": GAVE_UP}, {**STOPPED, "failureText": OUT_OF_TIME}
        contrast = "Its contrast check may have hung."
        unfinished = ("It doesn't name the audit's check, as docs/ios-app/README.md#accessibility-audits has it do, and "
                      "no log shows that the audit finished late.")
        cases = {
            "a contrast check": (contrast, [audit_failure("contrast")], None),
            "a contrast check on the first attempt": (
                contrast, [audit_failure("clipped-text", "failed in its contrast check: Audit failed to complete in "
                                                         "time")], None),
            "a contrast check that finished late": (
                contrast, [audit_failure("contrast", reason="Timed out while running accessibility audit with config: "
                                                            "<XCAXAuditConfiguration: 0x1060e6b20>.")],
                session_log("asked", "gave up", "answered")),
            "another failure after a first attempt out of time": (
                "Its clipped-text check failed otherwise.",
                [audit_failure("clipped-text", "failed in its hit-region check: Audit failed to complete in time",
                               reason="Error getting main window")], None),
            "a check of another name": ("Its other check may have hung.", [audit_failure("other")], None),
            # The audit's own limit answers with an error, whatever the check, and says nothing once it finishes.
            "a check that nothing names": (unfinished, [unnamed], session_log("asked", "answered with an error")),
            "no answer": (unfinished, [gave_up], session_log("asked", "answered", "asked", "gave up")),
            "an answer with an error": (unfinished, [gave_up],
                                        session_log("asked", "gave up", "answered with an error")),
            # The later audit's own answer, by all the log tells.
            "another audit before the answer": (unfinished, [gave_up],
                                                session_log("asked", "gave up", "asked", "answered")),
            "another audit that never finished": (
                unfinished, [gave_up, gave_up], session_log("asked", "gave up", "answered", "asked", "gave up")),
            "one of each kind": (unfinished, [gave_up, unnamed],
                                 session_log("asked", "gave up", "answered", "asked", "answered with an error")),
            "another test's audit": (unfinished, [gave_up], session_log("asked", "gave up", "answered", test="testAdd")),
            "no log": (unfinished, [gave_up], None)}
        for case, (problem, failures, session) in cases.items():
            with self.subTest(case):
                result = self.check_with(1, Tests={"failures": failures,
                                                   "logs": {SESSION_LOG: session} if session else {}})
                self.assertIn(f"{STOPPED_NAME} failed: {failures[0]['failureText'].rstrip('.')}. {problem}\n",
                              result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        with self.subTest("a failure that only the summary gives"):
            hung = {"failures": [audit_failure("contrast"), UNLAUNCHED], "silent": [STOPPED["testIdentifierURL"]]}
            self.assertIn(contrast, self.check_with(1, Tests=hung).stderr)
            self.assertEqual(len(self.ran_tests()), 1)
        self.assertEqual(self.records(), [])

    def test_reruns_a_ui_test_whose_app_ran_before_the_simulator_said_so(self):
        text, late = UNREPORTED["failureText"], ("launching", "launched", "unreported", "reported")
        first = {"failures": [UNREPORTED], "logs": {SESSION_LOG: session_log(*late)}}
        result = self.check_with(0, Tests=first)
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {text}\n==>", result.stdout)
        self.assertIn(f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}. Evidence:",
                      result.stdout)
        again = {"nodeType": "Test Case", "nodeIdentifier": "ListTests/testList()", "result": "Failed",
                 "nodeIdentifierURL": STOPPED["testIdentifierURL"],
                 "children": [{"nodeType": "Failure Message", "name": text}]}
        ended = "launching", "launched", "unreported", "ended", "reported", "launching", "launched"
        for case, run in {"said so once the test had ended": {"logs": {SESSION_LOG: session_log(*ended)}},
                          "beside a stopped test": {"failures": [UNREPORTED, KILLED]},
                          "two launches": {"nodes": [again], "logs": {SESSION_LOG: session_log(*late, *late)}}}.items():
            with self.subTest(case):
                self.check_with(0, Tests={**first, **run})
                self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("late again"):
            result = self.check_with(1, Tests=first, Rerun=first)
            self.assertIn(f"Rerun on iPhone failed from outside the tests too: {STOPPED_NAME}: {text}", result.stderr)
            self.assertEqual(len(self.ran_tests()), 2)
        with self.subTest("beside an assertion"):
            self.assertIn("2 failed test(s)",
                          self.check_with(1, Tests={**first, "failures": [UNREPORTED, ASSERTION]}).stderr)
            self.assertEqual(len(self.ran_tests()), 1)
        cases = {
            "no launch": session_log("launching", "unreported", "reported"),
            "an earlier launch": session_log("launching", "launched", "launching", "unreported", "reported"),
            "no word of the app": session_log("launching", "launched", "unreported"),
            "word of another process": session_log(
                "launching", "launched", "unreported",
                "com.example.App (pid:97402) application state Not Running (1) -> Running Foreground (4)"),
            "word of another app": session_log(
                "launching", "launched", "unreported",
                "com.example.Other (pid:97401) application state Not Running (1) -> Running Foreground (4)"),
            "word that the app had ended": session_log(
                "launching", "launched", "unreported",
                "com.example.App (pid:97401) application state Unknown (0) -> Not Running (1)"),
            "word in time": session_log("launching", "launched", "reported"),
            "only the next test's launch": session_log("launching", "launched", "unreported", "ended", "launching",
                                                       "launched", "reported"),
            "another test's launch": session_log(*late, test="testAdd"),
            "no log": None}
        for case, log in cases.items():
            with self.subTest(case):
                result = self.check_with(1, Tests={"failures": [UNREPORTED], "logs": {SESSION_LOG: log} if log else {}})
                self.assertIn(f"{STOPPED_NAME} failed: {text}. No log shows that its app ran before the Simulator said "
                              "so.\n", result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        for case, run in {"one of two launches": {"nodes": [again], "logs": first["logs"]},
                          "a failure that only the summary gives": {
                              "failures": [UNREPORTED, UNLAUNCHED], "silent": [STOPPED["testIdentifierURL"]]}}.items():
            with self.subTest(case):
                result = self.check_with(1, Tests={"failures": [UNREPORTED], **run})
                self.assertIn("No log shows that its app ran before the Simulator said so.\n", result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)

    def test_reruns_a_ui_test_whose_simulator_granted_its_app_a_background_assertion_late(self):
        text, late = UNGRANTED["failureText"], session_log("requested", "ungranted", "granted")
        first = {"failures": [UNGRANTED], "logs": {SESSION_LOG: late}}
        result = self.check_with(0, Tests=first)
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {text}\n==>", result.stdout)
        self.assertIn(f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}. Evidence:",
                      result.stdout)
        with self.subTest("granted once the test had ended"):
            ended = session_log("requested", "ungranted", "ended", "granted", "requested", "granted")
            self.check_with(0, Tests={**first, "logs": {SESSION_LOG: ended}})
            self.assertEqual(len(self.ran_tests()), 2)
        cases = {
            "no grant": session_log("requested", "ungranted"),
            "a grant in time": session_log("requested", "granted", "ungranted"),
            "a grant for another process": session_log("requested", "ungranted", "Got reply for background assertion "
                                                       "for 97402, acquired: YES."),
            "a refusal": session_log("requested", "ungranted", "Got reply for background assertion for 97401, "
                                     "acquired: NO.", "granted"),
            # The later request's own grant, by all the log tells.
            "another request before the grant": session_log("requested", "ungranted", "requested", "granted"),
            "another test's grant": session_log("requested", "ungranted", "granted", test="testAdd"),
            "no log": None}
        unshown = "No log shows that the Simulator granted it late.\n"
        for case, log in cases.items():
            with self.subTest(case):
                result = self.check_with(1, Tests={"failures": [UNGRANTED], "logs": {SESSION_LOG: log} if log else {}})
                self.assertIn(f"{STOPPED_NAME} failed: {text} {unshown}", result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        with self.subTest("a failure that only the summary gives"):
            result = self.check_with(1, Tests={"failures": [UNGRANTED, UNLAUNCHED],
                                               "silent": [STOPPED["testIdentifierURL"]]})
            self.assertIn(unshown, result.stderr)
            self.assertEqual(len(self.ran_tests()), 1)

    def test_reruns_a_ui_test_whose_simulator_reported_the_last_app_s_end_too_late(self):
        text, late = UNENDED["failureText"], ("ending", "exited", "unended")
        first = {"failures": [UNENDED], "logs": {SESSION_LOG: session_log(*late)}}
        result = self.check_with(0, Tests=first)
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", SERIAL, [STOPPED_NAME])])
        self.assertIn(f"so these run again:\n  {STOPPED_NAME}: {text}\n==>", result.stdout)
        self.assertIn(f"after a rerun of what failed only from outside the tests: {STOPPED_NAME}. Evidence:",
                      result.stdout)
        cases = {
            # As when the Simulator's launchd_sim was frozen, and the app did keep running.
            "an exit after the failure": session_log("ending", "unended", "exited"),
            "no exit": session_log("ending", "unended"),
            "an exit before the request": session_log("ending", "exited", "ending", "unended"),
            "another process's exit": session_log(
                "ending", "Automation session connection to pid 97402 interrupted", "unended"),
            "only the next test's exit": session_log("ending", "unended", "ended", *late)}
        unshown = "No log shows that the app had exited by then.\n"
        for case, log in cases.items():
            with self.subTest(case):
                result = self.check_with(1, Tests={**first, "logs": {SESSION_LOG: log}})
                self.assertIn(f"{STOPPED_NAME} failed: {text}. {unshown}", result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        with self.subTest("a failure that only the summary gives"):
            result = self.check_with(1, Tests={"failures": [UNENDED, UNLAUNCHED],
                                               "silent": [STOPPED["testIdentifierURL"]]})
            self.assertIn(unshown, result.stderr)
            self.assertEqual(len(self.ran_tests()), 1)

    def test_excuses_the_launch_that_failed_as_xcodebuild_restarted_a_stopped_test_s_runner(self):
        # The clone that was shut down first failed to launch the app again, and then ran its other tests.
        launch = "Simulator device failed to launch com.example.App."
        self.check_with(0, Tests={"failures": [STOPPED], "errors": [launch]})
        self.assertEqual(len(self.ran_tests()), 2)
        for failing in ({"Tests": {"errors": [launch]}},
                        {"Tests": {"failures": [STOPPED]}, "Rerun": {"errors": [launch]}},
                        {"Tests": {"failures": [STOPPED], "errors": [launch + " Then more."]}}):
            with self.subTest(failing=failing):
                self.assertIn("the result bundle counts errorCount 1", self.check_with(1, **failing).stderr)

    def test_excuses_the_coverage_that_a_run_whose_tests_never_ran_did_not_write(self):
        # On December 22, 2026, a clone that had just booted didn't launch the small app's only test bundle.
        folder = "/build/ProfileData/CLONE"
        coverage = (f"Failed to merge raw profiles in directory {folder} to destination {folder}/Coverage.profdata: No "
                    f"profile data files were written to '{folder}'")
        unlaunched = {"failures": [UNLAUNCHED_HOST], "passed": 0, "warnings": [coverage]}
        self.check_with(0, Tests=unlaunched, Rerun=unlaunched)
        self.assertEqual(len(self.ran_tests()), 3)
        for failing in ({"Tests": {"warnings": [coverage]}}, {"Tests": unlaunched, "Rerun": {"warnings": [coverage]}},
                        {"Tests": {**unlaunched, "warnings": [coverage, "Another warning"]}}):
            with self.subTest(failing=failing):
                self.assertIn("the result bundle counts warningCount", self.check_with(1, **failing).stderr)

    def test_reruns_unlaunched_bundles_whole_with_the_stopped_tests_outside_them_on_as_many_simulators(self):
        # The stopped UI test runs again with its bundle. No test passed in the first run, so it left no output.
        result = self.check_with(0, Tests={"failures": [STOPPED, KILLED, UNLAUNCHED], "passed": 0})
        self.assertEqual(self.ran_tests()[1:], [("test-without-building", CLONES, ["AppUITests", KILLED_NAME])])
        self.assertFalse(self.boots_before(1))
        self.assertIn("  AppUITests: Failed to install or launch the test runner.\n", result.stdout)
        self.assertNotIn(f"  {STOPPED_NAME}:", result.stdout)

    def test_runs_what_failed_to_launch_again_a_last_time_on_its_booted_simulator(self):
        both = {"failures": [UNLAUNCHED, UNLAUNCHED_HOST]}
        for first, again, last in ((both, both, ["AppUITests", "AppTests"]), (both, {"failures": [UNLAUNCHED]},
                                                                              ["AppUITests"]),
                                   # Only the test that ran again, not its whole bundle.
                                   ({"failures": [STOPPED, KILLED]}, {"failures": [UNLAUNCHED]}, [STOPPED_NAME])):
            with self.subTest(last=last):
                self.check_with(0, Tests=first, Rerun=again)
                self.assertEqual(self.ran_tests()[2:], [("test-without-building", SERIAL, last)])
                self.assertTrue(self.boots_before(2))

    def test_any_other_failure_fails_the_run_without_a_rerun(self):
        never_ended = {"nodeType": "Test Case", "nodeIdentifier": "ListTests/testNext()", "result": "unknown"}
        again = {"nodeType": "Test Case", "nodeIdentifier": "ListTests/testList()", "result": "Failed", "children": [
            {"nodeType": "Failure Message", "name": "XCTAssertTrue failed"}]}
        runtime_warning = {"nodeType": "Runtime Warning", "name": "Publishing changes from background threads"}
        cases = {
            "an assertion": {"failures": [STOPPED, ASSERTION]},
            "a crash of the test's own": {"failures": [{**STOPPED, "failureText": "Test crashed with signal abrt."}]},
            "an assertion before something stopped the test": {
                "failures": [{**STOPPED, "failureText": "XCTAssertTrue failed"}, STOPPED]},
            "a runner that hung once launched": {
                "failures": [{**UNLAUNCHED, "failureText": "The test runner hung before establishing connection."}]},
            "an unlaunched bundle of no target": {"failures": [{**UNLAUNCHED, "targetName": ""}]},
            "a failure the summary doesn't list": {"failures": [STOPPED], "failed": 2},
            "another build error": {"failures": [UNLAUNCHED], "errors": ["Coverage data could not be read"]},
            "a build error beside a stopped test": {"failures": [STOPPED], "errors": ["Failed to launch"]},
            "a test that never ended": {"failures": [STOPPED], "nodes": [never_ended]},
            "a stopped test's later failure, which the summary leaves out": {"failures": [STOPPED], "nodes": [again]},
            "a runtime warning": {"failures": [STOPPED], "nodes": [runtime_warning]},
            "a build warning": {"failures": [STOPPED]}}
        for case, run in cases.items():
            with self.subTest(case):
                env = {"FAKE_OUTPUT_test": "ld: warning: '/nonexistent' not found"} if case == "a build warning" else {}
                result = self.check_with(1, Tests=run, env=env)
                self.assertIn("Tests on iPhone failed; see", result.stderr)
                self.assertEqual(len(self.ran_tests()), 1)
        self.assertEqual(self.records(), [])

    def test_a_run_that_xcodebuild_did_not_finish_fails_without_a_rerun(self):
        # On December 22, 2026, an interrupted xcodebuild exited with 73, and its result bundle counted 2 of 6 tests and
        # said nothing of the 4 that never ran.
        result = self.check_with(1, Tests={"failures": [STOPPED]}, env={"FAKE_STATUS_test": "73"})
        self.assertIn("Tests on iPhone failed with status 73; see", result.stderr)
        self.assertEqual(len(self.ran_tests()), 1)
        self.assertEqual(self.records(), [])

    def test_a_failed_rerun_fails_the_check(self):
        stopped, unlaunched = {"failures": [STOPPED]}, {"failures": [UNLAUNCHED]}
        cases = {
            "an assertion": (stopped, {"Rerun": {"failures": [ASSERTION]}}, 2, "Rerun on iPhone failed; see"),
            "a test stopped again": (stopped, {"Rerun": stopped}, 2, "Rerun on iPhone failed from outside the tests "
                                     f"too: {STOPPED_NAME}: Test crashed with signal term."),
            # xcodebuild passes when -only-testing names no test.
            "a test that didn't run": (stopped, {"Rerun": {"unrun": [STOPPED["testIdentifierURL"]]}}, 2,
                                       f"{STOPPED_NAME} did not pass"),
            "an app that never launches": (unlaunched, {"Rerun": unlaunched, "Last_rerun": unlaunched}, 3,
                                           "Last rerun on iPhone failed from outside the tests too: AppUITests: Failed "
                                           "to install or launch the test runner.")}
        for case, (first, again, count, message) in cases.items():
            with self.subTest(case):
                result = self.check_with(1, Tests=first, **again)
                self.assertIn(message, result.stderr)
                self.assertEqual(len(self.ran_tests()), count)
                self.assertEqual(json.loads((self.runs()[-1] / "run.json").read_text())["result"], "failed")
        self.assertEqual(self.records(), [])
        self.assertEqual(self.left(), [])


if __name__ == "__main__":
    unittest.main()
