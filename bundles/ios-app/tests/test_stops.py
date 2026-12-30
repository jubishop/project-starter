"""Stop bin/check-ios, alone and as the gate of a release, by each signal that can stop it, and find no Simulator left.

bin/version stands in for the release commands, which all run their gate and stop the same way: it needs no App Store
Connect or Sentry, only an origin to push its version change to.
"""

from contextlib import ExitStack, contextmanager, suppress
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import textwrap
import time
import unittest

from ios_fixture import Fixture, HANG_GUARD, ROOT, SETTINGS, stop_once, write_tool

VERSION_FILE = "ios/Config/Version.xcconfig"


class Stops(Fixture):
    def setUp(self):
        super().setUp()
        # A check would inherit a signal this suite ignores, SIGHUP under nohup or SIGINT in a shell's background job; it
        # starts with the default for one handled here.
        for number, handler in ((signal.SIGHUP, lambda *_: None), (signal.SIGINT, signal.default_int_handler)):
            self.addCleanup(signal.signal, number, signal.signal(number, handler))

    def start_held(self, step, *args, **env):
        """Start a check, wait until its step holds, and return the check, its output, and the file that lets the step
        go on."""
        release = self.base / f"release-{step}"
        process, output = self.start(*args, **{f"FAKE_HOLD_{step}": str(release)}, **env)
        self.wait_for(f"{release}.started", f"its {step} step", process)
        return process, output, release

    def assert_stopped(self, process, output):
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assert_no_simulators(output.read_text())

    def assert_no_simulators(self, output):
        self.assertIn("simctl clone", self.steps())
        self.assertEqual(self.left(), [], output)


def in_a_finally(stops, make, work, delete):
    with stops.held():
        made = make()
        try:
            with stops.released():
                work()
        finally:
            delete(made)


def on_a_stack(stops, make, work, delete):
    with stops.held(), ExitStack() as cleanup, stops.released():
        with stops.held():
            cleanup.callback(delete, make())
        work()


def in_a_context_manager(stops, make, work, delete):
    @contextmanager
    def thing():
        with stops.held():
            made = make()
            try:
                yield
            finally:
                delete(made)

    with thing(), stops.released():
        work()


class MomentTests(unittest.TestCase):
    """Send the first stop at each moment of the ways to clean up that bin/_ios_stops.py gives, one run for each."""

    def setUp(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, number, signal.getsignal(number))

    def stopped_at(self, moment, form):
        """Run the form, sending a SIGTERM before the bytecode instruction that this moment numbers. Return whether it
        got that far, whether it was interrupted, and what it made, worked on, and deleted."""
        spec = importlib.util.spec_from_file_location("stops", ROOT / "bundles/ios-app/files/bin/_ios_stops.py")
        stops = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stops)
        stops.catch()
        left, done, sent, interrupted = moment, [], False, False

        def make():
            done.append("made")
            return "thing"

        def delete(made):
            done.append("deleting " + made)
            done.append("deleted " + made)

        def run():
            # A stop halfway into or out of an except clause, where Python itself takes none, leaves the exception
            # current, but only until the generator that caught it ends.
            form(stops, make, lambda: done.append("worked"), delete)
            monitoring.set_events(monitoring.DEBUGGER_ID, 0)
            yield from ()

        def count(_code, _offset):
            nonlocal left, sent
            left -= 1
            if left < 0 and not sent:
                sent = True
                signal.raise_signal(signal.SIGTERM)

        monitoring, instruction = sys.monitoring, sys.monitoring.events.INSTRUCTION
        monitoring.use_tool_id(monitoring.DEBUGGER_ID, "test_stops")
        monitoring.register_callback(monitoring.DEBUGGER_ID, instruction, count)
        try:
            monitoring.set_events(monitoring.DEBUGGER_ID, instruction)
            next(run(), None)
        except KeyboardInterrupt:
            interrupted = True
        finally:
            monitoring.set_events(monitoring.DEBUGGER_ID, 0)
            monitoring.free_tool_id(monitoring.DEBUGGER_ID)
        return sent, interrupted, done

    def test_a_first_stop_at_any_moment_raises_once_and_leaves_the_cleanup_whole(self):
        for form in (in_a_finally, on_a_stack, in_a_context_manager):
            with self.subTest(form.__name__):
                moment, found = 0, []
                while (run := self.stopped_at(moment, form))[0]:
                    found.append(run[1:])
                    moment += 1
                self.assertEqual(run, (False, False, ["made", "worked", "deleting thing", "deleted thing"]))
                self.assertEqual([moment for moment, (interrupted, _) in enumerate(found) if not interrupted], [])
                self.assertEqual([moment for moment, (_, done) in enumerate(found)
                                  if done and done[-2:] != ["deleting thing", "deleted thing"]], [])
                # Some stops came before the work, and some after it, the last once nothing was left to clean up.
                self.assertEqual({tuple(done) for _, done in found},
                                 {(), ("made", "deleting thing", "deleted thing"), tuple(run[2])})

    def test_released_raises_a_stop_that_waits_before_the_work_begins(self):
        def form(stops, make, work, delete):
            in_a_finally(stops, lambda: [make(), signal.raise_signal(signal.SIGTERM)][0], work, delete)

        self.assertEqual(self.stopped_at(sys.maxsize, form), (False, True, ["made", "deleting thing", "deleted thing"]))


