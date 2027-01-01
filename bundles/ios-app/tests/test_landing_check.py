"""Exercise bin/check-ios --landing, which runs only the UI tests a change could affect, and the passes it records."""

import json
import unittest

from ios_fixture import SETTINGS, Fixture, test_plan
from test_reruns import STOPPED, STOPPED_NAME, UNLAUNCHED, Reruns

MAP = "ios/ui-tests.json"
UI_TESTS = {"ios/AppUITests/LaunchTests.swift": "final class LaunchTests: XCTestCase {}\n",
            "ios/AppUITests/ListTests.swift": "final class ListTests: XCTestCase {}\n"
                                              "final class RowTests: XCTestCase {}\n",
            "ios/AppUITests/FormTests.swift": "@MainActor final class FormTests: XCTestCase {}\n",
            "ios/AppUITests/ShotTests.swift": "final class ShotTests: XCTestCase {}\n",
            "ios/AppUITests/Journeys.swift": "final class Waits: NSObject {}\nextension XCUIApplication {}\n"}
COVERS = {"LaunchTests": [], "ListTests": ["ios/App/List*"], "RowTests": ["ios/App/List/Row.swift"],
          "FormTests": ["ios/App/Form*"]}
OTHERS = ["AppKitTests", "AppTests"]
URL = "git@example.invalid:app.git"


