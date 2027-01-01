"""Exercise bin/pre-push-ios, the gate that refuses a push of covered files without a recorded bin/check-ios pass."""

from datetime import datetime, timedelta, timezone
import json
import shutil
import unittest

from ios_fixture import Fixture, ROOT

ZERO = "0" * 40


class PrePushTests(Fixture):
    def setUp(self):
        super().setUp()
        # The remote's default branch, from which a new branch's changes count.
        self.git("remote", "add", "origin", "git@example.invalid:app.git")
        self.base_commit = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base_commit)
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def push(self, *lines, env=None):
        return self.run_command(str(self.repo / "bin/pre-push-ios"), "origin", "git@example.invalid:app.git",
                                input="".join(line + "\n" for line in lines), check=False, env=env)

    def branch(self, local, remote=ZERO, name="feature"):
        return f"refs/heads/{name} {local} refs/heads/{name} {remote}"

    def test_refuses_covered_files_without_a_pass_and_accepts_them_with_one(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        commit = self.commit("Name the app")
        refused = self.push(self.branch(commit))
        self.assertEqual(refused.returncode, 1)
        self.assertIn("feature changes the covered files", refused.stderr)
        self.assertIn("Run bin/check-ios --landing --reuse in this checkout", refused.stderr)
        self.assertIn("Never bypass this check with git push --no-verify.", refused.stderr)
        self.check(check=0)
        accepted = self.push(self.branch(commit, self.base_commit, "main"))
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("the covered files in main passed bin/check-ios", accepted.stderr)

    def test_advises_checking_out_the_pushed_commit_when_the_checkout_differs(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        commit = self.commit("Name the app")
        self.write("ios/App/App.swift", "struct App {}\n")
        self.assertIn("check out the commit you are pushing", self.push(self.branch(commit)).stderr)

    def test_accepts_pushes_that_change_no_covered_file_and_ref_kinds_it_skips(self):
        self.write("ios/README.md", "# App, documented\n")
        self.write("docs/notes.md", "Notes\n")
        commit = self.commit("Document the app")
        for line in (self.branch(commit), self.branch(commit, self.base_commit, "main"),
                     f"refs/tags/v1 {commit} refs/tags/v1 {ZERO}", f"(delete) {ZERO} refs/heads/old {commit}"):
            with self.subTest(line):
                result = self.push(line)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_bundle_s_package_counts_whatever_checked_paths_holds_but_its_readme_doesnt(self):
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["checkedPaths"] = ["ios"]
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        base = self.commit("Check the whole ios folder")
        self.git("update-ref", "refs/remotes/origin/main", base)
        self.check(check=0)
        source = "Packages/AppTelemetry/Sources/AppTelemetry/Telemetry.swift"
        self.write(source, (self.repo / source).read_text() + "// Changed\n")
        commit = self.commit("Change AppTelemetry")
        refused = self.push(self.branch(commit))
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertIn("feature changes the covered files", refused.stderr)
        self.clear_events()
        self.assertIn("iOS checks passed", self.check("--reuse", check=0).stdout)
        self.assertIn("xcodebuild build", self.steps())
        self.assertEqual(self.push(self.branch(commit)).returncode, 0)
        self.write("Packages/AppTelemetry/README.md", "# AppTelemetry, documented\n")
        commit = self.commit("Document AppTelemetry")
        self.assertIn("already passed for these covered files", self.check("--reuse", check=0).stdout)
        self.assertEqual(self.push(self.branch(commit)).returncode, 0)

    def test_a_sync_only_change_to_every_bundle_file_but_its_production_and_checked_ones_passes(self):
        # A sync-only commit runs no check, so it must change nothing the gate or a pass covers; bin/sync routes a sync
        # of the bundle's production and checked files through the adopter's checks instead.
        self.check(check=0)
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        routed = set(manifest["production"]) | set(manifest.get("checked", []))
        synced = [path for path in manifest["managed"]
                  if (ROOT / "bundles/ios-app/files" / path).is_file() and path not in routed]
        self.assertIn("bin/pre-push-ios", synced)
        for path in synced:
            self.write(path, (self.repo / path).read_text() + "\n")
        commit = self.commit("Sync Project Starter [skip ci]")
        result = self.push(self.branch(commit, self.base_commit, "main"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check("--verify", check=0)

    def test_a_pass_covers_a_new_formatter_once_its_format_step_passes_and_lasts_no_longer(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        self.commit("Name the app")
        self.check(check=0)
        days_ago = (datetime.now(timezone.utc) - timedelta(days=6)).isoformat(timespec="seconds")
        for path in (self.repo / ".git/ios-app-checks").iterdir():
            path.write_text(json.dumps({**json.loads(path.read_text()), "passedAt": days_ago}))
        (earlier,) = self.records()
        self.clear_events()
        for path in ("bin/format-swift", ".swift-format"):
            with self.subTest(path):
                self.write(path, (self.repo / path).read_text() + "\n")
                commit = self.commit(f"Sync {path}")
                found = self.check("--reuse", check=1, FAKE_STATUS_LINT="1",
                                   FAKE_OUTPUT_LINT="ios/App/App.swift:1:1: warning: [Spacing] add a space")
                self.assertIn("1 difference(s) from .swift-format", found.stderr)
                self.check("--verify", check=1)
                self.assertEqual(self.push(self.branch(commit)).returncode, 1)
                self.assertIn("only its format step", self.check("--reuse", check=0).stdout)
                self.check("--verify", check=0)
                self.assertEqual(self.push(self.branch(commit)).returncode, 0)
        self.assertEqual({(record["passedAt"], record["evidence"]) for record in self.records()},
                         {(days_ago, earlier["evidence"])})
        self.assertEqual(set(self.steps()),
                         {"xcodebuild -version", "xcodebuild -checkFirstLaunchStatus", "swift-format lint"})

    def test_a_new_branch_counts_its_changes_from_where_it_left_the_default_branch(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        self.commit("Name the app")
        self.check(check=0)
        self.write("docs/notes.md", "Notes\n")
        commit = self.commit("Add notes")
        self.assertEqual(self.push(self.branch(commit)).returncode, 0)

    def test_passes_on_a_host_without_xcodebuild(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        commit = self.commit("Name the app")
        tools = self.base / "no-xcode"
        shutil.copytree(self.tools, tools, symlinks=True)
        (tools / "xcodebuild").unlink()
        # Only the copied tools, since a Mac's /usr/bin holds xcodebuild.
        result = self.push(self.branch(commit), env={"PATH": str(tools)})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refuses_input_it_cannot_read(self):
        result = self.push("refs/heads/feature not-a-commit refs/heads/feature")
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read the pushed refs", result.stderr)


if __name__ == "__main__":
    unittest.main()
