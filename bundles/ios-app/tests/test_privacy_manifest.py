"""Check that the AppTelemetry package's privacy manifest declares each required-reason API its sources use.

App Store Connect refuses an app that uses one of these APIs without declaring why. APIS holds the ones Apple lists for
each category, as of 2026-12-23, and the reasons it offers apps:
https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitype
"""

from pathlib import Path
import plistlib
import re
import unittest

SOURCES = Path(__file__).resolve().parents[1] / "files/Packages/AppTelemetry/Sources/AppTelemetry"
CATEGORY = "NSPrivacyAccessedAPICategory"
APIS = {
    "FileTimestamp": (
        {"DDA9.1", "C617.1", "3B52.1"},
        ("creationDate", "creationDateKey", "modificationDate", "contentModificationDateKey", "fileModificationDate",
         "stat(", "fstat(", "fstatat(", "lstat(", "getattrlist(", "getattrlistbulk(", "fgetattrlist(",
         "getattrlistat(")),
    "SystemBootTime": ({"35F9.1", "8FFB.1", "3D61.1"}, ("systemUptime", "mach_absolute_time")),
    "DiskSpace": (
        {"85F4.1", "E174.1", "7D9E.1", "B728.1"},
        ("volumeAvailableCapacityKey", "volumeAvailableCapacityForImportantUsageKey",
         "volumeAvailableCapacityForOpportunisticUsageKey", "volumeTotalCapacityKey", "systemFreeSize", "systemSize",
         "statfs(", "statvfs(", "fstatfs(", "fstatvfs(", "getattrlist(", "fgetattrlist(", "getattrlistat(")),
    "ActiveKeyboards": ({"3EC4.1", "54BD.1"}, ("activeInputModes",)),
    "UserDefaults": ({"CA92.1", "1C8F.1", "AC6B.1"}, ("UserDefaults", "AppStorage")),
}


def used_categories(swift):
    """Return the categories whose APIs Swift code uses. A line that is only a comment uses none."""
    code = re.sub(r"(?m)^\s*//.*", "", swift)
    return {category for category, (_, names) in APIS.items()
            if any(re.search(r"\b" + re.escape(name) + (r"" if name.endswith("(") else r"\b"), code) for name in names)}


class PrivacyManifest(unittest.TestCase):
    def test_the_manifest_declares_each_required_reason_api_the_sources_use(self):
        manifest = plistlib.loads((SOURCES / "PrivacyInfo.xcprivacy").read_bytes())
        declared = {entry["NSPrivacyAccessedAPIType"].removeprefix(CATEGORY): entry["NSPrivacyAccessedAPITypeReasons"]
                    for entry in manifest["NSPrivacyAccessedAPITypes"]}
        used = set().union(*(used_categories(path.read_text()) for path in SOURCES.rglob("*.swift")))
        self.assertEqual(set(declared), used)
        for category, reasons in declared.items():
            self.assertTrue(reasons and set(reasons) <= APIS[category][0], (category, reasons))
        self.assertEqual((manifest["NSPrivacyTracking"], manifest["NSPrivacyTrackingDomains"]), (False, []))

    def test_the_scan_finds_each_category(self):
        for category, code in {
            "FileTimestamp": "var info = stat()", "SystemBootTime": "ProcessInfo.processInfo.systemUptime",
            "DiskSpace": "url.resourceValues(forKeys: [.volumeTotalCapacityKey])",
            "ActiveKeyboards": "UITextInputMode.activeInputModes", "UserDefaults": "UserDefaults.standard",
        }.items():
            with self.subTest(category=category):
                self.assertEqual(used_categories("  let found = " + code + "\n"), {category})
        # Apple lists this one under two categories.
        self.assertEqual(used_categories("  getattrlist(path, &list, &buffer, size, 0)\n"),
                         {"FileTimestamp", "DiskSpace"})
        self.assertEqual(used_categories("  // UserDefaults keeps nothing here.\n  let state = status(of: item)\n"),
                         set())


if __name__ == "__main__":
    unittest.main()
