"""Check the clip art set, that check-clip-art finds what would break it, how bundle-clip-art builds it into an app, and
that the bundle syncs into an adopter as production code."""

import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
BUNDLE = ROOT / "bundles/clip-art"
PACKAGE = "files/Packages/ClipArt"
PAGE = "docs/clip-art/README.md"
DRAWING = ('<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">'
           '<circle cx="128" cy="128" r="100" fill="#F26B5B"/></svg>\n')
# Stands in for actool: it records its arguments and the catalog it was given, and fills the bundle.
XCRUN = """#!{python}
import json, os, pathlib, shutil, sys
record = pathlib.Path(os.environ["FAKE_ACTOOL"])
calls = json.loads(record.read_text()) if record.exists() else []
record.write_text(json.dumps(calls + [sys.argv[1:]]))
print(os.environ.get("FAKE_ACTOOL_OUTPUT", ""))
pathlib.Path(sys.argv[sys.argv.index("--compile") + 1], "Assets.car").write_text("compiled")
"""


def item(key, category="produce", expires=True, **changes):
    return {"key": key, "name": key.capitalize(), "category": category, "expires": expires, "synonyms": [], **changes}


class ClipArtFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="clip art ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.package = self.work / "bundle" / PACKAGE

    def write_set(self, items, fallback="bag", revision=1):
        """Write a set with a drawing for each item."""
        shutil.rmtree(self.package, ignore_errors=True)
        (self.package / "Drawings").mkdir(parents=True)
        categories = [{"key": "produce", "name": "Produce"}, {"key": "other", "name": "Other"}]
        (self.package / "catalog.json").write_text(json.dumps({"revision": revision, "fallback": fallback,
                                                               "categories": categories, "items": items}))
        for entry in items:
            (self.package / "Drawings" / (entry["key"] + ".svg")).write_text(DRAWING)


class CheckTests(ClipArtFixture):
    def check(self, script=None):
        return subprocess.run([sys.executable, "-B", str(script or BUNDLE / "check-clip-art")], text=True,
                              capture_output=True)

    def test_the_set_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_it_names_each_problem_that_would_break_an_app(self):
        script = self.work / "bundle/check-clip-art"
        bag = item("bag", "other", False)

        def problems(items, **options):
            self.write_set(items, **options)
            shutil.copy2(BUNDLE / "check-clip-art", script)
            result = self.check(script)
            self.assertEqual(result.returncode, 1 if result.stderr else 0)
            return result.stderr.replace("clip-art: ", "").splitlines()

        self.assertEqual(problems([item("apples"), bag]), [])
        unmarked = item("pears")
        del unmarked["expires"]
        self.assertIn("item 2 must be an object with exactly key, name, category, expires, and synonyms",
                      problems([item("apples"), unmarked, bag]))
        for expected, items in (
                ("item apples's expires must be true or false", [item("apples", expires="yes"), bag]),
                ("the fallback bag shows for anything, so its expires must be false",
                 [item("apples"), item("bag", "other")]),
                ("item apples is out of order: group items in the categories' order, by key in each",
                 [item("pears"), item("apples"), bag]),
                (f"item {'a' * 61}'s key is longer than 60 characters, which Groceries can't sync",
                 [item("a" * 61), bag])):
            with self.subTest(expected):
                self.assertEqual(problems(items), [expected])
        self.assertEqual(problems([item("apples"), bag], fallback="sack"), ["the fallback 'sack' isn't an item"])
        for revision in (0, True, "2"):
            with self.subTest(revision=revision):
                self.assertEqual(problems([item("apples"), bag], revision=revision),
                                 ["the revision must be a whole number from 1"])

        self.write_set([item("apples"), bag])
        drawings = self.package / "Drawings"
        (drawings / "bag.svg").rename(drawings / "sack.svg")
        (drawings / "apples.svg").write_text(DRAWING.replace("<circle", '<image href="apple.png"/><circle'))
        self.assertEqual(self.check(script).stderr.replace("clip-art: ", "").splitlines(), [
            "item bag has no drawing Drawings/bag.svg", "Drawings/sack.svg isn't an item's drawing",
            "apples.svg uses the element image, which the style guide doesn't allow",
            "apples.svg's href 'apple.png' must refer to an ID in the drawing"])

    def release(self, tag, items, **options):
        """Commit a set and tag it as a release."""
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.write_set(items, **options)
        for args in (("init", "--quiet"), ("add", "--all"),
                     ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet",
                      "--message", tag), ("tag", tag)):
            subprocess.run(["git", *args], cwd=self.work, env=env, check=True)

    def test_a_key_the_latest_release_has_must_stay(self):
        script = self.work / "bundle/check-clip-art"
        bag = item("bag", "other", False)
        self.release("v4.9.0", [item("apples"), item("pears"), bag])
        self.release("v4.10.0", [item("apples"), bag], revision=2)
        shutil.copy2(BUNDLE / "check-clip-art", script)
        self.write_set([item("plums"), item("red-apples"), bag], revision=3)
        self.assertEqual(self.check(script).stderr,
                         "clip-art: item apples is gone since v4.10.0; keep it and its key, which apps store\n")
        self.write_set([item("apples", name="Red apples"), item("plums"), bag], revision=3)
        self.assertEqual(self.check(script).stderr, "")

    def test_a_set_changed_since_the_latest_release_needs_a_higher_revision(self):
        script = self.work / "bundle/check-clip-art"
        bag = item("bag", "other", False)
        self.release("v4.9.0", [item("apples"), bag], revision=9)
        self.release("v4.10.0", [item("apples"), bag], revision=10)
        shutil.copy2(BUNDLE / "check-clip-art", script)
        changed = "clip-art: the set changed since v4.10.0, so raise the revision to 11\n"
        for expected, items, revision in (
                ("", [item("apples"), bag], 10),
                # As when only the matching gets better.
                ("", [item("apples"), bag], 11),
                ("clip-art: the revision was 10 in v4.10.0 and never goes down\n", [item("apples"), bag], 9),
                (changed, [item("apples"), item("pears"), bag], 10),
                (changed, [item("apples", synonyms=["gala"]), bag], 10),
                ("", [item("apples"), item("pears"), bag], 11)):
            with self.subTest(expected, revision=revision):
                self.write_set(items, revision=revision)
                self.assertEqual(self.check(script).stderr, expected)


