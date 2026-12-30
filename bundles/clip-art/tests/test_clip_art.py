"""Check the clip art sets, that check-clip-art finds what would break them, how bundle-clip-art builds an app's into it,
and that the bundle syncs the sets an adopter chooses, as production code."""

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
SETS = "choices/sets"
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


CATEGORIES = [{"key": "produce", "name": "Produce"}, {"key": "other", "name": "Other"}]


def write_drawings(package, items):
    (package / "Drawings").mkdir(parents=True)
    for entry in items:
        (package / "Drawings" / (entry["key"] + ".svg")).write_text(DRAWING)


class ClipArtFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="clip art ")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()

    def git_env(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        return {**env, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


class CheckTests(ClipArtFixture):
    BAG = item("bag", "other", False)

    def setUp(self):
        super().setUp()
        self.bundle = self.work / "bundle"
        self.script = self.bundle / "check-clip-art"

    def write_sets(self, revision=1, **sets):
        """Write the named sets, each a list of its items, or a dict that also changes its catalog, with a drawing for
        each item."""
        shutil.rmtree(self.bundle, ignore_errors=True)
        (self.bundle / PACKAGE).mkdir(parents=True)
        (self.bundle / PACKAGE / "catalog.json").write_text(json.dumps({"revision": revision}))
        for name, catalog in sets.items():
            catalog = catalog if isinstance(catalog, dict) else {"items": catalog}
            used = {entry["category"] for entry in catalog["items"]}
            catalog = {"categories": [entry for entry in CATEGORIES if entry["key"] in used], **catalog}
            package = self.package(name)
            write_drawings(package, catalog["items"])
            (package / "catalog.json").write_text(json.dumps(catalog))
        shutil.copy2(BUNDLE / "check-clip-art", self.script)

    def package(self, name):
        return self.bundle / SETS / name / "Packages/ClipArt"

    def check(self, script=None):
        return subprocess.run([sys.executable, "-B", str(script or self.script)], text=True, capture_output=True,
                              env=self.git_env())

    def problems(self):
        result = self.check()
        self.assertEqual(result.returncode, 1 if result.stderr else 0)
        return [line.removeprefix("clip-art: ") for line in result.stderr.splitlines()]

    def test_the_sets_pass(self):
        result = self.check(BUNDLE / "check-clip-art")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_it_names_each_problem_in_a_set_that_would_break_an_app(self):
        food = {"fallback": "bag", "shopping": True, "items": [item("apples"), self.BAG]}
        self.write_sets(food=food)
        self.assertEqual(self.problems(), [])
        # A set may have no fallback, or nothing yet.
        self.write_sets(food=[item("apples")], places=[])
        self.assertEqual(self.problems(), [])
        unmarked = item("pears")
        del unmarked["expires"]
        self.write_sets(food=[item("apples"), unmarked, self.BAG])
        self.assertIn("food: item 2 must be an object with exactly key, name, category, expires, and synonyms",
                      self.problems())
        for expected, catalog in (
                ("item apples's expires must be true or false", [item("apples", expires="yes"), self.BAG]),
                ("the fallback bag shows for anything, so its expires must be false",
                 {**food, "items": [item("apples"), item("bag", "other")]}),
                ("the fallback 'sack' isn't an item", {**food, "fallback": "sack"}),
                ("shopping must be true, or left out", {**food, "shopping": "yes"}),
                ("catalog.json must be an object of categories, items, and at most fallback and shopping",
                 {**food, "revision": 1, "items": []}),
                ("item apples is out of order: group items in the categories' order, by key in each",
                 [item("pears"), item("apples"), self.BAG]),
                (f"item {'a' * 61}'s key is longer than 60 characters, which Groceries can't sync",
                 [item("a" * 61), self.BAG])):
            with self.subTest(expected):
                self.write_sets(food=catalog)
                self.assertEqual(self.problems(), ["food: " + expected])
        for revision in (0, True, "2"):
            with self.subTest(revision=revision):
                self.write_sets(revision, food=food)
                self.assertEqual(self.problems(),
                                 [PACKAGE + "/catalog.json must hold only the revision, a whole number from 1"])

        self.write_sets(food=food)
        drawings = self.package("food") / "Drawings"
        (drawings / "bag.svg").rename(drawings / "sack.svg")
        (drawings / "apples.svg").write_text(DRAWING.replace("<circle", '<image href="apple.png"/><circle'))
        self.assertEqual(self.problems(), [
            "food: item bag has no drawing Drawings/bag.svg", "food: Drawings/sack.svg isn't an item's drawing",
            "food: apples.svg uses the element image, which the style guide doesn't allow",
            "food: apples.svg's href 'apple.png' must refer to an ID in the drawing"])

    def test_two_drawings_in_a_set_cannot_list_the_same_name(self):
        def check(*synonyms, home=()):
            self.write_sets(food=[item("crepes", synonyms=list(synonyms)), item("jalapenos", name="Jalapeños"),
                                  item("mint"), self.BAG], home=[item("mops", "other", False, synonyms=list(home))])
            return self.problems()

        for synonym, other in (("mint", "mint"), ("jalapenos", "jalapenos"), ("ja la-peños", "jalapenos")):
            with self.subTest(synonym):
                self.assertEqual(check(synonym),
                                 [f"food: items crepes and {other} both list {other}, so nothing tells them apart"])
        # Matching tells a plural from its singular, an app's order of sets two sets' drawings, and one drawing may
        # list a name twice.
        self.assertEqual(check("mints", "jalapeno", "crêpes", home=["mint"]), [])

    def test_sets_an_app_takes_together_cannot_clash(self):
        self.write_sets(food=[item("apples"), self.BAG], home=[item("mops", "other", False)])
        self.assertEqual(self.problems(), [])
        self.write_sets(food=[item("apples"), self.BAG], home=[item("bag", "other", False)])
        self.assertEqual(self.problems(), ["item bag is in food too; a drawing belongs to one set"])
        self.write_sets(food=[self.BAG], home={"categories": [{"key": "other", "name": "The rest"}],
                                               "items": [item("mops", "other", False)]})
        self.assertEqual(self.problems(), ["category other is 'The rest' in home and 'Other' in food"])

    def release(self, tag, revision, **sets):
        """Commit the sets and tag them as a release."""
        self.write_sets(revision, **sets)
        for args in (("init", "--quiet"), ("add", "--all"),
                     ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet",
                      "--message", tag), ("tag", tag)):
            subprocess.run(["git", *args], cwd=self.work, env=self.git_env(), check=True)

    def test_a_key_the_latest_release_has_must_stay_in_its_set(self):
        self.release("v4.9.0", 1, food=[item("apples"), item("pears"), self.BAG], home=[])
        self.release("v4.10.0", 2, food=[item("apples"), self.BAG], home=[])
        self.write_sets(3, food=[item("plums"), item("red-apples"), self.BAG], home=[])
        self.assertEqual(self.problems(), ["item apples is gone since v4.10.0; keep it and its key, which apps store"])
        self.write_sets(3, food=[item("apples")], home=[self.BAG])
        self.assertEqual(self.problems(),
                         ["item bag was in food in v4.10.0; keep it there, for apps that take only that set"])
        self.write_sets(3, food=[item("apples", name="Red apples"), item("plums"), self.BAG], home=[])
        self.assertEqual(self.problems(), [])

    def test_a_set_changed_since_the_latest_release_needs_a_higher_revision(self):
        food = [item("apples"), self.BAG]
        self.release("v4.9.0", 9, food=food)
        self.release("v4.10.0", 10, food=food, home=[])
        changed = ["a set changed since v4.10.0, so raise the revision to 11"]
        for expected, revision, sets in (
                ([], 10, {}),
                # As when only the matching gets better.
                ([], 11, {}),
                (["the revision was 10 in v4.10.0 and never goes down"], 9, {}),
                (changed, 10, {"food": [item("apples"), item("pears"), self.BAG]}),
                (changed, 10, {"food": [item("apples", synonyms=["gala"]), self.BAG]}),
                (changed, 10, {"food": {"fallback": "bag", "items": food}}),
                (changed, 10, {"home": [item("mops", "other", False)]}),
                (changed, 10, {"places": []}),
                ([], 11, {"home": [item("mops", "other", False)]})):
            with self.subTest(expected, revision=revision, sets=sets):
                self.write_sets(revision, **{"food": food, "home": [], **sets})
                self.assertEqual(self.problems(), expected)


class BuildTests(ClipArtFixture):
    def setUp(self):
        super().setUp()
        # What sync gives an app: its sets' drawings, and one catalog of them.
        self.package = self.work / "app/Packages/ClipArt"
        items = [item("apples"), item("bag", "other", False)]
        write_drawings(self.package, items)
        (self.package / "catalog.json").write_text(json.dumps({"revision": 1, "fallback": "bag",
                                                               "categories": CATEGORIES, "items": items}))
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
    def test_xcode_compiles_every_drawing_in_the_sets(self):
        for path in (BUNDLE / SETS).glob("*/Packages/ClipArt/Drawings/*.svg"):
            shutil.copy2(path, self.package / "Drawings")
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
    def setUp(self):
        super().setUp()
        self.repo = self.work / "adopter"
        self.repo.mkdir()
        self.run_command("git", "init", "--quiet")

    def run_command(self, *command, check=True):
        env = {**self.git_env(), "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
               "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        result = subprocess.run(command, cwd=self.repo, env=env, text=True, capture_output=True)
        if check:
            self.assertEqual(result.returncode, 0, (command, result.stdout, result.stderr))
        return result

    def sync(self, *args, check=True):
        return self.run_command(str(ROOT / "bin/sync"), *args, "--ref", "WORKTREE", str(self.repo), check=check)

    def manifest(self):
        return json.loads((self.repo / ".project-starter.json").read_text())

    def choose(self, sets):
        """Have the adopter record its sets and sync them, and return its catalog."""
        manifest = self.manifest()
        manifest["bundles"]["clip-art"] = {"sets": sets}
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.commit()
        self.sync()
        self.commit()
        return self.catalog()

    def commit(self):
        self.run_command("git", "add", "--all")
        self.run_command("git", "commit", "--quiet", "--allow-empty", "--message", "Change")

    def catalog(self):
        return json.loads((self.repo / "Packages/ClipArt/catalog.json").read_text())

    def built(self, catalog):
        """Return the paths an app builds from, given its catalog, as production code."""
        return {"Packages/ClipArt/" + path for path in (
            "Package.swift", "bundle-clip-art", "catalog.json",
            *("Drawings/" + entry["key"] + ".svg" for entry in catalog["items"]),
            *("Sources/ClipArt/" + path.name for path in (BUNDLE / PACKAGE / "Sources/ClipArt").iterdir()))}

    def test_it_syncs_what_an_app_builds_from_as_production_code(self):
        adopted = self.sync("--init", "--bundle", "clip-art").stdout
        # Until the app chooses, it has every set.
        self.assertIn("the clip-art bundle syncs every choice of its setting sets", adopted)
        self.assertEqual(set(self.manifest()["production"]), self.built(self.catalog()))
        # The output leaves room for what the reader needs, such as that setting, by counting the drawings.
        drawings = len(self.catalog()["items"])
        self.assertIn(f"  production: Packages/ClipArt/Drawings/ ({drawings} files), Packages/ClipArt/Package.swift, ",
                      adopted)
        self.assertNotIn(".svg", adopted)
        self.assertTrue(os.access(self.repo / "Packages/ClipArt/bundle-clip-art", os.X_OK))
        # The bundle's page, whose steps an adopter takes, is what its docs index must link.
        unlinked = self.run_command("bin/check", "--documents-only", check=False)
        self.assertIn(PAGE + ": active page missing from docs/README.md", unlinked.stderr)
        index = self.repo / "docs/README.md"
        index.write_text(index.read_text() + "- [Clip art](clip-art/README.md): the shared set.\n")
        self.run_command("bin/check", "--documents-only")

    def test_an_app_gets_only_the_sets_it_names(self):
        sets = {path.parents[2].name: json.loads(path.read_text())
                for path in (BUNDLE / SETS).glob("*/Packages/ClipArt/catalog.json")}

        def keys(*names, field="items"):
            return {entry["key"] for name in names for entry in sets[name][field]}

        self.sync("--init", "--bundle", "clip-art")
        for chosen, fallback in ((["household"], None), (["groceries", "household"], "grocery-bag"),
                                 (["groceries"], "grocery-bag"), (["household", "groceries"], "grocery-bag"),
                                 (["universal", "household"], "checklist")):
            with self.subTest(chosen=chosen):
                catalog = self.choose(chosen)
                drawings = {path.stem for path in (self.repo / "Packages/ClipArt/Drawings").iterdir()}
                self.assertEqual(drawings, keys(*chosen))
                self.assertEqual({entry["key"] for entry in catalog["items"]}, keys(*chosen))
                self.assertEqual({entry["key"] for entry in catalog["categories"]}, keys(*chosen, field="categories"))
                self.assertEqual(set(self.manifest()["production"]), self.built(catalog))
                self.assertEqual("shopping" in catalog, "groceries" in chosen)
                self.assertEqual(catalog.get("fallback"), fallback)
        self.assertIsInstance(catalog["revision"], int)

    def test_groceries_and_pantry_dates_keep_every_drawing_and_the_order_of_their_categories(self):
        self.sync("--init", "--bundle", "clip-art")
        catalog = self.choose(["groceries", "household"])
        self.assertEqual([entry["key"] for entry in catalog["categories"]], [
            "produce", "dairy-and-eggs", "bakery", "meat-and-seafood", "pantry", "condiments-and-spices",
            "snacks-and-sweets", "frozen", "drinks", "household", "home-and-garden", "personal-care", "baby", "pets",
            "other"])
        self.assertGreaterEqual({entry["key"] for entry in catalog["items"]},
                                {"apples", "paper-towels", "vitamins", "diapers", "cat-food", "flowers", "grocery-bag"})


if __name__ == "__main__":
    unittest.main()
