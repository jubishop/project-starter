"""Exercise bin/format-swift in a fixture adopter with a fake swift-format, and with Xcode's own on the Mac."""

import os
import sys
import unittest

from ios_fixture import Fixture

TESTING = """import AppKit
import Testing

struct KitTests {
  let kit = load()!

  @Test("Opens") func opens() throws {
    let name = kit.name as! String
    #expect(try! kit.open(name) == kit.names.first!)
    // swift-format-ignore: NeverForceUnwrap
    let first = kit.names.first!
    #expect(first == "a!")
  }
}
"""
XCTEST = """import XCTest

@testable import AppKit

final class AppUITests: XCTestCase {
  func testOpens() {
    let kit = try! Kit()
    let name = kit.name as! String
    XCTAssertEqual(name, kit.names.first!)
  }
}
"""


class FormatSwiftTests(Fixture):
    def format(self, *args, **env):
        return self.run_command(str(self.repo / "bin/format-swift"), *args, check=False,
                                env={f"FAKE_{key}": value for key, value in env.items()})

    def test_formats_the_swift_files_git_lists_under_the_lint_roots_in_place(self):
        self.write("ios/App/Untracked.swift", "struct Untracked {}\n")
        self.write(".build/xcode/DerivedData/Generated.swift", "struct Generated {}\n")
        self.write("server/Main.swift", "struct Server {}\n")
        result = self.format()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Formatted 4 Swift files", result.stdout)
        (event,) = self.events("xcrun")
        self.assertEqual(event[1:], ["swift-format", "format", "--in-place", "--parallel", "--configuration",
                                     ".swift-format", "ios/App/App.swift", "ios/App/Untracked.swift",
                                     "ios/AppKit/Package.swift", "ios/AppKit/Sources/AppKit/Kit.swift"])

    def test_check_reports_each_difference_once_with_its_notes_and_fails(self):
        lines = ["ios/App/App.swift:1:1: warning: [Indentation] replace leading whitespace with 2 spaces",
                 "ios/App/App.swift:1:9: note: the rule's explanation",
                 f"{self.repo}/ios/App/App.swift:1:1: warning: [Indentation] replace leading whitespace with 2 spaces",
                 "ios/AppKit/Package.swift:2:1: error: [LineLength] line is too long"]
        result = self.format("--check", OUTPUT_LINT="\n".join(lines), STATUS_LINT="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.splitlines(), [
            lines[0], lines[1], lines[3],
            "format-swift: 2 difference(s) from .swift-format; run bin/format-swift to fix those it can"])
        self.assertEqual(self.events("xcrun")[0][2:4], ["lint", "--strict"])

    def test_check_passes_without_differences_and_fails_when_swift_format_fails_silently(self):
        passed = self.format("--check")
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("Swift format check passed for 3 files", passed.stdout)
        failed = self.format("--check", OUTPUT_LINT="swift-format: crashed", STATUS_LINT="134")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("exited with status 134 without reporting a difference", failed.stderr)

    @unittest.skipIf(sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") == "true",
                     "a hosted runner's Xcode can lag the Mac's")
    def test_check_fails_on_force_unwraps_forced_casts_and_force_tries_in_tests(self):
        self.write("ios/AppKit/Tests/KitTests.swift", TESTING)
        self.write("ios/AppUITests/AppUITests.swift", XCTEST)
        result = self.run_command(str(self.repo / "bin/format-swift"), "--check", check=False,
                                  env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(result.returncode, 1, result.stdout)
        *found, summary = result.stderr.splitlines()
        self.assertEqual(sorted(found), [
            "ios/AppKit/Tests/KitTests.swift:5:13: error: [NeverForceUnwrap] do not force unwrap 'load()'",
            "ios/AppKit/Tests/KitTests.swift:8:16: error: [NeverForceUnwrap] do not force cast to 'String'",
            "ios/AppKit/Tests/KitTests.swift:9:13: error: [NeverUseForceTry] do not use force try",
            "ios/AppKit/Tests/KitTests.swift:9:36: error: [NeverForceUnwrap] do not force unwrap 'kit.names.first'",
            "ios/AppUITests/AppUITests.swift:7:15: error: [NeverUseForceTry] do not use force try",
            "ios/AppUITests/AppUITests.swift:8:16: error: [NeverForceUnwrap] do not force cast to 'String'",
            "ios/AppUITests/AppUITests.swift:9:26: error: [NeverForceUnwrap] do not force unwrap 'kit.names.first'"])
        self.assertIn("7 difference(s)", summary)

    def test_fails_without_swift_files_or_its_rules_and_rejects_other_arguments(self):
        (self.repo / ".swift-format").unlink()
        self.assertIn(".swift-format is missing", self.format().stderr)
        self.git("checkout", "--", ".swift-format")
        self.git("rm", "--quiet", "-r", "ios")
        self.assertIn("no Swift files under the lintRoots setting ios", self.format().stderr)
        self.assertEqual(self.format("--fix").returncode, 2)
        self.assertIn("Usage: bin/format-swift [--check]", self.format("--help").stdout)


if __name__ == "__main__":
    unittest.main()