class CheckStops(Stops):
    def test_a_closed_terminal_stops_the_check_and_deletes_its_simulators(self):
        process, output, _ = self.start_held("test")
        process.send_signal(signal.SIGHUP)
        self.assert_stopped(process, output)

    def test_output_that_has_nowhere_to_go_keeps_no_clone(self):
        release = self.base / "release"
        with subprocess.Popen([str(self.repo / "bin/check-ios")], cwd=self.repo, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,
                              env={**self.env, "FAKE_HOLD_test": str(release)}) as process:
            self.wait_for(f"{release}.started", "its tests")
            # As xcodebuild leaves its clones when a check stops its tests.
            state = self.simulators()
            state["testing"] = {"runtime-27-0": [
                {"name": f"Clone {number} of ios-app-check-app-{process.pid}", "udid": f"CLONE-{number}",
                 "state": "Booted"} for number in (1, 2)]}
            (self.base / "simulators.json").write_text(json.dumps(state))
            # Whatever read the check's output, such as the terminal, is gone before the check reports the cleanup.
            process.stdout.close()
            process.send_signal(signal.SIGHUP)
            process.wait(timeout=HANG_GUARD)
        self.assert_no_simulators("")

    def test_a_second_stop_leaves_the_cleanup_alone(self):
        shutdown = self.base / "shutdown"
        process, output, _ = self.start_held("test", FAKE_HOLD_shutdown=str(shutdown))
        process.terminate()
        self.wait_for(f"{shutdown}.started", "the cleanup", process)
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            process.send_signal(number)
            time.sleep(0.2)
        shutdown.touch()
        self.assert_stopped(process, output)

    def test_a_stop_during_the_cleanup_that_follows_the_tests_leaves_it_alone(self):
        process, output, release = self.start_held("shutdown")
        process.terminate()
        time.sleep(0.2)
        release.touch()
        self.assert_stopped(process, output)

    def test_a_stop_just_as_the_cleanup_begins_leaves_it_alone(self):
        result = self.check(check=130, **stop_once(self.base, "delete_own"))
        self.assertIn("xcodebuild test", self.steps())
        self.assert_no_simulators(result.stdout + result.stderr)

    def test_a_stop_while_simctl_clones_the_simulator_deletes_it(self):
        process, output, release = self.start_held("clone")
        process.terminate()
        time.sleep(0.2)
        release.touch()
        self.assert_stopped(process, output)

    def test_a_stop_during_a_rerun_deletes_its_simulator(self):
        stopped = {"failureText": "Test crashed with signal term.", "targetName": "AppUITests",
                   "testIdentifierURL": "test://com.apple.xcode/App/AppUITests/ListTests/testList"}
        process, output, _ = self.start_held("Rerun", FAKE_FAILURES=json.dumps({"Tests": {"failures": [stopped]}}))
        process.terminate()
        self.assert_stopped(process, output)

    def test_nohup_keeps_a_check_running_past_its_closed_terminal(self):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        process, output, release = self.start_held("test")
        process.send_signal(signal.SIGHUP)
        release.touch()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 0, output.read_text())


