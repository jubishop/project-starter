"""Run the ios-app bundle's bin/appstore in a fixture adopter.

Each test works in a copy of release_fixture's adopter against a fake App Store Connect, xcodebuild, dwarfdump,
sentry, gh, and llm, pushing to a bare origin, and the module requires that its tests reach every App Store route of
the fake.
"""

import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asc_fake  # noqa: E402
from release_fixture import Fixture, HANG_GUARD, VERSION_FILE  # noqa: E402

HITS = set()


def tearDownModule():
    missing = sorted(f"{method} {pattern.pattern}" for family, method, pattern, _ in asc_fake.ROUTES
                     if family == "appstore" and (method, pattern.pattern) not in HITS)
    if missing:
        raise AssertionError("No test reached these App Store Connect routes: " + ", ".join(missing))


class AppStore(Fixture):
    def tearDown(self):
        HITS.update(self.asc.hits)

    def give_testers_head(self):
        """Give the group's testers a TestFlight build of the newest app commit, 1.0.1 (10)."""
        self.commit("🔧 chore(ios): Set the app version to 1.0.1", {VERSION_FILE: "MARKETING_VERSION = 1.0.1\n"})
        self.git("tag", "--annotate", "--message", "Search.", "v1.0.1b10")
        self.git("push", "--quiet", "origin", "v1.0.1b10")
        return self.asc.add_build("1.0.1", 10, external="IN_BETA_TESTING", groups=[self.group])

    def receipt(self):
        return json.loads((self.repo / ".git/ios-app-appstore-release.json").read_text())

    def submitted(self, version):
        [found] = [value for value in self.asc.versions.values() if value["versionString"] == version]
        return found

    def test_release_uploads_a_new_minor_version_and_submits_it_once(self):
        self.give_testers_head()
        # Apple is still processing the upload when the wait ends.
        result = self.run_command("bin/appstore", code=1, env={"FAKE_UPLOAD_POLLS": "1000",
                                                               "IOS_APP_PROCESSING_TIMEOUT_SECONDS": "1",
                                                               "IOS_APP_RELEASE_POLL_SECONDS": "0.25"})
        self.assertIn("1.1 (11) did not finish processing in 1 seconds", result.stderr)
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.receipt(), {"version": "1.1", "notes": "Try the new search screen.", "commit": head,
                                          "build": 11, "status": "uploaded"})
        self.assertEqual(self.origin_git("rev-parse", "main"), head)
        self.assertEqual(self.version(), "1.1")
        self.assertIn("bin/appstore moved to App Store version 1.1.", self.git("log", "-1", "--format=%B"))
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v1.1b11")
        self.assertEqual(self.gh_state()["releases"], {"v1.1b11": "Try the new search screen."})
        # llm drafted the public notes from the app changes since the live App Store build.
        [llm] = self.events("llm")
        self.assertIn("People can search their saved items.", llm["input"])
        self.assertIn("What's New", llm["prompt"])
        # Once Apple finishes, the same command resumes without another upload and submits the version.
        self.asc.builds["build-11"]["polls"] = 0
        result = self.run_command("bin/appstore")
        self.assertIn("==> Resuming App Store 1.1, uploaded", result.stdout)
        self.assertIn("==> App Store 1.1 (11) is WAITING_FOR_REVIEW; it releases automatically after approval.",
                      result.stdout)
        self.assertEqual((len(self.archives()), len(self.uploads()), len(self.events("llm"))), (1, 1, 1))
        version = self.submitted("1.1")
        self.assertEqual((version["appVersionState"], version["build"], version["releaseType"]),
                         ("WAITING_FOR_REVIEW", "build-11", "AFTER_APPROVAL"))
        self.assertEqual([value["whatsNew"] for value in version["localizations"].values()],
                         ["Try the new search screen."])
        self.assertEqual(self.receipt()["status"], "submitted")
        [created] = [key for key, value in self.asc.versions.items() if value is version]
        [localization] = version["localizations"]
        [review] = self.asc.reviews
        self.assertEqual(self.writes(), [
            "POST /v1/appStoreVersions", f"PATCH /v1/appStoreVersions/{created}",
            f"PATCH /v1/appStoreVersionLocalizations/{localization}", "POST /v1/reviewSubmissions",
            "POST /v1/reviewSubmissionItems", f"PATCH /v1/reviewSubmissions/{review}"])
        # Repeating it confirms the submission and changes nothing.
        calls = len(self.asc.calls)
        result = self.run_command("bin/appstore")
        self.assertIn("==> App Store 1.1 (11) was submitted; confirming it", result.stdout)
        self.assertEqual([call["method"] for call in self.asc.calls[calls:]].count("GET"),
                         len(self.asc.calls[calls:]))
        self.assertEqual(len(self.archives()), 1)

    def test_release_submits_the_version_a_pull_request_already_set_without_a_commit(self):
        self.give_testers_head()
        head = self.commit("🔧 build(ios): Move the version to 2.0", {VERSION_FILE: "MARKETING_VERSION = 2.0\n"})
        release = ("bin/appstore", "--release", "2.0")
        # The gate fails before the upload. Without --release, the command chooses 2.0 too, rather than skip it for 2.1.
        for args in (("bin/appstore",), release):
            (self.repo / ".git/ios-app-appstore-release.json").unlink(missing_ok=True)
            result = self.run_command(*args, "--notes", "Faster search.", code=1, env={"FAKE_GATE_STATUS": "1"})
            self.assertIn("The release gate, bin/release-gate --fast, failed.", result.stderr)
            self.assertEqual(self.receipt(), {"version": "2.0", "notes": "Faster search.", "commit": head,
                                              "build": None, "status": "uploading"})
        self.assertEqual((self.archives(), self.git("tag", "--points-at", "HEAD")), ([], ""))
        # Repeating it uploads and tags the build, but Apple is still processing it when the wait ends.
        result = self.run_command(*release, code=1, env={"FAKE_UPLOAD_POLLS": "1000",
                                                         "IOS_APP_PROCESSING_TIMEOUT_SECONDS": "1",
                                                         "IOS_APP_RELEASE_POLL_SECONDS": "0.25"})
        self.assertIn("==> Resuming App Store 2.0, uploading", result.stdout)
        self.assertIn("2.0 (11) did not finish processing in 1 seconds", result.stderr)
        self.assertEqual(self.git("tag", "--points-at", "HEAD"), "v2.0b11")
        self.assertEqual(self.gh_state()["releases"], {"v2.0b11": "Faster search."})
        # Repeating it again submits that build.
        self.asc.builds["build-11"]["polls"] = 0
        result = self.run_command(*release)
        self.assertIn("==> App Store 2.0 (11) is WAITING_FOR_REVIEW; it releases automatically after approval.",
                      result.stdout)
        version = self.submitted("2.0")
        self.assertEqual((version["appVersionState"], version["build"]), ("WAITING_FOR_REVIEW", "build-11"))
        self.assertEqual((len(self.archives()), len(self.uploads())), (1, 1))
        self.assertEqual({event["head"] for event in self.events("gate")}, {head})
        self.assertEqual((self.git("rev-parse", "HEAD"), self.origin_git("rev-parse", "main")), (head, head))

    def test_release_refuses_a_current_version_already_tagged_and_an_older_one(self):
        self.give_testers_head()
        self.commit("🔧 build(ios): Move the version to 2.0", {VERSION_FILE: "MARKETING_VERSION = 2.0\n"})
        # 2 is the same version as 2.0, but the archive would say 2.0.
        for older in ("1.1", "2"):
            result = self.run_command("bin/appstore", "--release", older, code=1)
            self.assertEqual(result.stderr, "error: The release version must be newer than the current version, 2.0, "
                                            "or that version itself when no release tag has it.\n")
        self.git("tag", "--annotate", "--message", "Faster search.", "v2.0b11")
        result = self.run_command("bin/appstore", "--release", "2.0", code=1)
        self.assertEqual(result.stderr, "error: App Store 2.0 was already uploaded as v2.0b11. Add --build 11 to "
                                        "submit that build, or choose a newer version with --release.\n")
        self.assertFalse((self.repo / ".git/ios-app-appstore-release.json").exists())
        self.assertEqual((self.writes(), self.archives(), self.events("gate")), ([], [], []))
        self.assertEqual(self.filed(), [])

    def test_release_replaces_a_pending_version_with_an_uploaded_build(self):
        self.give_testers_head()
        older = self.asc.add_version("1.1", "WAITING_FOR_REVIEW", self.asc.add_build("1.1", 11), "Older notes")
        self.asc.versions[older]["releaseType"] = "MANUAL"
        review = self.asc.add_review("WAITING_FOR_REVIEW", [older])
        commit = self.commit("🔧 chore(ios): Set the app version to 1.2", {VERSION_FILE: "MARKETING_VERSION = 1.2\n"})
        self.git("tag", "--annotate", "--message", "Faster search.", "v1.2b12")
        self.asc.add_build("1.2", 12)
        self.commit("🐛 fix(ios): Later work", {"ios/App/App.swift": "struct App { let later = 1 }\n"})
        result = self.run_command("bin/appstore", "--release", "1.2", "--build", "12", "--notes", "Faster search.")
        self.assertIn("==> Cancelling the App Store 1.1 review submission", result.stdout)
        self.assertIn("==> Replaced the App Store 1.1 draft with 1.2", result.stdout)
        self.assertEqual(self.asc.reviews[review]["state"], "COMPLETE")
        version = self.asc.versions[older]
        self.assertEqual((version["versionString"], version["appVersionState"], version["build"],
                          version["releaseType"]), ("1.2", "WAITING_FOR_REVIEW", "build-12", "AFTER_APPROVAL"))
        self.assertEqual([value["whatsNew"] for value in version["localizations"].values()], ["Faster search."])
        self.assertEqual(self.receipt(), {"version": "1.2", "notes": "Faster search.",
                                          "commit": self.git("rev-parse", "HEAD"), "build": 12,
                                          "status": "submitted"})
        self.assertEqual(self.git("rev-parse", "v1.2b12^{commit}"), commit)
        self.assertEqual((self.archives(), self.events("llm"), self.events("gate")), ([], [], []))

    def test_release_names_each_error_behind_a_refused_review_then_resumes(self):
        self.give_testers_head()
        # The answer Apple gave on 2026-12-23 to an update that had never answered the age rating's newest question.
        required = "The provided entity is missing a required attribute"
        self.asc.fail("POST", "/v1/reviewSubmissionItems", 409, "Please check associated errors to see why.",
                      code="STATE_ERROR.ENTITY_STATE_INVALID", associated={
                          "/v1/ageRatingDeclarations/age-1": [
                              {"code": "ENTITY_ERROR.ATTRIBUTE.REQUIRED", "title": required,
                               "detail": "You must provide a value for the attribute 'socialMedia' with this request"},
                              {"code": "ENTITY_ERROR.ATTRIBUTE.REQUIRED", "title": required,
                               "detail": "You must provide a value for the attribute 'gambling' with this request"}],
                          "/v1/appInfos/info-1": [{"title": "The app has no primary category"}]})
        result = self.run_command("bin/appstore", code=1)
        self.assertEqual(result.stderr.splitlines()[-1],
                         "error: App Store Connect POST /v1/reviewSubmissionItems failed with 409: Refused: Please "
                         "check associated errors to see why.; /v1/ageRatingDeclarations/age-1: "
                         f"{required}: You must provide a value for the attribute 'socialMedia' with this request; "
                         f"/v1/ageRatingDeclarations/age-1: {required}: You must provide a value for the attribute "
                         "'gambling' with this request; /v1/appInfos/info-1: The app has no primary category")
        # Only answers in App Store Connect settle them, so no issue asks for a fix.
        self.assertEqual(self.filed(), [])
        # A request that Apple fails to answer does get one, and so does one that it calls malformed, with 409 too.
        self.asc.fail("POST", "/v1/reviewSubmissionItems", 500)
        self.run_command("bin/appstore", code=1)
        self.asc.fail("POST", "/v1/reviewSubmissionItems", 409, "The relationship 'appStoreVersion' is invalid",
                      code="ENTITY_ERROR.RELATIONSHIP.INVALID")
        self.run_command("bin/appstore", code=1)
        for (_, body), status in zip(self.filed(), (500, 409), strict=True):
            self.assertIn(f"POST /v1/reviewSubmissionItems failed with {status}", body)
        # Once they are settled, repeating the command submits the same build.
        result = self.run_command("bin/appstore")
        self.assertIn("==> Resuming App Store 1.1, uploaded", result.stdout)
        self.assertIn("==> App Store 1.1 (11) is WAITING_FOR_REVIEW", result.stdout)
        self.assertEqual((len(self.uploads()), len(self.asc.reviews)), (1, 1))

    def test_the_first_app_store_version_takes_no_whats_new_text(self):
        self.give_testers_head()
        self.asc.versions.clear()
        result = self.run_command("bin/appstore")
        self.assertIn("==> App Store 1.1 is the app's first version, which takes no What's New text", result.stdout)
        [version] = self.asc.versions.values()
        self.assertEqual((version["versionString"], version["appVersionState"], version["build"]),
                         ("1.1", "WAITING_FOR_REVIEW", "build-11"))
        self.assertEqual([value["whatsNew"] for value in version["localizations"].values()], [None])
        self.assertNotIn("PATCH /v1/appStoreVersionLocalizations", " ".join(self.writes()))
        self.assertEqual(self.gh_state()["releases"], {"v1.1b11": "• The first App Store release."})
        self.assertEqual(self.events("llm"), [])
        self.assertIn("was submitted; confirming it", self.run_command("bin/appstore").stdout)

    def test_release_stops_when_testers_lack_app_changes_or_a_release_is_unfinished(self):
        result = self.run_command("bin/appstore", code=1)
        self.assertIn('==> Testers in "Everyone" don\'t have 1 app commit yet; their newest build is v0.9.1b8.',
                      result.stdout)
        self.assertIn("✨ feat(ios): Add search", result.stdout)
        self.assertIn("Stopped before releasing app changes testers don't have. Run bin/testflight first, or run "
                      "bin/appstore in a terminal and answer y.", result.stderr)
        self.assertFalse((self.repo / ".git/ios-app-appstore-release.json").exists())
        (self.repo / ".git/ios-app-appstore-release.json").write_text(json.dumps({
            "version": "1.1", "notes": "Notes", "commit": self.git("rev-parse", "HEAD"), "build": None,
            "status": "preparing"}))
        result = self.run_command("bin/appstore", "--release", "1.3", code=1)
        self.assertIn("App Store 1.1 is unfinished. Repeat bin/appstore without --release", result.stderr)
        self.assertEqual(self.run_command("bin/appstore", "--notes", "Other", code=1).stderr,
                         "error: Retry this release with its original --notes.\n")
        for args in (("--status", "--notes", "x"), ("--release", "1.2.3"), ("--build", "12")):
            self.assertEqual(self.run_command("bin/appstore", *args, code=2).stdout, "")
        self.assertEqual((self.writes(), self.archives(), self.version()), ([], [], "1.0"))
        self.assertEqual(self.filed(), [])

    def test_release_says_bin_testflight_would_skip_an_unreleased_version(self):
        head = self.commit("🔧 build(ios): Move the version to 2.0", {VERSION_FILE: "MARKETING_VERSION = 2.0\n"})
        result = self.run_command("bin/appstore", code=1)
        self.assertEqual(result.stderr, "error: Stopped before releasing app changes testers don't have. Since "
                                        "bin/testflight would move 2.0 on to 2.0.1, set an older TestFlight version in "
                                        "a pull request, run bin/testflight, then set 2.0 again, or run bin/appstore "
                                        "in a terminal and answer y.\n")
        self.assertEqual((self.writes(), self.archives(), self.origin_git("rev-parse", "main")), ([], [], head))

    def test_deleting_the_receipt_abandons_a_release_whose_build_apple_rejected(self):
        self.give_testers_head()
        commit = self.commit("🔧 chore(ios): Set the app version to 1.1", {VERSION_FILE: "MARKETING_VERSION = 1.1\n"})
        self.git("tag", "--annotate", "--message", "Faster search.", "v1.1b11")
        self.git("push", "--quiet", "origin", "v1.1b11")
        self.asc.add_build("1.1", 11)
        self.asc.builds["build-11"]["processingState"] = "INVALID"
        path = self.repo / ".git/ios-app-appstore-release.json"
        path.write_text(json.dumps({"version": "1.1", "notes": "Faster search.", "commit": commit, "build": 11,
                                    "status": "uploaded"}))
        # Every retry meets the same rejected build, so each failure says how to abandon the release.
        result = self.run_command("bin/appstore", code=1)
        self.assertIn("App Store Connect marked 1.1 (11) INVALID.", result.stderr)
        self.assertIn(f"delete {path} to abandon App Store 1.1", result.stderr)
        result = self.run_command("bin/appstore", "--release", "1.2", code=1)
        self.assertIn(f"or delete {path} to abandon App Store 1.1", result.stderr)
        self.assertEqual(self.filed(), [])
        path.unlink()
        result = self.run_command("bin/appstore", "--notes", "Faster search.")
        self.assertIn("==> App Store 1.2 (12) is WAITING_FOR_REVIEW", result.stdout)

    def test_a_release_pushes_the_version_change_its_failed_gate_left(self):
        self.give_testers_head()
        start = self.git("rev-parse", "HEAD")
        result = self.run_command("bin/appstore", "--notes", "Faster search.", code=1, env={"FAKE_GATE_STATUS": "1"})
        self.assertIn("The release gate, bin/release-gate --fast, failed.", result.stderr)
        self.assertEqual((self.receipt()["status"], self.receipt()["commit"], self.git("rev-parse", "HEAD^"),
                          self.origin_git("rev-parse", "main"), self.version()),
                         ("preparing", start, start, start, "1.1"))
        result = self.run_command("bin/appstore", "--notes", "Faster search.")
        self.assertIn("==> Resuming App Store 1.1, preparing", result.stdout)
        self.assertIn("==> App Store 1.1 (11) is WAITING_FOR_REVIEW", result.stdout)
        self.assertEqual(self.origin_git("rev-parse", "main"), self.git("rev-parse", "HEAD"))

    def test_a_release_whose_version_change_main_overtook_says_to_abandon_it(self):
        self.give_testers_head()
        start = self.git("rev-parse", "HEAD")
        path = self.repo / ".git/ios-app-appstore-release.json"
        path.write_text(json.dumps({"version": "1.1", "notes": "Faster search.", "commit": start, "build": None,
                                    "status": "preparing"}))
        # A fix reached main before the release pushed its version change, so it can't resume from either commit.
        self.commit("🐛 fix(ios): Fix what the gate found", {"ios/App/App.swift": "struct App { let fixed = 1 }\n"})
        expected = (f"error: origin/main moved before App Store 1.1's version change was pushed, so the release "
                    f"can't resume; delete {path} to abandon App Store 1.1, then run bin/appstore again.\n")
        self.assertEqual(self.run_command("bin/appstore", code=1).stderr, expected)
        self.git("checkout", "--quiet", start)
        self.assertEqual(self.run_command("bin/appstore", code=1).stderr, expected)
        self.assertEqual((self.writes(), self.archives(), self.events("gate")), ([], [], []))
        self.assertEqual(self.filed(), [])

    def test_a_new_release_refuses_a_version_change_another_command_left_unpushed(self):
        self.give_testers_head()
        # bin/testflight's version change stays committed here when its gate fails.
        (self.repo / VERSION_FILE).write_text("MARKETING_VERSION = 1.0.2\n")
        self.git("commit", "--quiet", "--all", "--message", "🔧 chore(ios): Set the app version to 1.0.2")
        main = self.origin_git("rev-parse", "main")
        result = self.run_command("bin/appstore", "--notes", "Faster search.", code=1)
        self.assertEqual(result.stderr, "error: The change to 1.0.2 is still to be pushed; run bin/version 1.0.2 "
                                        "first.\n")
        self.assertFalse((self.repo / ".git/ios-app-appstore-release.json").exists())
        self.assertEqual((self.origin_git("rev-parse", "main"), self.archives(), self.writes()), (main, [], []))
        self.assertEqual(self.filed(), [])

    def test_a_testflight_only_app_refuses_an_app_store_release_before_anything_else(self):
        self.give_testers_head()
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["appStore"] = False
        self.commit("🔧 chore: Ship only through TestFlight",
                    {".project-starter.json": json.dumps(manifest, indent=2) + "\n"})
        head, calls = self.git("rev-parse", "HEAD"), len(self.asc.calls)
        for args in ((), ("--release", "2.0", "--notes", "Faster search."), ("--release", "1.1", "--build", "10")):
            result = self.run_command("bin/appstore", *args, code=1)
            self.assertEqual((result.stdout, result.stderr),
                             ("", "error: This app ships only through TestFlight: appStore is false in "
                                  ".project-starter.json's bundles.ios-app. Release it with bin/testflight.\n"))
        self.assertEqual((self.git("rev-parse", "HEAD"), self.origin_git("rev-parse", "main")), (head, head))
        self.assertEqual((self.asc.calls[calls:], self.events()), ([], []))
        self.assertFalse((self.repo / ".git/ios-app-appstore-release.json").exists())
        # Its status, which changes nothing, still shows.
        self.assertIn('Testers in "Everyone" have 1.0.1 (10).', self.run_command("bin/appstore", "--status").stdout)

    def test_the_app_store_setting_must_say_yes_or_no(self):
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        for value, problem in (("no", ".project-starter.json's bundles.ios-app settings are wrong: appStore must be "
                                      "true or false"),
                               (None, ".project-starter.json lacks the ios-app bundle's setting appStore")):
            manifest["bundles"]["ios-app"]["appStore"] = value
            (self.repo / ".project-starter.json").write_text(json.dumps(manifest))
            self.assertIn(problem, self.run_command("bin/appstore", code=1).stderr)
            # An agent can fix a setting, so each gets an issue, and nothing else happens.
            self.assertIn(problem, self.filed()[-1][1])
        self.assertEqual((self.asc.calls, {event["tool"] for event in self.events()}), ([], {"gh"}))

    def test_a_failed_release_files_an_issue_and_then_comments_on_it(self):
        self.give_testers_head()
        self.write_state("gh.json", {"labels": ["bug", "p1"]})
        result = self.run_command("bin/appstore", code=1, env={"FAKE_GATE_STATUS": "3"})
        self.assertIn("This failure is tracked in https://github.com/example/app/issues/7", result.stdout)
        self.assertIn("error: The release gate, bin/release-gate --fast, failed.", result.stderr)
        [(arguments, body)] = self.filed()
        self.assertEqual(arguments, [
            "issue", "create", "--title",
            "Fix the failed App Store release: The release gate, bin/release-gate --fast, failed", "--body-file", "-",
            "--label", "bug", "--label", "p1"])
        head = self.git("rev-parse", "--short=12", "HEAD")
        self.assertTrue(body.startswith("`bin/appstore` failed on "), body)
        self.assertIn(f", in the App Store release of version 1.1 from {head}. Its last step was: Running the release "
                      "gate, bin/release-gate --fast\n", body)
        # Whoever fixes it doesn't release the app to the App Store to show that, as they do to TestFlight.
        self.assertIn("- What failed works again, shown without an App Store release.", body)
        self.assertNotIn("releases the app again", body)
        # The same failure goes to the same issue, whichever command meets it, and each comment names its command.
        self.run_command("bin/appstore", code=1, env={"FAKE_GATE_STATUS": "4"})
        self.run_command("bin/testflight", "--notes", "Search.", code=1, env={"FAKE_GATE_STATUS": "4"})
        for (arguments, body), command, kind in zip(self.filed()[1:], ("bin/appstore", "bin/testflight"),
                                                    ("App Store", "TestFlight"), strict=True):
            self.assertEqual(arguments[:3], ["issue", "comment", "https://github.com/example/app/issues/7"])
            self.assertTrue(body.startswith(f"It failed this way again.\n\n`{command}` failed on "), body)
            self.assertIn(f", in the {kind} release of version 1.1 from {head}.", body)

    def test_an_issue_names_the_version_being_released_rather_than_the_checkouts(self):
        self.give_testers_head()
        lost = {"ASC_KEY_ID": ""}
        # Before the release has a receipt, with and without --release.
        self.run_command("bin/appstore", code=1, env=lost)
        self.run_command("bin/appstore", "--release", "3", code=1, env=lost)
        # With one, before the version change.
        self.write_state("sentry.json", {"auth_failure": [1, "Error: Can't open the local database."]})
        self.run_command("bin/appstore", "--release", "2.0", "--notes", "Faster search.", code=1)
        self.assertEqual((self.receipt()["version"], self.version()), ("2.0", "1.0.1"))
        self.write_state("sentry.json", {})
        self.run_command("bin/appstore")
        # Confirming a submitted release, and then starting the next one, whose receipt is still the last one's.
        self.run_command("bin/appstore", code=1, env=lost)
        self.commit("🐛 fix(ios): Keep the search text", {"ios/App/App.swift": "struct App { let text = 1 }\n"})
        self.run_command("bin/appstore", code=1, env=lost)
        # A receipt that the release can't read.
        (self.repo / ".git/ios-app-appstore-release.json").write_text("{}")
        self.run_command("bin/appstore", code=1)
        self.assertEqual([re.search(r"release of (.+) from [0-9a-f]{12}\.", body)[1] for _, body in self.filed()],
                         ["version 1.1", "version 3", "version 2.0", "version 2.0", "version 2.1",
                          "a version it couldn't read"])

    def test_a_release_that_crashes_files_its_traceback(self):
        self.give_testers_head()
        # An answer without the version that the release created, once its build is uploaded and tagged.
        self.asc.fail("POST", "/v1/appStoreVersions", 200)
        result = self.run_command("bin/appstore", code=1)
        self.assertIn("KeyError: 'data'", result.stderr)
        [(arguments, body)] = self.filed()
        self.assertEqual(arguments[3], "Fix the failed App Store release: bin/appstore crashed with KeyError ('data')")
        self.assertRegex(body, r'\n  File "bin/appstore", line \d+, in release\n')
        self.assertIn("\nKeyError: 'data'\n```\n", body)

    def test_a_failure_that_cannot_be_filed_still_ends_the_release_with_its_own_error(self):
        self.give_testers_head()
        self.write_state("gh.json", {"issues_fail": True})
        result = self.run_command("bin/appstore", code=1, env={"FAKE_GATE_STATUS": "3"})
        self.assertIn("Couldn't file a GitHub issue about this failure: gh issue list failed: HTTP 502", result.stdout)
        self.assertIn("error: The release gate, bin/release-gate --fast, failed.", result.stderr)

    def test_a_stop_while_filing_still_ends_the_release_with_its_own_error(self):
        started = self.base / "filing"
        self.write_state("gh.json", {"issues_hang": str(started)})
        with subprocess.Popen([str(self.repo / "bin/appstore")], cwd=self.repo, env={**self.env, "ASC_KEY_ID": ""},
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True) as release:
            deadline = time.monotonic() + HANG_GUARD
            while not started.exists() and release.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            release.send_signal(signal.SIGTERM)
            output, errors = release.communicate(timeout=HANG_GUARD)
        self.assertEqual(release.returncode, 1, (output, errors))
        self.assertIn("Couldn't file a GitHub issue about this failure: stopped", output)
        self.assertTrue(errors.startswith("error: Set ASC_KEY_ID to "), errors)

    def test_what_app_store_connect_needs_from_a_person_files_nothing(self):
        self.give_testers_head()
        release = ("bin/appstore", "--notes", "Faster search.")

        def refused(expected, *args):
            self.assertIn(expected, self.run_command(*release, *args, code=1).stderr)

        self.asc.fail("GET", "/v1/apps", 403, "A required agreement is missing or has expired.")
        refused("must accept the latest agreement")
        # What App Store Connect already has: a rejected review, a version that waits for an answer, one submitted with
        # another build, and one newer than the release's.
        for state, version, expected in (
                ("UNRESOLVED_ISSUES", None, "An App Store review is already open: UNRESOLVED_ISSUES."),
                (None, ("1.1", "WAITING_FOR_EXPORT_COMPLIANCE"), "can't be submitted in state WAITING_FOR_EXPORT_COMP"),
                (None, ("1.1", "IN_REVIEW"), "App Store 1.1 is already submitted"),
                (None, ("1.2", "PREPARE_FOR_SUBMISSION"), "Cannot replace the pending App Store versions 1.2"),
                (None, ("3.0", "READY_FOR_DISTRIBUTION"), "App Store 1.1 isn't newer than the live version")):
            with self.subTest(expected):
                review = state and self.asc.add_review(state, [])
                added = version and self.asc.add_version(*version)
                refused(expected)
                self.asc.reviews.pop(review, None)
                self.asc.versions.pop(added, None)
        self.assertFalse((self.repo / ".git/ios-app-appstore-release.json").exists())
        # What it says of the uploaded build.
        self.asc.review_state = "WAITING_FOR_EXPORT_COMPLIANCE"
        refused("Apple has not confirmed the App Store version's state")
        [version] = [key for key, value in self.asc.versions.items() if value["versionString"] == "1.1"]
        del self.asc.versions[version]
        self.asc.reviews.clear()
        build = self.asc.builds["build-11"]
        for change, expected in (({"usesNonExemptEncryption": None}, "1.1 (11) is missing export compliance."),
                                 ({"expired": True}, "1.1 (11) has expired in App Store Connect.")):
            with self.subTest(expected):
                before = dict(build)
                build.update(change)
                refused(expected)
                build.update(before)
        self.assertEqual(self.filed(), [])
        # The release exports each build for the App Store, so one that Apple doesn't take for it needs a fix.
        build["buildAudienceType"] = "INTERNAL_ONLY"
        refused("Build 11 isn't App Store eligible")
        self.assertIn("Build 11 isn't App Store eligible: INTERNAL_ONLY", self.filed()[-1][1])

    def test_a_release_without_a_build_in_testing_or_a_live_version_files_nothing(self):
        self.give_testers_head()
        self.asc.versions.clear()
        self.asc.add_version("0.9", "REPLACED_WITH_NEW_VERSION")
        self.assertIn("No live App Store version with a build gives the notes a starting point. Pass --notes.",
                      self.run_command("bin/appstore", code=1).stderr)
        self.assertIn("No tag v1.1b99 for build 99.",
                      self.run_command("bin/appstore", "--release", "1.1", "--build", "99", code=1).stderr)
        self.asc.builds.clear()
        self.asc.groups[self.group]["builds"].clear()
        self.assertIn('No build is in testing for "Everyone"', self.run_command("bin/appstore", code=1).stderr)
        self.assertEqual(self.filed(), [])

    def test_status_reports_versions_reviews_uploads_and_testers(self):
        pending = self.asc.add_version("1.1", "READY_FOR_REVIEW")
        review = self.asc.add_review("READY_FOR_REVIEW", [pending])
        self.asc.add_build("1.0", 10, external="WAITING_FOR_BETA_REVIEW", groups=[self.group],
                           submitted="2026-12-15T08:00:00Z")
        self.asc.builds["build-10"]["expired"] = True
        self.asc.add_build("1.0.1", 11, external="WAITING_FOR_BETA_REVIEW", groups=[self.group],
                           submitted="2026-12-15T08:00:00Z")
        self.asc.fail("GET", "/v1/apps", 503)
        lines = self.run_command("bin/appstore", "--status", env={"TZ": "UTC"}).stdout.splitlines()
        self.assertEqual(lines, [
            "Fixture App (com.example.App), local app version 1.0",
            "Live App Store version: 1.0 (build 9)",
            "App Store 1.1 (build none): READY_FOR_REVIEW; release AFTER_APPROVAL",
            f"Review submission {review}: READY_FOR_REVIEW",
            "Uploaded builds of 1.0, newest first:",
            "  10: VALID, expired",
            "  9: VALID",
            'Testers in "Everyone" have 0.9.1 (8).',
            'Build 1.0.1 (11) hasn\'t reached "Everyone": WAITING_FOR_BETA_REVIEW, submitted for review 2026-12-15 '
            "08:00 UTC."])
        self.assertEqual(len(self.asc.requests("GET", "/v1/apps")), 2)
        self.asc.fail("GET", "/v1/apps", 403, "The API key can't read apps")
        result = self.run_command("bin/appstore", "--status", code=1)
        self.assertEqual(result.stderr, "error: App Store Connect GET /v1/apps failed with 403: Refused: The API key "
                                        "can't read apps\n")
        # A read whose answer is cut short, whatever its status, is repeated as one that Apple refuses for a moment is.
        calls = len(self.asc.calls)
        self.asc.fail("GET", "/v1/apps", 503)
        self.asc.cut_short = [("GET", "/v1/apps"), ("GET", "/v1/apps/app-1/appStoreVersions")]
        self.assertEqual(self.run_command("bin/appstore", "--status", env={"TZ": "UTC"}).stdout.splitlines(), lines)
        self.assertEqual([call["path"] for call in self.asc.calls[calls:]][:4],
                         ["/v1/apps"] * 2 + ["/v1/apps/app-1/appStoreVersions"] * 2)
        # The API key's token goes only to Apple or a loopback fake.
        result = self.run_command("bin/appstore", "--status", code=1, env={"ASC_API_URL": "https://asc.invalid"})
        self.assertEqual(result.stderr, "error: ASC_API_URL must be https://api.appstoreconnect.apple.com or a "
                                        "loopback URL, not https://asc.invalid.\n")
        self.assertEqual((self.writes(), self.filed()), ([], []))


if __name__ == "__main__":
    unittest.main()
