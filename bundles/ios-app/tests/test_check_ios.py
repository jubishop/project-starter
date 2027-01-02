"""Exercise bin/check-ios and bin/check-swift-results in a fixture adopter with fake Xcode, Swift, and Simulator
tools."""

import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import unittest

from ios_fixture import EMPTIED_CACHE, HANG_GUARD, RUNTIMES, TEMPLATE, Fixture, write_tool

CHECK_STEPS = ["xcodebuild -version", "xcodebuild -version", "xcodebuild -version",
               "xcodebuild -checkFirstLaunchStatus", "swift-format lint", "swift", "xcodebuild build",
               "xcresulttool get"]
# How a check whose pass can't count starts.
UNRECORDED = "This check's pass won't be recorded"
# A swift whose package tests print whatever the test adds to the file tests, until the test makes the file done.
WRITING = """
import os, sys, time
from pathlib import Path
base = Path(os.environ["FAKE_STEP"])
if sys.argv[1:] == ["--version"]:
    print("swift-driver version: 1.0 Apple Swift version 6.4")
    sys.exit()
deadline = time.monotonic() + HANG_GUARD
with open(base / "tests") as tests:
    while not (base / "done").exists() and time.monotonic() < deadline:
        print(tests.read(), end="", flush=True)
        time.sleep(0.02)
print("Executed 3 tests, with 0 failures (0 unexpected)")
"""