# A swift whose package tests are the step a test stops, up to the test's own code. A step records each command it
# starts, itself first, and can wait until the stop has listed the processes some number of times.
STEP = """
import os, signal, subprocess, sys, time
from pathlib import Path
base = Path(os.environ["FAKE_STEP"])
if sys.argv[1:] == ["--version"]:
    print("swift-driver version: 1.0 Apple Swift version 6.4")
    sys.exit()


def record(number, pid):
    (base / "recording").write_text(str(pid))
    (base / "recording").rename(base / f"command-{number}")


def wait_for(name):
    deadline = time.monotonic() + HANG_GUARD
    while not (base / name).exists() and time.monotonic() < deadline:
        time.sleep(0.01)


"""
# Has each of a stop's listings make the file listing-<number>, counting from 1, then run the test's own code before the
# stop gets that listing, found. paused says whether the step was paused by then.
LISTED = """
def listed(pids, groups, collect=collect_processes):
    found = collect(pids, groups)
    base = Path(os.environ["FAKE_STEP"])
    number = len(list(base.glob("listing-*"))) + 1
    (base / f"listing-{number}").touch()
    paused = found[3] is not None and int((base / "command-0").read_text()) not in found[3]
"""
# Follows the fixture's hook in each Python as it starts, and has time stand still for the check until its step has
# recorded itself. So a limit reaches neither the steps before that one nor the step while it starts, however long a
# loaded Mac takes for them.
HELD_TIME = """
import time
if os.path.basename(sys.argv[0]) == "check-ios":
    recorded, clock, begun = os.path.join(os.environ["FAKE_STEP"], "command-0"), time.monotonic, time.monotonic()
    time.monotonic = lambda: clock() if os.path.exists(recorded) else begun
"""
# A ps that never answers, as on a Mac so loaded that its kernel keeps ps waiting.
DEAF_PS = "import time\ntime.sleep(HANG_GUARD)\n"
# An xcodebuild that runs its tests until it is stopped. At SIGINT, unless that is ignored, it waits FAKE_BUNDLE_WAIT
# seconds, then prints far more than a pipe holds before its result bundle is whole, as the real one does. SIGTERM ends
# it with no bundle.
XCODEBUILD = """
import os, signal, sys, time
from pathlib import Path
base, bundle = Path(os.environ["FAKE_STEP"]), Path(sys.argv[sys.argv.index("-resultBundlePath") + 1])


def finish(*_):
    (base / "interrupted").touch()
    time.sleep(float(os.environ.get("FAKE_BUNDLE_WAIT", 0)))
    print("In flight operation\\n" * 20000 + os.environ.get("FAKE_LATE_OUTPUT", ""))
    print("xcodebuild[1:2] [MT] IDEResultKit: Warning: While writing a result bundle to " + str(bundle) + ", not all "
          "contents have been imported", flush=True)
    bundle.mkdir(parents=True)
    (bundle / "Info.plist").touch()
    sys.exit(73)


def end(*_):
    (base / "terminated").touch()
    os._exit(1)


signal.signal(signal.SIGTERM, end)
if signal.getsignal(signal.SIGINT) != signal.SIG_IGN:
    signal.signal(signal.SIGINT, finish)
print("The last test began", flush=True)
(base / "testing").touch()
time.sleep(HANG_GUARD)
"""


def name_xcodebuild(folder):
    """Return a Python for the fakes whose processes the system names xcodebuild: a link, or on a Mac, which names one for
    the file a link leads to, a copy."""
    python = folder / "bin/xcodebuild"
    python.parent.mkdir()
    if sys.platform != "darwin":
        python.symlink_to(sys.executable)
        return python
    # A framework Python, such as Homebrew's, runs this program in place of sys.executable.
    program = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
    shutil.copy(program if program.exists() else sys.executable, python)
    # Tells the copy where its library is, as a virtual environment's does.
    (folder / "pyvenv.cfg").write_text(f"home = {Path(sys.executable).resolve().parent}\n")
    return python


