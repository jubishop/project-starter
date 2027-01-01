"""Run the ios-app bundle's bin/testflight, bin/shipit, and bin/version in a fixture adopter.

Each test releases from a copy of release_fixture's adopter against a fake App Store Connect, xcodebuild, dwarfdump,
sentry, gh, and llm, pushing to a bare origin, and the module requires that its tests reach every TestFlight and
tester route of the fake.
"""

from datetime import datetime, timedelta, timezone
import fcntl
import json
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asc_fake  # noqa: E402
from ios_fixture import stop_once  # noqa: E402
from release_fixture import Fixture, HANG_GUARD, VERSION_FILE  # noqa: E402

HITS = set()


def tearDownModule():
    missing = sorted(f"{method} {pattern.pattern}" for family, method, pattern, _ in asc_fake.ROUTES
                     if family in ("testflight", "testers") and (method, pattern.pattern) not in HITS)
    if missing:
        raise AssertionError("No test reached these App Store Connect routes: " + ", ".join(missing))


class Release(Fixture):
    def tearDown(self):
        HITS.update(self.asc.hits)

    def test_release_moves_an_app_store_version_to_testflight_and_submits_it_for_review(self):
        telemetry = "Packages/AppTelemetry/Sources/AppTelemetry/Telemetry.swift"
        self.commit("🐛 fix(telemetry): Report hangs\n\nHangs reach Sentry again.",
                    {telemetry: (self.repo / telemetry).read_text() + "// Changed\n"})
        self.commit("📝 docs(telemetry): Describe hangs",
                    {"Packages/AppTelemetry/README.md": "# AppTelemetry, documented\n"})
        own_sentry = self.base / "own-sentry"
        own_sentry.write_text('#!/bin/sh\necho "$1 $2" >> "$0.calls"\nexec sentry "$@"\n')
        own_sentry.chmod(0o755)
        result = self.run_command("bin/testflight", env={"SENTRY_BIN": str(own_sentry)})
        head = self.git("rev-parse", "HEAD")
        # The App Store version moved to its first TestFlight version in a commit of the version file alone, pushed
        # straight to main with the adopter's trailers.
        self.assertEqual(self.origin_git("rev-parse", "main"), head)
        self.assertEqual(self.version(), "1.0.1")
        self.assertEqual(self.git("diff", "--name-only", "HEAD^", "HEAD"), VERSION_FILE)
        message = self.git("log", "-1", "--format=%B")
        self.assertTrue(message.startswith("🔧 chore(ios): Set the app version to 1.0.1\n\nbin/testflight moved App "
                                           "Store version 1.0 to its first TestFlight version, 1.0.1."), message)
        self.assertEqual(self.git("log", "-1", "--format=%(trailers:key=App-Deploy,valueonly)").strip(), "skip")
        # The gate passed once on the version commit, before its push and the archive.
        self.assertEqual([(event["args"], event["head"]) for event in self.events("gate")], [(["--fast"], head)])
        # llm drafted the notes from the app changes since the testers' build, the bundle's AppTelemetry sources
        # included, though checkedPaths leaves out Packages/, leaving out the version change and the documentation,
        # and the release dropped the emoji App Store Connect rejects.
        [llm] = self.events("llm")
        self.assertIn("People can search their saved items.", llm["input"])
        self.assertIn("Hangs reach Sentry again.", llm["input"])
        self.assertNotIn("Set the app version", llm["input"])
        self.assertNotIn("Describe search", llm["input"])
        self.assertNotIn("Describe hangs", llm["input"])
        self.assertIn("Fixture App, an iPhone app", llm["prompt"])
        notes = "Try the new search screen."
        # The archive and upload: build 10, after the tags' 9, with the API key's signing, in the release's folder.
        [archive] = self.archives()
        folder = self.repo / ".build/xcode/releases/v1.0.1b10"
        self.assertIn("CURRENT_PROJECT_VERSION=10", archive["args"])
        self.assertEqual(archive["args"][archive["args"].index("-authenticationKeyID") + 1], "KEY123")
        self.assertEqual(archive["args"][archive["args"].index("-derivedDataPath") + 1], str(folder / "DerivedData"))
        self.assertNotIn("-xcconfig", archive["args"])
        [upload] = self.uploads()
        self.assertEqual(upload["options"]["teamID"], "TEAM1234")
        self.assertEqual((upload["options"]["method"], upload["options"]["destination"]),
                         ("app-store-connect", "upload"))
        self.assertEqual(upload["path"], "/usr/bin")
        self.assertTrue((folder / "archive.log").is_file())
        self.assertFalse((folder / "DerivedData").exists())
        # Sentry got the debug files before the upload. No earlier tag's Sentry release lists commits, as when the
        # app's earlier releases predate its Sentry setup, so the release lists the commits since the previous tag.
        [debug_files] = self.calls("sentry", "debug-files", "upload")
        self.assertEqual(debug_files["env"], {"SENTRY_ORG": "example-org", "SENTRY_PROJECT": "app-ios",
                                              "SENTRY_NO_CACHE": "1"})
        self.assertEqual([event.get("release") for event in self.calls("sentry", "api")],
                         [None, None, "com.example.App@1.0+9", "com.example.App@0.9.1+8"])
        create, commits = self.calls("sentry", "release")
        self.assertEqual(create["args"], ["release", "create", "example-org/com.example.App@1.0.1+10", "--project",
                                          "app-ios"])
        self.assertEqual(commits["args"], ["release", "set-commits", "example-org/com.example.App@1.0.1+10",
                                           "--from", "v1.0b9"])
        self.assertEqual(commits["head"], head)
        # Every one of those calls ran the CLI that SENTRY_BIN names, whose login the release checked first.
        self.assertEqual(Path(f"{own_sentry}.calls").read_text().splitlines(),
                         [" ".join(event["args"][:2]) for event in self.events("sentry")])
        # The tag holds the notes, origin has it, and its GitHub release does too.
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.0.1b10")
        self.assertEqual(self.git("tag", "--list", "--format=%(contents)", "v1.0.1b10").strip(), notes)
        self.assertIn("v1.0.1b10", self.origin_git("tag"))
        self.assertEqual(self.gh_state()["releases"], {"v1.0.1b10": notes})
        # The app has no server, so nothing asked GitHub what production runs.
        self.assertEqual(self.calls("gh", "api"), [])
        # The build went to the external group with What to Test and was submitted for Beta App Review.
        build = self.asc.builds["build-10"]
        self.assertEqual(build["localizations"], {"en-US": notes})
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])
        self.assertEqual(build["external"], "WAITING_FOR_BETA_REVIEW")
        self.assertIn('Fixture App 1.0.1 (10) is in "Everyone"; external testing: WAITING_FOR_BETA_REVIEW.',
                      result.stdout)
        self.assertEqual(self.git("status", "--porcelain"), "")


    def test_a_failed_publication_resumes_without_another_upload(self):
        self.write_state("gh.json", {"fail_create": 1})
        result = self.run_command("bin/testflight", code=1)
        self.assertIn("Could not create the v1.0.1b10 GitHub release", result.stderr)
        self.assertIn("v1.0.1b10 is uploaded and tagged. Run bin/testflight --distribute-only to retry.", result.stderr)
        self.assertIn("v1.0.1b10", self.origin_git("tag"))
        self.assertEqual(self.asc.builds["build-10"]["localizations"], {})
        result = self.run_command("bin/testflight")
        self.assertIn("This commit is already uploaded as v1.0.1b10; resuming its distribution", result.stdout)
        self.assertEqual((len(self.archives()), len(self.uploads()), len(self.events("llm"))), (1, 1, 1))
        self.assertEqual(len(self.calls("sentry", "release", "set-commits")), 2)
        self.assertEqual(self.gh_state()["releases"], {"v1.0.1b10": "Try the new search screen."})
        self.assertEqual(self.asc.builds["build-10"]["external"], "WAITING_FOR_BETA_REVIEW")

    def test_distribute_only_waits_for_processing_and_retries_what_failed(self):
        # A local tag that no upload made can't be distributed.
        self.git("tag", "--annotate", "--message", "Never uploaded.", "v1.0.1b10")
        result = self.run_command("bin/testflight", "--distribute-only", code=1)
        self.assertIn("No upload of v1.0.1b10 is confirmed", result.stderr)
        self.assertEqual(self.writes(), [])
        self.git("tag", "--delete", "v1.0.1b10")
        # Apple keeps processing past the wait, which says how to keep waiting.
        result = self.run_command("bin/testflight", code=1, env={"FAKE_UPLOAD_POLLS": "1000",
                                                                 "IOS_APP_PROCESSING_TIMEOUT_SECONDS": "1",
                                                                 "IOS_APP_RELEASE_POLL_SECONDS": "0.25"})
        self.assertIn("1.0.1 (10) did not finish processing in 1 seconds. The upload is kept", result.stderr)
        self.assertIn("v1.0.1b10 is uploaded and tagged. Run bin/testflight --distribute-only to retry.", result.stderr)
        build = self.asc.builds["build-10"]
        build.update(polls=0, usesNonExemptEncryption=None)
        result = self.run_command("bin/testflight", "--distribute-only", code=1)
        self.assertIn("1.0.1 (10) is missing export compliance. Answer it in TestFlight", result.stderr)
        # Unlike bin/appstore, it files what Apple holds up too.
        self.assertIn("1.0.1 (10) is missing export compliance.", self.filed()[-1][1])
        # Once processed, App Store Connect briefly can't find the build for its group, and the retry replaces the
        # notes an earlier run set.
        build.update(usesNonExemptEncryption=False, group404s=1, localizations={"en-US": "Earlier notes"})
        result = self.run_command("bin/testflight", "--distribute-only", "--notes", "Search, now faster.")
        self.assertIn("==> Distributing v1.0.1b10", result.stdout)
        self.assertIn('App Store Connect cannot find the build for "Everyone" yet', result.stdout)
        self.assertEqual(build["localizations"], {"en-US": "Search, now faster."})
        self.assertEqual(build["external"], "WAITING_FOR_BETA_REVIEW")
        self.assertEqual(len(self.archives()), 1)

    def fail_a_listing(self, failure):
        """Release build 10 after v0.9.1b8 and v1.0b9, whose Sentry releases both list their commits, so a listing
        must start from the newest, with the Sentry failure that failure names stopping build 10's listing, then
        move main past build 10; return the failed run."""
        self.asc.groups[self.group]["isInternalGroup"] = True
        self.write_state("sentry.json", {failure: 1, "releases": {
            "com.example.App@0.9.1+8": self.git("rev-list", "v0.9.1b8").split(),
            "com.example.App@1.0+9": self.git("rev-list", "v0.9.1b8..v1.0b9").split()}})
        result = self.run_command("bin/testflight", "--notes", "Search.", code=1)
        self.assertIn("v1.0.1b10 is uploaded and tagged.", result.stderr)
        self.commit("🐛 fix(ios): Keep the search text", {"ios/App/App.swift": "struct App { let text = 1 }\n"})
        return result

    def assert_next_release_lists_the_skipped_commits(self):
        """Release build 11, and require its Sentry release to list build 10's commits with its own, so that every
        commit since the oldest tag is on some release."""
        result = self.run_command("bin/testflight", "--notes", "Keeps your search.")
        self.assertEqual(self.calls("sentry", "release", "set-commits")[-1]["args"],
                         ["release", "set-commits", "example-org/com.example.App@1.0.1+11", "--from", "v1.0b9"])
        listed = {commit for commits in self.sentry_releases().values() for commit in commits}
        self.assertEqual(set(self.git("rev-list", "v0.9.1b8..HEAD").split()) - listed, set())
        self.assertIn("==> Sentry release com.example.App@1.0.1+10 lists no commits", result.stdout)

    def test_the_next_release_lists_the_commits_of_a_build_distributed_without_them(self):
        # Sentry created build 10's release before set-commits failed, so the release exists without commits.
        failed = self.fail_a_listing("fail_commits")
        self.assertEqual(self.sentry_releases()["com.example.App@1.0.1+10"], [])
        # The previous tag's release lists commits, so build 10's listing started from it after one lookup.
        self.assertEqual([event["release"] for event in self.calls("sentry", "api") if "release" in event],
                         ["com.example.App@1.0+9"])
        self.assertEqual(self.calls("sentry", "release", "set-commits")[-1]["args"][-2:], ["--from", "v1.0b9"])
        calls = len(self.events("sentry"))
        result = self.run_command("bin/testflight", "--distribute-only")
        self.assertIn("==> Distributing v1.0.1b10", result.stdout)
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])
        # The retry leaves Sentry alone, so it works while Sentry is what failed.
        self.assertEqual(len(self.events("sentry")), calls)
        self.assert_next_release_lists_the_skipped_commits()
        self.assertIn("v1.0.1b10 is uploaded and tagged. Run bin/testflight again from its commit to retry, or, once "
                      "main has moved past it, bin/testflight --distribute-only to distribute it; the next release "
                      "then lists its commits on Sentry.", failed.stderr)

    def test_a_fresh_build_lists_the_commits_of_one_left_without_them(self):
        # Reading v1.0b9's Sentry release failed, so build 10's release was never created.
        result = self.fail_a_listing("release_api_fail")
        self.assertIn("error: sentry api organizations/example-org/releases/com.example.App%401.0%2B9/ failed\n"
                      "v1.0.1b10 is uploaded and tagged.", result.stderr)
        self.assertNotIn("com.example.App@1.0.1+10", self.sentry_releases())
        self.assert_next_release_lists_the_skipped_commits()

    def prepare_testflight_build(self, state):
        """Commit 1.0.1, tag it as build 10 in state for the group, and commit an app change after it."""
        self.commit("🔧 chore(ios): Set the app version to 1.0.1", {VERSION_FILE: "MARKETING_VERSION = 1.0.1\n"})
        self.git("tag", "--annotate", "--message", "Search.", "v1.0.1b10")
        self.git("push", "--quiet", "origin", "v1.0.1b10")
        self.commit("🐛 fix(ios): Keep the search text", {"ios/App/App.swift": "struct App { let text = 1 }\n"})
        self.asc.add_build("1.0.1", 10, external=state, groups=[self.group], submitted="2026-12-15T08:00:00Z")

    def test_apple_reviewing_an_older_build_moves_the_release_to_the_next_patch_version(self):
        self.prepare_testflight_build("IN_BETA_REVIEW")
        result = self.run_command("bin/testflight", "--notes", "Keeps your search.")
        self.assertIn("Apple is reviewing 1.0.1 (10), so this release keeps that review and moves to the next patch "
                      "version", result.stdout)
        self.assertEqual(self.version(), "1.0.2")
        self.assertIn("Apple was reviewing an older build of 1.0.1, so bin/testflight moved to 1.0.2.",
                      self.git("log", "-1", "--format=%B"))
        self.assertEqual(self.origin_git("rev-parse", "main"), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.0.2b11")
        self.assertEqual(self.asc.builds["build-10"]["external"], "IN_BETA_REVIEW")
        self.assertFalse(self.asc.builds["build-10"]["expired"])
        self.assertEqual(self.asc.builds["build-11"]["external"], "WAITING_FOR_BETA_REVIEW")
        self.assertEqual(self.events("llm"), [])

    def test_an_older_build_waiting_for_review_is_expired_and_replaced(self):
        self.prepare_testflight_build("WAITING_FOR_BETA_REVIEW")
        result = self.run_command("bin/testflight", "--notes", "Keeps your search.")
        self.assertIn("Expiring 1.0.1 (10), which is waiting for Beta App Review, so that 1.0.1 (11) replaces its "
                      "submission", result.stdout)
        self.assertEqual(self.version(), "1.0.1")
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.0.1b11")
        self.assertTrue(self.asc.builds["build-10"]["expired"])
        self.assertEqual(self.asc.builds["build-11"]["external"], "WAITING_FOR_BETA_REVIEW")
        self.assertEqual(self.writes().count("PATCH /v1/builds/build-10"), 1)

    def test_an_internal_group_gets_the_build_without_beta_app_review(self):
        self.asc.groups[self.group]["isInternalGroup"] = True
        result = self.run_command("bin/testflight", "--notes", "  Internal   notes 🚀 ")
        build = self.asc.builds["build-10"]
        self.assertEqual(build["localizations"], {"en-US": "Internal notes"})
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])
        self.assertEqual(build["internal"], "IN_BETA_TESTING")
        self.assertNotIn("POST /v1/betaAppReviewSubmissions", self.writes())
        self.assertEqual(self.events("llm"), [])
        self.assertIn('is in "Everyone"; internal testing: IN_BETA_TESTING.', result.stdout)

    def test_release_stops_before_the_upload_without_dwarf_files_in_sentry(self):
        self.write_state("sentry.json", {"skip": True})
        result = self.run_command("bin/testflight", code=1)
        self.assertRegex(result.stderr, r"Sentry lists no DWARF debug file for App's UUID [0-9a-f-]{36}, so "
                                        r"v1\.0\.1b10 was not uploaded")
        self.assertEqual((len(self.archives()), self.uploads()), (1, []))
        self.assertEqual(self.git("tag", "--list", "v1.0.1*"), "")

    @unittest.skipUnless(sys.platform == "darwin", "only a Mac can set when a folder was created")
    def test_an_export_clears_the_folders_it_worked_in_and_leaves_another_release_s(self):
        folder, stay = self.repo / ".build/xcode/releases/v1.0.1b10", set()
        # When the other export began at the same moment, nothing tells the folders of a failed one from its.
        for failed, seconds, told_apart in ((True, 60, True), (True, 0.2, False), (False, -60, True)):
            with self.subTest(failed=failed, seconds=seconds):
                result = self.run_command("bin/testflight", code=int(failed), env={
                    "FAKE_OTHER_EXPORT": str(seconds), "FAKE_EXPORT_STATUS": "70" if failed else "0"})
                export = self.uploads()[-1]
                stay.update(export["others"], [] if told_apart else export["ours"])
                self.assertEqual({path.name for path in self.temporary.iterdir()}, stay)
                # A failed export's folders stay with the release, and its logs do either way, where upload.log says.
                self.assertEqual({path.name for path in folder.glob("XcodeDistPipeline.*")},
                                 set(export["ours"]) if failed and told_apart else set())
                [logs] = folder.glob("*.xcdistributionlogs")
                self.assertIn(f'"{logs}"', (folder / "upload.log").read_text())
                if failed:
                    self.assertIn("Uploading failed with status 70. See ", result.stderr)

    def test_changes_in_the_checkout_during_the_archive_leave_the_release_alone(self):
        self.commit("Set the version", {VERSION_FILE: "MARKETING_VERSION = 1.0.1\n"})
        began = self.git("rev-parse", "HEAD")
        meanwhile = f"""cd {shlex.quote(str(self.repo))}
            echo '# Notes' > NOTES.md; git add NOTES.md; git commit --quiet --message 'Add notes'
            echo unfinished > ios/App/App.swift; echo new > ios/New.swift"""
        result = self.run_command("bin/testflight", env={"FAKE_MEANWHILE": meanwhile})
        self.assertEqual(self.git("log", "-1", "--format=%s"), "Add notes")
        self.assertEqual((len(self.archives()), len(self.uploads())), (1, 1))
        self.assertEqual(self.origin_git("rev-parse", "v1.0.1b10^{commit}"), began)
        # Sentry reads the commits to list up to the HEAD of where it runs.
        self.assertEqual([event["head"] for event in self.calls("sentry", "release")], [began, began])
        self.assertIn('1.0.1 (10) is in "Everyone"', result.stdout)
        # The other session's work is as it left it, the release's logs stayed, and its worktree didn't.
        self.assertEqual(self.git("status", "--porcelain"), "M ios/App/App.swift\n?? ios/New.swift")
        self.assertTrue((self.repo / ".build/xcode/releases/v1.0.1b10/archive.log").is_file())
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)

    def test_a_checkout_that_moved_on_is_left_without_the_version_change(self):
        meanwhile = f"cd {shlex.quote(str(self.repo))}; git switch --quiet --create other"
        result = self.run_command("bin/testflight", env={"FAKE_MEANWHILE": meanwhile})
        self.assertIn(f"This checkout changed during the release, so it lacks the version change, "
                      f"{self.origin_git('rev-parse', 'main')[:12]}.", result.stdout)
        self.assertEqual((self.version(), self.version("origin/main")), ("1.0", "1.0.1"))

    def test_a_build_that_changes_its_own_files_stops_the_upload(self):
        result = self.run_command("bin/testflight", code=1, env={"FAKE_TOUCH": "ios/New.swift"})
        self.assertIn("The build of v1.0.1b10 changed the files it was made from, so nothing was uploaded: these files "
                      "changed:\n?? ios/New.swift", result.stderr)
        self.assertEqual(self.uploads(), [])

    def test_release_preconditions_stop_it_before_anything_changes(self):
        main = self.origin_git("rev-parse", "main")
        result = self.run_command("bin/testflight", code=1, env={"ASC_KEY_ID": ""})
        self.assertIn("Set ASC_KEY_ID to the App Store Connect API key's .p8 file, key ID, and issuer ID",
                      result.stderr)
        (self.repo / "ios/Draft.swift").write_text("struct Draft {}\n")
        result = self.run_command("bin/testflight", code=1)
        self.assertIn("Commit or remove these changes first:\n?? ios/Draft.swift", result.stderr)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "Draft")
        result = self.run_command("bin/testflight", code=1)
        self.assertRegex(result.stderr, r"HEAD [0-9a-f]{12} is not origin/main [0-9a-f]{12}\. Check out main")
        self.git("reset", "--quiet", "--hard", "origin/main")
        # Only the sentry CLI's own word that no one is signed in asks for a login.
        for status, message, login in ((10, "Error: Not authenticated. Run 'sentry auth login' first.", True),
                                       (1, "Error: Can't open the local database.", False)):
            self.write_state("sentry.json", {"auth_failure": [status, message]})
            failure = self.run_command("bin/testflight", code=1).stderr
            self.assertIn(message, failure)
            self.assertEqual("Sentry authentication is required" in failure, login, failure)
        self.write_state("sentry.json", {})
        lock = self.repo / ".git/ios-app-release.lock"
        with lock.open("a+") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            stream.write("pid 1: bin/appstore elsewhere\n")
            stream.flush()
            result = self.run_command("bin/testflight", code=1)
        self.assertIn(f"Another release command holds {lock}: pid 1: bin/appstore elsewhere.", result.stderr)
        self.write_state("gh.json", {"signed_out": True})
        self.assertIn("gh is not signed in to github.com", self.run_command("bin/testflight", code=1).stderr)
        self.write_state("gh.json", {})
        status, output = self.run_in_terminal("n\n", "bin/testflight")
        self.assertEqual(status, 1, output)
        self.assertIn("Stopped without the drafted notes.", output)
        # What only the person who ran the release can settle files nothing: the changes, the commit, the lock, the
        # sign-in, and the notes.
        self.assertEqual([(arguments[1], "Set ASC_KEY_ID" in body, "in Sentry" in body)
                          for arguments, body in self.filed()],
                         [("create", True, False), ("create", False, True), ("comment", False, True)])
        self.assertEqual((self.origin_git("rev-parse", "main"), self.writes(), self.archives()), (main, [], []))

    def test_a_failed_gate_leaves_the_version_commit_for_the_next_run_to_push(self):
        main = self.origin_git("rev-parse", "main")
        result = self.run_command("bin/testflight", code=1, env={"FAKE_GATE_STATUS": "3"})
        self.assertIn("The release gate, bin/release-gate --fast, failed. Fix it on main before releasing (status 3)",
                      result.stderr)
        self.assertEqual((self.origin_git("rev-parse", "main"), self.version()), (main, "1.0.1"))
        self.assertEqual(self.archives(), [])
        result = self.run_command("bin/testflight")
        self.assertIn("Pushing the version change to main", result.stdout)
        self.assertEqual(self.origin_git("rev-parse", "main^"), main)
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.0.1b10")

    def test_a_failed_release_files_an_issue_and_then_comments_on_it(self):
        self.write_state("gh.json", {"labels": ["bug", "p1", "p2"]})
        now = datetime.now(timezone.utc)
        old = self.repo / ".build/xcode/check/20261201-000000-old/run.json"
        old.parent.mkdir(parents=True)
        old.write_text(json.dumps({"result": "failed", "startedAt": (now - timedelta(hours=1)).isoformat(),
                                   "detail": "An earlier check's failure"}))
        detail = (f"ListTests.testOpens(): no row for tester@example.com\n```\n"
                  f"Tests on iPhone failed; see {self.repo.resolve()}/.build/xcode/check/now/report.txt and "
                  "/Users/someone/Library/Logs/app.log")
        env = {"FAKE_GATE_STATUS": "3", "FAKE_CHECK_REPORT": json.dumps(
            {"result": "failed", "startedAt": (now + timedelta(seconds=1)).isoformat(), "detail": detail})}
        result = self.run_command("bin/testflight", code=1, env=env)
        self.assertIn("This failure is tracked in https://github.com/example/app/issues/7", result.stdout)
        self.assertIn("error: The release gate, bin/release-gate --fast, failed.", result.stderr)
        [(arguments, body)] = self.filed()
        self.assertEqual(arguments, [
            "issue", "create", "--title",
            "Fix the failed TestFlight release: The release gate, bin/release-gate --fast, failed", "--body-file",
            "-", "--label", "bug", "--label", "p1"])
        self.assertIn(f", in the TestFlight release of version 1.0.1 from {self.git('rev-parse', '--short=12', 'HEAD')}. "
                      "Its last step was: Running the release gate, bin/release-gate --fast\n", body)
        self.assertIn("failed. Fix it on main before releasing (status 3)", body)
        # What the check found, from this release's own run, in a fence that its text can't close.
        self.assertIn("\n````text\nListTests.testOpens(): no row for <email>\n```\nTests on iPhone failed; see "
                      ".build/xcode/check/now/report.txt and ~/Library/Logs/app.log\n````\n", body)
        self.assertIn("in `.build/xcode/check/20270101-000000-now`", body)
        self.assertNotIn("An earlier check's failure", body)

        # The same failure on another commit goes to the same issue, and another failure gets its own. A line too long
        # to quote whole keeps its end.
        env = {"FAKE_GATE_STATUS": "4", "FAKE_CHECK_REPORT": json.dumps(
            {"result": "failed", "startedAt": (now + timedelta(seconds=1)).isoformat(), "detail": "x" * 7000 + "end"})}
        self.run_command("bin/testflight", code=1, env=env)
        arguments, body = self.filed()[-1]
        self.assertEqual(arguments[:3], ["issue", "comment", "https://github.com/example/app/issues/7"])
        self.assertTrue(body.startswith("It failed this way again.\n\n`bin/testflight` failed on "), body)
        self.assertRegex(body, r"\n\[…\]\nx{5000,}end\n")
        shutil.rmtree(self.repo / ".build/xcode/check/20270101-000000-now")
        self.run_command("bin/testflight", code=1, env={"FAKE_ARCHIVE_STATUS": "65"})
        arguments, body = self.filed()[-1]
        self.assertEqual(arguments[1], "create")
        self.assertIn("error: Signing failed", body)

    def test_failures_alike_but_for_a_build_s_uuid_and_version_share_an_issue(self):
        self.write_state("sentry.json", {"skip": True})
        for version in ("1.0.1", "1.0.100"):
            self.commit(f"Set {version}", {VERSION_FILE: f"MARKETING_VERSION = {version}\n"})
            result = self.run_command("bin/testflight", code=1, env={"FAKE_BUILD": version})
            self.assertIn("Sentry lists no DWARF debug file", result.stderr)
        self.assertEqual([arguments[1] for arguments, _ in self.filed()], ["create", "comment"])

    def test_a_version_file_or_settings_that_a_release_cannot_use_file_an_issue_too(self):
        self.commit("Set two versions", {VERSION_FILE: "MARKETING_VERSION = 1.0\nMARKETING_VERSION = 1.1\n"})
        result = self.run_command("bin/testflight", code=1)
        self.assertIn(f"error: {VERSION_FILE} must set MARKETING_VERSION to one version", result.stderr)
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["releaseGate"] = []
        head = self.commit("Drop the gate", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})
        result = self.run_command("bin/testflight", code=1)
        self.assertIn("settings are wrong: releaseGate must be ", result.stderr)
        filed = self.filed()
        self.assertEqual([(arguments[1], "MARKETING_VERSION" in body, "releaseGate must be" in body)
                          for arguments, body in filed], [("create", True, False), ("create", False, True)])
        self.assertIn(f"release of a version it couldn't read from {head[:12]}.", filed[-1][1])

    def test_a_release_that_crashes_files_its_traceback(self):
        # An answer without the build that the release asked for, once it is uploaded and tagged.
        self.asc.fail("GET", "/v1/builds/build-10", 200)
        result = self.run_command("bin/testflight", code=1)
        self.assertIn("KeyError: 'data'", result.stderr)
        [(arguments, body)] = self.filed()
        self.assertEqual(arguments[3],
                         "Fix the failed TestFlight release: bin/testflight crashed with KeyError ('data')")
        self.assertRegex(body, r'\n  File "bin/_app_store_connect\.py", line \d+, in ')
        self.assertIn("\nKeyError: 'data'\n```\n", body)
        self.use_build_secrets("")
        (self.base / "build.env").write_bytes(b"APP_KEY=server-key\xff\n")
        self.run_command("bin/testflight", code=1)
        arguments, body = self.filed()[-1]
        self.assertIn("crashed with UnicodeDecodeError ('utf-8' codec can't decode byte", arguments[3])
        self.assertNotIn("server-key", body)

    def test_a_failure_that_cannot_be_filed_still_ends_the_release_with_its_own_error(self):
        self.write_state("gh.json", {"issues_fail": True})
        result = self.run_command("bin/testflight", code=1, env={"FAKE_GATE_STATUS": "3"})
        self.assertIn("Couldn't file a GitHub issue about this failure: gh issue list failed: HTTP 502", result.stdout)
        self.assertIn("error: The release gate, bin/release-gate --fast, failed.", result.stderr)

    def test_build_secrets_reach_the_archive_through_an_ignored_xcconfig(self):
        def use(path):
            manifest = json.loads((self.repo / ".project-starter.json").read_text())
            manifest["bundles"]["ios-app"]["buildSecrets"] = path
            self.commit("Use build secrets", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})

        home = self.base / "home"
        use("ios/Secrets.env")
        self.commit("Track secrets", {"ios/Secrets.env": "APP_KEY=tracked\n"})
        result = self.run_command("bin/testflight", code=1, env={"HOME": str(home)})
        self.assertIn("ios/Secrets.env, must be ignored by Git and untracked", result.stderr)
        use("~/.config/app/build.env")
        main = self.origin_git("rev-parse", "main")
        result = self.run_command("bin/testflight", code=1, env={"HOME": str(home)})
        self.assertIn(f"The buildSecrets file, {home}/.config/app/build.env, doesn't exist", result.stderr)
        self.assertEqual(self.origin_git("rev-parse", "main"), main)
        secrets = home / ".config/app/build.env"
        secrets.parent.mkdir(parents=True)
        secrets.write_text('# The server key\nexport APP_KEY="abc///def;"\nSERVER = https://example.com\n')
        self.run_command("bin/testflight", env={"HOME": str(home)})
        [archive] = self.archives()
        self.assertEqual(archive["xcconfig"], "APP_KEY = abc/$()/$()/def;$()\nSERVER = https:/$()/example.com\n")
        xcconfig = Path(archive["args"][archive["args"].index("-xcconfig") + 1])
        self.assertEqual(xcconfig.parent, self.repo / ".build/xcode/releases/v1.0.1b10")
        self.assertFalse(xcconfig.exists())
        self.assertEqual(self.git("status", "--porcelain", "--ignored", "--", "ios"), "")

    def use_build_secrets(self, text):
        """Release with a secrets file outside the repository, and return the folder of the next release."""
        (self.base / "build.env").write_text(text)
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["buildSecrets"] = str(self.base / "build.env")
        self.commit("Use build secrets", {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})
        return self.repo / ".build/xcode/releases/v1.0.1b10"

    def test_a_release_leaves_no_build_secret_in_its_folder_or_output(self):
        folder = self.use_build_secrets("APP_KEY=server-key///with'quotes'=and-more;\n"
                                        "SERVER=https://secret.example.com\n"
                                        "DSN=https://secret.example.com/dsn-token\nUNSET=\n")
        for failed in (True, False):
            with self.subTest(failed=failed):
                result = self.run_command("bin/testflight", code=int(failed),
                                          env={"FAKE_ARCHIVE_STATUS": "65"} if failed else None)
                left = {"output": result.stdout + result.stderr,
                        **{str(path.relative_to(folder)): path.read_text(errors="replace")
                           for path in folder.rglob("*") if path.is_file()}}
                self.assertIn("archive.log", left)
                for name, text in left.items():
                    for part in ("server-key", "quotes", "and-more", "secret.example.com", "dsn-token"):
                        self.assertNotIn(part, text, name)
                # The log still says which settings the archive got, and a failure still says why.
                for line in ("APP_KEY = <APP_KEY>", "SERVER = <SERVER>", "DSN = <DSN>", "UNSET = ",
                             "-D<APP_KEY> -D<SERVER> -D<DSN> -D", "The script read <APP_KEY> <SERVER> <DSN>"):
                    self.assertIn(line, left["archive.log"])
                if failed:
                    self.assertIn("Archiving failed with status 65.", result.stderr)
                    self.assertIn("error: Signing failed <APP_KEY> <SERVER> <DSN>", result.stderr)
                    self.assertIn("** ARCHIVE FAILED **", result.stderr)

    def test_a_build_secret_that_xcode_would_alter_is_refused_without_being_shown(self):
        self.use_build_secrets("")
        for line in ("KEY=server$key", 'KEY="server-key "', "KEY=server key", "KEY=server\tkey", "KEY=server-key\\"):
            with self.subTest(line=line):
                (self.base / "build.env").write_text(f"# The server key\n{line}\n")
                result = self.run_command("bin/testflight", code=1)
                self.assertIn("Line 2 of", result.stderr)
                self.assertIn("with no $, whitespace, or final backslash in the value", result.stderr)
                self.assertNotIn("server", result.stdout + result.stderr)
                self.assertEqual(self.archives(), [])

    def test_a_stopped_release_stops_its_archive_and_removes_the_build_secrets(self):
        folder, started = self.use_build_secrets("APP_KEY=server-key\n"), self.base / "started"
        # Under nohup the release would inherit an ignored SIGHUP; it starts with the default for one handled here.
        self.addCleanup(signal.signal, signal.SIGHUP, signal.signal(signal.SIGHUP, lambda *_: None))
        # A second stop, as a closed terminal's shell can send, doesn't cut the cleanup short: one of another kind at the
        # same moment, or the same one while xcodebuild is still stopping.
        for stop, second, pause in ((signal.SIGTERM, signal.SIGHUP, 0), (signal.SIGHUP, signal.SIGHUP, 0.2)):
            with self.subTest(stop=stop.name, pause=pause):
                started.unlink(missing_ok=True)
                with subprocess.Popen([str(self.repo / "bin/testflight")], cwd=self.repo, stdin=subprocess.DEVNULL,
                                      env={**self.env, "FAKE_ARCHIVE_HANGS": str(started)}, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as release:
                    deadline = time.monotonic() + HANG_GUARD
                    while not started.exists() and release.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    release.send_signal(stop)
                    time.sleep(pause)
                    release.send_signal(second)
                    output = release.communicate(timeout=HANG_GUARD)
                self.assertEqual(release.returncode, 130, output)
                self.assertIn("stopped before the command finished", output[1])
                # xcodebuild was interrupted, not killed, so its compilers stop before its derived data goes.
                self.assertTrue(self.archives()[-1]["interrupted"])
                self.assertEqual([path.name for path in folder.iterdir()], ["archive.log"])
                self.assertEqual(self.filed(), [])

    def test_a_stop_ends_an_xcodebuild_that_runs_on_once_its_output_has_closed(self):
        folder = self.use_build_secrets("APP_KEY=server-key\n")
        self.run_command("bin/testflight", code=130, env={
            "FAKE_ARCHIVE_HANGS": str(self.base / "started"), "FAKE_ARCHIVE_CLOSES_OUTPUT": "1",
            **stop_once(self.base, "xcodebuild", "wait")})
        self.assertTrue(self.archives()[-1]["interrupted"])
        self.assertEqual([path.name for path in folder.iterdir()], ["archive.log"])

    def test_a_stop_just_after_the_archive_removes_the_build_secrets(self):
        folder = self.use_build_secrets("APP_KEY=server-key\n")
        self.run_command("bin/testflight", code=130, env=stop_once(self.base, "xcodebuild", "archive_and_upload"))
        self.assertEqual((len(self.archives()), self.uploads()), (1, []))
        self.assertEqual({path.name for path in folder.iterdir()}, {"archive.log", "App.xcarchive"})


class Testers(Fixture):
    def tearDown(self):
        HITS.update(self.asc.hits)

    def test_tester_options_change_and_list_the_group(self):
        self.asc.add_tester("mia@example.com", groups=[self.group], first="Mia", last="Member")
        self.asc.add_tester("", groups=[self.group], first="Pat", invite="PUBLIC_LINK")
        self.asc.add_tester("leaver@example.com", groups=[self.group])
        team = self.asc.add_tester("Team@Example.com", "NOT_INVITED", app="app-2")
        result = self.run_command("bin/shipit", "--remove-tester", "leaver@example.com", "--add-tester",
                                  "New@Example.com", "--add-tester", "team@example.com", "--testers")
        self.assertEqual(result.stdout.splitlines(), [
            '==> Removing leaver@example.com from "Everyone"',
            '==> leaver@example.com is no longer in "Everyone".',
            '==> Adding new@example.com to "Everyone"',
            '==> new@example.com is in "Everyone"; TestFlight lists them as INVITED.',
            '==> Adding team@example.com, already a TestFlight tester on the team, to "Everyone"',
            "==> App Store Connect lists team@example.com as NOT_INVITED, so sending TestFlight's invitation",
            '==> team@example.com is in "Everyone" and invited to TestFlight.',
            '==> "Everyone" has 4 testers:',
            "Mia Member <mia@example.com>: ACCEPTED, invited by email",
            "new@example.com: INVITED, invited by email",
            "Team@Example.com: INVITED, invited by email",
            "Pat (no email): ACCEPTED, joined through the public link"])
        self.assertEqual(self.asc.testers[team]["state"], "INVITED")
        result = self.run_command("bin/testflight", "--add-tester", "mia@example.com", "--remove-tester",
                                  "nobody@example.com")
        self.assertEqual(result.stdout.splitlines(), [
            '==> nobody@example.com is not in "Everyone"; nothing changed.',
            '==> mia@example.com is already in "Everyone" as ACCEPTED; nothing changed.'])
        for args in (("--add-tester", "not-an-email"), ("--testers", "--notes", "x"),
                     ("--add-tester", "a@example.com", "--remove-tester", "A@example.com")):
            self.assertEqual(self.run_command("bin/testflight", *args, code=2).stdout, "")

    def test_an_internal_group_gets_people_who_test_another_app(self):
        self.asc.groups[self.group]["isInternalGroup"] = True
        others = [self.asc.add_tester(email, app="app-2") for email in ("ana@example.com", "ben@example.com")]
        # Ben also tests this app, in another of its groups, so the internal group takes that record.
        ben = self.asc.add_tester("ben@example.com", groups=[self.asc.add_group("Friends")])
        result = self.run_command("bin/testflight", "--add-tester", "ana@example.com", "--add-tester",
                                  "ben@example.com")
        self.assertEqual(result.stdout.splitlines(), [
            '==> Adding ana@example.com, already a TestFlight tester on the team, to "Everyone"',
            "==> App Store Connect refused ana@example.com's tester record from another app, so creating one in "
            '"Everyone"',
            '==> ana@example.com is in "Everyone"; TestFlight lists them as INVITED.',
            '==> Adding ben@example.com, already a TestFlight tester on the team, to "Everyone"',
            '==> ben@example.com is in "Everyone"; TestFlight lists them as ACCEPTED.'])
        ana = next(tester for tester, value in self.asc.testers.items()
                   if value["email"] == "ana@example.com" and tester not in others)
        self.assertEqual(self.asc.groups[self.group]["testers"], [ana, ben])

    def test_a_release_invites_testers_added_before_the_group_had_a_build(self):
        # An internal group with access to all builds, in an app whose builds have all expired.
        self.asc.groups[self.group].update(isInternalGroup=True, hasAccessToAllBuilds=True, builds=[])
        for build in self.asc.builds.values():
            build["expired"] = True
        mia = self.asc.add_tester("mia@example.com", "INVITED", [self.group])
        gone = self.asc.add_tester("gone@example.com", "REVOKED", [self.group])
        back = self.asc.add_tester("back@example.com", "REVOKED")
        result = self.run_command("bin/testflight", "--add-tester", "new@example.com", "--add-tester",
                                  "back@example.com")
        self.assertEqual(result.stdout.splitlines(), [
            '==> Adding new@example.com to "Everyone"',
            "==> App Store Connect lists new@example.com as NOT_INVITED, so sending TestFlight's invitation",
            '==> new@example.com is in "Everyone" but not invited yet, since the group has no build ready to test. '
            "A release invites them once it has one.",
            '==> Adding back@example.com, already a TestFlight tester on the team, to "Everyone"',
            "==> App Store Connect lists back@example.com as REVOKED, so sending TestFlight's invitation",
            '==> back@example.com is in "Everyone" but not invited yet, since the group has no build ready to test. '
            "Run bin/testflight --add-tester back@example.com again once it has one."])
        new = next(tester for tester, value in self.asc.testers.items() if value["email"] == "new@example.com")
        self.assertEqual(self.asc.groups[self.group]["testers"], [mia, gone, new, back])
        self.asc.calls.clear()
        result = self.run_command("bin/testflight", "--notes", "The first build.")
        self.assertIn("==> Invited new@example.com, who had no invitation yet, to TestFlight.", result.stdout)
        # Someone already invited, and those Apple lists as having left, get no email.
        self.assertEqual([call["body"]["data"]["relationships"]["betaTester"]["data"]["id"]
                          for call in self.asc.requests("POST", "/v1/betaTesterInvitations")], [new])
        self.assertEqual([self.asc.testers[tester]["state"] for tester in (mia, gone, new, back)],
                         ["INVITED", "REVOKED", "INVITED", "REVOKED"])

    def test_testers_of_a_first_external_build_are_invited_once_apple_approves_it(self):
        self.asc.groups[self.group]["builds"] = []
        new = self.asc.add_tester("new@example.com", "NOT_INVITED", [self.group])
        result = self.run_command("bin/testflight", "--notes", "The first build.")
        self.assertIn('is in "Everyone"; external testing: WAITING_FOR_BETA_REVIEW.', result.stdout)
        self.assertRegex(result.stdout, r"==> new@example\.com is still not invited: .* have no installable builds\. "
                         r"The next release tries again; to try sooner, run bin/testflight --add-tester "
                         r"new@example\.com\.")
        self.assertEqual(self.asc.testers[new]["state"], "NOT_INVITED")
        self.asc.builds["build-10"]["external"] = "IN_BETA_TESTING"
        self.run_command("bin/testflight", "--add-tester", "new@example.com")
        self.assertEqual(self.asc.testers[new]["state"], "INVITED")

    def test_a_refusal_to_add_a_tester_is_reported(self):
        self.asc.groups[self.group]["isInternalGroup"] = True
        joining = f"/v1/betaGroups/{self.group}/relationships/betaTesters"
        # Creating a tester can't help when Apple refuses this app's own record, or refuses for another reason.
        self.asc.add_tester("ana@example.com")
        self.asc.fail("POST", joining, 409, "Tester(s) cannot be assigned")
        self.assertIn("Tester(s) cannot be assigned",
                      self.run_command("bin/testflight", "--add-tester", "ana@example.com", code=1).stderr)
        self.asc.add_tester("ben@example.com", app="app-2")
        self.asc.fail("POST", joining, 403, "Not allowed")
        self.assertIn("Not allowed",
                      self.run_command("bin/testflight", "--add-tester", "ben@example.com", code=1).stderr)
        self.assertEqual(self.asc.requests("POST", "/v1/betaTesters"), [])
        # Apple's reason for refusing the new record is the one that counts, such as someone not on the team.
        self.asc.fail("POST", "/v1/betaTesters", 409, "Not an App Store Connect user")
        self.assertIn("Not an App Store Connect user",
                      self.run_command("bin/testflight", "--add-tester", "ben@example.com", code=1).stderr)
        # Only the lack of a build to install excuses a missing invitation.
        self.asc.add_tester("cam@example.com", "NOT_INVITED", [self.group])
        self.asc.fail("POST", "/v1/betaTesterInvitations", 409, "Tester invite cannot be sent")
        self.assertIn("Tester invite cannot be sent",
                      self.run_command("bin/testflight", "--add-tester", "cam@example.com", code=1).stderr)

    def test_a_change_whose_answer_is_cut_short_fails_and_is_sent_once(self):
        invitations = "/v1/betaTesterInvitations"
        self.asc.add_tester("cam@example.com", "NOT_INVITED", [self.group])
        # Refused, and then carried out.
        self.asc.fail("POST", invitations, 409, "Tester invite cannot be sent")
        for sent in (1, 2):
            self.asc.cut_short = [("POST", invitations)]
            result = self.run_command("bin/testflight", "--add-tester", "cam@example.com", code=1)
            self.assertEqual(result.stderr, f"error: App Store Connect POST {invitations} failed: the connection "
                                            "closed partway through the answer\n")
            self.assertEqual(len(self.asc.requests("POST", invitations)), sent)


class Version(Fixture):
    def test_version_prints_and_sets_the_version(self):
        self.assertEqual(self.run_command("bin/version").stdout, "1.0\n")
        self.assertIn("Usage: bin/version [VERSION]", self.run_command("bin/version", "--help").stdout)
        self.run_command("bin/version", "1.2.3.4", code=2)
        self.assertIn("The new version must not be older than 1.0.",
                      self.run_command("bin/version", "0.9", code=1).stderr)
        self.assertTrue(self.run_command("bin/version", "1.2").stdout.endswith("\n1.2\n"))
        self.assertEqual(self.origin_git("rev-parse", "main"), self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("log", "-1", "--format=%B").strip(),
                         "🔧 chore(ios): Set the app version to 1.2\n\nbin/version set the app version to 1.2.\n\n"
                         "App-Deploy: skip\nApp-Deploy-Reason: Only the app's version changed.")
        self.assertEqual([event["version"] for event in self.events("gate")], ["1.2"])
        self.assertIn("already 1.2; nothing to change", self.run_command("bin/version", "1.2").stdout)


if __name__ == "__main__":
    unittest.main()
