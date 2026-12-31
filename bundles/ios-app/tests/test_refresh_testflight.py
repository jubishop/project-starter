"""Run the ios-app bundle's bin/refresh-testflight in a fixture adopter.

The releases it starts are the bundle's own bin/version and bin/testflight, from release_fixture's adopter against its
fake App Store Connect, tools, and bare origin. Each test has a home folder of its own, where the command keeps its lock
and its worktree.
"""

from contextlib import suppress
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ios_fixture import stop_once  # noqa: E402
from release_fixture import Fixture, HANG_GUARD, VERSION_FILE  # noqa: E402

COMMAND = "bin/refresh-testflight"


class Refresh(Fixture):
    """The newest build is 1.0 (9), and origin/main has no TestFlight tag."""

    def setUp(self):
        super().setUp()
        home = self.base / "home"
        home.mkdir()
        self.env["HOME"] = str(home)
        self.folder = home / ".cache/ios-app/refresh-testflight"
        self.checkout = self.folder / "com.example.App-checkout"

    def assert_nothing_released(self):
        self.assertEqual((self.events("xcodebuild"), self.events("gate"), self.writes()), ([], [], []))
        self.assertEqual(self.origin_git("rev-parse", "main"), self.git("rev-parse", "HEAD"))
        self.assert_no_worktree()

    def assert_no_worktree(self):
        self.assertFalse(self.checkout.exists())
        self.assertNotIn(str(self.folder), self.git("worktree", "list"))

    def start(self, **env):
        """Start a refresh whose archive hangs, and return its process once it does."""
        hanging = self.base / "hanging"
        process = subprocess.Popen([str(self.repo / COMMAND)], cwd=self.repo, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                   env={**self.env, "FAKE_ARCHIVE_HANGS": str(hanging), **env})
        self.addCleanup(process.wait)
        self.addCleanup(self.stop, process, signal.SIGKILL)
        self.wait_until(hanging.exists, "the archive to start")
        return process

    def stop(self, process, number):
        """Send a signal to the refresh and to everything it started, which may outlive it."""
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, number)

    def wait_until(self, done, what):
        deadline = time.monotonic() + HANG_GUARD
        while not done():
            self.assertLess(time.monotonic(), deadline, f"Timed out waiting for {what}")
            time.sleep(0.05)

    def test_a_build_far_from_its_expiry_is_kept(self):
        self.asc.age("build-9", 74)
        self.asc.builds["build-9"]["installs"] = 1
        for options, last in (([], ""), (["--dry-run"], "==> Dry run: this would release nothing now\\.\n")):
            result = self.run_command(COMMAND, *options)
            self.assertRegex(result.stdout, r"^==> Fixture App 1\.0 \(9\) expires \d{4}-\d\d-\d\d \d\d:\d\d \S+, in "
                                            r"16\.0 days\. A new build is due 15 days before that\.\n" + last + "$")
            self.assertEqual(result.stderr, "")
        self.assert_nothing_released()

    def test_a_build_near_its_expiry_has_origin_main_released_whatever_this_checkout_holds(self):
        self.asc.age("build-9", 76)
        manifest = (self.repo / ".project-starter.json").read_text()
        self.commit("Use build secrets", {
            ".project-starter.json": manifest.replace('"buildSecrets": ""', '"buildSecrets": "ios/Secrets.env"')})
        # Only this checkout has the file, which Git ignores on every branch.
        with (self.repo / ".git/info/exclude").open("a") as stream:
            stream.write("Secrets.env\n")
        (self.repo / "ios/Secrets.env").write_text("APP_KEY=server-key\n")
        main = self.origin_git("rev-parse", "main")
        self.git("switch", "--quiet", "--create", "work", "HEAD^")
        (self.repo / "ios/App/App.swift").write_text("unfinished\n")
        # A run that was killed leaves its worktree, which Git keeps locked when that was while creating it.
        self.checkout.parent.mkdir(parents=True)
        self.git("worktree", "add", "--quiet", "--detach", "--lock", "--reason", "initializing", str(self.checkout),
                 "HEAD")
        (self.checkout / "left").write_text("behind\n")
        result = self.run_command(COMMAND)
        self.assertRegex(result.stdout, r"==> Fixture App 1\.0 \(9\) expires .+, in 14\.0 days\. A new build is due\.\n")
        self.assertRegex(result.stdout, r"==> Fixture App 1\.0\.1 \(10\) expires .+, in 90\.0 days\. .+\n$")
        self.assertEqual((len(self.archives()), len(self.uploads()), self.events("llm")), (1, 1, []))
        self.assertEqual(self.archives()[0]["xcconfig"], "APP_KEY = server-key\n")
        self.assertTrue((self.repo / ".build/xcode/releases/v1.0.1b10/archive.log").is_file())
        self.assertEqual(self.origin_git("rev-parse", "v1.0.1b10^{commit}"), self.origin_git("rev-parse", "main"))
        self.assertEqual(self.origin_git("rev-parse", "main^"), main)
        self.assertEqual(self.asc.builds["build-10"]["localizations"], {
            "en-US": "Replaces the last build before TestFlight expires it, so the app keeps opening. Any changes since "
                     "that build are in it too."})
        self.assertIn("build-10", self.asc.groups[self.group]["builds"])
        self.assertEqual(self.git("branch", "--show-current"), "work")
        self.assertEqual(self.git("status", "--porcelain"), "M ios/App/App.swift")
        self.assert_no_worktree()

    def test_an_expired_build_is_replaced(self):
        self.asc.age("build-8", 120)
        self.asc.age("build-9", 91)
        result = self.run_command(COMMAND)
        self.assertRegex(result.stdout, r"^==> Fixture App 1\.0 \(9\) expired \d{4}-.+\. A new build is due\.\n")
        self.assertIn("v1.0.1b10", self.origin_git("tag"))

    def test_a_commit_with_a_testflight_tag_moves_to_the_next_version_first(self):
        self.run_command("bin/testflight", "--notes", "The newest build.")
        released = self.origin_git("rev-parse", "main")
        self.asc.age("build-10", 80)
        self.events_file.unlink()
        result = self.run_command(COMMAND)
        self.assertIn("==> origin/main is already released as v1.0.1b10, so it moves to 1.0.2 first\n", result.stdout)
        head = self.origin_git("rev-parse", "main")
        self.assertEqual(self.origin_git("rev-parse", "main^"), released)
        self.assertEqual(self.origin_git("diff", "--name-only", released, head), VERSION_FILE)
        self.assertEqual(self.origin_git("tag", "--points-at", head), "v1.0.2b11")
        self.assertEqual(len(self.uploads()), 1)
        # The gate passed the version change before its push, and again in bin/testflight, a command of its own.
        self.assertEqual({(event["head"], event["version"]) for event in self.events("gate")}, {(head, "1.0.2")})
        self.assert_no_worktree()

    def test_a_dry_run_releases_nothing(self):
        self.asc.age("build-9", 80)
        result = self.run_command(COMMAND, "--dry-run", code=3)
        self.assertTrue(result.stdout.endswith("in 10.0 days. A new build is due.\n"
                                               "==> Dry run: this would release origin/main now.\n"), result.stdout)
        self.assert_nothing_released()

    def test_a_build_without_an_install_after_three_days_is_reported(self):
        self.asc.age("build-9", 2)
        self.assertEqual(self.run_command(COMMAND).stderr, "")
        self.asc.age("build-9", 4.5)
        for options in ([], ["--dry-run"]):
            result = self.run_command(COMMAND, *options, code=3)
            self.assertIn("Fixture App 1.0 (9) has no install from TestFlight 4 days after its upload", result.stderr)
            self.assertIn("Automatic Updates", result.stderr)
        self.asc.builds["build-9"]["installs"] = 1
        self.assertEqual(self.run_command(COMMAND).stderr, "")
        self.assertEqual(self.asc.missing("refresh"), [])
        self.assert_nothing_released()

    def test_a_newer_build_that_is_processing_holds_off_a_release_for_a_day(self):
        self.asc.age("build-9", 80)
        self.asc.builds[self.asc.add_build("1.0.1", 10)]["processingState"] = "PROCESSING"
        result = self.run_command(COMMAND)
        # Testers are about to move to the newer build, so the older one's installs don't matter.
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout, r"in 10\.0 days\. Apple is still processing 1\.0\.1 \(10\), uploaded .+\.\n$")
        self.assert_nothing_released()
        self.asc.age("build-10", 2)
        self.assertIn("A new build is due.", self.run_command(COMMAND, "--dry-run", code=3).stdout)

    def test_an_app_without_a_build_is_left_alone(self):
        self.asc.builds.clear()
        self.asc.groups[self.group]["builds"].clear()
        self.assertIn("Fixture App has no build in TestFlight to replace.", self.run_command(COMMAND).stdout)
        self.assert_nothing_released()

    def test_a_failed_release_fails_and_removes_its_worktree(self):
        self.run_command("bin/testflight", "--notes", "The newest build.")
        self.asc.age("build-10", 80)
        released = self.origin_git("rev-parse", "main")
        result = self.run_command(COMMAND, code=1, env={"FAKE_GATE_STATUS": "1"})
        self.assertIn("error: bin/version failed with status 1.", result.stderr)
        self.assertEqual(self.origin_git("rev-parse", "main"), released)
        self.assert_no_worktree()
        # Apple's answer still calls for a release after one.
        self.asc.upload_age = 80
        self.assertIn("a new build is still due", self.run_command(COMMAND, code=1).stderr)
        self.assert_no_worktree()

    def test_a_stopped_refresh_ends_its_release_and_removes_its_worktree(self):
        self.asc.age("build-9", 80)
        process = self.start()
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(HANG_GUARD), 130)
        self.assertTrue(any(event.get("interrupted") for event in self.archives()))
        self.assertEqual(self.uploads(), [])
        self.assert_no_worktree()

    def test_a_stop_just_after_its_release_removes_its_worktree(self):
        self.asc.age("build-9", 80)
        self.run_command(COMMAND, code=130, env=stop_once(self.base, "run_there", "worktree_of"))
        self.assertEqual(len(self.uploads()), 1)
        self.assert_no_worktree()

    def test_a_killed_refreshs_release_keeps_the_lock_and_its_worktree(self):
        self.asc.age("build-9", 80)
        process = self.start()
        process.kill()
        process.wait()
        result = self.run_command(COMMAND, code=1)
        self.assertIn("Another release command holds", result.stderr)
        self.assertIn("bin/refresh-testflight in ", result.stderr)
        self.assertTrue((self.checkout / COMMAND).is_file())
        # Once that release has ended, the next refresh goes on.
        self.stop(process, signal.SIGTERM)
        self.wait_until(lambda: self.run_command(COMMAND, code=None).returncode == 0, "the killed run's release to end")
        self.assertIn("v1.0.1b10", self.origin_git("tag"))
        self.assert_no_worktree()

    def test_its_requirements_are_checked_before_a_build_is_due(self):
        self.asc.fail("GET", "/v1/apps", 403, "This request requires an in-effect agreement that has not been signed.")
        self.assertIn("holder must accept the latest agreement at https://developer.apple.com/account",
                      self.run_command(COMMAND, code=1).stderr)
        self.run_command(COMMAND, "--now", code=2)
        self.assertIn("Usage: bin/refresh-testflight", self.run_command(COMMAND, "--help").stdout)


if __name__ == "__main__":
    unittest.main()
