"""A fixture adopter that enables the ios-app bundle, with fake Xcode, Swift, and Simulator tools first on PATH.

Each fake tool appends its name and arguments, as JSON, to the file FAKE_EVENTS names, then acts as the variables
below say. xcodebuild writes into the result bundle it names the build results, test summary, test tree, and test
output that xcrun xcresulttool later reads back, and simctl keeps its Simulators in the JSON file FAKE_SIMULATORS
names, which starts with a template for a check to clone. A test run goes by its name, such as Tests or Rerun, or
"Tests of Slow" for one of a further test plan, whose steps then go by names such as test_Slow.
"""

from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
# How many seconds the bundle's tests, and the fakes they write, give anything that only a hang would keep from
# happening. A passing test never waits this long, so it leaves room for a Mac busy with other sessions' tests.
HANG_GUARD = 300
SETTINGS = {"project": "ios/App.xcodeproj", "scheme": "App", "testPlan": "App", "destinations": ["iPhone"],
            "packageTests": ["ios/AppKit"], "lintRoots": ["ios"], "checkedPaths": ["ios", ":(exclude,glob)ios/*.md"],
            "uiTestMap": "", "testHostConfig": "app.testHost", "testLane": "app"}
XCODE = "Xcode 27.0\nBuild version 27A266a"
# simctl lists a runtime's device types newest first, so iPhone 11 comes after iPhone 18 Pro.
RUNTIMES = {"runtimes": [
    {"platform": "iOS", "isAvailable": True, "version": "26.4", "name": "iOS 26.4", "identifier": "runtime-26-4",
     "buildversion": "23E244",
     "supportedDeviceTypes": [{"name": "iPhone 17", "productFamily": "iPhone", "identifier": "iphone-17"}]},
    {"platform": "iOS", "isAvailable": True, "version": "27.0", "name": "iOS 27.0", "identifier": "runtime-27-0",
     "buildversion": "24A434",
     "supportedDeviceTypes": [{"name": "iPhone 18 Pro", "productFamily": "iPhone", "identifier": "iphone-18-pro"},
                              {"name": "iPad Pro", "productFamily": "iPad", "identifier": "ipad-pro"},
                              {"name": "iPhone 18", "productFamily": "iPhone", "identifier": "iphone-18"},
                              {"name": "iPhone 11", "productFamily": "iPhone", "identifier": "iphone-11"}]},
    {"platform": "iOS", "isAvailable": False, "version": "28.0", "name": "iOS 28.0", "identifier": "runtime-28-0",
     "supportedDeviceTypes": []}]}
TOOLS_NAMED = "iOS 27.0 (24A434), Xcode 27.0 Build version 27A266a"
TEMPLATE = {"name": f"ios-app-template iPhone 18 Pro, {TOOLS_NAMED}, v3", "udid": "TEMPLATE", "state": "Shutdown",
            "deviceTypeIdentifier": "iphone-18-pro"}
SCHEME = """<?xml version="1.0" encoding="UTF-8"?>
<Scheme LastUpgradeVersion = "2700" version = "1.7">
   <TestAction buildConfiguration = "Debug">
      <TestPlans>
         <TestPlanReference reference = "container:App.xctestplan" default = "YES"></TestPlanReference>
         <TestPlanReference reference = "container:Plans/Slow.xctestplan"></TestPlanReference>
      </TestPlans>
   </TestAction>
</Scheme>
"""


def test_plan(*targets):
    """Return a test plan of these targets, each its settings beyond its name."""
    return json.dumps({"configurations": [], "defaultOptions": {}, "version": 1, "testTargets": [
        {**target, "target": {"containerPath": "container:App.xcodeproj", "identifier": str(number), "name": name}}
        for number, (name, target) in enumerate(targets)]}, indent=2) + "\n"


APP_FILES = {"ios/App.xcodeproj/project.pbxproj": "// project\n",
             "ios/App.xcodeproj/xcshareddata/xcschemes/App.xcscheme": SCHEME,
             "ios/App.xctestplan": test_plan(("AppTests", {"parallelizable": True}),
                                             ("AppUITests", {"parallelizable": True})),
             "ios/App/App.swift": "struct App {}\n", "ios/AppKit/Package.swift": "// package\n",
             "ios/AppKit/Sources/AppKit/Kit.swift": "struct Kit {}\n",
             "ios/README.md": "# App\n", "README.md": "# Fixture\n"}