class BundleStops(Stops):
    """Stop a test run that hangs, and find the result bundle that only an interrupted xcodebuild writes."""

    # An xcodebuild that takes longer to write its bundle than a test waits for the check, which would let it.
    SLOW = {"FAKE_BUNDLE_WAIT": str(2 * HANG_GUARD), "IOS_APP_CHECK_BUNDLE_SECONDS": str(2 * HANG_GUARD)}

    def setUp(self):
        super().setUp()
        fakes = self.base / "fakes"
        fakes.mkdir()
        (self.tools / "xcodebuild").rename(fakes / "xcodebuild")
        tests = write_tool(self.base, "tests.py", XCODEBUILD)
        write_tool(self.tools, "xcodebuild", f"""
import os, sys
if sys.argv[-1] == "test":
    os.execv({str(name_xcodebuild(self.base))!r}, ["xcodebuild", {str(tests)!r}, *sys.argv[1:]])
os.execv({str(fakes / "xcodebuild")!r}, sys.argv)
""")

    def start_tests(self, *args, **env):
        process, output = self.start(*args, FAKE_STEP=str(self.base), **env)
        self.wait_for(self.base / "testing", "its tests", process)
        return process, output

    def bundle(self):
        return self.runs()[-1] / "Tests-iPhone.xcresult"

    def starts_over(self):
        """Return whether the next check builds from scratch, as after a build that printed a warning."""
        return (self.repo / ".build/xcode/DerivedData.warned").exists()

    def test_ctrl_c_ends_a_test_run_at_once_without_its_result_bundle(self):
        process, output = self.start_tests(**self.SLOW)
        process.send_signal(signal.SIGINT)
        self.assert_stopped(process, output)
        self.assertFalse((self.base / "interrupted").exists(), output.read_text())
        # The SIGTERM ended it, so it was gone before the grace period, which ends in a SIGKILL.
        self.assertTrue((self.base / "terminated").exists(), output.read_text())
        self.assertFalse(self.bundle().exists(), output.read_text())
        self.assertNotIn("result bundle", output.read_text())

    def test_ctrl_c_ends_a_time_limit_s_wait_for_the_result_bundle(self):
        process, output = self.start_tests("--test-timeout", "0.1", **self.SLOW)
        self.wait_for(self.base / "interrupted", "the time limit", process)
        process.send_signal(signal.SIGINT)
        self.assert_stopped(process, output)
        self.assertTrue((self.base / "terminated").exists(), output.read_text())
        self.assertIn("bin/check-ios stopped before it finished.", output.read_text())

    def test_the_end_of_a_killed_check_ends_a_time_limit_s_wait_for_the_result_bundle(self):
        process, output = self.start_tests("--test-timeout", "0.1", **self.SLOW)
        self.wait_for(self.base / "interrupted", "the time limit", process)
        process.kill()
        process.wait()
        self.wait_for(self.base / "terminated", "the end of its tests")

    def test_a_test_run_past_its_limit_leaves_its_result_bundle_and_shows_its_last_output(self):
        # As a shell starts a background job, with SIGINT ignored.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        process, output = self.start_tests("--test-timeout", "0.1", FAKE_LATE_OUTPUT="ld: warning: old library\n",
                                           IOS_APP_CHECK_PROGRESS_MINUTES="0.002")
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertTrue((self.bundle() / "Info.plist").exists(), output.read_text())
        report = output.read_text()
        self.assertIn("The last test began\nTests on iPhone: stopped after 0.1 minutes without finishing; see ", report)
        self.assertIn(f" and {self.bundle()}\n", report)
        # The hung run wrote nothing after its first line, so the check said once that it was still running.
        self.assertEqual(report.count("Tests on iPhone: still running after"), 1, report)
        self.assert_no_simulators(report)
        self.assertTrue(self.starts_over())

    @unittest.skipUnless(sys.platform == "darwin", "a stop reads the processes from ps on other systems")
    def test_a_limit_keeps_the_result_bundle_on_a_mac_whose_ps_never_answers(self):
        write_tool(self.tools, "ps", DEAF_PS)
        process, output = self.start_tests("--test-timeout", "0.1")
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertTrue((self.bundle() / "Info.plist").exists(), output.read_text())
        self.assertFalse((self.base / "terminated").exists(), output.read_text())

    def test_a_limit_stops_a_test_run_whose_log_is_gone(self):
        process, output = self.start_tests("--test-timeout", "0.1")
        (self.runs()[-1] / "tests-iPhone.log").unlink()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1, output.read_text())
        self.assertIn("Tests on iPhone: stopped after 0.1 minutes without finishing", output.read_text())
        self.assertTrue((self.bundle() / "Info.plist").exists(), output.read_text())


