"""Exercise bin/check-ios's lane on a second Mac, which a fake ssh stands in for on this Mac.

The fake runs each remote command with /bin/sh in a session of its own, in the host's home folder, with the host's
fakes for home-infra's lane lock helper and for the commands only the host's desktop session takes ahead of the fake
Xcode tools on PATH. It passes on the check's environment, but for the TEST_RUNNER_ variables, which ssh passes no more
than the rest, with each variable spelled REMOTE_* replacing its unprefixed one there, and relays its input to the session, closing the session's input when its own ends. A SIGTERM ends
it with 255, as it does ssh. While the file FAKE_SSH_DROPS names holds a number above 0, each connection that a check's
evidence comes back on fails once that begins, taking 1 off. A connection that fetches a check's result waits until the
file FAKE_SSH_HOLD_FETCH names exists, when it's set, after it writes .started beside it. When FAKE_SSH_LOST names a
file, the connection that would run a check there makes it, and that one and each later one finds the host unreachable.
"""

import ast
import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import time
import unittest

from ios_fixture import Fixture, HANG_GUARD, SETTINGS, TEMPLATE, write_tool

HOST = "mini"
SIMULATOR, MY_MAC = "platform=iOS Simulator", "platform=macOS"
SSH = r'''
import os, shlex, signal, subprocess, sys, threading, time
signal.signal(signal.SIGTERM, lambda *_: os._exit(255))
args = sys.argv[1:]
index = 0
while args[index].startswith("-"):
    index += 2 if len(args[index]) == 2 and args[index][1] in "BbcDEeFIiJLlmOoPpQRSWw" else 1
host, command = args[index], " ".join(args[index + 1:])
words = shlex.split(command)
mode, lost = words[words.index("-c") + 2], os.environ.get("FAKE_SSH_LOST")
with open(os.environ["FAKE_SSH_EVENTS"], "a") as stream:
    stream.write(command.split()[0] + "\n")
if lost and mode == "run":
    open(lost, "w").close()
if os.environ.get("FAKE_SSH_UNREACHABLE") or lost and os.path.exists(lost):
    print("ssh: connect to host " + host + " port 22: Host is down", file=sys.stderr)
    sys.exit(255)
env = {key: value for key, value in os.environ.items() if not key.startswith(("REMOTE_", "TEST_RUNNER_"))}
env.update({key[len("REMOTE_"):]: value for key, value in os.environ.items() if key.startswith("REMOTE_")})
drops, release = os.environ.get("FAKE_SSH_DROPS"), os.environ.get("FAKE_SSH_HOLD_FETCH")
left = int(open(drops).read()) if drops and mode in ("run", "fetch") else 0
if mode == "fetch" and release:
    open(release + ".started", "w").close()
    while not os.path.exists(release):
        time.sleep(0.05)
session = subprocess.Popen(["/bin/sh", "-c", command], cwd=env["HOME"], env=env, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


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


def relay(source, target):
    while chunk := os.read(source.fileno(), 65536):
        # Only the evidence of a check that ended comes on this output.
        if left and target == 1:
            with open(drops, "w") as stream:
                stream.write(str(left - 1))
            os.write(target, chunk[:1024])
            print("client_loop: ssh_packet_write_poll: Connection to " + host + " port 22: Broken pipe",
                  file=sys.stderr, flush=True)
            os._exit(255)
        while chunk:
            chunk = chunk[os.write(target, chunk):]


# The session gets none of this process's own streams, which end with it, as ssh's do. As _ios_stops.start() does, start
# the threads so that a SIGTERM reaches the main one.
stops = signal.SIGINT, signal.SIGTERM, signal.SIGHUP
relays = [threading.Thread(target=relay, args=pair, daemon=True) for pair in ((session.stdout, 1), (session.stderr, 2))]
signal.pthread_sigmask(signal.SIG_BLOCK, stops)
for thread in (threading.Thread(target=forward, daemon=True), *relays):
    thread.start()
signal.pthread_sigmask(signal.SIG_UNBLOCK, stops)
for thread in relays:
    thread.join()
sys.exit(session.wait())
'''
# Relative to the host's home folder, where home-infra installs its lane lock helper.
HELPER = "Library/Application Support/home-infra/mac-mini/mac_mini_lane_lock.py"
# The helper as the lanes use it, under the host's Python 3.9: [--folder-per-lane] APP HOLDER COMMAND... takes the first
# free one of FAKE_LANES lanes, 2 by default, then the scheduled-jobs lock shared, neither with a wait. It refuses an
# app's second run unless both say --folder-per-lane. A refused run runs nothing and exits 75 after printing "busy: "
# and the holders' lines. Otherwise COMMAND gets the lane's number and its Simulator limit, 3 when no other lane is
# taken, else 2, and its exit status is the helper's. With FAKE_OLD_HELPER, it exits 64, as it does for arguments it
# doesn't take. With FAKE_HOLD_LANE, a run that got a lane starts COMMAND only once the file that names exists, after it
# writes .started beside it.
LANE_LOCK = r'''
import fcntl, json, os, subprocess, sys, time
args = sys.argv[1:]
if os.environ.get("FAKE_OLD_HELPER"):
    print("usage: mac_mini_lane_lock.py {podhaven,screenr} HOLDER COMMAND [ARGUMENT...]", file=sys.stderr)
    sys.exit(64)
apart = args[:1] == ["--folder-per-lane"]
app, holder, command = args[apart], args[apart + 1], args[apart + 2:]
folder = os.path.dirname(os.path.abspath(__file__))
lanes = os.path.join(folder, "lanes")
os.makedirs(lanes, exist_ok=True)


def take(handle, operation):
    try:
        fcntl.flock(handle, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def busy(lines):
    print("busy: " + "; ".join(lines), file=sys.stderr, flush=True)
    sys.exit(75)


with open(os.path.join(lanes, "holders.lock"), "a") as starting:
    fcntl.flock(starting, fcntl.LOCK_EX)
    held, free = [], []
    for number in range(1, int(os.environ.get("FAKE_LANES", "2")) + 1):
        lane = open(os.path.join(lanes, "lane-%d.lock" % number), "a+")
        lane.seek(0)
        if take(lane, fcntl.LOCK_EX):
            free.append((number, lane))
        else:
            held.append(json.loads(lane.read()))
    if not free:
        busy(other["line"] for other in held)
    sharing = [other["line"] for other in held if other["app"] == app and not (apart and other["folder_per_lane"])]
    if sharing:
        busy(sharing)
    jobs = open(os.path.join(folder, "scheduled-jobs.lock"), "a+")
    if not take(jobs, fcntl.LOCK_SH):
        jobs.seek(0)
        busy([jobs.read().strip() or "another job"])
    number, own = free.pop(0)
    for _, lane in free:
        lane.close()
    own.truncate(0)
    own.write(json.dumps({"app": app, "folder_per_lane": apart, "line": holder + ", pid %d" % os.getpid()}))
    own.flush()
release = os.environ.get("FAKE_HOLD_LANE")
if release:
    open(release + ".started", "w").close()
    while not os.path.exists(release) and os.getppid() != 1:
        time.sleep(0.05)
status = subprocess.run(command, env=dict(os.environ, MAC_MINI_LANE=str(number),
                                          MAC_MINI_LANE_SIMULATORS="2" if held else "3")).returncode
sys.exit(128 - status if status < 0 else status)
'''
# sudo resets the environment, so what the helper sets there reaches the check only when the command passes it on.
SUDO = r'''
import os, sys
args = sys.argv[1:]
while args[0].startswith("-"):
    args = args[2:] if args[0] == "-u" else args[1:]
for name in ("MAC_MINI_LANE", "MAC_MINI_LANE_SIMULATORS"):
    os.environ.pop(name, None)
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
# Stands in for the host's disk, whose free space FAKE_FREE_GB gives, with plenty by default, whatever this Mac has.
DISK = """
def fake_disk_usage(path):
    return type("Usage", (), {"free": int(float(os.environ.get("FAKE_FREE_GB", "500")) * 1000 ** 3)})


shutil.disk_usage = fake_disk_usage
"""
# du -sk for folders that each give their size in GB in a file named size.
DU = r'''
import sys
assert sys.argv[1] == "-sk", sys.argv
for folder in sys.argv[2:]:
    print("%d\t%s" % (float(open(folder + "/size").read()) * 1000 ** 3 / 1024, folder))
