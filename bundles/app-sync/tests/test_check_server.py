"""Exercise bin/check-server in an adopter of both the app-sync and ios-app bundles, with the ios-app tests' fake tools and
a swift whose build of a product makes the program that the file SERVER names."""

import fcntl
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.append(str(ROOT / "bundles/ios-app/tests"))
from ios_fixture import EMPTIED_CACHE, FAKE, HANG_GUARD, SETTINGS as IOS_SETTINGS, write_tool  # noqa: E402
from test_build_slot import BuildSlots  # noqa: E402
from test_server_commands import SETTINGS as SYNC_SETTINGS  # noqa: E402

SWIFT = r'''
import os, sys
from pathlib import Path
if "--product" in sys.argv:
    folder = Path(sys.argv[sys.argv.index("--scratch-path") + 1], "debug")
    if "--show-bin-path" in sys.argv:
        print(folder)
        sys.exit()
    folder.mkdir(parents=True, exist_ok=True)
    made = folder / sys.argv[sys.argv.index("--product") + 1]
    made.write_text(Path(os.environ["SERVER"]).read_text())
    made.chmod(0o755)
''' + FAKE
# Stands in for bin/smoke-server where a test runs it often: it needs only the program it is given, and the build slot
# free, which FAKE_BUILD_SLOT names. It adds a line to the file that SYNCS names, as a sync meanwhile could.
SMOKE = """import fcntl, os, sys
if not os.access(sys.argv[1], os.X_OK):
    sys.exit("no program")
with open(os.environ["FAKE_BUILD_SLOT"]) as slot:
    fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
if "SYNCS" in os.environ:
    with open(os.environ["SYNCS"], "a") as synced:
        synced.write("\\n")
"""
STEPS = ("==> Server build", "==> Server smoke test")