class StepStops(Stops):
    """Stop a step that starts commands in sessions of their own meanwhile, and cut a stop short. On a Mac, ps never
    answers."""

    def stop_step(self, step, listed="", silent=False):
        """Stop a check whose package tests run the Python code step, running the code listed after each of the stop's
        listings, and wait until the check has ended. When silent, the check stops the step itself, once that has printed
        nothing for a while."""
        write_tool(self.tools, "swift", STEP + step)
        if sys.platform == "darwin":
            write_tool(self.tools, "ps", DEAF_PS)
        supervisor, main = self.repo / "bin/_ios_step.py", '\nif __name__ == "__main__":\n'
        text = supervisor.read_text()
        self.assertEqual(text.count(main), 1)
        hook = (f"from pathlib import Path\nHANG_GUARD = {HANG_GUARD}\n{LISTED}{textwrap.indent(listed, '    ')}\n"
                "    return found\n\n\ncollect_processes = listed\n")
        supervisor.write_text(text.replace(main, hook + main))
        self.addCleanup(self.end_commands)
        limit = {"IOS_APP_CHECK_QUIET_MINUTES": "0.02"} if silent else {}
        if silent:
            with (self.base / "hooks/sitecustomize.py").open("a") as hooks:
                hooks.write(HELD_TIME)
        process, output = self.start(FAKE_STEP=str(self.base), **limit)
        self.wait_for(self.base / "command-0", "its step", process)
        if not silent:
            process.terminate()
        self.assertEqual(process.wait(timeout=HANG_GUARD), 1 if silent else 130, output.read_text())
        if silent:
            self.assertIn("Package tests in ios/AppKit: stopped after 0.02 minutes without output", output.read_text())

    def running(self):
        """Return each command the step recorded that still runs, with its process ID."""
        found = {}
        for path in self.base.glob("command-*"):
            with suppress(ProcessLookupError):
                os.kill(int(path.read_text()), 0)
                found[path.name] = int(path.read_text())
        return found

    def end_commands(self):
        for pid in self.running().values():
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)

    def test_a_stop_ends_each_command_that_starts_while_it_lists_them(self):
        # Each command starts the next once the stop has read the processes, and only then does it get that listing.
        self.stop_step("""
number = int(sys.argv[1]) if sys.argv[1].isdigit() else 0
record(number, os.getpid())
if number < 3:
    wait_for(f"listing-{number + 1}")
    subprocess.Popen([sys.executable, __file__, str(number + 1)], start_new_session=True)
wait_for("never")
""", """
deadline = time.monotonic() + HANG_GUARD
while number <= 3 and not (base / f"command-{number}").exists() and time.monotonic() < deadline:
    time.sleep(0.01)
""")
        self.assertEqual(self.running(), {})
        self.assertTrue((self.base / "command-3").exists())

    def test_a_stop_ends_a_command_that_a_step_s_cleanup_leaves_running(self):
        self.stop_step("""
def clean_up(*_):
    record(1, subprocess.Popen(["sleep", str(HANG_GUARD)], start_new_session=True).pid)
    # The first listing from now on may have begun before that command did.
    wait_for(f"listing-{len(list(base.glob('listing-*'))) + 2}")
    (base / "cleaned-up").touch()
    sys.exit()


signal.signal(signal.SIGTERM, clean_up)
record(0, os.getpid())
wait_for("never")
""")
        self.assertTrue((self.base / "cleaned-up").exists(), "the stop didn't list the processes again meanwhile")
        self.assertEqual(self.running(), {})

    def test_a_stop_lets_each_command_in_a_group_of_its_own_clean_up(self):
        # Each of the step's six parents ends at once, three on their SIGTERM and three, each an xcodebuild, on the
        # SIGINT that a limit sends. Were a group it started still paused then, the kernel would send that group a
        # SIGHUP. How many commands that would reach depends on timing, so each starts ten.
        xcodebuild = name_xcodebuild(self.base)
        write_tool(self.base, "parent.py", STEP + """
signal.signal(signal.SIGINT, signal.SIG_DFL)
record(sys.argv[1], os.getpid())
time.sleep(HANG_GUARD)
""")
        self.stop_step(f"xcodebuild = {str(xcodebuild)!r}" + """
def clean_up(*_):
    (base / f"cleaned-up-{number}").touch()
    os._exit(0)


signal.signal(signal.SIGTERM, clean_up)
for parent in range(1, 67, 11):
    if os.fork():
        wait_for(f"command-{parent}")
        print(f"Parent {parent} started", flush=True)
        continue
    os.setpgid(0, 0)
    for number in range(parent + 1, parent + 11):
        pid = os.fork()
        if not pid:
            signal.alarm(HANG_GUARD)
            signal.pause()
        os.setpgid(pid, pid)
        record(number, pid)
    if parent % 2:
        os.execv(xcodebuild, ["xcodebuild", base / "parent.py", str(parent)])
    record(parent, os.getpid())
    os.execvp("sleep", ["sleep", str(HANG_GUARD)])
# The limit can stop this one as soon as it has recorded itself.
signal.signal(signal.SIGTERM, signal.SIG_DFL)
record(0, os.getpid())
os.execvp("sleep", ["sleep", str(HANG_GUARD)])
""", silent=True)
        self.assertEqual(len(list(self.base.glob("cleaned-up-*"))), 60)
        self.assertEqual(self.running(), {})

    def test_a_limit_interrupts_only_the_xcodebuild_that_a_step_s_program_runs(self):
        # The program would kill its xcodebuild soon after a SIGINT of its own, as subprocess.run() does.
        xcodebuild = name_xcodebuild(self.base)
        write_tool(self.base, "tests.py", XCODEBUILD)
        self.stop_step(f"xcodebuild = {str(xcodebuild)!r}" + """
signal.signal(signal.SIGINT, lambda *_: (base / "step-interrupted").touch())
signal.signal(signal.SIGTERM, lambda *_: (base / "cleaned-up").touch() or sys.exit())
build = subprocess.Popen(["xcodebuild", base / "tests.py", "-resultBundlePath", base / "Build.xcresult"],
                         executable=xcodebuild)
wait_for("testing")
record(0, os.getpid())
(base / "status").write_text(str(build.wait()))
wait_for("never")
""", silent=True)
        self.assertEqual((self.base / "status").read_text(), "73")
        self.assertTrue((self.base / "Build.xcresult/Info.plist").exists())
        self.assertFalse((self.base / "step-interrupted").exists())
        self.assertTrue((self.base / "cleaned-up").exists())
        self.assertEqual(self.running(), {})

    def test_a_limit_ends_an_xcodebuild_that_goes_on_after_its_interrupt(self):
        self.env["IOS_APP_CHECK_BUNDLE_SECONDS"] = "0.2"
        xcodebuild = name_xcodebuild(self.base)
        write_tool(self.base, "deaf.py", STEP + """
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGTERM, lambda *_: (base / "cleaned-up").touch() or sys.exit())
record(0, os.getpid())
time.sleep(HANG_GUARD)
""")
        self.stop_step(f"xcodebuild = {str(xcodebuild)!r}" + """
os.execv(xcodebuild, ["xcodebuild", base / "deaf.py"])
""", silent=True)
        self.assertTrue((self.base / "cleaned-up").exists())
        self.assertEqual(self.running(), {})

    # Handles a SIGTERM, as a step that cleans up does, and else goes on once the test lets it.
    PAUSED_STEP = """
def clean_up(*_):
    (base / "cleaned-up").touch()
    sys.exit()


signal.signal(signal.SIGTERM, clean_up)
record(0, os.getpid())
wait_for("go-on")
(base / "went-on").touch()
"""

    def test_a_step_cleans_up_when_a_listing_fails_while_a_stop_has_it_paused(self):
        self.stop_step(self.PAUSED_STEP, """
if paused:
    (base / "failed").touch()
    return *found[:2], None, None, None
""")
        self.assertTrue((self.base / "failed").exists())
        self.assertTrue((self.base / "cleaned-up").exists())
        self.assertEqual(self.running(), {})

    @unittest.skipIf(sys.platform == "darwin", "a stop on a Mac reads no output of ps")
    def test_a_stop_ends_a_step_while_some_process_has_a_name_that_is_not_utf_8(self):
        write_tool(self.tools, "ps", r"""
import subprocess, sys
sys.stdout.buffer.write(subprocess.check_output(["/bin/ps", *sys.argv[1:]]) + b"1 0 1 Ss caf\xe9\n")
""")
        self.stop_step(self.PAUSED_STEP)
        self.assertTrue((self.base / "cleaned-up").exists())
        self.assertEqual(self.running(), {})

    def test_a_step_goes_on_when_its_supervisor_is_killed_while_a_stop_has_it_paused(self):
        self.stop_step(self.PAUSED_STEP, """
if paused:
    (base / "killed").touch()
    os.kill(os.getpid(), signal.SIGKILL)
""")
        self.assertTrue((self.base / "killed").exists())
        self.assertEqual(list(self.running()), ["command-0"])
        (self.base / "go-on").touch()
        self.wait_for(self.base / "went-on", "its step to go on")


