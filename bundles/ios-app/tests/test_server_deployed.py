"""Run the ios-app bundle's release commands in fixture adopters whose app has a server, which must be deployed first.

One adopter deploys its server with the vps-service bundle, whose bin/deployment-decision asks a fake gh what production
runs, and the other has a bin/undeployed-change of its own. The app of the other modules' release tests has no server.
"""

import json
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_fixture import Fixture, VERSION_FILE  # noqa: E402

REFUSAL = ("error: Production must have every server change in a release first, since an app ahead of its server can "
           "lose what it sends, but ")
APP_STORE = ("bin/appstore", "--notes", "Faster search.")
DISTRIBUTE = ("bin/testflight", "--distribute-only")
# Prints why production lacks a server change that origin/main has, or nothing, and fails without the file that says
# what production runs.
UNDEPLOYED_CHANGE = """#!/bin/sh
deployed=$(cat "$FAKE_DEPLOYED") || exit 1
git diff --quiet "$deployed" origin/main -- server || echo "production runs $deployed, without main's server/"
"""


class Server(Fixture):
    def change_server(self, text):
        return self.commit(f"✨ feat(server): {text}", {"server/App.swift": f"// {text}\n"})

    def upload_without_distributing(self):
        """Release 1.0.1 (10) as far as its tag, and return the tag's commit."""
        self.write_state("gh.json", {**self.gh_state(), "fail_create": 1})
        result = self.run_command("bin/testflight", code=1)
        self.assertIn("Could not create the v1.0.1b10 GitHub release", result.stderr)
        self.assertNotIn("build-10", self.asc.groups[self.group]["builds"])
        return self.git("rev-parse", "v1.0.1b10^{commit}")

    def assert_refused(self, *command, why):
        """Require the command to stop over its server before it commits, runs the gate, builds, or changes anything at
        Apple."""
        def state():
            return (self.git("rev-parse", "HEAD"), self.origin_git("for-each-ref"), self.writes(), self.events("gate"),
                    self.events("xcodebuild"), self.events("llm"))

        before = state()
        result = self.run_command(*command, code=1)
        self.assertIn(REFUSAL + why, result.stderr)
        self.assertEqual(state(), before)


