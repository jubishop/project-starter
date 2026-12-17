"""Exercise bin/check-ios's lane on a second Mac, which a fake ssh stands in for on this Mac.

The fake runs each remote command with /bin/sh in a session of its own, in the host's home folder, with the host's
fakes for home-infra's lane lock helper and for the commands only the host's desktop session takes ahead of the fake
Xcode tools on PATH. It passes on the check's environment, with each variable spelled REMOTE_* replacing its
unprefixed one there, and relays its input to the session, closing the session's input when its own ends.
"""

import ast
import fcntl
import json
import os
import re
import socket
import unittest

from ios_fixture import Fixture, write_tool

HOST = "mini"
SSH = r'''
import os, subprocess, sys, threading
args = sys.argv[1:]
index = 0
while args[index].startswith("-"):
    index += 2 if len(args[index]) == 2 and args[index][1] in "BbcDEeFIiJLlmOoPpQRSWw" else 1
host, command = args[index], " ".join(args[index + 1:])
with open(os.environ["FAKE_SSH_EVENTS"], "a") as stream:
    stream.write(command.split()[0] + "\n")
if os.environ.get("FAKE_SSH_UNREACHABLE"):
    print("ssh: connect to host " + host + " port 22: Host is down", file=sys.stderr)
    sys.exit(255)
env = {key: value for key, value in os.environ.items() if not key.startswith("REMOTE_")}
env.update({key[len("REMOTE_"):]: value for key, value in os.environ.items() if key.startswith("REMOTE_")})
session = subprocess.Popen(["/bin/sh", "-c", command], cwd=env["HOME"], env=env, stdin=subprocess.PIPE,
                           start_new_session=True)


def forward():
    try:
        while True:
            chunk = os.read(0, 1024)
            if not chunk:
                break
            session.stdin.write(chunk)
            session.stdin.flush()
        session.stdin.close()
    except OSError:
        pass


threading.Thread(target=forward, daemon=True).start()
sys.exit(session.wait())
'''
# Relative to the host's home folder, where home-infra installs its lane lock helper.
HELPER = "Library/Application Support/home-infra/mac-mini/mac_mini_lane_lock.py"
# The helper as the lanes use it, under the host's Python 3.9: LANE HOLDER COMMAND... exits 64 for a lane it doesn't
# list, in FAKE_LANES when set, and otherwise takes the lane exclusively,
# then the scheduled-jobs lock shared, both without waiting; while either is held, it runs nothing and exits 75 after
# printing "busy: " and that holder's lines. Otherwise it writes HOLDER's line into its lane's file and exits with
# COMMAND's status.
LANE_LOCK = r'''
import datetime, fcntl, os, subprocess, sys
lane, holder, command = sys.argv[1], sys.argv[2], sys.argv[3:]
if lane not in os.environ.get("FAKE_LANES", lane).split(","):
    print("usage: mac_mini_lane_lock.py {podhaven,screenr} HOLDER COMMAND [ARGUMENT...]", file=sys.stderr)
    sys.exit(64)
folder = os.path.dirname(os.path.abspath(__file__))
os.makedirs(os.path.join(folder, "lanes"), exist_ok=True)
own = open(os.path.join(folder, "lanes", lane + ".lock"), "a+")
jobs = open(os.path.join(folder, "scheduled-jobs.lock"), "a+")
for handle, operation in ((own, fcntl.LOCK_EX), (jobs, fcntl.LOCK_SH)):
    try:
        fcntl.flock(handle, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.seek(0)
        lines = "; ".join(line.strip() for line in handle.read().splitlines() if line.strip())
        print("busy: " + (lines or "another job"), file=sys.stderr, flush=True)
        sys.exit(75)
own.seek(0)
own.truncate()
own.write(holder + ", pid %d\n" % os.getpid())
own.flush()
status = subprocess.run(command).returncode
sys.exit(128 - status if status < 0 else status)
'''
SUDO = r'''
import os, sys
args = sys.argv[1:]
while args[0].startswith("-"):
    args = args[2:] if args[0] == "-u" else args[1:]
os.execvp(args[0], args)
'''
LAUNCHCTL = r'''
import os, sys
args = sys.argv[1:]
assert args[:2] == ["asuser", str(os.getuid())], args
if os.environ.get("FAKE_DESKTOP_FAILURE"):
    print("Could not switch to audit session 0x186a1: 1: Operation not permitted", file=sys.stderr)
    sys.exit(1)
with open(os.environ["FAKE_DESKTOP_EVENTS"], "a") as stream:
    stream.write(" ".join(args[2:]) + "\n")
os.execvp(args[2], args[2:])
'''
FDESETUP = r'''
import os, sys
sys.exit(0 if os.environ.get("FAKE_FILEVAULT") else 1)
'''
# The host's /usr/bin/python3, macOS's Python 3.9, which runs bin/_ios_lane_host.py.
HOST_PYTHON = (3, 9)