class ReleaseStops(Stops):
    settings = {**SETTINGS, "bundleId": "com.example.App", "versionFile": VERSION_FILE, "appBinary": "App",
                "releaseGate": ["bin/check-ios", "--reuse"], "tagPrefix": "v", "testflightGroup": "Everyone",
                "appStore": True, "buildSecrets": "", "versionTrailers": {}}

    def prepare(self):
        self.write(VERSION_FILE, "MARKETING_VERSION = 1.0\n")

    def test_a_stopped_release_lets_its_gate_delete_its_simulator(self):
        origin = self.base / "origin.git"
        self.run_command("git", "init", "--quiet", "--bare", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "--quiet", "origin", "main")
        # A SIGTERM to the release alone, then what a closed terminal and Ctrl-C send to its whole process group.
        for number, send in ((signal.SIGTERM, os.kill), (signal.SIGHUP, os.killpg), (signal.SIGINT, os.killpg)):
            with self.subTest(number.name):
                self.git("reset", "--quiet", "--hard", "origin/main")
                self.clear_events()
                tests, shutdown = self.base / f"{number.name}-tests", self.base / f"{number.name}-shutdown"
                output = self.base / f"{number.name}.log"
                with output.open("w") as stream, subprocess.Popen(
                        [str(self.repo / "bin/version"), "1.0.1"], cwd=self.repo, stdin=subprocess.DEVNULL,
                        stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
                        env={**self.env, "FAKE_HOLD_test": str(tests), "FAKE_HOLD_shutdown": str(shutdown)}) as release:
                    self.wait_for(f"{tests}.started", "the gate's tests", release)
                    send(release.pid, number)
                    # simctl can take many seconds to shut a Simulator down, and a second stop doesn't end the wait.
                    self.wait_for(f"{shutdown}.started", "the gate's cleanup")
                    os.killpg(release.pid, signal.SIGHUP)
                    time.sleep(1)
                    self.assertIsNone(release.poll(), output.read_text())
                    shutdown.touch()
                    self.assertEqual(release.wait(timeout=HANG_GUARD), 130, output.read_text())
                self.assert_no_simulators(output.read_text())
                self.assertIn("bin/check-ios stopped before it finished.", output.read_text())
                self.assertIn("error: stopped before the command finished.", output.read_text())