class LandingFixture(Fixture):
    """A fixture adopter with a map of its UI tests, whose first commit is its remote's default branch."""

    settings = {**SETTINGS, "uiTestMap": MAP}

    def prepare(self):
        self.write_map()
        for path, text in UI_TESTS.items():
            self.write(path, text)
        self.write("ios/App.xctestplan", test_plan(
            ("AppKitTests", {"parallelizable": True}), ("AppTests", {"parallelizable": True}),
            ("AppUITests", {"parallelizable": True, "skippedTests": ["ShotTests", "ListTests/testSlow()"]})))
        self.write("ios/App/List/Row.swift", "struct Row {}\n")
        self.write("ios/App/Form.swift", "struct Form {}\n")

    def write_map(self, **changes):
        self.write(MAP, json.dumps({"target": "AppUITests", "folder": "ios/AppUITests", "smoke": ["LaunchTests"],
                                    "covers": COVERS, "none": ["ios/AppKit/*"], **changes}) + "\n")

    def setUp(self):
        super().setUp()
        self.git("remote", "add", "origin", URL)
        self.set_default_branch()

    def set_default_branch(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def only_testing(self):
        """What the last test run named with -only-testing."""
        event = [event for event in self.events("xcodebuild") if event[-1] == "test"][-1]
        return [arg.partition(":")[2] for arg in event if arg.startswith("-only-testing:")]

    def assert_selects(self, *classes):
        self.clear_events()
        self.check("--landing", check=0)
        self.assertEqual(self.only_testing(), OTHERS + [f"AppUITests/{name}" for name in classes])

    def push(self, commit, replaced="0" * 40, name="origin", url=URL):
        """Run the gate as Git does for a push of the commit to a remote by this name, or by its URL, over the branch's
        commit there."""
        return self.run_command(str(self.repo / "bin/pre-push-ios"), name, url,
                                input=f"refs/heads/topic {commit} refs/heads/topic {replaced}\n", check=False)


class LandingCheckTests(LandingFixture):
    def test_runs_everything_else_and_the_ui_tests_whose_files_changed(self):
        self.write("ios/App/List/Row.swift", "struct Row { let name = 1 }\n")
        self.commit("Name the row")
        result = self.check("--landing", check=0)
        self.assertEqual(self.only_testing(), [*OTHERS, "AppUITests/ListTests", "AppUITests/RowTests"])
        self.assertIn("runs these UI tests: ListTests, RowTests. A release needs a full bin/check-ios.", result.stdout)
        self.assertIn("iOS landing checks passed", result.stdout)
        (run,) = self.runs()
        report = json.loads((run / "run.json").read_text())
        self.assertEqual(report["uiTests"], ["ListTests", "RowTests"])
        self.assertEqual(list(report["phases"]), ["swift format", "package tests ios/AppKit", "release build",
                                                  "tests on iPhone"])

    def test_a_changed_test_file_selects_its_classes_and_an_unmapped_file_the_smoke_tests(self):
        for path, text, classes in (
                ("ios/AppUITests/FormTests.swift", UI_TESTS["ios/AppUITests/FormTests.swift"] + "// More\n",
                 ["FormTests"]),
                ("ios/AppKit/Sources/AppKit/Kit.swift", "struct Kit { let size = 1 }\n", ["FormTests"]),
                ("ios/AppUITests/ShotTests.swift", UI_TESTS["ios/AppUITests/ShotTests.swift"] + "// More\n",
                 ["FormTests"]),
                ("ios/AppUITests/Journeys.swift", UI_TESTS["ios/AppUITests/Journeys.swift"] + "// More\n",
                 ["FormTests", "LaunchTests"]),
                ("ios/README.md", "# App, documented\n", ["FormTests", "LaunchTests"])):
            with self.subTest(path):
                self.write(path, text)
                self.commit(f"Change {path}")
                self.assert_selects(*classes)

    def test_a_change_to_the_checks_settings_or_to_an_unmapped_app_file_selects_the_smoke_tests(self):
        self.write("ios/App/App.swift", "struct App { let name = 1 }\n")
        self.commit("Name the app")
        self.assert_selects("LaunchTests")
        self.set_default_branch()
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["packageTests"] = []
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.commit("Test no package")
        self.assert_selects("LaunchTests")

    def test_a_file_beside_the_ui_tests_that_is_not_text_selects_the_smoke_tests(self):
        (self.repo / "ios/AppUITests/Row.png").write_bytes(b"\x89PNG")
        self.assert_selects("LaunchTests")
        self.commit("Add a picture")
        self.assert_selects("LaunchTests")

    def test_a_removed_test_file_selects_nothing_of_its_own(self):
        (self.repo / "ios/AppUITests/FormTests.swift").unlink()
        self.write_map(covers={name: globs for name, globs in COVERS.items() if name != "FormTests"},
                       none=["ios/AppKit/*", MAP])
        self.commit("Drop the form tests")
        self.assert_selects()

    def test_counts_uncommitted_and_untracked_changes(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        self.write("ios/App/ListMenu.swift", "struct ListMenu {}\n")
        self.assert_selects("FormTests", "ListTests")
        self.assertEqual(self.records(), [])

    def test_its_pass_counts_for_landings_only(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        commit = self.commit("Name the form")
        self.assertIn("run bin/check-ios --landing --reuse", self.check("--landing", "--verify", check=1).stderr)
        self.assertIn("Run bin/check-ios --landing --reuse", self.push(commit).stderr)
        self.check("--landing", check=0)
        (record,) = self.records()
        self.assertEqual(record["uiTests"], ["FormTests"])
        self.assertIn("already passed", self.check("--landing", "--reuse", check=0).stdout)
        self.assertEqual(self.push(commit).returncode, 0)
        self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)
        self.clear_events()
        self.assertIn("iOS checks passed", self.check("--reuse", check=0).stdout)
        self.assertEqual(self.only_testing(), [])
        self.assertEqual(len(self.records()), 2)

    def test_its_pass_covers_new_format_rules_which_select_no_ui_test_once_its_format_step_passes(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        self.commit("Name the form")
        self.check("--landing", check=0)
        self.write(".swift-format", (self.repo / ".swift-format").read_text() + "\n")
        commit = self.commit("Sync the format rules")
        self.clear_events()
        self.check("--landing", "--reuse", check=0)
        self.assertNotIn("xcodebuild build", self.steps())
        self.assertEqual(self.push(commit).returncode, 0)
        self.assertIn("No bin/check-ios pass", self.check("--verify", check=1).stderr)
        self.assertEqual([record["uiTests"] for record in self.records()], [["FormTests"]] * 2)

    def test_its_pass_counts_for_a_push_that_names_the_remote_by_its_url(self):
        # A remote that sorts first, and one whose push URL differs from the one it fetches from.
        self.git("remote", "add", "fork", "git@example.invalid:fork.git")
        self.git("remote", "set-url", "--push", "origin", "https://example.invalid/app.git")
        base = self.git("rev-parse", "HEAD")
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        commit = self.commit("Name the form")
        self.check("--landing", check=0)
        for branch, replaced in (("a new branch", "0" * 40), ("an existing one", base)):
            with self.subTest(branch):
                # As Git does for a push by URL, which has no name.
                url = "https://example.invalid/app.git"
                accepted = self.push(commit, replaced, name=url, url=url)
                self.assertEqual(accepted.returncode, 0, accepted.stderr)
                self.assertIn("passed bin/check-ios", accepted.stderr)
        self.write("docs/notes.md", "Notes\n")
        # A new branch that changes no covered file needs no pass.
        self.set_default_branch()
        self.assertEqual(self.push(self.commit("Add notes"), name=url, url=url).stderr, "")

    def test_a_push_its_pass_cannot_cover_says_what_would_work(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        commit = self.commit("Name the form")
        self.check("--landing", check=0)
        # No configured remote has this URL, which may hold a password.
        url = "https://ann:secret@example.invalid/app.git"
        refused = self.push(commit, name=url, url=url)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Push by a configured remote's name instead, such as git push origin.", refused.stderr)
        self.assertNotIn("run bin/check-ios", refused.stderr)
        self.assertNotIn("secret", refused.stderr)
        # A landing check chooses its UI tests by origin's default branch, so another remote may need them all.
        self.git("remote", "add", "fork", "git@example.invalid:fork.git")
        refused = self.push(commit, name="fork", url="git@example.invalid:fork.git")
        self.assertIn("Run bin/check-ios --reuse in this checkout", refused.stderr)
        self.check(check=0)
        for name in ("fork", url):
            self.assertEqual(self.push(commit, name=name, url=url).returncode, 0)

    def test_a_full_pass_counts_for_a_landing(self):
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        commit = self.commit("Name the form")
        self.check(check=0)
        self.assertIn("already passed", self.check("--landing", "--reuse", check=0).stdout)
        self.assertEqual(self.push(commit).returncode, 0)

    def test_a_pass_that_ran_fewer_ui_tests_than_the_push_needs_does_not_count(self):
        base = self.git("rev-parse", "HEAD")
        self.write("ios/App/Form.swift", "struct Form { let name = 1 }\n")
        self.commit("Name the form")
        # As when the default branch already holds the first commit, and then loses it to a force push.
        self.set_default_branch()
        self.write("ios/App/List/Row.swift", "struct Row { let name = 1 }\n")
        commit = self.commit("Name the row")
        self.check("--landing", check=0)
        self.assertEqual(self.push(commit).returncode, 0)
        self.git("update-ref", "refs/remotes/origin/main", base)
        self.assertEqual(self.push(commit).returncode, 1)
        self.assertIn("No bin/check-ios --landing pass", self.check("--landing", "--verify", check=1).stderr)

    def test_a_map_that_falls_behind_the_tests_fails_the_landing_and_its_push_but_not_a_full_check(self):
        self.write("ios/AppUITests/NewTests.swift", "final class NewTests: XCTestCase {}\n")
        self.write_map(covers={**COVERS, "OldTests": []}, smoke=["ShotTests"])
        commit = self.commit("Add tests")
        failed = self.check("--landing", check=1)
        for problem in ("covers leaves out NewTests", "it names OldTests", "it names ShotTests"):
            self.assertIn(problem, failed.stderr)
        self.assertNotIn("xcodebuild build", self.steps())
        self.assertIn("covers leaves out NewTests", self.push(commit).stderr)
        self.check(check=0)

    def test_refuses_a_map_it_cannot_read(self):
        for text, problem in (("{", "isn't JSON"), ("{}", "must hold exactly"),
                              (json.dumps({"target": "AppUITests", "folder": "ios/AppUITests", "smoke": [],
                                           "covers": {}, "none": []}), "at least one smoke class")):
            with self.subTest(problem):
                self.write(MAP, text)
                self.assertIn(problem, self.check("--landing", check=1).stderr)
        self.write_map(target="OtherUITests")
        self.assertIn("runs no target named OtherUITests", self.check("--landing", check=1).stderr)
        (self.repo / MAP).unlink()
        self.assertIn("can't be read", self.check("--landing", check=1).stderr)

    def test_runs_every_test_without_a_default_branch_to_compare_with(self):
        self.git("symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.assertIn("runs every UI test", self.check("--landing", check=0).stdout)
        self.assertEqual(self.only_testing(), [])
        (record,) = self.records()
        self.assertIsNone(record["uiTests"])
        self.check("--verify", check=0)


class LandingRerunTests(LandingFixture, Reruns):
    """A landing check runs again what failed only from outside its tests, as a full check does, and no more."""

    def setUp(self):
        super().setUp()
        self.write("ios/App/List/Row.swift", "struct Row { let name = 1 }\n")
        self.commit("Name the row")

    def test_runs_only_the_selected_classes_of_an_unlaunched_ui_test_bundle_again(self):
        unlaunched = {"failures": [UNLAUNCHED]}
        self.check_with(0, "--landing", Tests=unlaunched, Rerun=unlaunched)
        self.assertEqual([names for _, _, names in self.ran_tests()[1:]],
                         [["AppUITests/ListTests", "AppUITests/RowTests"]] * 2)

    def test_runs_a_class_s_only_test_again_when_something_stopped_it(self):
        self.check_with(0, "--landing", Tests={
            "failures": [STOPPED], "unrun": ["test://com.apple.xcode/App/AppUITests/ListTests"]})
        self.assertEqual([names for _, _, names in self.ran_tests()[1:]], [[STOPPED_NAME]])


class PlanOfUITestsAloneTests(LandingFixture):
    def prepare(self):
        super().prepare()
        self.write("ios/App.xctestplan", test_plan(("AppUITests", {"skippedTests": ["ShotTests"]})))

    def test_makes_no_simulator_when_the_change_selects_no_ui_test(self):
        self.write("ios/AppKit/Sources/AppKit/Kit.swift", "struct Kit { let size = 1 }\n")
        self.commit("Size the kit")
        self.check("--landing", check=0)
        self.assertNotIn("simctl clone", self.steps())


class LandingWithoutAMapTests(Fixture):
    def test_is_a_full_check_whose_pass_counts_for_a_release(self):
        self.check("--landing", check=0)
        self.check("--verify", check=0)
        (record,) = self.records()
        self.assertIsNone(record["uiTests"])


if __name__ == "__main__":
    unittest.main()