class SecondMacTests(Fixture):
    def prepare(self):
        self.remote_home = self.base / "remote-home"
        helper = self.remote_home / HELPER
        helper.parent.mkdir(parents=True)
        helper.write_text(LANE_LOCK)
        self.lane_lock = helper.with_name("lanes") / "app.lock"
        commands = self.base / "remote-commands"
        commands.mkdir()
        for name, body in (("sudo", SUDO), ("launchctl", LAUNCHCTL), ("fdesetup", FDESETUP)):
            write_tool(commands, name, body)
        write_tool(self.tools, "ssh", SSH)
        self.ssh_events, self.desktop_events = self.base / "ssh.log", self.base / "desktop.log"
        self.remote_events = self.base / "remote-events.jsonl"
        # The host's PATH already holds Homebrew's folders, so its desktop session puts none ahead of the fakes.
        remote_path = [str(commands), str(self.tools), "/usr/bin", "/bin", "/opt/homebrew/bin", "/usr/local/bin"]
        self.env.update(FAKE_SSH_EVENTS=str(self.ssh_events), REMOTE_HOME=str(self.remote_home),
                        REMOTE_PATH=os.pathsep.join(remote_path), REMOTE_FAKE_EVENTS=str(self.remote_events),
                        REMOTE_FAKE_SIMULATORS=str(self.base / "remote-simulators.json"),
                        FAKE_DESKTOP_EVENTS=str(self.desktop_events))
        # The test's own folder, which the test user owns, stands in for the console the user is logged in at.
        host_side = self.repo / "bin/_ios_lane_host.py"
        text, count = re.subn(r'^CONSOLE = .*$', f"CONSOLE = {str(self.remote_home)!r}", host_side.read_text(),
                              count=1, flags=re.M)
        self.assertEqual(count, 1)
        host_side.write_text(text)
        self.git("config", "app.testHost", HOST)

    def remote_steps(self):
        return self.steps(self.remote_events)

    def hold_lane(self, record):
        self.lane_lock.parent.mkdir(parents=True, exist_ok=True)
        lock = self.lane_lock.open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.truncate(0)
        lock.write(record + "\n")
        lock.flush()
        return lock

    def test_the_host_side_runs_under_the_hosts_python(self):
        source = (self.repo / "bin/_ios_lane_host.py").read_text()
        ast.parse(source, feature_version=HOST_PYTHON)

    def test_runs_on_the_second_mac_streams_its_output_and_records_its_pass_here(self):
        result = self.check(check=0)
        self.assertIn("Running on the second Mac", result.stderr)
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", result.stdout)
        # The check ran there, in the lane's checkout of the exact commit, in the desktop session under nice.
        self.assertIn("xcodebuild test", self.remote_steps())
        self.assertNotIn("xcodebuild build", self.steps())
        lane = self.remote_home / "Library/Caches/ios-app-lanes/app/lane-1"
        self.assertEqual(self.run_command("git", "rev-parse", "HEAD", cwd=lane).stdout.strip(),
                         self.git("rev-parse", "HEAD"))
        self.assertIn(f"nice -n 10 {lane}/bin/check-ios --here --test-timeout 120", self.desktop_events.read_text())
        # Its evidence came back here, where its pass is recorded.
        (run,) = self.runs()
        self.assertIn(f"Check evidence: {run}\n", result.stdout)
        self.assertNotIn(str(lane), result.stdout)
        report = json.loads((run / "run.json").read_text())
        self.assertEqual(report["result"], "passed")
        self.assertTrue((run / "Tests-iPhone.xcresult/summary.json").is_file())
        (record,) = self.records()
        self.assertEqual((record["host"], record["evidence"]), (HOST, str(run)))
        self.assertEqual(self.lane_lock.read_text().split(", pid")[0],
                         f"app bin/check-ios from {socket.gethostname()} for {self.git('rev-parse', 'HEAD')[:12]}")
        self.check("--verify", check=0)

    def test_a_failure_there_fails_the_check_with_its_evidence_here(self):
        warning = "/lane/ios/App/App.swift:3:7: warning: variable 'x' was never used"
        result = self.check(check=1, REMOTE_FAKE_OUTPUT_test=f"{warning}\n** TEST SUCCEEDED **")
        self.assertIn(f"build log: {warning}", result.stderr)
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", result.stderr)
        self.assertNotIn("xcodebuild test", self.steps())
        self.assertEqual(json.loads((self.runs()[0] / "run.json").read_text())["result"], "failed")
        self.assertEqual(self.records(), [])

    def test_runs_here_when_the_second_mac_cannot_run_the_check(self):
        cases = {
            "it is unreachable: ssh: connect to host mini port 22: Host is down": {"FAKE_SSH_UNREACHABLE": "1"},
            "its Xcode is 'Xcode 27.1 Build version 27B5', not this Mac's": {
                "REMOTE_FAKE_XCODE": "Xcode 27.1\nBuild version 27B5"},
            "its desktop session refused a command: Could not switch to audit session": {
                "REMOTE_FAKE_DESKTOP_FAILURE": "1"},
        }
        # A format difference here ends each check soon after it chose this Mac.
        here = {"FAKE_OUTPUT_LINT": "ios/App/App.swift:1:1: warning: [Indentation] indent", "FAKE_STATUS_LINT": "1"}
        for reason, env in cases.items():
            with self.subTest(reason):
                self.clear_events()
                result = self.check(check=1, **here, **env)
                self.assertIn(f"Running on this Mac: the second Mac, {HOST}, can't run it: {reason}", result.stdout)
                self.assertIn("swift-format lint", self.steps())
        (self.remote_home / HELPER).unlink()
        self.assertIn("it lacks home-infra's lane lock helper", self.check(check=1, **here).stdout)
        self.assertNotIn("xcodebuild test", self.remote_steps())

    def test_runs_here_when_the_hosts_helper_lists_no_such_lane(self):
        result = self.check(check=1, FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]",
                            REMOTE_FAKE_LANES="podhaven,screenr")
        self.assertIn(f"Running on this Mac: home-infra's lane lock helper on the second Mac, {HOST}, has no lane app; "
                      "add it there.", result.stdout)
        self.assertIn("swift-format lint", self.steps())

    def test_runs_here_when_the_covered_files_differ_from_head(self):
        self.write("ios/App/App.swift", "struct App { let name = \"App\" }\n")
        result = self.check(check=0)
        self.assertIn("Running on this Mac: the covered files or the check's own differ from HEAD", result.stdout)
        self.assertFalse(self.ssh_events.exists())
        self.assertEqual(self.records(), [])

    def test_here_keeps_the_check_on_this_mac(self):
        self.check("--here", check=0)
        self.assertFalse(self.ssh_events.exists())
        self.assertIn("xcodebuild test", self.steps())

    def test_runs_here_while_the_lane_is_busy_and_a_slot_here_is_free(self):
        self.hold_lane("other bin/check-ios from studio for 0123456789ab")
        result = self.check(check=0)
        self.assertIn("Running on this Mac: the second Mac's lane is held by other bin/check-ios from studio for "
                      "0123456789ab, and a validation slot here is free.", result.stdout)
        self.assertIn("xcodebuild test", self.steps())
        self.assertEqual(self.remote_steps().count("xcodebuild test"), 0)

    def test_waits_for_whichever_frees_first_and_takes_the_lane(self):
        lane = self.hold_lane("nightly test runs")
        slot = self.home / ".cache/ios-app/validation-slot-1.lock"
        slot.parent.mkdir(parents=True)
        held = slot.open("a+")
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX)
        held.write("pid 1 since 2026-12-16 09:00:00 PST: bin/check-ios in /elsewhere\n")
        held.flush()
        process, output = self.start(IOS_APP_VALIDATION_SLOTS="1")
        self.wait_for_text(output, "Waiting for the second Mac's lane, held by nightly test runs, or a validation "
                                   "slot here, held by: pid 1 since 2026-12-16 09:00:00 PST", process)
        lane.close()
        self.assertEqual(process.wait(timeout=60), 0, output.read_text())
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}", output.read_text())
        self.assertNotIn("xcodebuild test", self.steps())
        # It left the queue here once the lane took it, so no ticket of its waits for a slot.
        self.assertEqual(list((self.home / ".cache/ios-app/validation-queue").iterdir()), [])

    def test_runs_here_when_the_connection_fails_during_the_run(self):
        release = self.base / "release"
        process, output = self.start(REMOTE_FAKE_HOLD_test=str(release))
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        # The connection drops: the client's ssh ends, as a lost network ends it.
        ssh = self.run_command("pgrep", "-f", "--", f"{self.tools}/ssh").stdout.split()
        self.assertTrue(ssh)
        for pid in ssh:
            os.kill(int(pid), 9)
        self.assertEqual(process.wait(timeout=60), 0, output.read_text())
        text = output.read_text()
        self.assertRegex(text, r"Running on this Mac: the (connection to the second Mac, mini, failed during its run|"
                               r"second Mac, mini, ended its run with exit status -?\d+ and no result)")
        self.assertIn("xcodebuild test", self.steps())
        release.touch()


if __name__ == "__main__":
    unittest.main()