class CheckServerTests(BuildSlots):
    settings = {**IOS_SETTINGS, "packageTests": ["backend"], "checkedPaths": ["ios", "backend"]}

    def prepare(self):
        super().prepare()
        write_tool(self.tools, "swift", SWIFT)
        server = write_tool(self.base, "server", f"import sys\nsys.path.append({str(ROOT / 'tests')!r})\n"
                            + (ROOT / "bundles/app-sync/tests/fake_server.py").read_text())
        self.env["SERVER"] = str(server)
        # Sync refuses uncommitted changes.
        self.commit("Adopt the ios-app bundle first")
        self.sync("--bundle", "app-sync")
        self.set_sync(SYNC_SETTINGS)
        # The server builds on AppSync only through the shared package.
        self.write("backend/Package.swift", '// .package(path: "../gone")\n.package(name: "Shared", path: "../shared")\n')
        self.write("backend/Package.resolved", "1.0.0\n")
        self.write("shared/Package.swift", '.package(path: "../Packages/AppSync")\n')

    def set_sync(self, settings, **manifest):
        path = self.repo / ".project-starter.json"
        found = {**json.loads(path.read_text()), **manifest}
        found["bundles"]["app-sync"] = settings
        path.write_text(json.dumps(found, indent=2) + "\n")

    def check_server(self, *command, check=0, **env):
        self.clear_events()
        result = self.run_command(str(self.repo / "bin/check-server"), *command, check=False, env=env)
        self.assertEqual(result.returncode, check, (result.stdout, result.stderr))
        return result

    def assert_runs(self, ran, **env):
        """Run the check and report whether it built the server and ran its smoke test, returning its output."""
        output = self.check_server(**env).stdout
        for step in STEPS:
            (self.assertIn if ran else self.assertNotIn)(step, output)
        self.assertEqual(bool(self.events("swift")), ran)
        return output

    def test_a_pass_is_reused_until_something_it_covers_changes(self):
        self.write("bin/smoke-server", SMOKE)
        commit = self.commit("Stand in for the smoke test")
        self.assert_runs(True)
        self.write("ios/App/App.swift", "struct App { let name = 1 }\n")
        self.write("backend/README.md", "# Server\n")
        for path in ("bin/format-swift", ".swift-format"):
            self.write(path, (self.repo / path).read_text() + "\n")
        self.set_sync(SYNC_SETTINGS, version="99.0.0")
        self.commit("Change what the server doesn't read, and sync")
        self.assertRegex(self.assert_runs(False), r"already passed .* with Xcode 27\.0 .*; macOS 27\.0 at "
                                                  rf"\d{{4}}-\d\d-\d\dT.*, in .* at commit {commit[:12]}\.")
        changed = {**SYNC_SETTINGS, "smokeTest": {**SYNC_SETTINGS["smokeTest"], "environment": {"CHORES_OWNER": "Ann"}}}
        for name, change in (
                ("the server", lambda: self.write("backend/Sources/main.swift", "// Changed\n")),
                ("a package it builds on", lambda: self.write("Packages/AppSync/Sources/AppSync/New.swift", "\n")),
                ("the smoke test", lambda: self.write("bin/smoke-server", SMOKE + "\n")),
                ("its settings", lambda: self.set_sync(changed))):
            with self.subTest(changed=name):
                change()
                self.assertIn("This pass is not recorded", self.assert_runs(True))
                self.commit(f"Change {name}")
                self.assert_runs(True)
                self.assert_runs(False)
        self.assert_runs(True, FAKE_XCODE="Xcode 27.1\nBuild version 27B1")
        self.assert_runs(True, FAKE_MACOS="27.1")

    def test_a_check_whose_scripts_changed_neither_reuses_nor_records_a_pass_of_the_old_ones(self):
        self.write("bin/smoke-server", SMOKE)
        self.commit("Stand in for the smoke test")
        script = self.repo / "bin/check-swift-results"
        self.assertIn("This pass is not recorded", self.assert_runs(True, SYNCS=str(script)))
        self.git("checkout", "--", str(script))
        with (self.repo / ".git/ios-app-check.lock").open("a") as checkout:
            fcntl.flock(checkout, fcntl.LOCK_EX)
            process, output = self.start_command(str(self.repo / "bin/check-server"), "echo", "then", "this")
            self.wait_for_text(output, "Waiting for the other run in this checkout", process)
            # A worktree that keeps the earlier scripts passes meanwhile.
            other = self.base / "other"
            self.git("worktree", "add", "--quiet", "--detach", str(other))
            self.run_command(str(other / "bin/check-server"), cwd=other)
            script.write_text(script.read_text() + "# Stricter\n")
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertNotIn("already passed", output.read_text())
        self.assertIn("passed its smoke test", output.read_text())
        self.assertTrue(output.read_text().endswith("then this\n"), output.read_text())
        self.assert_runs(False)

    def test_the_ios_check_it_becomes_builds_on_the_server_it_smoke_tested(self):
        # The full manifest cache that the build empties is no warning, for which the tests would build from scratch.
        output = self.check_server("bin/check-ios", "--landing", "--reuse", FAKE_BUILT_SWIFT=EMPTIED_CACHE).stdout
        self.assertIn("passed its smoke test", output)
        self.assertIn("iOS checks passed", output)
        self.assertNotIn("from scratch", output)
        built, tested = self.events("swift")
        self.assertEqual((built[1], tested[1]), ("build", "test"))
        for option in ("--package-path", "--scratch-path", "-Xswiftc"):
            self.assertEqual(built[built.index(option) + 1], tested[tested.index(option) + 1])
        # Each check waits for one slot, outside its steps' time limits.
        self.assertEqual([call[1] for call in self.taken()], ["bin/check-server", "bin/check-ios"])
        served = (self.repo / ".build/xcode/check-server/smoke-test.log").read_text()
        self.assertIn("The server binary passed its smoke test.", served)

    def test_a_build_warning_or_a_failed_smoke_test_fails_every_run_and_records_no_pass(self):
        warning = "ld: warning: search path '/example' not found"
        for _ in range(2):
            failed = self.check_server("touch", "ran", check=1, FAKE_BUILT_SWIFT=warning)
            self.assertIn(f"{warning}\nServer build reported 1 warning(s)", failed.stderr)
        self.assertIn("since a build there printed a warning", failed.stdout)
        Path(self.env["SERVER"]).write_text("#!/bin/sh\necho 'CHORES_OWNER is required.'\nexit 1\n")
        for _ in range(2):
            failed = self.check_server("touch", "ran", check=1)
            self.assertIn("CHORES_OWNER is required.", failed.stderr)
            self.assertIn("Server smoke test failed with status 1", failed.stderr)
        self.assertEqual(self.records(), [])
        self.assertFalse((self.repo / "ran").exists())


if __name__ == "__main__":
    import unittest
    unittest.main()
