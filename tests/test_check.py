"""Test the maintainer bin/check's command line and how it runs the test suites."""
from contextlib import suppress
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
        self.assertTrue(result.stdout.startswith("Running tests, bundles/one/tests, bundles/two/tests at once.\n"),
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
        for stops, status in (([signal.SIGTERM], 143), ([signal.SIGHUP, signal.SIGTERM], 129),
                              ([signal.SIGINT], -signal.SIGINT)):
            with self.subTest([number.name for number in stops]):
                process = subprocess.Popen([str(check)], cwd=self.repo, env=self.env, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
                try:
                    deadline = time.monotonic() + HANG_GUARD
                    while len(list(self.markers.iterdir())) < 3:
                        self.assertIsNone(process.poll())
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.05)
                    # Paused, the check gets every signal at once, and on Linux may take one on any of its threads.
                    for number in (signal.SIGSTOP, *stops, signal.SIGCONT):
                        process.send_signal(number)
                    self.assertEqual(process.wait(timeout=HANG_GUARD), status)
                    with self.assertRaises(ProcessLookupError):
                        os.killpg(process.pid, 0)
                finally:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    for marker in self.markers.iterdir():
                        marker.unlink()


if __name__ == "__main__":
    unittest.main()
