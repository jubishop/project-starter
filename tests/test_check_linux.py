"""Test bin/check-linux through its command line, with a fake Docker that runs the container's command here."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from _hang_guard import HANG_GUARD

ROOT = Path(__file__).resolve().parents[1]
# A Docker that keeps its images and the commands it gets in FAKE_DOCKER_STATE, and runs a check container's command
# in a home folder of its own with only the variables the command gives it, as a container would.
FAKE_DOCKER = r'''#!/usr/bin/env python3
import hashlib, json, os, subprocess, sys
path = os.environ["FAKE_DOCKER_STATE"]
with open(path) as stream:
    state = json.load(stream)
args = sys.argv[1:]
state["calls"].append(args)
status = 0
if args[0] == "version":
    # Each check fails while "unreachable" counts any left, as during a restart of Docker's virtual machine.
    if state["unreachable"]:
        state["unreachable"] -= 1
        print("Cannot connect to the Docker daemon at unix:///fake.sock. Is the docker daemon running?",
              file=sys.stderr)
        status = 1
    else:
        print("29.0.0")
elif args[0] == "pull":
    if state["pull_error"]:
        print(state["pull_error"], file=sys.stderr)
        status = 1
    else:
        # As Docker does, a pull that moves a tag keeps the image it pointed at, untagged unless another tag names it.
        replaced = state["images"].get(args[-1])
        state["images"][args[-1]] = state["ubuntu"]
        if replaced and replaced not in state["images"].values():
            state["images"]["<none>@" + replaced] = replaced
elif args[:2] == ["image", "inspect"]:
    known = state["images"].get(args[-1]) or (args[-1] in state["images"].values() and args[-1])
    if not known:
        print("Error: No such image: " + args[-1], file=sys.stderr)
        status = 1
    elif args[args.index("--format") + 1] == "{{len .RepoTags}}":
        print(sum(image == known and not name.startswith("<none>@") for name, image in state["images"].items()))
    else:
        print(known)
elif args[:2] == ["image", "ls"]:
    print("\n".join(name.split(":", 1)[1] for name in state["images"] if name.startswith(args[2] + ":")))
elif args[:2] == ["image", "rm"]:
    names = [name for name, image in state["images"].items() if args[-1] in (name, image)]
    for name in names:
        del state["images"][name]
    status = 0 if names else 1
elif args[0] == "commit":
    if args[1] in state["containers"]:
        state["images"][args[2]] = "sha256:" + hashlib.sha256(args[2].encode()).hexdigest()
    else:
        status = 1
elif args[0] == "rm":
    if args[-1] in state["containers"]:
        state["containers"].remove(args[-1])
elif args[0] == "run" and "--name" in args:
    state["containers"].append(args[args.index("--name") + 1])
    print("Setting up the image.")
    status = state["build_status"]
elif args[0] == "run":
    env, index = {"HOME": state["home"], "PATH": os.environ["PATH"]}, 1
    while args[index].startswith("--"):
        if args[index] == "--env":
            key, value = args[index + 1].split("=", 1)
            env[key] = value
        index += 2 if args[index] in ("--env", "--user") else 1
    if args[index] not in state["images"]:
        print("Unable to find image " + args[index], file=sys.stderr)
        status = 125
    else:
        os.makedirs(state["home"], exist_ok=True)
        status = subprocess.run(args[index + 1:], cwd=state["home"], env=env).returncode
with open(path, "w") as stream:
    json.dump(state, stream)
sys.exit(status)
'''
# The fixture's bin/check reports what its checkout holds, then fails as a failing check would.
CHECK = r'''#!/bin/sh
echo "checkout=$PWD"
echo "head=$(git rev-parse HEAD)"
echo "origin=$(git rev-parse refs/remotes/origin/HEAD)"
echo "refs=$(git for-each-ref --format='%(refname)' | tr '\n' ' ')"
echo "status=$(git status --porcelain)"
echo "notes=$(cat notes.txt)"
echo "hosted=$GITHUB_ACTIONS"
exit 3
'''
# One bundle suite's test, which passes only on the published commit in a hosted-like run.
SUITE = '''import os, unittest
from pathlib import Path

class PublishedTests(unittest.TestCase):
    def test_runs_the_published_commit_as_a_hosted_runner(self):
        self.assertEqual(Path("notes.txt").read_text(), "published\\n")
        self.assertEqual(os.environ["GITHUB_ACTIONS"], "true")
'''
BUILD = ["run", "--name"]
VERSION = ["version", "--format", "{{.Server.Version}}"]
WAITING = ("No Docker daemon is reachable yet; waiting up to {:g} seconds for one, in case Docker's virtual machine is "
           "restarting.\n")


class CheckLinuxTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repo = self.base / "starter checkout"
        for name in ("bin/check-linux", "starter/bin/_knowledge.py"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, self.repo / name)
        (self.repo / "bin/check").write_text(CHECK)
        (self.repo / "bin/check").chmod(0o755)
        for suite in ("tests", "bundles/one/tests"):
            (self.repo / suite).mkdir(parents=True)
            (self.repo / suite / "test_published.py").write_text(SUITE)
        (self.repo / "notes.txt").write_text("published\n")
        tools = self.base / "tools"
        tools.mkdir()
        (tools / "docker").write_text(FAKE_DOCKER)
        (tools / "docker").chmod(0o755)
        self.state = self.base / "docker.json"
        self.write_state(unreachable=0, pull_error="", ubuntu="sha256:ubuntu-1", images={}, containers=[], calls=[],
                         build_status=0, home=str(self.base / "container home"))
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "GITHUB_"))}
        self.env |= {"PATH": str(tools) + os.pathsep + self.env["PATH"], "FAKE_DOCKER_STATE": str(self.state),
                     "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                     "CHECK_LINUX_DOCKER_WAIT": str(HANG_GUARD), "CHECK_LINUX_DOCKER_POLL": "0.01"}
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "Publish")
        self.git("tag", "v1.0.0")
        self.git("clone", "-q", "--bare", ".", str(self.base / "origin.git"))
        self.git("remote", "add", "origin", str(self.base / "origin.git"))
        self.git("fetch", "-q", "origin")
        self.git("remote", "set-head", "origin", "main")
        self.git("branch", "local-only")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                              cwd=cwd or self.repo, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def write_state(self, **changes):
        state = json.loads(self.state.read_text()) if self.state.exists() else {}
        self.state.write_text(json.dumps(state | changes))

    def read_state(self):
        return json.loads(self.state.read_text())

    def check_linux(self, *args, cwd=None, env=None):
        cwd = cwd or self.repo
        return subprocess.run([str(cwd / "bin/check-linux"), *args], cwd=cwd, env=env or self.env, text=True,
                              capture_output=True, timeout=HANG_GUARD)

    def test_runs_bin_check_on_a_worktrees_committed_head_as_the_hosted_runner_and_exits_with_its_status(self):
        worktree = self.base / "feature worktree"
        self.git("worktree", "add", "-q", "-b", "feature", str(worktree))
        (worktree / "notes.txt").write_text("committed\n")
        self.git("commit", "-qam", "Change the notes", cwd=worktree)
        (worktree / "notes.txt").write_text("uncommitted\n")
        (worktree / "scratch.txt").write_text("untracked\n")
        result = self.check_linux(cwd=worktree)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        checkout = Path(self.read_state()["home"]) / "work/project-starter/project-starter"
        self.assertEqual(result.stdout.splitlines(), [
            "checkout=" + str(checkout),
            "head=" + self.git("rev-parse", "HEAD", cwd=worktree),
            "origin=" + self.git("rev-parse", "main"),
            "refs=refs/remotes/origin/HEAD refs/remotes/origin/main refs/tags/v1.0.0 ",
            "status=",
            "notes=committed",
            "hosted=true"])
        self.assertIn("Running bin/check for " + self.git("rev-parse", "HEAD", cwd=worktree), result.stderr)
        self.assertFalse((checkout.parent / "checkout.bundle").exists())
        calls = self.read_state()["calls"]
        self.assertEqual([call[0] for call in calls],
                         ["version", "image", "pull", "image", "image", "run", "commit", "rm", "image", "run"])
        built = calls[5]
        self.assertEqual(built[:2] + built[3:6], BUILD + ["ubuntu:latest", "sh", "-c"])
        self.assertEqual(self.read_state()["containers"], [])
        image = calls[6][2]
        self.assertTrue(image.startswith("project-starter-check-linux:"), image)
        self.assertEqual(calls[-1][:calls[-1].index(image)],
                         ["run", "--rm", "--interactive", "--init", "--user", "runner", "--env", "GITHUB_ACTIONS=true",
                          "--env", "CI=true", "--env", "LANG=C.UTF-8"])

    def test_runs_one_suite_for_a_revision_in_the_image_it_built_before(self):
        self.assertEqual(self.check_linux().returncode, 3)
        (self.repo / "notes.txt").write_text("changed\n")
        self.git("commit", "-qam", "Change the notes")
        self.write_state(calls=[])
        result = self.check_linux("--suite", "bundles/one/tests", "v1.0.0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
        self.assertIn("Running python3 -B -m unittest discover -s bundles/one/tests -v for "
                      + self.git("rev-parse", "v1.0.0"), result.stderr)
        self.assertNotIn(BUILD, [call[:2] for call in self.read_state()["calls"]])
        failed = self.check_linux("--suite", "tests")
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("AssertionError: 'changed\\n' != 'published\\n'", failed.stderr)

    def test_builds_again_when_ubuntu_changes_and_removes_only_the_images_it_replaces(self):
        self.assertEqual(self.check_linux().returncode, 3)
        first = [name for name in self.read_state()["images"] if name.startswith("project-starter-check-linux:")]
        self.write_state(ubuntu="sha256:ubuntu-2", calls=[])
        self.assertEqual(self.check_linux().returncode, 3)
        state = self.read_state()
        self.assertIn(BUILD, [call[:2] for call in state["calls"]])
        self.assertEqual(len(state["images"]), 2, state["images"])
        self.assertEqual(state["images"]["ubuntu:latest"], "sha256:ubuntu-2")
        self.assertNotIn(first[0], state["images"])
        self.assertNotIn("sha256:ubuntu-1", state["images"].values())
        # Another tag that still names the Ubuntu image a pull replaces keeps it.
        self.write_state(ubuntu="sha256:ubuntu-3", images=state["images"] | {"ubuntu:26.04": "sha256:ubuntu-2"},
                         calls=[])
        self.assertEqual(self.check_linux().returncode, 3)
        state = self.read_state()
        self.assertEqual(state["images"].get("ubuntu:26.04"), "sha256:ubuntu-2", state["images"])
        self.assertEqual(len(state["images"]), 3, state["images"])
        # Without a pull, a run uses the Ubuntu image Docker has, and names why.
        self.write_state(pull_error="toomanyrequests: You have reached your pull rate limit.", calls=[])
        offline = self.check_linux()
        self.assertEqual(offline.returncode, 3, offline.stdout + offline.stderr)
        self.assertIn("Could not pull ubuntu:latest, so this run uses the one Docker has: toomanyrequests",
                      offline.stderr)
        self.assertNotIn(BUILD, [call[:2] for call in self.read_state()["calls"]])
        self.assertEqual(self.read_state()["images"], state["images"])
        self.write_state(images={}, calls=[])
        missing = self.check_linux()
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(missing.stderr, "Could not pull ubuntu:latest: toomanyrequests: You have reached your pull "
                                         "rate limit.\n")

    def test_a_failed_build_shows_its_output_and_keeps_no_container_or_image(self):
        self.write_state(build_status=100)
        result = self.check_linux()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Setting up the image.\nBuilding project-starter-check-linux:", result.stderr)
        self.assertTrue(result.stderr.endswith(" failed.\n"), result.stderr)
        state = self.read_state()
        self.assertEqual(state["containers"], [])
        self.assertEqual(list(state["images"]), ["ubuntu:latest"])
        self.assertEqual(state["calls"][-1][0], "rm")

    def test_refuses_an_unknown_suite_or_revision_before_using_docker(self):
        for args, message in ((("--suite", "bundles/two/tests"), "bin/check-linux: error: bundles/two/tests is not a "
                               "suite of HEAD; choose one of bundles/one/tests, tests\n"),
                              (("no-such-revision",), "bin/check-linux: error: no-such-revision names no commit in "
                               + str(self.repo) + "\n"),
                              (("--full",), "bin/check-linux: error: unrecognized arguments: --full\n")):
            with self.subTest(args=args):
                result = self.check_linux(*args)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.startswith("usage: bin/check-linux"), result.stderr)
                self.assertTrue(result.stderr.endswith(message), result.stderr)
        self.assertEqual(self.read_state()["calls"], [])

    def test_waits_for_a_daemon_that_answers_after_a_restart(self):
        self.write_state(unreachable=3)
        result = self.check_linux()
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("hosted=true", result.stdout)
        self.assertTrue(result.stderr.startswith(WAITING.format(HANG_GUARD)), result.stderr)
        self.assertEqual(result.stderr.count("waiting"), 1, result.stderr)
        calls = self.read_state()["calls"]
        self.assertEqual(calls[:4], [VERSION] * 4)
        self.assertNotIn(VERSION, calls[4:])

    def test_says_when_docker_or_its_daemon_is_missing(self):
        self.write_state(unreachable=1000)
        result = self.check_linux(env=self.env | {"CHECK_LINUX_DOCKER_WAIT": "0.5"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, WAITING.format(0.5) + "No Docker daemon is reachable, so bin/check-linux "
                                        "can't run: Cannot connect to the Docker daemon at unix:///fake.sock. Is the "
                                        "docker daemon running?\n")
        calls = self.read_state()["calls"]
        self.assertGreater(len(calls), 1)
        self.assertEqual(calls, [VERSION] * len(calls))
        tools = self.base / "without docker"
        tools.mkdir()
        for name, target in (("git", shutil.which("git")), ("python3", sys.executable)):
            (tools / name).symlink_to(target)
        result = self.check_linux(env=self.env | {"PATH": str(tools)})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "bin/check-linux needs Docker, which is not on the PATH.\n")


if __name__ == "__main__":
    unittest.main()
