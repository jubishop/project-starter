"""Exercise the moreTestPlans setting, the further test plans that bin/check-ios runs after the testPlan setting's."""

import json
import unittest

from ios_fixture import SETTINGS, Fixture
from test_landing_check import LandingFixture
from test_reruns import ASSERTION, STOPPED, Reruns
from test_second_mac import HOST, SecondMac

ADD = "AppUITests/ListTests/testAdd"
SLOW = {"name": "Slow", "minutes": 30, "alone": True}
WARNING = "ios/App/App.swift:3:7: warning: variable 'x' was never used"


class MorePlans(Reruns):
    settings = {**SETTINGS, "moreTestPlans": [SLOW]}

    def commands_of_tests(self, events=None):
        """Return the arguments of each test run, in order."""
        return [event for event in self.events("xcodebuild", events) if event[-1] == "test"]

    def plans(self, events=None):
        return [command[command.index("-testPlan") + 1] for command in self.commands_of_tests(events)]

    def report(self):
        return json.loads((self.runs()[-1] / "run.json").read_text())


class MorePlanTests(MorePlans):
    settings = {**MorePlans.settings, "destinations": ["iPhone", "iPad"]}

    def test_runs_each_plan_on_each_destination_with_evidence_of_its_own_for_one_pass(self):
        self.check(check=0)
        self.assertEqual(self.plans(), ["App", "App", "Slow", "Slow"])
        self.assertEqual(list(self.report()["phases"])[-4:], ["tests on iPhone", "tests on iPad",
                                                              "tests of Slow on iPhone", "tests of Slow on iPad"])
        (run,) = self.runs()
        for name in ("Tests-iPhone", "Tests-iPad", "Tests-Slow-iPhone", "Tests-Slow-iPad"):
            self.assertTrue((run / f"{name}.xcresult/summary.json").is_file(), name)
        self.assertEqual(len(list(run.glob("tests-*[!s].log"))), 4, sorted(run.iterdir()))
        self.assertEqual((len(self.records()), self.left()), (1, []))
        self.check("--verify", check=0)

    def test_only_a_plan_that_runs_alone_goes_without_parallel_tests_on_a_simulator_that_booted(self):
        self.check(check=0)
        booted = [event[3] for event in self.events("xcrun") if event[1:3] == ["simctl", "bootstatus"]]
        ran = [(command[command.index("-destination") + 1].partition("id=")[2] in booted,
                "-parallel-testing-enabled" in command) for command in self.commands_of_tests()]
        self.assertEqual(ran, [(False, False), (False, False), (True, True), (True, True)])


class FurtherPlanRules(MorePlans):
    def assert_fails(self, reason, **env):
        result = self.check(check=1, **env)
        self.assertIn(reason, result.stderr)
        self.assertEqual(self.plans(), ["App", "Slow"])
        self.assertEqual(self.report()["phases"]["tests on iPhone"]["result"], "passed")
        self.assertEqual(self.report()["phases"]["tests of Slow on iPhone"]["result"], "failed")
        self.assertEqual(self.records(), [])

    def test_a_failed_test_in_a_further_plan_fails_the_check(self):
        self.assert_fails("Tests of Slow on iPhone failed", FAKE_FAILURES=json.dumps(
            {"Tests of Slow": {"failures": [ASSERTION]}}))
        self.assertEqual(self.report()["failedTests"], [
            {"test": ADD, "destination": "iPhone", "plan": "Slow", "text": "XCTAssertTrue failed"}])
        report = self.check(check=0).stdout.partition("These tests are flaky")[2]
        self.assertIn(f"  {ADD} on iPhone in the Slow plan: XCTAssertTrue failed\n", report)

    def test_a_further_plan_that_runs_no_test_fails_the_check(self):
        # As xcodebuild leaves a plan that skips every test: it succeeds.
        self.assert_fails("no test passed", FAKE_FAILURES=json.dumps({"Tests of Slow": {"passed": 0}}))

    def test_a_warning_in_a_further_plan_fails_the_check(self):
        self.assert_fails(f"build log: {WARNING}", FAKE_OUTPUT_test_Slow=WARNING)

    def test_what_failed_from_outside_a_further_plan_runs_again_by_that_plan(self):
        self.check(check=0, FAKE_FAILURES=json.dumps({"Tests of Slow": {"failures": [STOPPED]}}))
        (rerun,) = self.report()["reruns"]
        self.assertEqual((rerun["plan"], rerun["destination"], rerun["run"]), ("Slow", "iPhone", "Rerun"))
        (command,) = [event for event in self.events("xcodebuild") if event[-1] == "test-without-building"]
        self.assertEqual(command[command.index("-testPlan") + 1], "Slow")