# What SwiftPM prints when a package's manifest doesn't fit in the cache that all the Mac's builds share.
EMPTIED_CACHE = ("warning: 'swift-nio-ssl': truncating MANIFEST_CACHE cache database since it reached max size of "
                 "104857600 bytes")
FAKE = r'''
import fcntl, json, os, plistlib, resource, shutil, subprocess, sys, time, uuid
from contextlib import contextmanager, suppress
from pathlib import Path
tool, args = Path(sys.argv[0]).name, sys.argv[1:]
TELEMETRY = Path("Packages/AppTelemetry/Package.swift")
with open(os.environ["FAKE_EVENTS"], "a") as stream:
    stream.write(json.dumps([tool, *args]) + "\n")
if "FAKE_OPEN_FILES" in os.environ:
    # Each call's soft limit on open files.
    with open(os.environ["FAKE_OPEN_FILES"], "a") as stream:
        stream.write(json.dumps([tool, resource.getrlimit(resource.RLIMIT_NOFILE)[0]]) + "\n")


def setting(name, default=""):
    return os.environ.get("FAKE_" + name, default)


def hold(name):
    # Run, as a long step does, until the test makes the file FAKE_HOLD_<name> names, once this wrote .started beside
    # it; a test that never makes it leaves this to its time limit.
    release = setting("HOLD_" + name)
    if release:
        Path(release + ".started").write_text(str(os.getpid()))
        deadline = time.monotonic() + HANG_GUARD
        while not os.path.exists(release) and time.monotonic() < deadline:
            time.sleep(0.05)


def option(name):
    return args[args.index(name) + 1]


def finish(name, output, status=0):
    # As bytes, so a test can send output that isn't UTF-8, as an app's logs can be.
    sys.stdout.flush()
    sys.stdout.buffer.write(os.fsencode(setting("OUTPUT_" + name, output)) + b"\n")
    sys.stdout.buffer.flush()
    sys.exit(int(setting("STATUS_" + name, status)))


def built(folder, name, packages):
    # Fail as clang does when the folder holds modules built with other versions of the packages, which these files
    # set. Print FAKE_BUILT_<name>, such as a linker's warning, only when nothing is built in the folder yet, as an
    # incremental build does.
    versions, record = [path.read_text() for path in packages if path.is_file()], folder / "versions.json"
    if record.exists() and json.loads(record.read_text()) != versions:
        sys.exit("error: file 'SentryEvent.h' has been modified since the module file 'Sentry.pcm' was built")
    folder.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(versions))
    made = folder / name
    if not made.exists():
        made.parent.mkdir(parents=True, exist_ok=True)
        made.touch()
        if setting("BUILT_" + name):
            print(setting("BUILT_" + name), flush=True)


@contextmanager
def simulators():
    # The Simulators by device set and runtime, which the block may change while no other fake tool does.
    path = Path(setting("SIMULATORS"))
    with open(str(path) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text() if path.is_file() else setting("FIRST_SIMULATORS"))
        yield state
        path.write_text(json.dumps(state))


def data_folder(udid):
    return Path(setting("SIMULATORS")).parent / "devices" / udid / "data"


def boot_sound(device, data):
    # Set the volume to its default, as a Simulator does at each boot, by replacing its audio settings, and leave them
    # without a word when it can't. Then load the server of system sounds, which play at any volume, and run the
    # Simulator's own launch daemons.
    settings, daemons = data / "var/run/simulatoraudio/audiosettings.plist", data / "Library/LaunchDaemons"
    for folder in (settings.parent, daemons):
        folder.mkdir(parents=True, exist_ok=True)
    new = settings.with_name("new.plist")
    try:
        new.write_bytes(plistlib.dumps({"sim_volume": 60, "sim_output_device_uid": "Speakers"}))
        new.replace(settings)
    except PermissionError:
        pass
    services = ["user/foreground/com.apple.audio.systemsoundserver-simd"]
    for daemon in daemons.iterdir():
        command = plistlib.loads(daemon.read_bytes())["ProgramArguments"]
        if command[:2] == ["/bin/launchctl", "bootout"]:
            services.remove(command[2])
    device["volume"], device["services"] = plistlib.loads(settings.read_bytes())["sim_volume"], services


def delete_data(data):
    # As CoreSimulator does once simctl has deleted a Simulator: move its data to the temporary folder and delete it
    # there, giving up without a word at the first folder that can't be written to.
    if data.exists():
        moved = Path(setting("SIMULATORS")).parent / "temporary" / ("Deleting-" + str(uuid.uuid4()).upper())
        moved.mkdir(parents=True)
        data.rename(moved / "data")
        for allowed in moved.glob("data/var/run/*.deletable"):
            allowed.with_suffix("").chmod(0o755)
        with suppress(PermissionError):
            shutil.rmtree(moved)


def record_test_run():
    # Add the folder a test run is in, the variables that reach its tests, and its Swift files to FAKE_TESTED.
    if "FAKE_TESTED" in os.environ:
        files = {str(path): path.read_text() for path in sorted(Path("ios").rglob("*.swift"))}
        variables = {name: value for name, value in os.environ.items() if name.startswith("TEST_RUNNER_")}
        with open(os.environ["FAKE_TESTED"], "a") as stream:
            stream.write(json.dumps({"checkout": os.getcwd(), "variables": variables, "files": files}) + "\n")


def results(name, only):
    # The summary, test tree, and build results of the test run of this name: clean, unless FAKE_FAILURES gives the run
    # failures, as testFailures lists them, the URLs of tests that failed as expected, didn't run, or whose failure text
    # the test tree lacks, how many passed, errors or warnings of the build's own, or logs, the text of each file that a
    # UI test runner exports. A bundle that didn't launch also leaves two build errors, its failure and the error under
    # it.
    run = json.loads(setting("FAILURES", "{}")).get(name, {})
    failures, passed, expected = run.get("failures", []), run.get("passed", 5), run.get("expected", [])
    failed = {failure.get("testIdentifierURL") or failure["targetName"] for failure in failures}
    cases = [test if "/" in test else test + "/ListTests/testList" for test in only]
    urls = ["test://com.apple.xcode/App/" + test for test in cases if test.split("/")[0] not in failed]
    tests = [{"nodeType": "Test Case", "nodeIdentifierURL": url,
              "result": "Expected Failure" if url in expected else "Passed"}
             for url in urls if url not in failed and url not in run.get("unrun", [])]
    tests += [{"nodeType": "Test Case", "nodeIdentifier": failure.get("testIdentifierString", failure.get("testName")),
               "nodeIdentifierURL": failure.get("testIdentifierURL", ""), "result": "Failed",
               "children": [{"nodeType": "Failure Message", "name": failure["failureText"]}]
               if failure.get("testIdentifierURL") not in run.get("silent", []) else []} for failure in failures]
    warnings = run.get("warnings", [])
    errors = run.get("errors", []) + [text for failure in failures if "testIdentifierURL" not in failure for text in (
        "Simulator device failed to launch", failure["testName"] + " (" + failure["failureText"] + ")")]
    result = "Failed" if failures else "Passed" if passed or not expected else "Expected Failure"
    return ({"result": result, "passedTests": passed, "skippedTests": 0,
             "expectedFailures": len(expected), "failedTests": run.get("failed", len(failed)),
             "testFailures": failures},
            {"testNodes": tests + run.get("nodes", [])},
            {"errorCount": len(errors), "warningCount": len(warnings), "analyzerWarningCount": 0,
             "errors": [{"issueType": "Uncategorized", "message": error} for error in errors],
             "warnings": [{"issueType": "Uncategorized", "message": warning} for warning in warnings]})


if tool == "xcodebuild":
    if args == ["-version"]:
        print(setting("XCODE", "Xcode 27.0\nBuild version 27A266a"))
    elif args == ["-checkFirstLaunchStatus"]:
        sys.exit(int(setting("FIRST_LAUNCH_STATUS", "0")))
    else:
        action = args[-1]
        versions = [path for path in sorted(Path.cwd().rglob("Package.resolved")) if ".build" not in path.parts]
        built(Path(option("-derivedDataPath")) / "Build", action, [*versions, TELEMETRY])
        bundle = Path(option("-resultBundlePath"))
        # A test run's bundle is named for the run and its destination, such as Last-rerun-iPhone, with a further test
        # plan's name between them.
        name = next((run for run in ("Tests", "Rerun", "Last-rerun") if bundle.stem.startswith(run)), None)
        step = action
        if name and bundle.stem.removeprefix(name + "-") not in ("iPhone", "iPad"):
            name, step = name + " of " + option("-testPlan"), step + "_" + option("-testPlan")
        if action == "test":
            record_test_run()
        hold(name if action == "test-without-building" else step)
        only = [arg.partition(":")[2] for arg in args if arg.startswith("-only-testing:")]
        summary, tests, build = results(name, only)
        bundle.mkdir(parents=True)
        (bundle / "build.json").write_text(json.dumps(build))
        if action != "build":
            (bundle / "summary.json").write_text(json.dumps(summary))
            (bundle / "tests.json").write_text(json.dumps(tests))
            # A run whose every bundle failed to launch leaves no output.
            ran = summary["passedTests"] or summary["expectedFailures"]
            (bundle / "output.txt").write_text("The test host started\n" if ran else "")
            logs = json.loads(setting("FAILURES", "{}")).get(name, {}).get("logs", {})
            (bundle / "logs.json").write_text(json.dumps(logs))
        failed = summary["failedTests"] > 0
        finish(step, "Command line invocation:\n** " + action.upper() + (" FAILED **" if failed else " SUCCEEDED **"),
               65 if failed else 0)
elif tool == "xcrun" and args[0] == "swift-format":
    hold("LINT")
    finish("LINT", "")
elif tool == "xcrun" and args[0] == "xcresulttool":
    bundle = Path(option("--path"))
    if args[1] == "export":
        output = Path(option("--output-path")) / "Run" / "StandardOutputAndStandardError-App.txt"
        output.parent.mkdir(parents=True)
        if (bundle / "output.txt").exists():
            output.write_text((bundle / "output.txt").read_text())
        if (bundle / "logs.json").exists():
            (output.parent / "AppUITests").mkdir()
            for name, text in json.loads((bundle / "logs.json").read_text()).items():
                (output.parent / "AppUITests" / name).write_text(text)
    else:
        name = "build" if args[2] == "build-results" else args[3]
        print((bundle / (name + ".json")).read_text())
elif tool == "xcrun" and args[0] == "simctl":
    rest = args[1:]
    device_set = "default"
    if rest[0] == "--set":
        device_set, rest = rest[1], rest[2:]
    command = rest[0]
    if setting("STATUS_" + command):
        sys.exit(int(setting("STATUS_" + command)))
    if command == "shutdown":
        hold(command)
    with simulators() as state:
        if device_set not in state:
            print("Provided set path does not exist", file=sys.stderr)
            sys.exit(1)
        devices, output = state[device_set], ""
        udid = rest[1] if len(rest) > 1 else None
        found = [(listed, device) for listed in devices.values() for device in listed if device["udid"] == udid]
        if command == "list":
            output = setting("RUNTIMES") if rest[-1] == "runtimes" else json.dumps({"devices": devices})
        elif command == "create":
            output = str(uuid.uuid4()).upper()
            devices.setdefault(rest[3], []).append({"name": rest[1], "udid": output, "state": "Shutdown",
                                                    "deviceTypeIdentifier": rest[2],
                                                    "dataPath": str(data_folder(output))})
        elif not found:
            print("Invalid device: " + udid, file=sys.stderr)
            sys.exit(1)
        else:
            (listed, device), = found
            if command == "delete":
                listed.remove(device)
                delete_data(data_folder(udid))
            elif command == "bootstatus":
                device["state"], output = "Booted", "Device already booted, nothing to do."
                boot_sound(device, data_folder(udid))
            elif command == "spawn":
                device["defaults"] = rest[3:]
            elif command == "shutdown":
                device["state"] = "Shutdown"
            elif command == "rename":
                device["name"] = rest[2]
            elif command == "clone":
                if device["state"] != "Shutdown" or "damaged" in device:
                    print("Unable to clone a device in current state: " + device["state"], file=sys.stderr)
                    sys.exit(149)
                output = str(uuid.uuid4()).upper()
                listed.append({**device, "name": rest[2], "udid": output, "dataPath": str(data_folder(output))})
                if data_folder(udid).exists():
                    # cp keeps a folder's access rules, as simctl does.
                    data_folder(output).parent.mkdir(parents=True)
                    subprocess.run(["cp", "-Rp", data_folder(udid), data_folder(output)], check=True)
    if command != "shutdown":
        hold({"bootstatus": "boot"}.get(command, command))
    print(output)
elif tool == "swift":
    if args == ["--version"]:
        print("swift-driver version: 1.0 Apple Swift version 6.4")
    else:
        built(Path(option("--scratch-path")), "SWIFT", [Path(option("--package-path"), "Package.resolved"), TELEMETRY])
        finish("SWIFT", "Test Suite 'All tests' passed\nExecuted 3 tests, with 0 failures (0 unexpected)")
elif tool == "sw_vers":
    print(setting("MACOS", "27.0"))
else:
    sys.exit("unexpected fake tool call: " + tool + " " + " ".join(args))
'''
# The real ps, but where a command asks for priorities, only the processes of each booted Simulator: its launchd, a
# daemon at work, one that waits for nothing, and for as many looks as the file named starved says, three that can run
# but get no core; and one from elsewhere on the Mac, whose arguments aren't UTF-8 and end with a line separator.
PS = r'''#!/bin/sh
case "$*" in *pri=*) ;; *) exec /bin/ps "$@" ;; esac
exec python3 - <<'END'
import json, os, sys
from pathlib import Path
sys.stdout.buffer.write(b"990000 1 31 S /bin/echo \xff\xe2\x80\xa8\n")
sys.stdout.buffer.flush()
simulators = Path(os.environ["FAKE_SIMULATORS"])
starved = simulators.with_name("starved")
looks = int(starved.read_text())
booted = [device["udid"] for listed in json.loads(simulators.read_text()).values() for devices in listed.values()
          for device in devices if device["state"] == "Booted"]
for number, udid in enumerate(booted, 1):
    print(f"99000{number} 1 31 S launchd_sim /Devices/{udid}/data/var/run/launchd_bootstrap.plist")
    for priority, state in ((37, "R"), (4, "S"), *((4, "R"),) * (3 if looks else 0)):
        print(f"99100{number} 99000{number} {priority} {state} /usr/libexec/dasd")
if booted and looks:
    starved.write_text(str(looks - 1))
END
'''
# GNU's chmod, which has no access rules and which Homebrew's coreutils can put first on a Mac's PATH.
GNU_CHMOD = r'''#!/bin/sh
[ "$1" = +a ] || exec /bin/chmod "$@"
echo "chmod: invalid mode: '+a'" >&2
exit 1
'''
# Stands on Linux for the Mac's own: a file beside a read-only folder is the rule that lets its files be deleted, which
# delete_data() heeds. A Mac runs the real one.
MAC_CHMOD = r'''#!/bin/sh
[ "$1 $2" = "+a everyone allow delete_child" ] && touch "$3.deletable"
'''
TOOLS = ("xcodebuild", "xcrun", "swift", "sw_vers")
# Python loads this as it starts, and each thread runs first() before its own work. In a command that handles stops, it
# appends to the file STOPPABLE_THREADS names each thread but the main one that a stop could reach.
THREAD_HOOK = """
import os, signal, sys, threading


def first(_frame, _event, _argument):
    sys.setprofile(None)
    stops = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
    if callable(signal.getsignal(signal.SIGTERM)) and not stops <= signal.pthread_sigmask(signal.SIG_BLOCK, ()):
        with open(os.environ["STOPPABLE_THREADS"], "a") as stream:
            stream.write(sys.argv[0] + ": " + threading.current_thread().name + "\\n")


threading.setprofile(first)
"""
# Python loads this as it starts. Once its main thread has reached a line of each function that STOP_ONCE names, in that
# order, it gets a SIGTERM before that last line runs.
STOP_HOOK = """
import os, signal, sys

awaited = os.environ.get("STOP_ONCE", "").split()


def enter(frame, _event, _argument):
    return follow if frame.f_code.co_name in awaited else None


def follow(frame, event, _argument):
    if event == "line" and awaited and frame.f_code.co_name == awaited[0]:
        awaited.pop(0)
        if not awaited:
            sys.settrace(None)
            signal.raise_signal(signal.SIGTERM)
    return follow


if awaited:
    sys.settrace(enter)
"""