class DeployedByVpsService(Server):
    bundles = {"vps-service": {"service": "app", "repository": "example/app"}}

    def setUp(self):
        super().setUp()
        home = self.base / "home"
        home.mkdir()
        self.env["HOME"] = str(home)
        self.deploy("HEAD")

    def deploy(self, revision):
        """Have GitHub report this revision as the last successful production deployment."""
        self.write_state("gh.json", {**self.gh_state(), "deployed": self.git("rev-parse", revision + "^{commit}")})

    def test_a_release_waits_for_the_deployment_of_a_server_change(self):
        # Without a deploy skip in versionTrailers, each version commit needs a deployment too.
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["versionTrailers"] = {}
        self.commit("Deploy version changes", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})
        change = self.change_server("Add search")
        self.assert_refused("bin/testflight", why=change + " is neither a reviewed skip")
        self.deploy(change)
        # The version change that a failed gate leaves unpushed can't be deployed, so it doesn't hold up the next run.
        self.run_command("bin/testflight", code=1, env={"FAKE_GATE_STATUS": "1"})
        self.assertEqual((self.origin_git("rev-parse", "main"), self.git("rev-parse", "HEAD^")), (change, change))
        self.run_command("bin/testflight")
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.0.1b10")
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])

    def test_a_commit_to_paths_that_never_deploy_holds_up_nothing(self):
        change = self.commit("✨ feat(ios): Search faster", {"ios/App/Search.swift": "// Search\n"})
        self.assert_refused("bin/testflight", why=change + " is neither a reviewed skip")
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["vps-service"]["deploySkipPaths"] = ["ios/"]
        # A version commit is one too, so it needs no trailers.
        manifest["bundles"]["ios-app"]["versionTrailers"] = {}
        self.deploy(self.commit("List them", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"}))
        for release in ("v1.0.1b10", "v1.0.1b11"):
            self.commit(f"✨ feat(ios): Search faster for {release}", {"ios/App/Search.swift": f"// {release}\n"})
            self.run_command("bin/testflight")
            self.assertEqual(self.git("tag", "--points-at", "HEAD"), release)

    def test_the_released_commits_own_list_decides_what_never_deploys(self):
        uploaded = self.upload_without_distributing()
        self.deploy("v1.0b9")
        search = self.git("rev-parse", uploaded + "~2")
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["vps-service"]["deploySkipPaths"] = ["ios/"]
        listed = self.commit("List them", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})
        # The older upload's server could read what a later commit lists.
        self.assert_refused(*DISTRIBUTE, why=search + " is neither a reviewed skip nor only Markdown outside the kit")
        # A checkout behind main doesn't have main's list, which a refresh from there releases by.
        self.commit("✨ feat(ios): Search faster", {"ios/App/Search.swift": "// Faster\n"})
        self.deploy(listed)
        self.asc.age("build-10", 80)
        self.asc.builds["build-10"]["installs"] = 1
        self.git("checkout", "--quiet", uploaded)
        self.assertIn("==> Dry run: this would release origin/main now.\n",
                      self.run_command("bin/refresh-testflight", "--dry-run").stdout)

    def test_a_deployment_that_cannot_be_read_stops_a_release(self):
        self.write_state("gh.json", {"api_fails": True})
        self.assert_refused("bin/testflight", why="the last production deployment could not be checked (")
        self.write_state("gh.json", {})
        self.assert_refused("bin/testflight", why="no successful production deployment was found.\n")

    def test_an_upload_is_distributed_once_production_has_its_own_commit(self):
        uploaded = self.upload_without_distributing()
        # Production lacks the search, which only commits that skip deployment follow.
        self.deploy("v1.0b9")
        search = self.git("rev-parse", uploaded + "~2")
        self.assert_refused(*DISTRIBUTE, why=search + " is neither a reviewed skip")
        # Repeating the release from the uploaded commit would distribute it too.
        self.assert_refused("bin/testflight", why=search + " is neither a reviewed skip")
        # Production has moved past the upload, and main past production, with a change that the upload doesn't have.
        self.deploy(self.change_server("Add sorting"))
        self.change_server("Add filters")
        self.run_command(*DISTRIBUTE)
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])

    def test_a_refresh_waits_for_the_deployment_before_its_version_change(self):
        self.run_command("bin/testflight", "--notes", "Search.")
        self.asc.age("build-10", 80)
        self.asc.builds["build-10"]["installs"] = 1
        self.deploy("v1.0b9")
        search = self.git("rev-parse", "HEAD~2")
        self.assert_refused("bin/refresh-testflight", why=search + " is neither a reviewed skip")
        self.assertIn(f"==> Dry run: this would refuse to release origin/main now, since {search} is neither a "
                      "reviewed skip", self.run_command("bin/refresh-testflight", "--dry-run").stdout)
        self.deploy(search)
        self.assertIn("==> Dry run: this would release origin/main now.\n",
                      self.run_command("bin/refresh-testflight", "--dry-run").stdout)
        self.run_command("bin/refresh-testflight")
        self.assertEqual(self.origin_git("tag", "--points-at", "main"), "v1.0.2b11")

    def test_an_app_store_release_waits_for_the_deployment(self):
        tested = self.commit("🔧 chore(ios): Set the app version to 1.0.1",
                             {VERSION_FILE: "MARKETING_VERSION = 1.0.1\n"})
        self.git("tag", "--annotate", "--message", "Search.", "v1.0.1b10")
        self.asc.add_build("1.0.1", 10, external="IN_BETA_TESTING", groups=[self.group])
        self.git("tag", "--annotate", "--message", "Faster search.", "v1.1b11")
        self.asc.add_build("1.1", 11)
        change = self.change_server("Add search")
        receipt = self.repo / ".git/ios-app-appstore-release.json"
        self.assert_refused(*APP_STORE, why=change + " is neither a reviewed skip")
        # A build already uploaded needs only the server changes of its own commit.
        submit = (*APP_STORE, "--release", "1.1", "--build", "11")
        self.assert_refused(*submit, why=tested + " is neither a reviewed skip")
        self.assertFalse(receipt.exists())
        self.deploy(tested)
        self.asc.fail("POST", "/v1/reviewSubmissionItems", 409, "Please check associated errors to see why.")
        self.assertIn("Please check associated errors", self.run_command(*submit, code=1).stderr)
        # Resuming the release checks again.
        self.assertEqual(json.loads(receipt.read_text())["status"], "uploaded")
        self.deploy("v1.0b9")
        self.assert_refused(*APP_STORE, why=tested + " is neither a reviewed skip")
        self.deploy(tested)
        self.assertIn("==> App Store 1.1 (11) is WAITING_FOR_REVIEW", self.run_command(*APP_STORE).stdout)


class DeployedAnotherWay(Server):
    def setUp(self):
        super().setUp()
        self.deployed = self.base / "deployed"
        self.env["FAKE_DEPLOYED"] = str(self.deployed)
        self.commit("🔧 build(server): Name the changes that production lacks", {"bin/undeployed-change":
                                                                              UNDEPLOYED_CHANGE})

    def deploy(self, revision):
        self.deployed.write_text(self.git("rev-parse", revision))

    def test_the_repositorys_own_check_decides_whether_a_release_goes_on(self):
        self.deploy("HEAD")
        self.assert_refused("bin/testflight", why="bin/undeployed-change can't say what production lacks: ")
        (self.repo / "bin/undeployed-change").chmod(0o755)
        self.git("commit", "--quiet", "--all", "--message", "Let the check run")
        self.git("push", "--quiet", "origin", "main")
        self.change_server("Add search")
        lacks = f"production runs {self.deployed.read_text()}, without main's server/.\n"
        self.assert_refused("bin/testflight", why=lacks)
        self.deploy("HEAD")
        uploaded = self.upload_without_distributing()
        self.deployed.unlink()
        self.assert_refused(*DISTRIBUTE, why="bin/undeployed-change can't say what production lacks: cat: ")
        self.deploy(uploaded)
        self.run_command(*DISTRIBUTE)
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])


if __name__ == "__main__":
    unittest.main()
