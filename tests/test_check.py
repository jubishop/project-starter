"""Test the maintainer bin/check's command line and how it runs the test suites."""
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from _hang_guard import HANG_GUARD

ROOT = Path(__file__).resolve().parents[1]
# A suite whose one test marks that it started, waits up to SUITE_WAIT seconds for SUITE_COUNT suites to start, and
# fails in the suite FAIL_SUITE names.
SUITE = '''import os, time, unittest
from pathlib import Path

class SuiteTests(unittest.TestCase):
    def test_every_suite_runs_at_once(self):
        markers = Path(os.environ["SUITE_MARKERS"])
        (markers / "{name}").touch()
        deadline = time.monotonic() + float(os.environ["SUITE_WAIT"])
        while len(list(markers.iterdir())) < int(os.environ["SUITE_COUNT"]):
            self.assertLess(time.monotonic(), deadline, "{name} waited alone")
            time.sleep(0.05)
        self.assertNotEqual(os.environ["FAIL_SUITE"], "{name}", "{name} failed")
'''
# A suite whose one test fails with the names of the Python that runs it and of the one its commands find on PATH.
PYTHON_SUITE = '''import os, subprocess, unittest

class PythonTests(unittest.TestCase):
    def test_names_its_pythons(self):
        command = subprocess.run(["python3", "-c", "import os; print(os.environ['PYTHON_NAME'])"], text=True,
                                 stdout=subprocess.PIPE, check=True)
        self.fail("suite: " + os.environ["PYTHON_NAME"] + ", commands: " + command.stdout)
'''
# A suite whose tests check that the file a suite runner names changes as each test ends, and not while one runs. They
# don't get its name, so a check that a test runs gives no sign for the check that runs the test. Once the three of one
# class have run in one process, the last runs in another.
PROGRESS_SUITE = '''import os, time, unittest
from pathlib import Path

PROGRESS = Path(os.environ["PROGRESS_FILE"])
DONE = Path(os.environ["SUITE_MARKERS"]) / "done"

class ProgressTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        DONE.touch()

    def test_1_starts_with_no_sign(self):
        self.assertFalse(PROGRESS.exists())
        self.assertIsNone(os.environ.get("RUN_SUITES_PROGRESS"))
        self.skipTest("A skipped test ends too.")

    def test_2_gets_the_first_tests_sign_and_gives_none_while_it_runs(self):
        os.utime(PROGRESS, (0, 0))
        time.sleep(1)
        self.assertEqual(PROGRESS.stat().st_mtime, 0)
        PROGRESS.unlink()

    def test_3_gets_the_second_tests_sign(self):
        PROGRESS.unlink()

class ApartTests(unittest.TestCase):
    def test_takes_the_third_tests_sign_and_leaves_its_own(self):
        deadline = time.monotonic() + float(os.environ["SUITE_WAIT"])
        while not DONE.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        PROGRESS.unlink()
'''
# A suite of one class whose two tests each wait for the other to start.
PAIR_SUITE = '''import os, time, unittest
from pathlib import Path

class PairTests(unittest.TestCase):
    def meet(self, name, other):
        markers = Path(os.environ["SUITE_MARKERS"])
        (markers / name).touch()
        deadline = time.monotonic() + float(os.environ["SUITE_WAIT"])
        while not (markers / other).exists():
            self.assertLess(time.monotonic(), deadline, name + " waited alone")
            time.sleep(0.05)

    def test_one(self):
        self.meet("one", "other")

    def test_other(self):
        self.meet("other", "one")
'''
# Suites whose two tests share what their class sets up, and what their module checks once they end. Each marks the
# processes that ran them.
CLASS_SUITE = '''import os, unittest
from pathlib import Path

class SharedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (Path(os.environ["SUITE_MARKERS"]) / ("class " + str(os.getpid()))).touch()

    def test_one(self):
        pass

    def test_other(self):
        pass
'''
MODULE_SUITE = '''import os, unittest
from pathlib import Path

RAN = []

def tearDownModule():
    (Path(os.environ["SUITE_MARKERS"]) / ("module " + str(os.getpid()))).touch()
    if len(RAN) < 2:
        raise AssertionError("Only one test ran here.")

class OneTests(unittest.TestCase):
    def test_one(self):
        RAN.append(1)

class OtherTests(unittest.TestCase):
    def test_other(self):
        RAN.append(1)
'''
# A suite with a test that fails between one that is skipped and one that passes.
MIXED_SUITE = '''import unittest

class MixedTests(unittest.TestCase):
    @unittest.skip("not here")
    def test_1_is_skipped(self):
        pass

    def test_2_fails(self):
        self.fail("as it should")

    def test_3_passes(self):
        pass
'''
# A suite with a test that ends its process, as a crash would but with the status of a success, before the next runs.
DROPPED_SUITE = '''import os, unittest

class DroppedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pass

    def test_1_ends_its_process(self):
        os._exit(0)

    def test_2_never_runs(self):
        pass
'''