class BuildTests(ClipArtFixture):
    def setUp(self):
        super().setUp()
        self.write_set([item("apples"), item("bag", "other", False)])
        shutil.copy2(BUNDLE / PACKAGE / "bundle-clip-art", self.package)
        tools = self.work / "tools"
        tools.mkdir()
        (tools / "xcrun").write_text(XCRUN.format(python=sys.executable))
        (tools / "xcrun").chmod(0o755)
        self.calls = self.work / "actool.json"
        self.built = self.work / "products/App.app/ClipArt.bundle"
        # What Xcode gives an app target's build phase.
        self.env = {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "FAKE_ACTOOL": str(self.calls),
                    "DERIVED_FILE_DIR": str(self.work / "derived"), "TARGET_BUILD_DIR": str(self.work / "products"),
                    "UNLOCALIZED_RESOURCES_FOLDER_PATH": "App.app", "PLATFORM_NAME": "iphonesimulator",
                    "IPHONEOS_DEPLOYMENT_TARGET": "27.0", "TARGETED_DEVICE_FAMILY": "1",
                    "PRODUCT_BUNDLE_IDENTIFIER": "com.example.App", "XCODE_PRODUCT_BUILD_VERSION": "27C47"}

    def build(self, **env):
        return subprocess.run([sys.executable, "-B", str(self.package / "bundle-clip-art")], text=True,
                              capture_output=True, env={**self.env, **env})

    def devices(self):
        call = json.loads(self.calls.read_text())[-1]
        return [call[index + 1] for index, argument in enumerate(call) if argument == "--target-device"]

    def test_it_builds_the_catalog_and_every_drawing_at_a_small_size_into_the_app(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.built / "catalog.json").read_bytes(), (self.package / "catalog.json").read_bytes())
        self.assertTrue((self.built / "Assets.car").exists())
        self.assertEqual(plistlib.loads((self.built / "Info.plist").read_bytes())["CFBundleIdentifier"],
                         "com.example.App.ClipArt")
        images = self.work / "derived/ClipArt.xcassets/apples.imageset"
        self.assertIn('width="64" height="64" viewBox="0 0 256 256"', (images / "apples.svg").read_text())
        self.assertTrue(json.loads((images / "Contents.json").read_text())["properties"]
                        ["preserves-vector-representation"])
        self.assertEqual(self.devices(), ["iphone"])

    def test_it_builds_for_each_device_family_the_app_supports(self):
        self.assertEqual(self.build(TARGETED_DEVICE_FAMILY="1,2").returncode, 0)
        self.assertEqual(self.devices(), ["iphone", "ipad"])

    def test_it_builds_again_only_after_a_change(self):
        for change, builds in ((lambda: None, 1), (lambda: None, 1),
                               (lambda: (self.package / "Drawings/apples.svg").write_text(DRAWING + "\n"), 2),
                               (lambda: self.env.update(TARGETED_DEVICE_FAMILY="1,2"), 3),
                               (lambda: shutil.rmtree(self.built), 4)):
            change()
            result = self.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(json.loads(self.calls.read_text())), builds)

    @unittest.skipIf(sys.platform != "darwin" or os.environ.get("GITHUB_ACTIONS") == "true",
                     "a hosted runner's Xcode can lag the Mac's")
    def test_xcode_compiles_every_drawing_in_the_set(self):
        shutil.rmtree(self.package)
        shutil.copytree(BUNDLE / PACKAGE, self.package)
        result = self.build(PATH=os.environ["PATH"], TARGETED_DEVICE_FAMILY="1,2")
        self.assertEqual(result.returncode, 0, result.stderr)
        compiled = json.loads(subprocess.run(["xcrun", "assetutil", "--info", str(self.built / "Assets.car")],
                                             check=True, capture_output=True, text=True).stdout)
        drawings = {path.stem for path in (self.package / "Drawings").iterdir()}
        self.assertEqual(drawings - {asset.get("Name") for asset in compiled}, set())

    def test_a_warning_from_actool_fails_the_build_and_the_next_one_tries_again(self):
        failed = self.build(FAKE_ACTOOL_OUTPUT="warning: apples.svg has no size")
        self.assertEqual(failed.returncode, 1)
        # Xcode shows a line that starts with error: as the build's error.
        self.assertTrue(failed.stderr.startswith("error: actool couldn't compile the clip art:\n"), failed.stderr)
        self.assertIn("apples.svg has no size", failed.stderr)
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(len(json.loads(self.calls.read_text())), 2)