class CtrlCOnlyGate(Stops):
    def test_ctrl_c_sends_a_release_gate_no_second_signal(self):
        # A Python gate that handles only Ctrl-C, which reaches it from the terminal: a SIGTERM would end its cleanup.
        started = self.base / "started"
        gate = ("import pathlib, sys, time\n"
                "try:\n"
                "    pathlib.Path(sys.argv[1]).touch()\n"
                f"    time.sleep({HANG_GUARD})\n"
                "except KeyboardInterrupt:\n"
                "    time.sleep(1)\n"
                "    print('cleaned up', flush=True)\n")
        runner = ("import os, sys\n"
                  "sys.path.insert(0, 'bin')\n"
                  "import _ios_release as release\n"
                  "release.run(lambda: release.run_tool([sys.executable, '-c', *sys.argv[1:]], 'The gate failed', "
                  "os.environ))\n")
        process, output = self.start_command(sys.executable, "-c", runner, gate, str(started))
        self.wait_for(started, "the gate", process)
        os.killpg(process.pid, signal.SIGINT)
        self.assertEqual(process.wait(timeout=HANG_GUARD), 130, output.read_text())
        self.assertIn("cleaned up\n", output.read_text())


class FullCheckReleaseStops(ReleaseStops):
    """The same stops of a release that bin/check --full gates, with the adopter page's bin/check-application."""

    settings = {**ReleaseStops.settings, "releaseGate": ["bin/check", "--full"]}

    def prepare(self):
        super().prepare()
        application = self.repo / "bin/check-application"
        application.write_text("#!/bin/sh\nexec bin/check-ios --reuse\n")
        application.chmod(0o755)
        index = self.repo / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")
        write_tool(self.tools, "shellcheck", "")


if __name__ == "__main__":
    unittest.main()
