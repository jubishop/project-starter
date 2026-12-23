"""Check that the ios-app bundle's .gitignore lines hide Swift and Xcode output in an adopter, and only that."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ios_fixture import HANG_GUARD

ROOT = Path(__file__).resolve().parents[3]
# Output that Swift packages, SourceKit-LSP, Xcode, and the bundle's xcodebuild commands write, including the
# Package.resolved that resolving the bundle's AppTelemetry package writes beside it.
OUTPUT = [".build/index-build/index.db", ".build/xcode/Build/Products/Debug-iphonesimulator/App.app/App",
          "ios/AppKit/.build/debug/AppKit.build/output", "ios/AppKit/.swiftpm/xcode/package.xcworkspace/contents",
          "ios/App.xcodeproj/xcuserdata/me.xcuserdatad/xcschemes/xcschememanagement.plist",
          "ios/App.xcodeproj/project.xcworkspace/xcuserdata/me.xcuserdatad/UserInterfaceState.xcuserstate",
          "Packages/AppTelemetry/Package.resolved"]
# Source an app keeps, including a folder named build that an unanchored build/ line would hide and the app's own
# Package.resolved files, which an unanchored Package.resolved line would hide.
SOURCE = ["ios/App.xcodeproj/project.pbxproj", "ios/App.xcodeproj/xcshareddata/xcschemes/App.xcscheme",
          "ios/App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved",
          "ios/AppKit/Package.swift", "ios/AppKit/Package.resolved", "ios/AppKit/Sources/AppKit/build/Builder.swift",
          "build/notes.txt"]


class GitignoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ios-app gitignore ")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name).resolve()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1",
                        GIT_AUTHOR_NAME="Bundle test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Bundle test", GIT_COMMITTER_EMAIL="test@example.invalid")
        # Only the adopter's own ignore rules: without a global config, Git still reads ~/.config/git/ignore.
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.excludesFile", GIT_CONFIG_VALUE_0=os.devnull)

    def run_command(self, *args):
        result = subprocess.run(args, cwd=self.repo, env=self.env, text=True, capture_output=True, timeout=HANG_GUARD)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result.stdout

    def untracked(self):
        return set(self.run_command("git", "ls-files", "--others", "--exclude-standard").splitlines())

    def test_an_adopter_ignores_swift_and_xcode_output_until_it_removes_the_bundle(self):
        self.run_command("git", "init", "-b", "main")
        self.run_command(str(ROOT / "bin/sync"), "--init", "--ref", "WORKTREE", "--bundle", "ios-app", str(self.repo))
        self.run_command("git", "add", "-A")
        self.run_command("git", "commit", "-m", "Adopt with the ios-app bundle")
        for relative in OUTPUT + SOURCE:
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")
        self.assertEqual(self.untracked(), set(SOURCE))
        self.run_command("git", "add", "-A")
        self.run_command("git", "commit", "-m", "Add the app")

        self.run_command(str(ROOT / "bin/sync"), "--ref", "WORKTREE", "--remove-bundle", "ios-app", str(self.repo))
        self.assertEqual(self.untracked(), set(OUTPUT))
        self.assertEqual((self.repo / ".gitignore").read_text(), (ROOT / "starter/.gitignore").read_text())


if __name__ == "__main__":
    unittest.main()