class SyncTests(ClipArtFixture):
    def test_it_syncs_what_an_app_builds_from_as_production_code(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        repo = self.work / "adopter"

        def run(*command, check=True):
            return subprocess.run(command, cwd=repo, env=env, check=check, text=True, capture_output=True)

        repo.mkdir()
        run("git", "init", "--quiet")
        run(str(ROOT / "bin/sync"), "--init", "--bundle", "clip-art", "--ref", "WORKTREE", str(repo))
        manifest = json.loads((repo / ".project-starter.json").read_text())
        catalog = json.loads((repo / "Packages/ClipArt/catalog.json").read_text())
        built = {"Package.swift", "bundle-clip-art", "catalog.json",
                 *("Drawings/" + entry["key"] + ".svg" for entry in catalog["items"]),
                 *("Sources/ClipArt/" + path.name for path in (BUNDLE / PACKAGE / "Sources/ClipArt").iterdir())}
        self.assertEqual(set(manifest["production"]), {"Packages/ClipArt/" + path for path in built})
        self.assertTrue(os.access(repo / "Packages/ClipArt/bundle-clip-art", os.X_OK))
        # The bundle's page, whose steps an adopter takes, is what its docs index must link.
        unlinked = run("bin/check", "--documents-only", check=False)
        self.assertIn(PAGE + ": active page missing from docs/README.md", unlinked.stderr)
        index = repo / "docs/README.md"
        index.write_text(index.read_text() + "- [Clip art](clip-art/README.md): the shared set.\n")
        run("bin/check", "--documents-only")


if __name__ == "__main__":
    unittest.main()