class CheckIOSTests(Fixture):
    def test_checks_format_packages_a_release_build_and_tests_on_its_own_simulator_then_records_the_pass(self):
        result = self.check(check=0)
        self.assertIn("iOS checks passed with no warnings", result.stdout)
        steps = self.steps()
        self.assertEqual(steps[:len(CHECK_STEPS)], CHECK_STEPS)
        self.assertEqual([step for step in steps if step.startswith(("simctl", "xcodebuild test"))],
                         ["simctl list", "simctl list", "simctl list", "simctl list", "simctl clone", "simctl list",
                          "xcodebuild test", "simctl list", "simctl shutdown", "simctl delete"])
        (run,) = self.runs()
        lint = self.events("xcrun")[0]
        self.assertEqual(lint[1:7], ["swift-format", "lint", "--strict", "--parallel", "--configuration",
                                     ".swift-format"])
        self.assertEqual(lint[7:], ["ios/App/App.swift", "ios/AppKit/Package.swift",
                                    "ios/AppKit/Sources/AppKit/Kit.swift"])
        (swift,) = self.events("swift")
        self.assertEqual(swift[1:], ["test", "--package-path", "ios/AppKit", "--scratch-path",
                                     str(self.repo / ".build/xcode/packages/ios-AppKit"), "-Xswiftc",
                                     "-warnings-as-errors"])
        build, test = (event for event in self.events("xcodebuild") if event[-1] in ("build", "test"))
        derived = ["-derivedDataPath", str(self.repo / ".build/xcode/DerivedData")]
        self.assertEqual(build[1:], ["-hideShellScriptEnvironment", "-project", "ios/App.xcodeproj", "-scheme", "App",
                                     *derived, "-skipMacroValidation",
                                     "SWIFT_TREAT_WARNINGS_AS_ERRORS=$(IOS_APP_ERRORS_WHEN_SILENCED_"
                                     "$(SWIFT_SUPPRESS_WARNINGS:default=NO))",
                                     "IOS_APP_ERRORS_WHEN_SILENCED_NO=YES", "IOS_APP_ERRORS_WHEN_SILENCED_YES=NO",
                                     "-configuration", "Release", "-destination", "generic/platform=iOS Simulator",
                                     "-resultBundlePath", str(run / "Release.xcresult"), "build"])
        (cloned,) = [event for event in self.events("xcrun") if event[1:3] == ["simctl", "clone"]]
        self.assertEqual(cloned[3], TEMPLATE["udid"])
        self.assertRegex(cloned[4], r"ios-app-check-app-\d+$")
        udid = next(event for event in self.events("xcrun") if event[1:3] == ["simctl", "delete"])[3]
        self.assertNotEqual(udid, TEMPLATE["udid"])
        self.assertEqual(test[test.index("-testPlan"):], ["-testPlan", "App", "-destination",
                                                          f"platform=iOS Simulator,id={udid}",
                                                          "-parallel-testing-worker-count", "3",
                                                          "-collect-test-diagnostics", "never", "-resultBundlePath",
                                                          str(run / "Tests-iPhone.xcresult"), "test"])
        self.assertEqual(self.left(), [])
        report = json.loads((run / "run.json").read_text())
        self.assertEqual(report["result"], "passed")
        self.assertEqual(report["revision"], self.git("rev-parse", "HEAD"))
        self.assertEqual(list(report["phases"]), ["swift format", "package tests ios/AppKit", "release build",
                                                  "tests on iPhone"])
        self.assertTrue((run / "Tests-iPhone.validation/problems.json").is_file())
        (record,) = self.records()
        self.assertEqual((record["commit"], record["evidence"], record["host"]),
                         (self.git("rev-parse", "HEAD"), str(run), None))
        self.assertRegex(record["toolchain"], r"^Xcode 27\.0 Build version 27A266a; check scripts [0-9a-f]{12}$")
        self.assertIn(f"Check evidence: {run}\n", result.stdout)
        self.assertNotIn(UNRECORDED, result.stdout)
        self.assertNotIn("still running", result.stdout)

        # A reuse and a verification accept the recorded pass without running anything.
        self.clear_events()
        for args in (["--reuse"], ["--verify"]):
            self.assertIn("already passed for these covered files", self.check(*args, check=0).stdout)
        self.assertNotIn("xcodebuild build", self.steps())

    def test_a_change_outside_the_covered_files_keeps_the_pass_and_one_inside_needs_a_new_one(self):
        self.check(check=0)
        self.write("ios/README.md", "# App, documented\n")
        self.write("docs/notes.md", "Notes\n")
        self.commit("Document the app")
        self.check("--verify", check=0)
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        failed = self.check("--verify", check=1)
        self.assertIn("covered files differ from HEAD", failed.stderr)
        self.commit("Name the app")
        self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)
        self.check(check=0)
        # Settings the check doesn't read, such as the Sentry ones and the lane's, keep the pass once committed.
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"].update(sentryIntakePriority="p1", testLane="other")
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.assertIn("covered files differ from HEAD", self.check("--verify", check=1).stderr)
        self.commit("Raise the intake priority")
        self.check("--verify", check=0)
        manifest["bundles"]["ios-app"]["destinations"] = ["iPhone", "iPad"]
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.commit("Test on the iPad too")
        self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)

    def test_each_production_file_of_the_bundle_s_package_needs_a_new_pass_beyond_checked_paths(self):
        # checkedPaths names only ios/, less its pages, yet the AppTelemetry package the bundle syncs to Packages/
        # builds into the app.
        self.check(check=0)
        production = json.loads((self.repo / ".project-starter.json").read_text())["production"]
        self.assertIn("Packages/AppTelemetry/Package.swift", production)
        for path in production:
            with self.subTest(path):
                self.write(path, (self.repo / path).read_text() + "// Changed\n")
                self.commit(f"Change {path}")
                self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)
                self.git("reset", "--quiet", "--hard", "HEAD^")
                self.check("--verify", check=0)
        # The package's README, which isn't production, keeps the pass.
        self.write("Packages/AppTelemetry/README.md", "# AppTelemetry, documented\n")
        self.commit("Document AppTelemetry")
        self.check("--verify", check=0)

    def test_each_checked_file_of_the_bundle_needs_a_new_pass_but_the_formatter_s_only_the_format_step(self):
        # bin/sync routes a sync of these files through the adopter's checks, which then must not reuse a pass that
        # an earlier version of the rules or the scripts that apply them gave.
        self.check(check=0)
        checked = json.loads((self.repo / ".project-starter.json").read_text())["checked"]
        self.assertLessEqual({".swift-format", "bin/check-ios", "bin/check-swift-results", "bin/format-swift"},
                             set(checked))
        for path in checked:
            with self.subTest(path):
                self.write(path, (self.repo / path).read_text() + ("\n" if path == ".swift-format" else "# Changed\n"))
                self.commit(f"Change {path}")
                self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)
                # The package tests, a whole check's next step after the format one, fail.
                whole = path not in (".swift-format", "bin/format-swift")
                self.clear_events()
                self.check("--reuse", check=int(whole), FAKE_STATUS_SWIFT="1")
                self.assertIn("swift-format lint", self.steps())
                self.assertEqual("swift" in self.steps(), whole)
                self.git("reset", "--quiet", "--hard", "HEAD^")
                self.check("--verify", check=0)

    def test_a_formatter_that_changes_during_a_check_leaves_its_pass_for_all_but_the_format_step(self):
        release = self.base / "release"
        process, output = self.start(FAKE_HOLD_build=str(release))
        self.wait_for(f"{release}.started", "the build", process)
        self.write("bin/format-swift", (self.repo / "bin/format-swift").read_text() + "\n")
        self.commit("Sync the formatter")
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        # Its format step may have run either formatter, so neither has a whole pass.
        self.git("checkout", "--quiet", "HEAD^")
        self.check("--verify", check=1)
        self.git("checkout", "--quiet", "-")
        self.check("--verify", check=1)
        # The package tests, a whole check's next step after the format one, fail.
        self.check("--reuse", check=0, FAKE_STATUS_SWIFT="1")
        self.check("--verify", check=0)

    def test_checkouts_on_different_check_scripts_keep_their_own_passes(self):
        # A worktree from before a sync has the same app files as one after it but earlier scripts, so neither's pass
        # may replace the other's, which would make each run its check again.
        self.check(check=0)
        script = self.repo / "bin/check-swift-results"
        script.write_text(script.read_text() + "# Stricter\n")
        self.commit("Sync a stricter bin/check-swift-results")
        self.check(check=0)
        self.git("reset", "--quiet", "--hard", "HEAD^")
        self.check("--verify", check=0)

    def start_waiting_check(self):
        """Start a check, and a second with --reuse that waits for it. Return a function that lets the first finish and
        returns the output of each, once both have passed."""
        release = self.base / "release"
        first, first_output = self.start(FAKE_HOLD_build=str(release))
        self.wait_for(f"{release}.started", "the first check's build", first)
        second, second_output = self.start("--reuse")
        self.wait_for_text(second_output, "Waiting for the other run in this checkout", second)

        def finish():
            release.touch()
            for process, output in ((first, first_output), (second, second_output)):
                self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
            return first_output.read_text(), second_output.read_text()
        return finish

    def test_a_check_whose_scripts_changed_while_it_waited_neither_reuses_nor_records_a_pass_of_the_old_ones(self):
        finish = self.start_waiting_check()
        # A worktree that keeps the earlier scripts passes meanwhile.
        other = self.base / "other"
        self.git("worktree", "add", "--quiet", "--detach", str(other))
        self.run_command(str(other / "bin/check-ios"), cwd=other)
        script = self.repo / "bin/check-swift-results"
        script.write_text(script.read_text() + "# Stricter\n")
        self.commit("Sync a stricter bin/check-swift-results")
        first, second = finish()
        self.assertNotIn("already passed", second)
        self.assertIn("iOS checks passed", second)
        self.check("--verify", check=0)
        # The first ran the earlier bin/check-ios with the later bin/check-swift-results.
        self.assertIn("This pass is not recorded", first)

    def test_a_check_whose_settings_changed_while_it_waited_runs_by_the_new_ones(self):
        finish = self.start_waiting_check()
        path = self.repo / ".project-starter.json"
        manifest = json.loads(path.read_text())
        manifest["bundles"]["ios-app"]["destinations"] = ["iPhone", "iPad"]
        path.write_text(json.dumps(manifest, indent=2) + "\n")
        self.commit("Test on the iPad too")
        self.assertIn("==> Tests on iPad", finish()[1])

    def test_a_sync_that_changes_a_check_script_runs_the_check_again_past_the_push_gate(self):
        # The adopter stands in for one on an earlier release, whose bin/check-swift-results let more through, so its
        # pass says nothing of whether the app meets the stricter script a sync brings.
        script = self.repo / "bin/check-swift-results"
        script.write_text(script.read_text() + "# An earlier release\n")
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["managed"]["bin/check-swift-results"] = hashlib.sha256(script.read_bytes()).hexdigest()
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        earlier = self.commit("Adopt an earlier release")
        self.check(check=0)
        synced = self.sync().stdout
        commit = self.commit("Sync Project Starter")
        self.clear_events()
        self.assertIn("iOS checks passed", self.check("--reuse", check=0).stdout)
        self.assertIn("xcodebuild build", self.steps())
        self.assertIn("already passed for these covered files", self.check("--reuse", check=0).stdout)
        self.assertIn("  updated: bin/check-swift-results\n  checked: bin/check-swift-results\n", synced)
        self.assertIn("bin/check --full", synced)
        # The push gate compares only the app's files, .swift-format, and the check's settings, which the sync left
        # alone.
        gate = self.run_command(str(self.repo / "bin/pre-push-ios"), "origin", "git@example.invalid:app.git",
                                input=f"refs/heads/main {commit} refs/heads/main {earlier}\n", check=False)
        self.assertEqual(gate.returncode, 0, gate.stderr)

    def test_an_uncommitted_change_runs_the_check_but_records_no_pass_and_says_so_before_the_first_step(self):
        self.write("ios/App/New.swift", "struct New {}\n")
        result = self.check(check=0)
        before, _, after = result.stdout.partition("==> Swift format check")
        self.assertIn(UNRECORDED, before)
        self.assertIn("This pass is not recorded", after)
        self.assertEqual(self.records(), [])
        self.assertIn("ios/App/New.swift", self.events("xcrun")[0])

    def test_a_change_during_the_check_leaves_its_pass_unrecorded_without_a_notice_at_the_start(self):
        release = self.base / "release"
        process, output = self.start(FAKE_HOLD_build=str(release))
        self.wait_for(f"{release}.started", "the build", process)
        self.write("ios/App/New.swift", "struct New {}\n")
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn("This pass is not recorded", output.read_text())
        self.assertNotIn(UNRECORDED, output.read_text())
        self.assertEqual(self.records(), [])

    def test_output_that_is_not_utf_8_passes_into_the_log(self):
        self.check(check=0, FAKE_OUTPUT_test="Command line invocation:\nApp log: caf\udce9\n** TEST SUCCEEDED **")
        self.assertIn("App log: caf\ufffd", (self.runs()[0] / "tests-iPhone.log").read_text())

    def test_keeps_the_newest_three_runs(self):
        runs = self.repo / ".build/xcode/check"
        for name in ("20261214-090000-a", "20261215-090000-b", "20261216-090000-c"):
            (runs / name).mkdir(parents=True)
        (runs / "notes").mkdir()
        self.check(check=0)
        names = [path.name for path in self.runs()]
        self.assertEqual(len(names), 4)
        self.assertLessEqual({"20261215-090000-b", "20261216-090000-c", "notes"}, set(names))

    def test_fails_on_a_build_log_warning_and_still_deletes_its_simulator(self):
        warning = "/tmp/App.swift:3:7: warning: initialization of 'x' was never used"
        result = self.check(check=1, FAKE_OUTPUT_test=f"Command line invocation:\n{warning}\n** TEST SUCCEEDED **")
        self.assertIn(f"build log: {warning}", result.stderr)
        self.assertEqual(self.left(), [])
        self.assertEqual(self.records(), [])
        self.assertEqual(json.loads((self.runs()[0] / "run.json").read_text())["result"], "failed")

    def test_a_warning_an_earlier_run_s_build_printed_fails_each_run_until_it_is_fixed(self):
        # The linker, for one, warns only when it links, so a build that keeps the last one's output prints nothing.
        warning = "ld: warning: search path '/nonexistent' not found"
        for name, step in (("SWIFT", "Package tests in ios/AppKit"), ("build", "Release build"),
                           ("test", "Tests on iPhone")):
            with self.subTest(name):
                shutil.rmtree(self.repo / ".build", ignore_errors=True)
                for run in range(2):
                    result = self.check(check=1, **{f"FAKE_BUILT_{name}": warning})
                    self.assertIn(warning, result.stderr)
                    self.assertIn(step, result.stderr)
                self.check(check=0)

    def test_swiftpm_emptying_its_full_manifest_cache_is_no_warning_but_another_about_that_cache_is(self):
        self.check(check=0, FAKE_BUILT_SWIFT=EMPTIED_CACHE)
        self.assertNotIn("from scratch", self.check(check=0).stdout)
        other = "warning: 'swift-nio-ssl': failed storing manifest for 'swift-nio-ssl' in cache: disk I/O error"
        self.assertIn(other, self.check(check=1, FAKE_OUTPUT_SWIFT=other).stderr)

    def test_a_stopped_run_s_warning_fails_the_next_run(self):
        # A run stopped once its build printed a warning never judges its log.
        warning = 'Assets.xcassets: warning: The file "icon.png" for the image set "Icon" does not exist.'
        process, _ = self.start(FAKE_BUILT_build=warning, FAKE_HOLD_build=str(self.base / "building"))
        self.wait_for(self.base / "building.started", "the build", process)
        self.wait_for_text(self.runs()[0] / "release-build.log", warning, process)
        process.kill()
        process.wait()
        self.assertIn(warning, self.check(check=1, FAKE_BUILT_build=warning).stderr)

    def test_builds_from_scratch_once_a_package_version_changes_and_on_the_last_output_otherwise(self):
        resolved = "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        app_builds, package_builds = ".build/xcode/DerivedData", ".build/xcode/packages/ios-AppKit"
        # An adopter that tracks no Package.resolved for its project gets AppTelemetry's sentry-cocoa from its manifest.
        manifest = "Packages/AppTelemetry/Package.swift"
        for path in ("ios/AppKit/Package.resolved", f"ios/App.xcodeproj/{resolved}"):
            self.write(path, '{"pins": ["sentry-cocoa 9.30.1"]}\n')
        self.commit("Track the package versions")
        self.check(check=0)
        for path in ("ios/AppKit/Package.resolved", f"ios/App.xcodeproj/{resolved}", manifest):
            with self.subTest(path):
                for builds in (app_builds, package_builds):
                    self.write(f"{builds}/last-output", "")
                self.assertNotIn("from scratch", self.check(check=0).stdout)
                self.assertTrue((self.repo / app_builds / "last-output").exists())
                self.write(path, (self.repo / path).read_text().replace("9.3", "9.4"))
                result = self.check(check=0)
                for builds in (app_builds, package_builds):
                    self.assertIn(f"Building {builds} from scratch, since nothing shows that its last build used these "
                                  "package versions.", result.stdout)
                    self.assertFalse((self.repo / builds / "last-output").exists())

    def test_builds_on_what_the_adopter_s_own_script_built_in_a_folder_it_prepared(self):
        # As Groceries' bin/check-application builds its server just before it starts bin/check-ios.
        builds = ".build/xcode/packages/ios-AppKit"
        self.run_command("python3", "-c", "import sys; sys.path.insert(0, 'bin'); import _ios_app as app; "
                         f"app.prepare_builds(app.ROOT / '{builds}', app.settings('project', 'packageTests'))")
        self.write(f"{builds}/last-output", "")
        self.assertNotIn("from scratch", self.check(check=0).stdout)
        self.assertTrue((self.repo / builds / "last-output").exists())

    def test_starts_over_output_whose_package_versions_no_run_recorded(self):
        # As a release before the record left it.
        self.write(".build/xcode/DerivedData/Build/versions.json", '["sentry-cocoa 9.30.1"]')
        self.assertIn("Building .build/xcode/DerivedData from scratch", self.check(check=0).stdout)

    def test_fails_on_a_package_test_warning_skip_or_empty_run_before_building(self):
        swift_testing = "Test run with 2 tests in 1 suite passed after 0.1 seconds."
        cases = {"reported 1 warning(s)": "Sources/Kit.swift:1:1: warning: unused\nExecuted 3 tests, with 0 failures",
                 "no test ran": "Executed 0 tests, with 0 failures (0 unexpected) in 0.001 seconds",
                 "skipped tests": "Executed 3 tests, with 1 test skipped and 0 failures (0 unexpected)",
                 "Test example() skipped.": f"\u2718 Test example() skipped.\n{swift_testing}",
                 'Test "Lists" skipped: "flaky"': f'\u2718 Test "Lists" skipped: "flaky"\n{swift_testing}'}
        for problem, output in cases.items():
            with self.subTest(problem):
                self.clear_events()
                self.assertIn(problem, self.check(check=1, FAKE_OUTPUT_SWIFT=output).stderr)
                self.assertNotIn("xcodebuild build", self.steps())
        self.check(check=0, FAKE_OUTPUT_SWIFT=f"\x1b[1m✔\x1b[0m {swift_testing}")
        # A test whose name mentions skipping passes.
        self.check(check=0, FAKE_OUTPUT_SWIFT=f'\u2714 Test "Skipped episodes stay hidden" passed after 0.1 seconds.\n'
                                               f'\u2714 Test "Items are skipped." passed after 0.1 seconds.\n'
                                               f"{swift_testing}")

    def test_fails_on_a_format_difference_before_building(self):
        lint = "ios/App/App.swift:1:1: warning: [Indentation] replace leading whitespace with 2 spaces"
        result = self.check(check=1, FAKE_OUTPUT_LINT=f"{lint}\n{lint}", FAKE_STATUS_LINT="1")
        self.assertIn("1 difference(s) from .swift-format", result.stderr)
        self.assertNotIn("swift", self.steps())

    def test_a_failed_release_build_stops_before_the_tests(self):
        result = self.check(check=1, FAKE_STATUS_build="65", FAKE_OUTPUT_build="error: no such module 'Kit'")
        self.assertIn("Release build failed with status 65", result.stderr)
        self.assertNotIn("xcodebuild test", self.steps())

    def test_a_failed_step_shows_its_logs_end_but_reports_only_its_errors(self):
        issue = "\u2718 Test adds() recorded an issue at KitTests.swift:4:5: Expectation failed: 1 == 2"
        for name, output, error, problem in (
                ("SWIFT", f"Signed in as someone\n{issue}\nTest run with 1 test failed", issue,
                 "Package tests in ios/AppKit failed with status 65"),
                ("build", "export USER=someone\nerror: no such module 'Kit'\nThe following build commands failed:",
                 "error: no such module 'Kit'", "Release build failed with status 65")):
            with self.subTest(problem):
                result = self.check(check=1, **{f"FAKE_STATUS_{name}": "65", f"FAKE_OUTPUT_{name}": output})
                self.assertIn(output, result.stderr)
                # A release files this in the app's repository, which may be public.
                run = Path(re.search(r"^Check evidence: (.+)$", result.stdout, re.MULTILINE)[1])
                detail = json.loads((run / "run.json").read_text())["detail"]
                self.assertEqual(detail.partition("; see ")[0], f"{error}\n{problem}")

    def test_stops_a_step_past_its_time_or_quiet_limit_or_when_terminated_and_deletes_its_simulator(self):
        # Each limit is shortened only where no step before the held one runs under it, so a slow earlier step on a
        # loaded Mac can't trip it: --test-timeout limits only the tests, and the format check is the first step.
        result = self.check("--test-timeout", "0.02", check=1, FAKE_HOLD_test=str(self.base / "never-tests"))
        self.assertIn("Tests on iPhone: stopped after 0.02 minutes without finishing", result.stderr)
        self.assertEqual(self.left(), [])
        result = self.check(check=1, FAKE_HOLD_LINT=str(self.base / "never-lint"), IOS_APP_CHECK_QUIET_MINUTES="0.02",
                            IOS_APP_CHECK_PROGRESS_MINUTES="0.002")
        self.assertIn("Swift format check: stopped after 0.02 minutes without output", result.stderr)
        self.assertNotIn("still running", result.stdout)
        # Every stop ends the step's processes; a terminated check shows it once the step has started.
        process, output = self.start(FAKE_HOLD_test=str(self.base / "terminated"))
        self.wait_for(self.base / "terminated.started", "the tests", process)
        process.terminate()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.base / "terminated.started").read_text()), 0)
        self.assertEqual(self.left(), [])

    def test_a_step_that_keeps_writing_prints_its_progress_with_its_count_of_tests_when_that_grew(self):
        write_tool(self.tools, "swift", WRITING)
        tests, done = self.base / "tests", self.base / "done"
        by_themselves = '''\
◇ Test readsSettings() started.
✔ Test readsSettings() passed after 0.087 seconds.
✘ Test "names each setting" failed after 0.088 seconds with 1 issue.
✔ Suite SettingsTests passed after 0.088 seconds.
✔ Test run with 2 tests in 1 suite passed after 0.089 seconds.
Test Case '-[KitTests.ListTests testList]' started.
Test Case '-[KitTests.ListTests testList]' passed (0.001 seconds).
Test Suite 'All tests' passed at 2026-12-27 08:44:33.725.
'''
        # xcodebuild names a test once for each of its arguments.
        in_parallel = '''\
Test case 'ListTests/shows(_:)' passed on 'Clone 1 of App - xctest (72027)' (0.000 seconds)
Test case 'ListTests/shows(_:)' passed on 'Clone 2 of App - xctest (72028)' (0.000 seconds)
'''
        # What a parallel UI test writes as it starts. xcodebuild names it only once the last one ends.
        launch = "IDELaunchParametersSnapshot: no debugger version\n"
        at_the_end = "Test case 'ListUITests/testOpens()' passed on 'Clone 1 of App - Runner (72029)' (9.1 seconds)\n"
        step = "Package tests in ios/AppKit: still running after"

        def write(text):
            with tests.open("a") as stream:
                stream.write(text)

        tests.write_text("")
        process, output = self.start(FAKE_STEP=str(self.base), IOS_APP_CHECK_PROGRESS_MINUTES="0.002")
        for text, finished in ((by_themselves, 3), (in_parallel, 4)):
            write(text)
            self.wait_for_text(output, f"; tests finished: {finished}\n", process)
        printed = output.read_text()
        write(launch)
        self.wait_for_text(output, printed + step, process)
        write(at_the_end)
        self.wait_for_text(output, "; tests finished: 5\n", process)
        done.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        # A count that stood still would look like a hang.
        self.assertRegex(output.read_text(), rf"\n{step} \d+ minutes; tests finished: 4\n({step} \d+ minutes\n)+"
                                             rf"{step} \d+ minutes; tests finished: 5\n")

    def test_each_step_has_the_same_open_file_limit_whatever_limit_the_check_starts_with(self):
        limits, hard = self.base / "open-files.jsonl", resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        # What macOS gives a process, as over SSH, and a higher one, as in some terminals.
        for soft in (256, 2048):
            self.run_command("/bin/sh", "-c", f'ulimit -Sn {soft} && exec "$0"', str(self.repo / "bin/check-ios"),
                             env={"FAKE_OPEN_FILES": str(limits)})
        calls = [json.loads(line) for line in limits.read_text().splitlines()]
        self.assertLessEqual({"swift", "xcodebuild", "xcrun"}, {tool for tool, _ in calls})
        self.assertEqual({limit for _, limit in calls}, {min(1_048_576, hard)})

    def test_deletes_the_simulators_of_checks_that_ended_and_keeps_those_of_running_ones(self):
        ended, running = "ios-app-check-other-999999", f"ios-app-check-other-{os.getpid()}"
        self.set_simulators(TEMPLATE, {"name": ended, "udid": "ENDED", "state": "Booted"},
                            {"name": running, "udid": "RUNNING", "state": "Booted"},
                            {"name": "Someone's iPhone", "udid": "OTHER", "state": "Shutdown"},
                            testing={"runtime-27-0": [{"name": f"Clone 1 of {ended}", "udid": "CLONE",
                                                       "state": "Booted"}]})
        result = self.check(check=0)
        self.assertIn(f"Deleted Simulator {ended} (ENDED)", result.stdout)
        self.assertIn(f"Deleted Simulator Clone 1 of {ended} (CLONE)", result.stdout)
        self.assertEqual(self.left(), [running, "Someone's iPhone"])

    def test_fails_without_an_ios_runtime(self):
        runtimes = {"runtimes": [runtime for runtime in RUNTIMES["runtimes"] if not runtime["isAvailable"]]}
        self.assertIn("No iOS Simulator runtime", self.check(check=1, FAKE_RUNTIMES=json.dumps(runtimes)).stderr)

    def test_stops_while_xcode_first_launch_is_pending(self):
        result = self.check(check=1, FAKE_FIRST_LAUNCH_STATUS="1")
        self.assertIn("sudo xcodebuild -runFirstLaunch", result.stderr)
        self.assertNotIn("swift-format lint", self.steps())

    def test_names_each_missing_or_wrong_setting(self):
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        settings = manifest["bundles"]["ios-app"]
        del settings["testPlan"]
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest))
        self.assertIn("lacks the ios-app bundle's setting testPlan", self.check(check=1).stderr)
        settings.update(testPlan="App", destinations=["iPhone", "Apple TV"], testLane="App Lane")
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest))
        stderr = self.check(check=1).stderr
        self.assertIn("destinations must be a list of iPhone, iPad, each at most once", stderr)
        self.assertIn("testLane must be a lane name", stderr)