def stop_once(folder, *functions):
    """Return the variables that stop a command as it reaches the last of these functions, having reached the others in
    turn, for a moment too short for a test to send the signal itself. This keeps the hook in the folder."""
    hooks = folder / "stop-hook"
    hooks.mkdir(exist_ok=True)
    (hooks / "sitecustomize.py").write_text(STOP_HOOK)
    return {"PYTHONPATH": str(hooks), "STOP_ONCE": " ".join(functions)}


def write_tool(folder, name, body):
    """Write a Python command whose code, body, can use HANG_GUARD."""
    path = folder / name
    path.write_text(f"#!{sys.executable}\nHANG_GUARD = {HANG_GUARD}\n{body}")
    path.chmod(0o755)
    return path


class Fixture(unittest.TestCase):
    """A fixture adopter at self.repo, committed with SETTINGS, whose commands run with fakes in self.env."""

    settings = SETTINGS

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ios-app ")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.repo, self.home, self.tools = self.base / "app", self.base / "home", self.base / "tools"
        hooks, self.stoppable_threads = self.base / "hooks", self.base / "stoppable-threads"
        for folder in (self.repo, self.home, self.tools, hooks):
            folder.mkdir()
        (hooks / "sitecustomize.py").write_text(THREAD_HOOK)
        self.addCleanup(self.assert_only_main_threads_stop)
        for name in TOOLS:
            write_tool(self.tools, name, FAKE)
        (self.tools / "python3").symlink_to(sys.executable)
        for name, text in (("ps", PS), ("chmod", GNU_CHMOD), ("mac-chmod", MAC_CHMOD)):
            (self.tools / name).write_text(text)
            (self.tools / name).chmod(0o755)
        self.starve_simulators(0)
        self.events_file = self.base / "events.jsonl"
        gitconfig = self.base / "gitconfig"
        gitconfig.write_text("[user]\n\tname = Fixture\n\temail = fixture@example.invalid\n"
                             "[init]\n\tdefaultBranch = main\n")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("GIT_", "FAKE_", "IOS_APP_")) and key != "SDKROOT"}
        self.env.update(HOME=str(self.home), PATH=os.pathsep.join([str(self.tools), "/usr/bin", "/bin"]),
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(gitconfig), PYTHONDONTWRITEBYTECODE="1",
                        FAKE_EVENTS=str(self.events_file), FAKE_RUNTIMES=json.dumps(RUNTIMES),
                        FAKE_SIMULATORS=str(self.base / "simulators.json"),
                        FAKE_FIRST_SIMULATORS=json.dumps({"default": {"runtime-27-0": [TEMPLATE]}}),
                        PYTHONPATH=str(hooks), STOPPABLE_THREADS=str(self.stoppable_threads),
                        IOS_APP_CHECK_TEMPLATE_SETTLE_SECONDS="0",
                        IOS_APP_CHECK_LOOK_SECONDS="0.01", IOS_APP_CHECK_REMOTE_POLL_SECONDS="0.2",
                        IOS_APP_CHECK_ASK_SECONDS="0.2")
        if sys.platform != "darwin":
            self.env["IOS_APP_CHECK_CHMOD"] = str(self.tools / "mac-chmod")
        self.git("init", "--quiet")
        self.sync("--init", "--bundle", "ios-app")
        manifest = json.loads((self.repo / ".project-starter.json").read_text())
        manifest["bundles"]["ios-app"] = dict(self.settings)
        (self.repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for relative, text in APP_FILES.items():
            self.write(relative, text)
        self.prepare()
        self.commit("Adopt the ios-app bundle")

    def prepare(self):
        """Change the fixture before its first commit."""

    def assert_only_main_threads_stop(self):
        """Fail when a command that handles stops ran a thread that a stop could reach, which Linux may then give it to
        without waking the main thread, where Python handles it."""
        found = self.stoppable_threads.read_text() if self.stoppable_threads.exists() else ""
        self.assertEqual(found, "", "start these threads with _ios_stops.start()")

    def run_command(self, *args, check=True, input=None, env=None, cwd=None):
        result = subprocess.run(args, cwd=cwd or self.repo, env={**self.env, **(env or {})}, text=True,
                                capture_output=True, input=input, timeout=HANG_GUARD)
        if check:
            self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def git(self, *args):
        return self.run_command("git", *args).stdout.strip()

    def sync(self, *args):
        return self.run_command(str(ROOT / "bin/sync"), "--ref", "WORKTREE", *args, str(self.repo))

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", message)
        return self.git("rev-parse", "HEAD")

    def check(self, *args, check=None, **env):
        """Run bin/check-ios with these FAKE_ and other variables, asserting its exit status when check is given."""
        result = self.run_command(str(self.repo / "bin/check-ios"), *args, check=False, env=env)
        if check is not None:
            self.assertEqual(result.returncode, check, (result.stdout, result.stderr))
        return result

    def events(self, tool=None, path=None):
        path = path or self.events_file
        if not path.exists():
            return []
        events = [json.loads(line) for line in path.read_text().splitlines()]
        return [event for event in events if tool is None or event[0] == tool]

    def clear_events(self):
        self.events_file.unlink(missing_ok=True)

    def steps(self, path=None):
        """Name each step the fakes saw, or those that recorded to path: a tool and its first word, or xcodebuild's
        action."""
        named = []
        for tool, *args in self.events(path=path):
            if tool == "xcodebuild":
                named.append("xcodebuild " + (args[0] if len(args) == 1 else args[-1]))
            elif tool == "xcrun":
                if args[1:2] == ["--set"]:
                    args = [args[0], *args[3:]]
                named.append(" ".join(args[:2]) if args[0] in ("simctl", "xcresulttool", "swift-format") else args[0])
            else:
                named.append(tool)
        return named

    def runs(self):
        folder = self.repo / ".build/xcode/check"
        return sorted(path for path in folder.iterdir() if path.is_dir()) if folder.is_dir() else []

    def records(self):
        """Return each recorded pass of bin/check-ios, without the second record of its steps but the format one."""
        store = self.repo / ".git/ios-app-checks"
        passes = [json.loads(path.read_text()) for path in sorted(store.glob("*.json")) if "-failed-" not in path.name]
        return [found for found in passes if not found["toolchain"].endswith(" without bin/format-swift")]

    def simulators(self):
        path = self.base / "simulators.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def set_simulators(self, *devices, runtime="runtime-27-0", testing=None):
        """Give the Mac these Simulators, each by its name, UDID, and state, or whole, and clones in the testing set."""
        state = {"default": {runtime: list(devices)}}
        (self.base / "simulators.json").write_text(json.dumps({**state, **({"testing": testing} if testing else {})}))

    def starve_simulators(self, looks):
        """Have ps show booted Simulators whose daemons wait for a core, for this many looks."""
        (self.base / "starved").write_text(str(looks))

    def starved_looks(self):
        return int((self.base / "starved").read_text())

    def left(self):
        """Name each Simulator there is, a template among them only when it isn't shut down."""
        return [device["name"] for listed in self.simulators().values() for devices in listed.values()
                for device in devices if not device["name"].startswith("ios-app-template ")
                or device["state"] != "Shutdown"]

    def undeleted(self):
        """Return each folder of a deleted Simulator's data that CoreSimulator gave up on."""
        return list((self.base / "temporary").glob("Deleting-*"))

    def wait_for(self, path, what, process=None):
        deadline = time.monotonic() + HANG_GUARD
        while not Path(path).exists():
            if process is not None and process.poll() is not None:
                self.fail(f"the check ended before {what}: {process.stdout.read() if process.stdout else ''}")
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.05)

    def wait_for_text(self, path, text, process):
        deadline = time.monotonic() + HANG_GUARD
        while text not in (Path(path).read_text() if Path(path).exists() else ""):
            if process.poll() is not None:
                self.fail(f"the check ended before printing {text!r}: {Path(path).read_text()}")
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {text!r}: {Path(path).read_text()}")
            time.sleep(0.05)

    def start(self, *args, checkout=None, **env):
        """Start bin/check-ios in the background, in self.repo or another checkout, its output in a file, and return
        the process and that file."""
        checkout = checkout or self.repo
        return self.start_command(str(checkout / "bin/check-ios"), *args, cwd=checkout, **env)

    def start_command(self, *command, cwd=None, **env):
        """Start a command as start() does, in a session of its own. The cleanup ends its whole process group, so a
        failed test leaves nothing that a script started."""
        output = self.base / f"check-{len(list(self.base.glob('check-*.log')))}.log"
        stream = output.open("w")
        self.addCleanup(stream.close)
        process = subprocess.Popen(command, cwd=cwd or self.repo, env={**self.env, **env}, stdout=stream,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)

        def stop():
            if process.poll() is None:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        self.addCleanup(stop)
        return process, output