'''
# The host's /usr/bin/python3, macOS's Python 3.9, which runs bin/_ios_lane_host.py.
HOST_PYTHON = (3, 9)
# A format difference on the host ends a check soon after its commit is checked out there.
ENDS_SOON = {"REMOTE_FAKE_OUTPUT_LINT": "ios/App/App.swift:1:1: warning: [Indentation] indent",
             "REMOTE_FAKE_STATUS_LINT": "1"}


class SecondMac(Fixture):
    """The fixture adopter with its second Mac configured, for the tests below."""

    def prepare(self):
        self.remote_home = self.base / "remote-home"
        helper = self.remote_home / HELPER
        helper.parent.mkdir(parents=True)
        helper.write_text(LANE_LOCK)
        self.lane_locks = helper.with_name("lanes")
        self.lanes = self.remote_home / "Library/Caches/ios-app-lanes/app"
        commands = self.base / "remote-commands"
        commands.mkdir()
        for name, body in (("sudo", SUDO), ("launchctl", LAUNCHCTL), ("fdesetup", FDESETUP), ("du", DU)):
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
        before, main, after = text.partition('\n\nif __name__ == "__main__":\n')
        self.assertTrue(main)
        host_side.write_text(before + DISK + main + after)
        self.git("config", "app.testHost", HOST)

    def remote_steps(self):
        return self.steps(self.remote_events)

    def hold(self, path, operation=fcntl.LOCK_EX, text=None):
        """Lock a file on the host, with this text in it when given, until the test closes the returned file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock, operation)
        if text is not None:
            lock.truncate(0)
            lock.write(text)
            lock.flush()
        return lock

    def hold_lanes(self, *lines):
        """Hold the host's lanes, from the first, for another app's checks with these holder lines."""
        return [self.hold(self.lane_locks / f"lane-{number}.lock",
                          text=json.dumps({"app": "other", "folder_per_lane": True, "line": line}))
                for number, line in enumerate(lines, 1)]

    def fill_lane(self, number, **sizes):
        """Give a lane build output of these sizes in GB, by the folder's name."""
        for name, size in sizes.items():
            folder = self.lanes / f"lane-{number}/.build/xcode" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "size").write_text(str(size))

    def second_checkout(self):
        """Return a second worktree of the adopter, at a commit of its own."""
        folder = self.base / "second"
        self.git("worktree", "add", "--quiet", "-b", "second", str(folder))
        (folder / "ios/App/App.swift").write_text("struct App { let second = true }\n")
        self.run_command("git", "commit", "--quiet", "--all", "--message", "Change the app", cwd=folder)
        return folder

    def start_there(self, release, **env):
        """Start a check whose first test run on the host lasts until the file release exists, and wait for it."""
        process, output = self.start(REMOTE_FAKE_HOLD_test=str(release), **env)
        self.wait_for(f"{release}.started", "the second Mac's tests", process)
        return process, output

    def head(self, checkout):
        return self.run_command("git", "rev-parse", "HEAD", cwd=checkout).stdout.strip()

    def runs_at(self, events):
        """The destination of each test run that recorded to events and the workers it asked for, or None, in the order
        they began."""
        def option(args, name):
            return args[args.index(name) + 1].partition(",")[0] if name in args else None
        return [(option(args, "-destination"), option(args, "-parallel-testing-worker-count"))
                for args in self.events("xcodebuild", events) if args[-1] == "test"]

    def remote_tests(self):
        return self.runs_at(self.remote_events)

    def signal_commands(self, pattern, number):
        found = self.run_command("pgrep", "-f", "--", pattern).stdout.split()
        self.assertTrue(found)
        for pid in found:
            os.kill(int(pid), number)

    def drop_connection(self):
        """End the client's ssh, as a lost network does."""
        self.signal_commands(f"{self.tools}/ssh", signal.SIGTERM)

    def wait_for_lanes(self):
        """Wait until each run on the host has ended, even one that lost its connection, and so writes nothing more."""
        for number in (1, 2):
            self.hold(self.lane_locks / f"lane-{number}.lock").close()

    def drop_evidence(self, times):
        """Return the setting that fails this many connections as a check's evidence comes back on them."""
        drops = self.base / "ssh-drops"
        drops.write_text(str(times))
        return {"FAKE_SSH_DROPS": str(drops)}


class SecondMacTests(SecondMac):
    def test_the_host_side_runs_under_the_hosts_python(self):
        source = (self.repo / "bin/_ios_lane_host.py").read_text()
        ast.parse(source, feature_version=HOST_PYTHON)

    def test_runs_on_the_second_mac_streams_its_output_and_records_its_pass_here(self):
        result = self.check(check=0)
        self.assertIn("Running on the second Mac", result.stderr)
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", result.stdout)
        # The check ran there, in the lane's checkout of the exact commit, in the desktop session under nice, with the
        # Simulators the lane allows a check that starts alone.
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3")])
        self.assertNotIn("xcodebuild build", self.steps())
        lane = self.lanes / "lane-1"
        self.assertEqual(self.head(lane), self.head(self.repo))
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
        self.assertEqual(json.loads((self.lane_locks / "lane-1.lock").read_text())["line"].split(", pid")[0],
                         f"app bin/check-ios from {socket.gethostname()} for {self.head(self.repo)[:12]}")
        self.check("--verify", check=0)

    def test_a_landing_check_there_runs_the_ui_tests_chosen_here(self):
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"]["uiTestMap"] = "ios/ui-tests.json"
        self.write(".project-starter.json", json.dumps(manifest, indent=2) + "\n")
        self.write("ios/ui-tests.json", json.dumps({"target": "AppUITests", "folder": "ios/AppUITests",
                                                    "smoke": ["LaunchTests"], "covers": {"LaunchTests": []},
                                                    "none": ["ios/AppKit/*"]}) + "\n")
        self.write("ios/AppUITests/LaunchTests.swift", "final class LaunchTests: XCTestCase {}\n")
        self.commit("Map the UI tests")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        for path, text, chosen in (("ios/AppKit/Sources/AppKit/Kit.swift", "struct Kit { let size = 1 }\n", []),
                                   ("ios/App/App.swift", "struct App { let name = 1 }\n", ["LaunchTests"])):
            with self.subTest(chosen=chosen):
                self.write(path, text)
                self.commit(f"Change {path}")
                result = self.check("--landing", check=0)
                self.assertIn(f"iOS landing checks passed on the second Mac, {HOST}", result.stdout)
                self.assertIn(f"/bin/check-ios --here --test-timeout 120 --ui-tests={','.join(chosen)}",
                              self.desktop_events.read_text())
                self.assertIn(chosen, [record["uiTests"] for record in self.records()])
                self.check("--landing", "--verify", check=0)
                self.check("--verify", check=1)

    def test_two_checks_run_there_at_once_each_reporting_its_own_result(self):
        release, second = self.base / "release", self.second_checkout()
        first, output = self.start_there(release, REMOTE_IOS_APP_VALIDATION_SLOTS="1")
        # The second passes the first, in a folder of its own, with fewer Simulators and no wait for a validation slot.
        warning = "ios/App/App.swift:3:7: warning: variable 'x' was never used"
        result = self.run_command(str(second / "bin/check-ios"), cwd=second, check=False,
                                  env={"REMOTE_FAKE_OUTPUT_test": warning, "REMOTE_IOS_APP_VALIDATION_SLOTS": "1"})
        self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
        self.assertIn(f"build log: {warning}", result.stderr)
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", result.stderr)
        self.assertIsNone(first.poll(), output.read_text())
        release.touch()
        self.assertEqual(first.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", output.read_text())
        self.assertNotIn("xcodebuild test", self.steps())
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3"), (SIMULATOR, "2")])
        self.assertEqual([self.head(self.lanes / name) for name in ("lane-1", "lane-2")],
                         [self.head(self.repo), self.head(second)])
        # Each check's streamed output names this Mac's checkout, not the host's, and only the first's commit passed.
        for text in (output.read_text(), result.stdout):
            self.assertNotIn(str(self.lanes), text)
        self.assertEqual([record["commit"] for record in self.records()], [self.head(self.repo)])

    def test_uses_whichever_lane_the_helper_gives_it(self):
        self.hold_lanes("other bin/check-ios", "third bin/check-ios")
        result = self.check(check=1, REMOTE_FAKE_LANES="3", **ENDS_SOON)
        self.assertIn("in lane 3, with at most 2 Simulators at once", result.stderr)
        self.assertEqual(self.head(self.lanes / "lane-3"), self.head(self.repo))
        self.assertNotIn(str(self.lanes), result.stdout)

    def test_a_failure_there_fails_the_check_with_its_evidence_here(self):
        warning = "/lane/ios/App/App.swift:3:7: warning: variable 'x' was never used"
        result = self.check(check=1, REMOTE_FAKE_OUTPUT_test=f"{warning}\n** TEST SUCCEEDED **")
        self.assertIn(f"build log: {warning}", result.stderr)
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", result.stderr)
        self.assertNotIn("xcodebuild test", self.steps())
        self.assertEqual(json.loads((self.runs()[0] / "run.json").read_text())["result"], "failed")
        self.assertEqual(self.records(), [])

    def test_a_pass_there_after_a_rerun_records_the_rerun_here(self):
        test = "AppUITests/ListTests/testList"
        stopped = {"failureText": "Test crashed with signal term.", "targetName": "AppUITests",
                   "testIdentifierURL": f"test://com.apple.xcode/App/{test}"}
        result = self.check(check=0, REMOTE_FAKE_FAILURES=json.dumps({"Tests": {"failures": [stopped]}}))
        self.assertIn(f"passed on the second Mac, {HOST}, with no warnings, after a rerun of what failed only from "
                      f"outside the tests: {test}. Evidence:", result.stdout)
        (record,) = self.records()
        self.assertEqual([list(rerun["failures"]) for rerun in record["reruns"]], [[test]])

    def test_a_test_that_failed_there_and_passed_there_is_reported_here_once(self):
        assertion = {"failureText": "XCTAssertTrue failed", "targetName": "AppUITests",
                     "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testAdd"}
        self.check(check=1, REMOTE_FAKE_FAILURES=json.dumps({"Tests": {"failures": [assertion]}}))
        (evidence,) = self.runs()
        passed = self.check(check=0).stdout
        self.assertIn(f"passed on the second Mac, {HOST}", passed)
        self.assertIn(f" in {self.repo}, on the second Mac, {HOST}; evidence: {evidence}\n"
                      "  AppUITests/ListTests/testAdd on iPhone: XCTAssertTrue failed\n", passed)
        self.assertEqual(passed.count("are flaky"), 1)
        self.assertEqual(list(self.remote_home.rglob("*-failed-*")), [])

    def test_a_check_there_makes_the_template_it_clones_and_keeps_it(self):
        there = self.base / "remote-simulators.json"
        there.write_text(json.dumps({"default": {}}))
        self.check(check=0)
        ((made,),) = json.loads(there.read_text())["default"].values()
        self.assertEqual((made["name"], made["state"]), (TEMPLATE["name"], "Shutdown"))
        self.assertFalse((self.base / "simulators.json").exists())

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

    def test_runs_here_when_the_second_macs_disk_is_short_of_space(self):
        here = {"FAKE_OUTPUT_LINT": "ios/App/App.swift:1:1: warning: [Indentation] indent", "FAKE_STATUS_LINT": "1"}
        refused = f"Running on this Mac: the second Mac, {HOST}, can't run it: its disk has "
        result = self.check(check=1, **here, REMOTE_FAKE_FREE_GB="39.99")
        self.assertIn(refused + "39.9 GB free, under the 40.0 GB a check there needs.", result.stdout)
        # What a lane holds counts, but not past runs' evidence, and never for the reserve.
        self.fill_lane(1, DerivedData=5.06, packages=2.5, check=9)
        result = self.check(check=1, **here, REMOTE_FAKE_FREE_GB="32.42")
        self.assertIn(refused + "32.4 GB free, under the 32.5 GB a check there needs on top of its lane's build "
                      "output.", result.stdout)
        self.fill_lane(1, DerivedData=30)
        result = self.check(check=1, **here, REMOTE_FAKE_FREE_GB="19")
        self.assertIn(refused + "19.0 GB free, under the 20.0 GB", result.stdout)
        self.assertIn("swift-format lint", self.steps())
        self.assertNotIn("Running on the second Mac", result.stderr)

    def test_runs_there_with_room_for_what_its_lane_lacks_or_a_report_without_free_space(self):
        def runs_there(**env):
            result = self.check(check=1, **ENDS_SOON, **env)
            self.assertIn("Running on the second Mac", result.stderr)
            self.assertNotIn("Running on this Mac", result.stdout)
        runs_there(REMOTE_FAKE_FREE_GB="40")
        self.fill_lane(1, DerivedData=5, packages=2.5)
        runs_there(REMOTE_FAKE_FREE_GB="32.6")
        host_side = self.repo / "bin/_ios_lane_host.py"
        text = host_side.read_text()
        self.assertEqual(text.count('report["free"] ='), 1)
        host_side.write_text(text.replace("    print(json.dumps(report))", '    del report["free"]\n'
                                          "    print(json.dumps(report))"))
        self.git("commit", "--quiet", "--all", "--message", "Report no free space")
        runs_there()

    def test_runs_here_when_the_lane_it_gets_is_short_of_space(self):
        # The probe counts the fullest lane, but the check gets the other one.
        self.fill_lane(2, DerivedData=9)
        result = self.check(REMOTE_FAKE_FREE_GB="33")
        self.assertIn("The second Mac can't run the check in lane 1: its disk has 33.0 GB free, under the 40.0 GB a "
                      "check there needs", result.stderr)
        self.assertIn(f"Running on this Mac: the second Mac, {HOST}, ended its run with exit status 3 and no result.",
                      result.stdout)
        self.assertIn("xcodebuild test", self.steps())
        self.assertNotIn("xcodebuild test", self.remote_steps())

    def test_runs_here_when_the_hosts_helper_takes_no_folder_per_lane(self):
        result = self.check(check=1, FAKE_STATUS_LINT="1", FAKE_OUTPUT_LINT="App.swift:1:1: warning: [Spacing]",
                            REMOTE_FAKE_OLD_HELPER="1")
        self.assertIn(f"Running on this Mac: home-infra's lane lock helper on the second Mac, {HOST}, doesn't take "
                      "--folder-per-lane; install the current one with home-infra's bin/deploy-mac-mini.",
                      result.stdout)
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

    def test_runs_here_while_every_lane_is_taken_and_a_slot_here_is_free(self):
        self.hold_lanes("other bin/check-ios from studio for 0123456789ab", "third bin/check-ios")
        result = self.check(check=0)
        self.assertIn("Running on this Mac: the second Mac is busy with other bin/check-ios from studio for "
                      "0123456789ab; third bin/check-ios, and a validation slot here is free.", result.stdout)
        self.assertIn("xcodebuild test", self.steps())
        self.assertEqual(self.remote_steps().count("xcodebuild test"), 0)

    def test_waits_for_whichever_frees_first_and_takes_the_lane(self):
        lane, _ = self.hold_lanes("nightly test runs", "third bin/check-ios")
        slot = self.home / ".cache/ios-app/validation-slot-1.lock"
        slot.parent.mkdir(parents=True)
        held = slot.open("a+")
        self.addCleanup(held.close)
        fcntl.flock(held, fcntl.LOCK_EX)
        held.write("pid 1 since 2026-12-16 09:00:00 PST: bin/check-ios in /elsewhere\n")
        held.flush()
        process, output = self.start(IOS_APP_VALIDATION_SLOTS="1")
        self.wait_for_text(output, "Waiting for a lane on the second Mac, busy with nightly test runs; third "
                                   "bin/check-ios, or a validation slot here, held by: pid 1 since 2026-12-16 "
                                   "09:00:00 PST", process)
        lane.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}", output.read_text())
        self.assertNotIn("xcodebuild test", self.steps())
        # It left the queue here once the lane took it, so no ticket of its waits for a slot.
        self.assertEqual(list((self.home / ".cache/ios-app/validation-queue").iterdir()), [])

    def test_a_pass_there_survives_a_connection_that_fails_before_its_evidence_arrives(self):
        # The first try to fetch the evidence fails partway too.
        result = self.check(check=0, **self.drop_evidence(2))
        self.assertIn(f"The connection to the second Mac, {HOST}, failed during its run, so this Mac asks it for the "
                      "check's result.", result.stdout)
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}, with no warnings", result.stdout)
        # Nothing ran again, there or here.
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3")])
        self.assertNotIn("xcodebuild build", self.steps())
        (run,) = self.runs()
        self.assertEqual(json.loads((run / "run.json").read_text())["result"], "passed")
        self.assertTrue((run / "Tests-iPhone.xcresult/summary.json").is_file())
        (record,) = self.records()
        self.assertEqual((record["host"], record["evidence"]), (HOST, str(run)))
        # The output says so only once this Mac has the pass.
        self.assertEqual(result.stdout.count("Recorded this pass"), 1)
        self.assertGreater(result.stdout.index("Recorded this pass"), result.stdout.index("passed on the second Mac"))

    def test_a_failure_there_survives_a_connection_that_fails_before_its_evidence_arrives(self):
        result = self.check(check=1, **ENDS_SOON, **self.drop_evidence(1))
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}: Swift format check failed", result.stderr)
        self.assertEqual(self.remote_steps().count("swift-format lint"), 1)
        self.assertNotIn("swift-format lint", self.steps())

    def test_runs_here_when_a_result_there_never_arrives(self):
        result = self.check(check=0, **self.drop_evidence(1000))
        gave_up = (f"Running on this Mac: the connection to the second Mac, {HOST}, failed during its run, and each "
                   "try to fetch the check's result failed too.")
        self.assertIn(gave_up, result.stdout)
        self.assertIn("xcodebuild test", self.steps())
        # The pass there isn't recorded here, and no output says that it is.
        self.assertGreater(result.stdout.index("Recorded this pass"), result.stdout.index(gave_up))
        (record,) = self.records()
        self.assertIsNone(record["host"])

    def test_runs_here_at_once_when_the_second_mac_is_lost_before_the_check_starts_there(self):
        # The check there never began, so it left no result to ask for, which would keep this one from a free slot here.
        result = self.check(check=0, FAKE_SSH_LOST=str(self.base / "lost"))
        self.assertNotIn("asks it for the check's result", result.stdout)
        self.assertIn(f"Running on this Mac: the second Mac, {HOST}, can't run it: sending the commit to it failed: ",
                      result.stdout)
        self.assertIn("xcodebuild test", self.steps())

    def test_a_stop_ends_a_check_that_waits_for_its_result(self):
        fetch = self.base / "fetch"
        process, output = self.start(FAKE_SSH_HOLD_FETCH=str(fetch), **ENDS_SOON, **self.drop_evidence(1))
        self.wait_for(f"{fetch}.started", "the connection that fetches its result", process)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())

    def test_starts_over_in_a_free_lane_when_the_connection_fails_during_the_run(self):
        release, shutdown = self.base / "release", self.base / "shutdown"
        process, output = self.start_there(release, REMOTE_FAKE_HOLD_shutdown=str(shutdown))
        self.drop_connection()
        # The run there stops, and gets the time to delete its Simulator, while the check runs in the other lane.
        self.wait_for(f"{shutdown}.started", "the second Mac's cleanup", process)
        self.wait_for_text(output, "in lane 2", process)
        for path in (shutdown, release):
            path.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn(f"The check on the second Mac, {HOST}, hadn't finished, so it starts over, there or here.",
                      output.read_text())
        self.assertIn(f"iOS checks passed on the second Mac, {HOST}", output.read_text())
        self.assertEqual(self.remote_tests(), [(SIMULATOR, "3"), (SIMULATOR, "2")])
        self.assertNotIn("xcodebuild test", self.steps())
        self.wait_for_lanes()
        self.assertNotIn("ios-app-check", (self.base / "remote-simulators.json").read_text())

    def test_runs_here_once_the_connection_has_failed_during_two_runs(self):
        release, started, fetch = (self.base / name for name in ("release", "release.started", "fetch"))
        process, output = self.start_there(release, FAKE_SSH_HOLD_FETCH=str(fetch))
        started.unlink()
        self.drop_connection()
        # The run there was stopped, which its report says, so its failure isn't the check's.
        self.wait_for_lanes()
        (stopped,) = self.lanes.glob("lane-1/.build/xcode/check/*/run.json")
        report = json.loads(stopped.read_text())
        self.assertEqual((report["result"], report["stopped"]), ("failed", True))
        fetch.touch()
        self.wait_for(started, "the second Mac's tests again", process)
        self.drop_connection()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertIn(f"Running on this Mac: the connection to the second Mac, {HOST}, failed during its run again.",
                      output.read_text())
        self.assertIn("xcodebuild test", self.steps())
        self.assertEqual([record["host"] for record in self.records()], [None])
        self.wait_for_lanes()

    def mirror_refs(self):
        listing = self.run_command("git", "for-each-ref", "--format=%(refname)", cwd=self.lanes / "mirror.git").stdout
        return set(listing.split())

    def test_checks_delete_old_refs_from_the_mirror_only_while_no_other_uses_it(self):
        self.check(check=1, **ENDS_SOON)
        own, head, now = self.mirror_refs(), self.head(self.repo), int(time.time())
        self.assertEqual(len(own), 1, own)
        # As checks 6 and 8 days ago, and one of an earlier bundle, which named its ref for its commit, left them.
        recent, *stale = (f"refs/check-ios/{name}" for name in (f"{now - 6 * 86400}-1", f"{now - 8 * 86400}-1", head))
        for ref in (recent, *stale):
            self.run_command("git", "update-ref", ref, head, cwd=self.lanes / "mirror.git")
        push = self.hold(self.lanes / "mirror.lock", fcntl.LOCK_SH)
        self.check(check=1, **ENDS_SOON)
        refs = self.mirror_refs()
        self.assertEqual(len(refs), 5, refs)
        self.assertLessEqual({*own, recent, *stale}, refs)
        push.close()
        self.check(check=1, **ENDS_SOON)
        kept = self.mirror_refs()
        self.assertEqual(len(kept), 4, kept)
        self.assertLessEqual(refs - set(stale), kept)

    def test_a_push_waits_while_another_check_deletes_from_the_mirror(self):
        self.run_command("git", "init", "--quiet", "--bare", str(self.lanes / "mirror.git"))
        tidying = self.hold(self.lanes / "mirror.lock")
        process, output = self.start(**ENDS_SOON)
        self.wait_for_text(self.ssh_events, "/usr/bin/python3\n/usr/bin/python3\n", process)
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(timeout=1)
        self.assertEqual(self.mirror_refs(), set())
        tidying.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", output.read_text())

    def test_an_apps_first_checks_can_make_its_mirror_at_once(self):
        env = {**self.env, "HOME": str(self.remote_home), "PATH": self.env["REMOTE_PATH"]}
        probes = [subprocess.Popen(["/usr/bin/python3", str(self.repo / "bin/_ios_lane_host.py"), "probe", "app"],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                  for _ in range(4)]
        for probe in probes:
            stdout, stderr = probe.communicate(timeout=HANG_GUARD)
            self.assertEqual((probe.returncode, stderr), (0, ""))
            self.assertEqual(json.loads(stdout)["folder"], str(self.lanes))
        self.assertEqual(self.mirror_refs(), set())

    def test_a_lane_checks_commits_on_either_side_of_a_package_update(self):
        versions = "ios/AppKit/Package.resolved"
        self.write(versions, '{"pins": ["sentry-cocoa 9.30.1"]}\n')
        before = self.commit("Track the package versions")
        self.write(versions, '{"pins": ["sentry-cocoa 9.32.0"]}\n')
        after = self.commit("Update sentry-cocoa")
        for commit, scratch in ((before, False), (after, True), (after, False), (before, True)):
            self.git("reset", "--quiet", "--hard", commit)
            result = self.check(check=0)
            self.assertIn("passed on the second Mac", result.stdout)
            self.assertEqual("Building .build/xcode/DerivedData from scratch" in result.stdout, scratch)

    def test_makes_a_lanes_broken_checkout_again(self):
        self.check(check=1, **ENDS_SOON)
        lane = self.lanes / "lane-1"
        (lane / ".git").unlink()
        # As a run killed while it made the checkout leaves it.
        (self.lanes / "mirror.git/worktrees/lane-1/locked").write_text("initializing\n")
        self.assertIn(f"bin/check-ios failed on the second Mac, {HOST}", self.check(check=1, **ENDS_SOON).stderr)
        self.assertEqual(self.head(lane), self.head(self.repo))


class SecondMacWithMyMacTests(SecondMac):
    settings = {**SETTINGS, "destinations": ["My Mac", "iPhone"]}

    def test_runs_other_tests_here_while_the_lanes_and_my_mac_are_busy(self):
        self.hold_lanes("nightly test runs", "third bin/check-ios")
        my_mac = self.hold(self.home / ".cache/ios-app/my-mac-tests.lock", text="pid 1: bin/check-ios in /elsewhere\n")
        process, output = self.start()
        self.wait_for_text(output, "Waiting for the My Mac test lock", process)
        self.assertIn("a validation slot here is free", output.read_text())
        # It built its app and ran its Simulator's tests here meanwhile, but not those on My Mac.
        self.assertEqual(self.steps().count("xcodebuild build"), 1)
        self.assertEqual(self.runs_at(self.events_file), [(SIMULATOR, "3")])
        my_mac.close()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
        self.assertEqual(self.runs_at(self.events_file), [(SIMULATOR, "3"), (MY_MAC, None)])

    def test_my_mac_tests_there_wait_for_each_other_while_other_work_goes_on(self):
        release, second = self.base / "release", self.second_checkout()
        first, first_output = self.start_there(release)
        other, other_output = self.start(checkout=second)
        self.wait_for_text(other_output, "Waiting for the My Mac test lock", other)
        # The second check built its app and ran its Simulator's tests meanwhile, but not those on My Mac.
        self.assertEqual(self.remote_tests(), [(MY_MAC, None), (SIMULATOR, "2")])
        self.assertEqual(self.remote_steps().count("xcodebuild build"), 2)
        self.assertIsNone(first.poll(), first_output.read_text())
        release.touch()
        for process, output in ((first, first_output), (other, other_output)):
            self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())
            self.assertIn(f"iOS checks passed on the second Mac, {HOST}", output.read_text())
        self.assertCountEqual(self.remote_tests(), [(MY_MAC, None)] * 2 + [(SIMULATOR, "2"), (SIMULATOR, "3")])


if __name__ == "__main__":
    unittest.main()