class CheckSwiftResultsTests(Fixture):
    """bin/check-swift-results on its own, reading a result bundle that the fake xcresulttool serves."""

    def results(self, *options, build=None, summary=None, tests=None, output="The test host started\n",
                log="** TEST SUCCEEDED **\n"):
        """Check a bundle with these results. The tests' output exports as no file when output is None."""
        bundle, build_log = self.base / "Tests.xcresult", self.base / "tests.log"
        bundle.mkdir(exist_ok=True)
        build_log.write_text(log)
        (bundle / "build.json").write_text(json.dumps(build or {"errorCount": 0, "warningCount": 0,
                                                                "analyzerWarningCount": 0}))
        (bundle / "summary.json").write_text(json.dumps(summary or {"result": "Passed", "passedTests": 5,
                                                                    "failedTests": 0, "skippedTests": 0}))
        (bundle / "tests.json").write_text(json.dumps(tests or {"testNodes": []}))
        (bundle / "output.txt").unlink(missing_ok=True)
        if output is not None:
            (bundle / "output.txt").write_text(output)
        return self.run_command(str(self.repo / "bin/check-swift-results"), str(bundle), "--build-log",
                                str(build_log), *options, check=False)

    def failed_tests(self):
        return json.loads((self.base / "Tests.validation/failed-tests.json").read_text())

    def test_passes_a_clean_test_run_and_keeps_what_it_read_beside_the_bundle(self):
        result = self.results()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Tests.xcresult: 5 tests passed with no warnings, skips, or runtime diagnostics", result.stdout)
        validation = self.base / "Tests.validation"
        self.assertEqual(sorted(path.name for path in validation.iterdir()),
                         ["build.json", "diagnostics", "failed-tests.json", "problems.json", "summary.json",
                          "tests.json"])
        self.assertEqual(json.loads((validation / "problems.json").read_text()), [])
        self.assertEqual(self.failed_tests(), {})

    def test_fails_on_warnings_errors_failures_skips_and_runtime_diagnostics(self):
        runtime_warning = {"testNodes": [{"nodeType": "Test Case", "nodeIdentifier": "AppTests/testList()",
                                          "children": [{"nodeType": "Runtime Warning",
                                                        "name": "Publishing changes from background threads"}]}]}
        cases = {
            "the result bundle counts warningCount 2": {
                "build": {"errorCount": 0, "warningCount": 2, "analyzerWarningCount": 0}},
            "the result bundle counts analyzerWarningCount missing": {"build": {"errorCount": 0, "warningCount": 0}},
            "1 test(s) were skipped": {
                "summary": {"result": "Passed", "passedTests": 4, "failedTests": 0, "skippedTests": 1}},
            "the test result is Failed with 1 failed test(s)": {
                "summary": {"result": "Failed", "passedTests": 4, "failedTests": 1, "skippedTests": 0}},
            "no test passed": {"summary": {"result": "Passed", "passedTests": 0, "failedTests": 0, "skippedTests": 0}},
            "Main Thread Checker: UI API called on a background thread": {
                "output": "Main Thread Checker: UI API called on a background thread\n"},
            "runtime warning in AppTests/testList(): Publishing changes from background threads": {
                "tests": runtime_warning},
            "build log: App.swift:3:7: warning: variable 'x' was never used": {
                "log": "App.swift:3:7: warning: variable 'x' was never used\n"},
            "the build log is missing or empty": {"log": ""},
        }
        for problem, values in cases.items():
            with self.subTest(problem):
                result = self.results(**values)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(problem, result.stderr)
                self.assertIn(problem, json.loads((self.base / "Tests.validation/problems.json").read_text())[0])

    def test_names_the_tests_that_failed_by_themselves(self):
        def url(test):
            return f"test://com.apple.xcode/App/AppUITests/ListTests/{test}"

        texts = {"testAdd": ["XCTAssertTrue failed", "XCTAssertEqual failed"],
                 "testCrash": ["Test crashed with signal abrt."],
                 "testStopped": ["Test crashed with signal term."], "testUnlisted": [],
                 "testLate": ["Test crashed with signal kill.", "XCTAssertNil failed"],
                 "testHung": ["Failed to get matching snapshots: Unable to perform work on main run loop, process main "
                              "thread busy for 30.0s"]}
        nodes = [{"nodeType": "Test Case", "nodeIdentifierURL": url(test), "result": "Failed",
                  "children": [{"nodeType": "Failure Message", "name": text} for text in found]}
                 for test, found in texts.items()]
        nodes.append({"nodeType": "Test Case", "nodeIdentifierURL": url("testKnown"), "result": "Expected Failure",
                      "children": [{"nodeType": "Failure Message", "name": "XCTAssertTrue failed"}]})
        failures = [{"testIdentifierURL": url(test), "failureText": (found or ["XCTAssertNotNil failed"])[0]}
                    for test, found in texts.items()]
        failures += [{"targetName": target, "failureText": text} for target, text in (
            ("AppTests", "Failed to install or launch the test runner."),
            ("AppKitTests", "Lost pending connection to the test runner after launch."))]
        result = self.results(tests={"testNodes": nodes}, summary={
            "result": "Failed", "passedTests": 5, "failedTests": 8, "skippedTests": 0, "testFailures": failures})
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(self.failed_tests(), {
            "AppUITests/ListTests/testAdd": "XCTAssertTrue failed",
            "AppUITests/ListTests/testCrash": "Test crashed with signal abrt.",
            "AppUITests/ListTests/testUnlisted": "XCTAssertNotNil failed",
            "AppUITests/ListTests/testLate": "XCTAssertNil failed",
            "AppUITests/ListTests/testHung": texts["testHung"][0],
            "AppKitTests": "Lost pending connection to the test runner after launch."})

    def test_fails_a_test_run_whose_output_was_not_exported_or_is_empty(self):
        # A scan of nothing finds no runtime diagnostic, so a passing run needs output that was scanned.
        for output in (None, "", "\n"):
            with self.subTest(output):
                result = self.results(output=output)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("the tests' exported standard output and error are missing or empty", result.stderr)
        self.assertEqual(self.results().returncode, 0)

    def test_a_build_only_bundle_needs_only_a_clean_build_and_the_app_intents_notice_is_no_warning(self):
        notice = ("2026-10-13 16:01:06.345 appintentsmetadataprocessor[47552:59012224] warning: Metadata extraction "
                  "skipped, no AppIntents.framework dependency found")
        result = self.results("--build-only", summary={"result": "Failed"}, output=None,
                              log=f"{notice}\n** BUILD SUCCEEDED **\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Tests.xcresult: the build passed with no warnings", result.stdout)
        self.assertNotIn("summary", [event[3] for event in self.events("xcrun") if event[2] == "get"])

    def test_names_the_build_log_when_the_bundle_is_missing(self):
        log = self.base / "tests.log"
        log.write_text("error: Unable to boot the Simulator.\n")
        missing = self.run_command(str(self.repo / "bin/check-swift-results"), str(self.base / "Missing.xcresult"),
                                   "--build-log", str(log), check=False)
        self.assertEqual(missing.returncode, 1)
        self.assertIn(f"Missing.xcresult is missing; see {log}", missing.stderr)


if __name__ == "__main__":
    unittest.main()