class PlanTimeTests(MorePlans):
    settings = {**SETTINGS, "moreTestPlans": [{"name": "Slow", "minutes": 0.02}]}

    def test_a_further_plan_has_a_time_limit_of_its_own(self):
        result = self.check(check=1, FAKE_HOLD_test_Slow=str(self.base / "release"))
        self.assertIn("Tests of Slow on iPhone: stopped after 0.02 minutes without finishing", result.stderr)


class PlanSettingTests(Fixture):
    def test_an_unset_setting_means_no_further_plan(self):
        self.assertNotIn("moreTestPlans", self.settings)
        self.assertNotIn("moreTestPlans", self.sync("--dry-run").stdout)
        self.check(check=0)
        self.assertEqual(self.steps().count("xcodebuild test"), 1)
        # Setting it to none changes nothing that a pass covers.
        for plans in ([], None):
            self.set_plans(plans)
            self.commit(f"Set the plans to {plans}")
            self.check("--verify", check=0)

    def set_plans(self, plans):
        path = self.repo / ".project-starter.json"
        manifest = json.loads(path.read_text())
        manifest["bundles"]["ios-app"]["moreTestPlans"] = plans
        path.write_text(json.dumps(manifest, indent=2) + "\n")

    def test_a_pass_covers_the_plans_it_ran(self):
        self.check(check=0)
        self.set_plans([SLOW])
        self.commit("Run the slow plan too")
        self.check("--verify", check=1)

    def test_refuses_a_setting_it_cannot_run(self):
        for plans in ("Slow", ["Slow"], [{}], [{"name": ""}], [SLOW, SLOW], [{"name": "Slow", "minutes": 0}],
                      [{"name": "Slow", "minutes": True}], [{"name": "Slow", "alone": 1}],
                      [{"name": "Slow", "parallel": False}]):
            with self.subTest(plans):
                self.set_plans(plans)
                self.assertIn("moreTestPlans must be a list of the scheme's further test plans",
                              self.check(check=1).stderr)


class LandingPlanTests(LandingFixture):
    settings = {**LandingFixture.settings, "moreTestPlans": [SLOW]}

    def test_a_landing_check_runs_a_further_plan_whole(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        self.commit("Name the form")
        self.check("--landing", check=0)
        chosen = [[arg for arg in event if arg.startswith("-only-testing:")] for event in self.events("xcodebuild")
                  if event[-1] == "test"]
        self.assertEqual(len(chosen), 2)
        self.assertIn("-only-testing:AppUITests/FormTests", chosen[0])
        self.assertEqual(chosen[1], [])


class SecondMacPlanTests(SecondMac, MorePlans):
    def test_a_check_there_brings_back_the_evidence_of_both_plans(self):
        result = self.check(check=0)
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", result.stdout)
        self.assertEqual(self.plans(self.remote_events), ["App", "Slow"])
        self.assertEqual(self.plans(), [])
        (run,) = self.runs()
        for name in ("Tests-iPhone", "Tests-Slow-iPhone"):
            self.assertTrue((run / f"{name}.xcresult/summary.json").is_file(), name)
        self.assertEqual([record["host"] for record in self.records()], [HOST])

    def test_a_failure_in_the_second_plan_there_fails_the_check_here(self):
        result = self.check(check=1, REMOTE_FAKE_FAILURES=json.dumps({"Tests of Slow": {"failures": [ASSERTION]}}))
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}: Tests of Slow on iPhone failed", result.stderr)
        self.assertEqual(self.records(), [])


if __name__ == "__main__":
    unittest.main()