class CheckCommandLineTests(unittest.TestCase):
    def run_check(self, *args):
        # A copy outside any Git checkout fails and prints at once if it starts checking, and can never run this
        # suite again from inside itself.
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / "bin").mkdir()
            shutil.copy2(ROOT / "bin/check", repo / "bin/check")
            shutil.copytree(ROOT / "starter/bin", repo / "starter/bin", ignore=shutil.ignore_patterns("__pycache__"))
            env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
            return subprocess.run([str(repo / "bin/check"), *args], cwd=repo, env=env, text=True,
                                  capture_output=True, timeout=HANG_GUARD)

    def test_help_prints_usage_without_checking(self):
        for args in (("--help",), ("-h",)):
            with self.subTest(args=args):
                result = self.run_check(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.startswith("Usage: bin/check"), result.stdout)
                self.assertIn("always runs everything", result.stdout)
                self.assertEqual(result.stderr, "")

    def test_other_arguments_fail_with_usage_without_checking(self):
        for args in (("--full",), ("--documents-only",), ("--help", "--full"), ("extra",)):
            with self.subTest(args=args):
                result = self.run_check(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr.startswith("Usage: bin/check"), result.stderr)
                self.assertEqual(result.stdout, "")

    def test_project_starters_own_skills_follow_the_frontmatter_rules(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve() / "starter checkout"
            (repo / "bin").mkdir(parents=True)
            shutil.copy2(ROOT / "bin/check", repo / "bin/check")
            shutil.copytree(ROOT / "starter", repo / "starter", ignore=shutil.ignore_patterns("__pycache__", ".cache"))
            (repo / "docs").mkdir()
            (repo / "docs/README.md").write_text("# Design\n")
            skill = repo / ".agents/skills/sync-fleet/SKILL.md"
            skill.parent.mkdir(parents=True)
            # Without ShellCheck on PATH, a run whose document checks pass stops before the tests, which it would
            # otherwise run from inside itself.
            tools = repo.parent / "tools"
            tools.mkdir()
            for name, target in (("python3", sys.executable), ("git", shutil.which("git"))):
                (tools / name).symlink_to(target)
            env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
            env.update(PATH=str(tools), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
            for flag, expected in (("user_invocable: true\n", ".agents/skills/sync-fleet/SKILL.md: user_invocable is a"
                                    " spelling no runtime reads; use user-invocable\n"),
                                   ("", "Install shellcheck before running bin/check.\n")):
                with self.subTest(flag=flag):
                    skill.write_text("---\nname: sync-fleet\ndescription: Sync the fleet.\n" + flag
                                     + "disable-model-invocation: false\n---\n\n# Sync the Fleet\n")
                    result = subprocess.run([str(repo / "bin/check")], cwd=repo, env=env, text=True,
                                            capture_output=True, timeout=HANG_GUARD)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stderr, expected)


class SwiftBundleTests(unittest.TestCase):
    # Print the bundles whose Swift tests the check at the path given would run.
    BUNDLES = ("import json, sys; check = {'__name__': 'check', '__file__': sys.argv[1]}; "
               "exec(open(sys.argv[1]).read(), check); print(json.dumps(check['changed_swift_bundles']()))")

    def test_an_sdk_update_or_a_changed_privacy_manifest_or_crash_test_runs_the_swift_tests(self):
        ios = "bundles/ios-app/tests/"
        package = "bundles/ios-app/files/Packages/AppTelemetry/"
        changes = {package + "Package.swift": ["ios-app"],
                   package + "Sources/AppTelemetry/PrivacyInfo.xcprivacy": ["ios-app"], package + "README.md": [],
                   ios + "CrashText/Sources/Crashes/crashes.c": ["ios-app"], ios + "crash_text.py": ["ios-app"],
                   ios + "test-swift": ["clip-art", "ios-app"], ios + "test_sentry.py": [],
                   "bundles/clip-art/choices/sets/groceries/Packages/ClipArt/catalog.json": ["clip-art"]}
        env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve() / "starter checkout"
            shutil.copytree(ROOT / "starter/bin", repo / "starter/bin", ignore=shutil.ignore_patterns("__pycache__"))
            (repo / "bin").mkdir()
            shutil.copy2(ROOT / "bin/check", repo / "bin/check")
            for name in (*changes, ios + "AppTelemetryTests/Package.swift",
                         "bundles/clip-art/tests/ClipArtTests/Package.swift"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text("before\n")
            identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
            for args in (("init", "-q"), ("add", "--all"), (*identity, "commit", "-qm", "Base"),
                         ("update-ref", "refs/remotes/origin/HEAD", "HEAD")):
                subprocess.run(["git", *args], cwd=repo, env=env, check=True)
            for name, bundles in changes.items():
                with self.subTest(name):
                    (repo / name).write_text("after\n")
                    result = subprocess.run([sys.executable, "-B", "-c", self.BUNDLES, str(repo / "bin/check")],
                                            env=env, text=True, capture_output=True, timeout=HANG_GUARD)
                    (repo / name).write_text("before\n")
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(json.loads(result.stdout), bundles)


class CheckSuiteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = repo = Path(temporary.name).resolve() / "starter checkout"
        (repo / "bin").mkdir(parents=True)
        for name in ("bin/check", "bin/sync", ".github/workflows/check.yml"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, repo / name)
        shutil.copytree(ROOT / "starter", repo / "starter", ignore=shutil.ignore_patterns("__pycache__", ".cache"))
        (repo / "docs").mkdir()
        (repo / "docs/README.md").write_text("# Design\n")
        # The maintainer suite and two bundles' suites, whose test modules share a name.
        for suite, name in (("tests", "maintainer"), ("bundles/one/tests", "one"), ("bundles/two/tests", "two")):
            (repo / suite).mkdir(parents=True)
            (repo / suite / "test_suite.py").write_text(SUITE.format(name=name))
            if suite.startswith("bundles/"):
                (repo / suite).parent.joinpath("bundle.json").write_text(
                    '{"description": "A sample bundle.", "gitignore": ["/' + name + '/"]}\n')
        self.markers = repo.parent / "markers"
        self.markers.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
        # As on a hosted runner, so a check that wrongly went on past the failed suite would skip the real-QMD smoke
        # check, which this copy's untracked knowledge tools would start.
        self.env.update(GITHUB_ACTIONS="true", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        SUITE_MARKERS=str(self.markers), SUITE_COUNT="3", SUITE_WAIT=str(HANG_GUARD),
                        FAIL_SUITE="one")
        subprocess.run(["git", "init", "-q"], cwd=repo, env=self.env, check=True)

    def test_suites_run_at_once_end_with_their_total_and_each_failure_fails_the_check(self):
        # Run one after another, the first two suites would each wait in vain, and the check would then say so.
        result = subprocess.run([str(self.repo / "bin/check")], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=3 * HANG_GUARD)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("Running tests, bundles/one/tests, bundles/two/tests at once with "),
                        result.stdout)
        for suite in ("tests", "bundles/one/tests", "bundles/two/tests"):
            self.assertEqual(result.stdout.count("\n" + suite + ":\n"), 1, result.stdout)
        self.assertEqual(result.stdout.count("\nOK\n"), 2, result.stdout)
        self.assertIn("AssertionError: 'one' == 'one' : one failed", result.stdout)
        self.assertNotIn("waited alone", result.stdout)
        # A reader of the last unittest summary, as a suite runner records a suite's test count, gets the total.
        totals = re.findall(r"(?m)^Ran \d+ tests? in .*$", result.stdout)
        self.assertRegex(totals[-1], r"^Ran 3 tests in \d+\.\d{3}s across 3 suites\.$", result.stdout)
        self.assertEqual(result.stderr, "Tests failed in bundles/one/tests.\n")

    def test_a_suite_runner_gets_a_sign_as_each_test_ends_and_none_while_one_runs(self):
        shutil.rmtree(self.repo / "bundles")
        (self.repo / "tests/test_suite.py").write_text(PROGRESS_SUITE)
        progress = self.repo.parent / "suite.progress"
        self.env.update(RUN_SUITES_PROGRESS=str(progress), PROGRESS_FILE=str(progress))
        result = subprocess.run([str(self.repo / "bin/check")], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=3 * HANG_GUARD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("\nOK (skipped=1)\n", result.stdout)
        self.assertTrue(progress.exists())

    def test_one_classs_tests_run_at_once_unless_they_share_a_fixture(self):
        for suite, text in (("tests", PAIR_SUITE), ("bundles/one/tests", CLASS_SUITE),
                            ("bundles/two/tests", MODULE_SUITE)):
            (self.repo / suite / "test_suite.py").write_text(text)
        result = subprocess.run([str(self.repo / "bin/check")], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=3 * HANG_GUARD)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(marker.name.split()[0] for marker in self.markers.iterdir()),
                         ["class", "module", "one", "other"])
        for suite, names in (("tests", ("PairTests.test_one", "PairTests.test_other")),
                             ("bundles/one/tests", ("SharedTests.test_one", "SharedTests.test_other")),
                             ("bundles/two/tests", ("OneTests.test_one", "OtherTests.test_other"))):
            # As one unittest run prints them, in the order it runs them.
            lines = "".join(name.split(".")[1] + r" \(test_suite\." + re.escape(name) + r"\) \.\.\. ok\n"
                            for name in names)
            self.assertRegex(result.stdout, "\n\n" + suite + ":\n" + lines + "\n-{70}\n"
                             + r"Ran 2 tests in \d+\.\d{3}s\n\nOK\n")
        self.assertRegex(result.stdout, r"\nRan 6 tests in \d+\.\d{3}s across 3 suites\.\n")

    def test_a_dropped_test_fails_the_check_and_each_suites_errors_follow_its_tests(self):
        for suite, text in (("tests", DROPPED_SUITE), ("bundles/one/tests", MIXED_SUITE),
                            ("bundles/three/tests", "")):
            (self.repo / suite).mkdir(parents=True, exist_ok=True)
            (self.repo / suite / "test_suite.py").write_text(text)
        shutil.copy2(self.repo / "bundles/two/bundle.json", self.repo / "bundles/three/bundle.json")
        (self.repo / "bundles/two/tests/test_broken.py").write_text("import no_such_module\n")
        (self.repo / "bundles/two/tests/test_skipped.py").write_text(CLASS_SUITE.replace(
            "        (Path", '        raise unittest.SkipTest("not here")\n        (Path'))
        self.env["SUITE_COUNT"] = "1"
        result = subprocess.run([str(self.repo / "bin/check")], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=3 * HANG_GUARD)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "Tests failed in tests, bundles/one/tests, bundles/three/tests, "
                                        "bundles/two/tests.\n")
        suites = dict(re.findall(r"(?ms)^((?:bundles/\w+/)?tests):\n(.*?\n(?:OK|FAILED|NO TESTS RAN)[^\n]*)\n",
                                 result.stdout))
        self.assertRegex(suites["tests"], r"(?s)\Atest_1_ends_its_process .*\nERROR: .* ended with status 0, .*"
                         r"test_suite\.DroppedTests\.test_1_ends_its_process\n"
                         r"test_suite\.DroppedTests\.test_2_never_runs\n.*\nFAILED \(errors=1\)\Z")
        self.assertRegex(suites["bundles/one/tests"], r"(?s)\Atest_1.* skipped 'not here'\ntest_2.* FAIL\ntest_3.* ok\n"
                         r"\n={70}\nFAIL: test_2_fails .*AssertionError: as it should\n\n-{70}\n"
                         r"Ran 3 tests in \d+\.\d{3}s\n\nFAILED \(failures=1, skipped=1\)\Z")
        self.assertRegex(suites["bundles/two/tests"], r"(?s)\Atest_broken .* ERROR\nsetUpClass .* skipped 'not here'\n"
                         r"test_every.* ok\n.*No module named 'no_such_module'.*\nRan 2 tests in .*\n"
                         r"FAILED \(errors=1, skipped=1\)\Z")
        self.assertRegex(suites["bundles/three/tests"], r"\nRan 0 tests in \d+\.\d{3}s\n\nNO TESTS RAN\Z")
        self.assertRegex(result.stdout, r"\nRan 5 tests in \d+\.\d{3}s across 4 suites\.\n\Z")

    def test_a_stop_starts_none_of_the_tests_that_wait_for_a_process(self):
        # Each suite's test waits for a fourth, which never starts, and only two run at a time.
        self.env.update(SUITE_COUNT="4", SUITE_WAIT=str(2 * HANG_GUARD))
        check = self.repo / "bin/check"
        check.write_text(re.sub(r"(?m)^TEST_PROCESSES = \d+$", "TEST_PROCESSES = 2", check.read_text()))
        process = subprocess.Popen([str(check)], cwd=self.repo, env=self.env, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            deadline = time.monotonic() + HANG_GUARD
            while len(list(self.markers.iterdir())) < 2:
                self.assertIsNone(process.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            # Long enough for a third to start, were it let.
            time.sleep(1)
            process.send_signal(signal.SIGTERM)
            output = process.communicate(timeout=HANG_GUARD)[0]
            self.assertEqual(process.returncode, 143)
            self.assertEqual(len(list(self.markers.iterdir())), 2)
            self.assertEqual(output.count(", unfinished:\ntest_every_suite_runs_at_once "), 2, output)
            self.assertEqual(output.count(", unfinished, 1 of 1 tests not started:\n"), 1, output)
            with self.assertRaises(ProcessLookupError):
                os.killpg(process.pid, 0)
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()

    def test_on_a_mac_outside_github_the_suites_run_with_homebrews_python_when_it_is_installed(self):
        suites = ("tests", "bundles/one/tests", "bundles/two/tests")
        for suite in suites:
            (self.repo / suite / "test_suite.py").write_text(PYTHON_SUITE)

        def install(path, name):
            path.parent.mkdir(parents=True)
            path.write_text("#!/bin/sh\nPYTHON_NAME=" + name + " exec '" + sys.executable + "' \"$@\"\n")
            path.chmod(0o755)

        first, homebrew = self.repo.parent / "first/python3", self.repo.parent / "homebrew/bin/python3"
        install(first, "first")
        self.env["PATH"] = str(first.parent) + os.pathsep + self.env["PATH"]
        check = self.repo / "bin/check"
        check.write_text(check.read_text().replace('"/opt/homebrew/bin/python3"', repr(str(homebrew))))

        def assert_suites_use(python, name):
            result = subprocess.run([str(check)], cwd=self.repo, env=self.env, text=True, capture_output=True,
                                    timeout=3 * HANG_GUARD)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertEqual(result.stdout.count("AssertionError: suite: " + name + ", commands: " + name + "\n"), 3,
                             result.stdout)
            self.assertTrue(result.stdout.startswith("Running " + ", ".join(suites) + " at once with " + str(python)
                                                     + ".\n"), result.stdout)

        # Every suite fails, so no check goes on to the real-QMD smoke check.
        del self.env["GITHUB_ACTIONS"]
        with self.subTest("not installed"):
            assert_suites_use(sys.executable, "first")
        # Homebrew links its command to the one in the formula's own folder.
        install(self.repo.parent / "homebrew/Cellar/bin/python3", "homebrew")
        homebrew.parent.mkdir()
        homebrew.symlink_to("../Cellar/bin/python3")
        with self.subTest("installed"):
            assert_suites_use(*((homebrew, "homebrew") if sys.platform == "darwin" else (sys.executable, "first")))
        self.env["GITHUB_ACTIONS"] = "true"
        with self.subTest("on GitHub"):
            assert_suites_use(sys.executable, "first")

    def test_a_whitespace_error_fails_the_check_before_the_suites_run(self):
        (self.repo / "docs/notes.txt").write_text("Ends in a space \n")
        subprocess.run(["git", "add", "docs/notes.txt"], cwd=self.repo, env=self.env, check=True)
        result = subprocess.run([str(self.repo / "bin/check")], cwd=self.repo, env=self.env, text=True,
                                capture_output=True, timeout=3 * HANG_GUARD)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("docs/notes.txt:1: trailing whitespace.\n", result.stdout)
        self.assertNotIn("Running", result.stdout)
        self.assertEqual(list(self.markers.iterdir()), [])

    def test_a_stop_that_only_the_check_gets_ends_its_suites(self):
        # The suites wait for a fourth, which never starts, for twice as long as a stopped check gets to end.
        self.env.update(SUITE_COUNT="4", SUITE_WAIT=str(2 * HANG_GUARD))
        check = self.repo / "bin/check"
        check.write_text(check.read_text().replace("SUITE_STOP_SECONDS = 10\n", "SUITE_STOP_SECONDS = 1\n"))
        # The check would inherit a signal this suite ignores, SIGHUP under nohup or SIGINT in a shell's background job;
        # it starts with the default for one handled here.
        for number, handler in ((signal.SIGHUP, lambda *_: None), (signal.SIGINT, signal.default_int_handler)):
            self.addCleanup(signal.signal, number, signal.signal(number, handler))
        # A second stop that comes with the first can't keep it from ending the suites.
        for stops, statuses in (([signal.SIGTERM], [143]), ([signal.SIGHUP, signal.SIGTERM], [129, 143]),
                                ([signal.SIGINT], [-signal.SIGINT])):
            with self.subTest([number.name for number in stops]):
                process = subprocess.Popen([str(check)], cwd=self.repo, env=self.env, text=True,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
                try:
                    deadline = time.monotonic() + HANG_GUARD
                    while len(list(self.markers.iterdir())) < 3:
                        self.assertIsNone(process.poll())
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.05)
                    # Paused, the check gets every signal at once, and on Linux may take one on any of its threads, so
                    # either of two can come first.
                    for number in (signal.SIGSTOP, *stops, signal.SIGCONT):
                        process.send_signal(number)
                    output = process.communicate(timeout=HANG_GUARD)[0]
                    self.assertIn(process.returncode, statuses)
                    self.assertEqual(output.count(", unfinished:\ntest_every_suite_runs_at_once "), 3, output)
                    with self.assertRaises(ProcessLookupError):
                        os.killpg(process.pid, 0)
                finally:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    for marker in self.markers.iterdir():
                        marker.unlink()

    def test_a_canceled_hosted_step_prints_what_its_unfinished_suites_said(self):
        # One suite ends, and the others wait for a third until the test stands in for it. The stopped check gives them
        # longer to end than this test waits for its output, since GitHub kills a canceled step before that time is up.
        (self.repo / "bundles/one/tests/test_suite.py").write_text(
            "import unittest\n\nclass SuiteTests(unittest.TestCase):\n    def test_ends(self):\n        pass\n")
        self.env["SUITE_WAIT"] = str(2 * HANG_GUARD)
        check = self.repo / "bin/check"
        check.write_text(check.read_text().replace("SUITE_STOP_SECONDS = 10\n",
                                                   "SUITE_STOP_SECONDS = " + str(2 * HANG_GUARD) + "\n"))
        # GitHub runs a step's command as a Bash script and sends its first signal, a SIGINT, to that process alone.
        step = self.repo.parent / "step.sh"
        step.write_text(re.search(r"(?m)^ +run: (.*bin/check\n)", (self.repo / ".github/workflows/check.yml")
                                  .read_text())[1])
        # The check would inherit a SIGINT this suite ignores, as in a shell's background job.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        log = self.repo.parent / "step.log"
        with log.open("wb") as output:
            process = subprocess.Popen(["bash", "-e", str(step)], cwd=self.repo, env=self.env, stdout=output,
                                       stderr=subprocess.DEVNULL, start_new_session=True)

        def wait_until(ready):
            deadline = time.monotonic() + HANG_GUARD
            while not ready():
                self.assertIsNone(process.poll(), log.read_text())
                self.assertLess(time.monotonic(), deadline, log.read_text())
                time.sleep(0.05)

        try:
            wait_until(lambda: len(list(self.markers.iterdir())) == 2 and "\nOK\n" in log.read_text())
            process.send_signal(signal.SIGINT)
            wait_until(lambda: log.read_text().count(" ... \n") == 2)
            (self.markers / "third").touch()
            self.assertEqual(process.wait(timeout=HANG_GUARD), -signal.SIGINT)
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        running = r"test_every_suite_runs_at_once \(.*\) \.\.\. \n"
        self.assertRegex(log.read_text(), r"\ARunning .*\n\nbundles/one/tests:\ntest_ends [^:]*\n\nOK\n"
                         r"\ntests, unfinished:\n" + running + r"\nbundles/two/tests, unfinished:\n" + running + r"\Z")


if __name__ == "__main__":
    unittest.main()
