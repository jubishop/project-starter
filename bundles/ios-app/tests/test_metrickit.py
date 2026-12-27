"""Run the ios-app bundle's MetricKit diagnostic summarizer in a fixture adopter.

Each test runs the adopter's copy on synthetic diagnostics in both formats sentry-cocoa attaches, against the fake
sentry command, which holds the app's debug files in its first Sentry project, and a fake atos. Never copy a real
diagnostic into these fixtures: it holds a person's device metadata.
"""

import base64
import json
from pathlib import Path
import re
import sys
import unittest
import uuid

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from test_sentry import ORG, AdopterTests, make_fake  # noqa: E402

HELPER = ".agents/scripts/sentry-cli/summarize_metrickit_diagnostic.py"
APP_UUID = "0A1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D"
APP_ID = APP_UUID.lower()
KERNEL = "libsystem_kernel.dylib"
ENDPOINT = f"projects/{ORG}/app-ios/files/dsyms/"
DSYM = b"\xcf\xfa\xed\xfe synthetic dSYM"
DEBUG_FILES = [{"id": "exe-1", "objectName": "App", "data": {"type": "exe", "features": ["symtab", "unwind"]}},
               {"id": "../escape", "objectName": "App", "data": {"type": "dbg", "features": ["debug"]}},
               {"id": "dsym-1", "objectName": "App",
                "data": {"type": "dbg", "features": ["unwind", "symtab", "debug"]}}]
FUNCTIONS = {"0x2000": "main (in App) (AppMain.swift:0)",
             "0x4000": "FeedView.body.getter (in App) (FeedView.swift:42)"}
# Device metadata that the summary must never print.
DEVICE = {"appVersion": "9.9", "appBuildVersion": "99", "deviceType": "iPhone99,9",
          "osVersion": "iPhone OS 99.0 (99A999)", "regionFormat": "ZZ", "platformArchitecture": "arm64e"}


def binary_uuid(binary):
    """A synthetic binary's UUID, in MetricKit's uppercase form."""
    return APP_UUID if binary == "App" else str(uuid.uuid5(uuid.NAMESPACE_URL, binary)).upper()


def frame(binary, offset, samples, *callees):
    """One frame of a synthetic call stack tree, in the format Apple documents for MXCallStackTree."""
    found = {"binaryUUID": binary_uuid(binary), "offsetIntoBinaryTextSegment": offset, "binaryName": binary,
             "address": 0x1_0000_0000 + offset}
    if samples is not None:
        found["sampleCount"] = samples
    if callees:
        found["subFrames"] = list(callees)
    return found


def chain(*frames):
    """A thread's call stack as MetricKit roots a crash's: at the frame that was running, the first given, with each
    caller, the next, nested in the frame it called, and one sample in every frame."""
    root = None
    for binary, offset in reversed(frames):
        root = frame(binary, offset, 1, *([root] if root else []))
    return root


def unnamed(stack, *binaries):
    """A copy of a call stack whose frames in the binaries given name only their UUID, as MetricKit sometimes
    sends an app's frames, and the kernel's."""
    def copy(original):
        kept = {key: value for key, value in original.items()
                if key != "subFrames" and not (key == "binaryName" and value in binaries)}
        if "subFrames" in original:
            kept["subFrames"] = [copy(callee) for callee in original["subFrames"]]
        return kept

    attributed, roots = stack
    return attributed, [copy(root) for root in roots]


def payload_diagnostic(*stacks, per_thread=True, **metadata):
    """One diagnostic's jsonRepresentation(), as sentry-cocoa attaches it before iOS 27."""
    return {"diagnosticMetaData": {**DEVICE, **metadata},
            "callStackTree": {"callStackPerThread": per_thread,
                              "callStacks": [{"threadAttributed": attributed, "callStackRootFrames": roots}
                                             for attributed, roots in stacks]}}


def report(result, *stacks, per_thread=True, **measurements):
    """One DiagnosticReport as sentry-cocoa attaches it on iOS 27: MetricKit's Codable form, with the result under
    a key such as hangDiagnostic, frames without names, and binaryInfo naming them."""
    names = {}

    def convert(legacy):
        names[legacy["binaryUUID"]] = legacy["binaryName"]
        kept = {key: value for key, value in legacy.items() if key not in ("binaryName", "subFrames")}
        return {**kept, "subFrames": [convert(callee) for callee in legacy.get("subFrames", [])]}

    threads = [{"threadAttributed": attributed, "rootFrames": [convert(root) for root in roots]}
               for attributed, roots in stacks]
    environment = {"applicationVersion": DEVICE["appVersion"], "applicationBuildVersion": DEVICE["appBuildVersion"],
                   "deviceType": DEVICE["deviceType"], "regionFormat": DEVICE["regionFormat"],
                   "osVersion": {"platform": "iOS", "number": "99.0", "buildNumber": "99A999"},
                   "platformArchitecture": "arm64e", "bundleIdentifier": "com.example.private"}
    return {"version": "2.0.0", "timeRange": {"begin": 786_000_000, "end": 786_000_060}, "environment": environment,
            result: {**measurements, "callStackTree": {
                "callStackPerThread": per_thread, "callStackThreads": threads,
                "binaryInfo": [{"uuid": identifier, "name": name} for identifier, name in names.items()]}}}


def symbolicated_event(*named, moved=0):
    """Return the event that carries a synthetic diagnostic as Sentry gives it, with the frames given as (binary,
    instruction address less where binaries load, function), whose binaries were loaded moved bytes further on."""
    base = 0x1_0000_0000 + moved
    # sentry-cocoa takes a binary's place from one of its frames, which can put it a byte further on.
    images = [{"type": "macho", "debug_id": binary_uuid(binary).lower(), "image_addr": hex(base + 1)}
              for binary in dict.fromkeys(binary for binary, *_ in named)]
    frames = [{"package": binary, "instructionAddr": hex(base + place), "function": function}
              for binary, place, function in named]
    return {"id": "e1", "entries": [
        {"type": "exception", "data": {"values": [{"stacktrace": {"frames": frames}}]}},
        {"type": "threads", "data": {"values": [{"id": 0, "stacktrace": None}]}},
        {"type": "debugmeta", "data": {"images": [*images, {"debug_id": None, "image_addr": "0x0"}]}}]}


# A hang's main thread: the app's main calls UIKit, which spends 70 samples in an app view, whose rendering calls
# back into it for 10, and 30 waiting in the run loop.
MAIN_THREAD = (True, [frame("dyld", 0x1000, 100, frame("App", 0x2000, 100, frame(
    "UIKitCore", 0x3000, 100,
    frame("App", 0x4000, 70, frame("SwiftUI", 0x5000, 70, frame("App", 0x6000, 60), frame("App", 0x4000, 10))),
    frame("CoreFoundation", 0x7000, 30, frame(KERNEL, 0x8000, 25)))))])
WAITING_THREAD = (False, [frame("libsystem_pthread.dylib", 0x100, 40, frame(KERNEL, 0x200, 40))])
TREE = "    Call tree, outermost first, each branch with 10% of the samples or more:\n"
MAIN_SUMMARY = (
    "  Thread 0, attributed: 100 samples, 9 frames\n"
    "    Samples by binary, in its own frames and anywhere on the stack:\n"
    "      App  70 own, 100 on the stack\n"
    "      libsystem_kernel.dylib  25 own, 25 on the stack\n"
    "      CoreFoundation  5 own, 30 on the stack\n"
    "      3 more binaries on the stack, with no samples of their own\n"
    + TREE +
    "        0  dyld  0x1000  100\n"
    "        1  App  0x2000  100{main}\n"
    "        2  UIKitCore  0x3000  100\n"
    "          3  App  0x4000  70{body}\n"
    "          4  SwiftUI  0x5000  70\n"
    "            5  App  0x6000  60\n"
    "            5  App  0x4000  10{body}\n"
    "          3  CoreFoundation  0x7000  30\n"
    "          4  libsystem_kernel.dylib  0x8000  25\n"
    "    App frames, 3 offsets, most samples on the stack first:\n"
    "      0x2000  100 on the stack, 0 own{main}\n"
    "      0x4000  70 on the stack, 10 own{body}\n"
    "      0x6000  60 on the stack, 60 own\n")
SYMBOLS = {"main": "  main (AppMain.swift:0)", "body": "  FeedView.body.getter (FeedView.swift:42)"}
OFFSETS_ONLY = {"main": "", "body": ""}
WAITING_SUMMARY = (
    ": 40 samples, 2 frames\n"
    "    Samples by binary, in its own frames and anywhere on the stack:\n"
    "      libsystem_kernel.dylib  40 own, 40 on the stack\n"
    "      1 more binary on the stack, with no samples of its own\n"
    + TREE +
    "        0  libsystem_pthread.dylib  0x100  40\n"
    "        1  libsystem_kernel.dylib  0x200  40\n"
    "    App frames: none\n")
MAIN_FIRST = "  Read first: thread 0, the main one, whose heaviest path starts in dyld\n"
ATTRIBUTED_FIRST = ("  Read first: thread {}, which MetricKit attributes the {} to; its heaviest path ends at the "
                    "frame that was running\n")
SYMBOLIZED = f"Symbols for App {APP_ID}: Sentry's debug file dsym-1, a dSYM; atos placed 2 of 3 offsets\n"

# A crash's threads: the app's view body crashed under the app's main, and another thread waited in the kernel.
CRASHED_THREAD = (True, [chain(("App", 0x4000), ("SwiftUI", 0x5000), ("UIKitCore", 0x3000), ("App", 0x2000),
                               ("dyld", 0x1000))])
IDLE_THREAD = (False, [chain((KERNEL, 0x200), ("libsystem_pthread.dylib", 0x100))])
CRASH_SUMMARY = (
    "  Thread 0, attributed: 1 sample, 5 frames\n"
    "    Samples by binary, in its own frames and anywhere on the stack:\n"
    "      App  1 own, 1 on the stack\n"
    "      3 more binaries on the stack, with no samples of their own\n"
    "    Heaviest path, outermost first, 5 frames:\n"
    "        0  dyld  0x1000  1\n"
    "        1  App  0x2000  1{main}\n"
    "        2  UIKitCore  0x3000  1\n"
    "        3  SwiftUI  0x5000  1\n"
    "        4  App  0x4000  1{body}\n"
    "    App frames, 2 offsets, most samples on the stack first:\n"
    "      0x4000  1 on the stack, 1 own{body}\n"
    "      0x2000  1 on the stack, 0 own{main}\n"
    "  Thread 1: 1 sample, 2 frames\n"
    "    Samples by binary, in its own frames and anywhere on the stack:\n"
    "      libsystem_kernel.dylib  1 own, 1 on the stack\n"
    "      1 more binary on the stack, with no samples of its own\n"
    "    Heaviest path, outermost first, 2 frames:\n"
    "        0  libsystem_pthread.dylib  0x100  1\n"
    "        1  libsystem_kernel.dylib  0x200  1\n"
    "    App frames: none\n")


class MetricKitTests(AdopterTests):
    def setUp(self):
        super().setUp()
        make_fake(self.work / "bin", "atos", fakes.ATOS)
        self.atos_state = self.work / "atos.json"
        self.write_atos()
        self.env["FAKE_ATOS"] = str(self.atos_state)

    def write_atos(self, functions=FUNCTIONS):
        self.atos_state.write_text(json.dumps({"binary": DSYM.hex(), "functions": functions}))

    def lookup(self, files=DEBUG_FILES, api=None, raw=DSYM, **state):
        """Have the app's Sentry project hold files for the app's UUID, each of which downloads as raw."""
        self.write_sentry({"api": {f"{ENDPOINT}?debug_id={APP_ID}": files, **(api or {})},
                           "raw": {f"{ENDPOINT}?id={record['id']}": base64.b64encode(raw).decode()
                                   for record in files}, **state})

    def reset(self):
        for state in (self.sentry_state, self.atos_state):
            state.with_name(state.name + ".calls").unlink(missing_ok=True)

    def summarize(self, document, *args, name="MXDiagnosticPayload.json", event=None, env=None, code=0):
        path = self.work / name
        path.write_bytes(document if isinstance(document, bytes) else json.dumps(document).encode())
        if event is not None:
            (self.work / "event_e1.json").write_text(json.dumps(event))
            args = ("--event-json", str(self.work / "event_e1.json"), *args)
        return self.run_command(HELPER, *args, str(path), env=env, code=code)

    def edit_settings(self, **settings):
        """Change the adopter's ios-app settings for this test, removing each given as None."""
        path = self.adopter / ".project-starter.json"
        original = path.read_text()
        self.addCleanup(path.write_text, original)
        manifest = json.loads(original)
        manifest["bundles"]["ios-app"].update(settings)
        manifest["bundles"]["ios-app"] = {key: value for key, value in manifest["bundles"]["ios-app"].items()
                                          if value is not None}
        path.write_text(json.dumps(manifest))

    def test_both_formats_summarize_with_the_apps_symbols_or_offline(self):
        for name, document in (
                ("MXDiagnosticPayload.json", payload_diagnostic(MAIN_THREAD, WAITING_THREAD, hangDuration="9.9 sec")),
                ("DiagnosticReport.json", report("hangDiagnostic", MAIN_THREAD, WAITING_THREAD,
                                                 hangDuration={"value": 9.9, "unit": "s"}))):
            with self.subTest(name):
                self.reset()
                self.lookup()
                result = self.summarize(document, name=name)
                body = ("Diagnostic 1 of 1, hang: 2 call stacks, one per thread\n" + MAIN_FIRST + "{}  Thread 1"
                        + WAITING_SUMMARY)
                self.assertEqual(result.stdout, f"{name}: 1 diagnostic\n" + SYMBOLIZED
                                 + body.format(MAIN_SUMMARY.format(**SYMBOLS)))
                self.assertEqual(self.calls(self.sentry_state), [["api", f"{ENDPOINT}?debug_id={APP_ID}", "--json"],
                                                                 ["api", f"{ENDPOINT}?id=dsym-1"]])
                [atos] = self.calls(self.atos_state)
                self.assertEqual((atos["args"][0], Path(atos["args"][1]).name, atos["args"][2:], atos["offsets"]),
                                 ("-o", "App", ["-offset"], ["0x2000", "0x4000", "0x6000"]))
                self.assertFalse(Path(atos["args"][1]).exists(), "the downloaded debug file outlived the run")
                for value in (*DEVICE.values(), "9.9 sec", "99A999", "com.example.private"):
                    self.assertNotIn(value, result.stdout)

                self.reset()
                offline = self.summarize(document, "--offline", name=name).stdout
                self.assertEqual(offline, f"{name}: 1 diagnostic\nSymbols for App {APP_ID}: unavailable, not looked "
                                 "up with --offline; showing offsets only\n"
                                 + body.format(MAIN_SUMMARY.format(**OFFSETS_ONLY)))
                self.assertEqual((self.calls(self.sentry_state), self.calls(self.atos_state)), ([], []))

    def test_an_executable_symbolicates_and_an_address_from_atos_stays_unplaced(self):
        # atos answers an offset that no named function covers with its address: alone, or, from an executable that
        # marks where a nameless function starts, with its distance from that start.
        for answer, files, source in (
                ("0x0000000100006000 (in App)", DEBUG_FILES, "dsym-1, a dSYM"),
                ("0x0000000100006000 (in App) + 24", [{"id": 7, "data": {"type": "exe", "features": ["symtab"]}}],
                 "7, an executable with only its symbol table")):
            with self.subTest(answer):
                self.lookup(files)
                self.write_atos({**FUNCTIONS, "0x6000": answer})
                result = self.summarize(payload_diagnostic(MAIN_THREAD)).stdout
                self.assertIn(f"Sentry's debug file {source}; atos placed 2 of 3 offsets\n", result)
                self.assertIn(MAIN_SUMMARY.format(**SYMBOLS), result)
                self.assertNotIn("0x0000000100006000", result)

    def test_absent_symbols_show_offsets_and_say_why(self):
        no_atos = self.work / "no-atos"
        no_atos.mkdir()
        for name in ("python3", "sentry"):
            (no_atos / name).symlink_to(self.work / "bin" / name)
        listing, download = f"{ENDPOINT}?debug_id={APP_ID}", f"{ENDPOINT}?id=dsym-1"
        cases = (
            ("Sentry holds no debug file for it", {"files": []}, None, 1),
            ("Sentry holds no debug file for it", {"files": DEBUG_FILES[1:2]}, None, 1),
            (f"{listing}: Sentry API returned HTTP 403", {"api_status": {listing: 403}}, None, 1),
            (f"sentry api {listing} failed: synthetic failure for {listing}", {"api_fail": [listing]}, None, 1),
            (f"sentry api {download} failed: synthetic failure for {download}", {"api_fail": [download]}, None, 2),
            ("Sentry's debug file dsym-1 is not a Mach-O file", {"raw": b'{"'}, None, 2),
            ("atos is not on PATH; it comes with Xcode", {}, {"PATH": str(no_atos)}, 0),
        )
        for reason, state, env, lookups in cases:
            with self.subTest(reason):
                self.reset()
                self.lookup(**state)
                result = self.summarize(payload_diagnostic(MAIN_THREAD), env=env).stdout
                self.assertIn(f"Symbols for App {APP_ID}: unavailable, {reason}; showing offsets only\n", result)
                self.assertIn(MAIN_SUMMARY.format(**OFFSETS_ONLY), result)
                self.assertEqual((len(self.calls(self.sentry_state)), self.calls(self.atos_state)), (lookups, []))

    def test_frames_that_name_only_a_uuid_are_the_apps_when_its_debug_files_say_so(self):
        kernel = binary_uuid(KERNEL).lower()
        modern = report("hangDiagnostic", MAIN_THREAD)
        info = modern["hangDiagnostic"]["callStackTree"]["binaryInfo"]
        info[:] = [entry for entry in info if entry["name"] not in ("App", KERNEL)]
        for name, document, kind, first in (
                ("MXDiagnosticPayload.json", payload_diagnostic(unnamed(MAIN_THREAD, "App", KERNEL)), "unknown kind", ""),
                ("DiagnosticReport.json", modern, "hang", MAIN_FIRST)):
            with self.subTest(name):
                self.reset()
                self.lookup(api={f"{ENDPOINT}?debug_id={kernel}": []})
                result = self.summarize(document, name=name).stdout
                self.assertEqual(result, (
                    f"{name}: 1 diagnostic\n"
                    f"Symbols for App {APP_ID}, named by Sentry's debug files since MetricKit named no binary: "
                    "Sentry's debug file dsym-1, a dSYM; atos placed 2 of 3 offsets\n"
                    "Frames that name only a binary UUID: 1, in binaries Sentry holds no App debug file for\n"
                    f"Diagnostic 1 of 1, {kind}: 1 call stack, one per thread\n" + first
                    + MAIN_SUMMARY.format(**SYMBOLS).replace(KERNEL, "(no binary)")))
                self.assertCountEqual(self.calls(self.sentry_state), [
                    ["api", f"{ENDPOINT}?debug_id={kernel}", "--json"],
                    ["api", f"{ENDPOINT}?debug_id={APP_ID}", "--json"], ["api", f"{ENDPOINT}?id=dsym-1"]])
                self.assertNotIn(kernel, result.lower())

        # Debug files that name another binary leave the UUID unnamed.
        self.reset()
        self.lookup([{"id": "share-1", "objectName": "AppShare", "data": {"type": "dbg", "features": ["debug"]}}])
        result = self.summarize(payload_diagnostic(unnamed(MAIN_THREAD, "App"))).stdout
        self.assertIn("Symbols: no App frame has both a binary UUID and an offset.\n"
                      "Frames that name only a binary UUID: 4, in binaries Sentry holds no App debug file for\n",
                      result)
        self.assertIn("      (no binary)  70 own, 100 on the stack\n", result)
        self.assertEqual((len(self.calls(self.sentry_state)), self.calls(self.atos_state)), (1, []))

        # A failed lookup, even one whose error repeats the request, counts the frames without naming their UUIDs.
        for args, reason, lookups in (
                (("--offline",), "not looked up with --offline", 0),
                ((), f"sentry api {ENDPOINT}?debug_id=UUID failed: synthetic failure for {ENDPOINT}?debug_id=UUID", 2)):
            with self.subTest(reason):
                self.reset()
                self.lookup(api_fail=["?debug_id="])
                result = self.summarize(payload_diagnostic(unnamed(MAIN_THREAD, "App", KERNEL)), *args).stdout
                self.assertIn("Symbols: no App frame has both a binary UUID and an offset.\n"
                              f"Frames that name only a binary UUID: 5, unmatched, {reason}; "
                              "App's frames may be among them\n", result)
                self.assertIn("      (no binary)  95 own, 100 on the stack\n", result)
                self.assertTrue(result.endswith("    App frames: none\n"), result)
                self.assertEqual(len(self.calls(self.sentry_state)), lookups)
                for binary in ("App", KERNEL):
                    self.assertNotIn(binary_uuid(binary).lower(), result.lower())

    def test_a_whole_payload_shows_each_diagnostic_and_names_a_frame_from_another(self):
        self.lookup()
        document = {"timeStampBegin": "2026-11-09 23:00:00", "timeStampEnd": "2026-11-10 23:00:00",
                    "cpuExceptionDiagnostics": [payload_diagnostic(WAITING_THREAD, per_thread=False,
                                                                   totalCPUTime="9 min")],
                    "hangDiagnostics": [payload_diagnostic(MAIN_THREAD, hangDuration="9.9 sec"),
                                        payload_diagnostic(unnamed(MAIN_THREAD, "App", KERNEL))]}
        result = self.summarize(document).stdout
        main = MAIN_FIRST + MAIN_SUMMARY.format(**SYMBOLS)
        self.assertEqual(result, "MXDiagnosticPayload.json: 3 diagnostics\n" + SYMBOLIZED
                         + "Diagnostic 1 of 3, hang: 1 call stack, one per thread\n" + main
                         + "Diagnostic 2 of 3, hang: 1 call stack, one per thread\n" + main
                         + "Diagnostic 3 of 3, CPU exception: 1 call stack, all threads together\n"
                         + "  Call stack 0" + WAITING_SUMMARY)
        self.assertEqual((len(self.calls(self.sentry_state)), len(self.calls(self.atos_state))), (2, 1))

    def test_crash_and_memory_exception_stacks_read_from_the_outermost_caller(self):
        crash = payload_diagnostic(CRASHED_THREAD, IDLE_THREAD, exceptionType=1, signal=11)
        for label, name, document, kind in (
                ("one crash", "MXDiagnosticPayload.json", crash, "crash"),
                ("a whole payload", "MXDiagnosticPayload.json", {"crashDiagnostics": [crash]}, "crash"),
                ("a crash naming only its termination reason", "metrickit-crash-diagnostic.json",
                 payload_diagnostic(CRASHED_THREAD, IDLE_THREAD, terminationReason="Namespace SIGNAL, Code 11"),
                 "crash"),
                ("an iOS 27 crash", "DiagnosticReport.json",
                 report("crashDiagnostic", CRASHED_THREAD, IDLE_THREAD, exceptionType=1, signal=11), "crash"),
                ("an iOS 27 memory exception", "DiagnosticReport.json",
                 report("memoryExceptionDiagnostic", CRASHED_THREAD, IDLE_THREAD), "memory exception")):
            with self.subTest(label):
                self.reset()
                self.lookup()
                self.assertEqual(self.summarize(document, name=name).stdout, (
                    f"{name}: 1 diagnostic\n"
                    f"Symbols for App {APP_ID}: Sentry's debug file dsym-1, a dSYM; atos placed 2 of 2 offsets\n"
                    f"Diagnostic 1 of 1, {kind}: 2 call stacks, one per thread\n"
                    + ATTRIBUTED_FIRST.format(0, kind) + CRASH_SUMMARY.format(**SYMBOLS)))

    def test_only_crash_and_memory_exception_stacks_are_turned_around(self):
        stack = (True, [chain(("App", 0x4000), (KERNEL, 0x200), ("dyld", 0x1000))])
        app, kernel, dyld = "App  0x4000  1\n", "libsystem_kernel.dylib  0x200  1\n", "dyld  0x1000  1\n"
        as_rooted = f"        0  {app}        1  {kernel}        2  {dyld}"
        turned = f"        0  {dyld}        1  {kernel}        2  {app}"
        for stem, kind, metadata, path in (
                ("hang", "hang", {"hangDuration": "9 sec"}, as_rooted),
                ("cpuException", "CPU exception", {"totalCPUTime": "9 min"}, as_rooted),
                ("diskWriteException", "disk write exception", {"writesCaused": "9 GB"}, as_rooted),
                ("appLaunch", "app launch", {"launchDuration": "9 sec"}, as_rooted),
                ("crash", "crash", {"signal": 11}, turned),
                ("memoryException", "memory exception", None, turned)):
            documents = [("an iOS 27 report", "DiagnosticReport.json", report(stem + "Diagnostic", stack))]
            if metadata:  # Only iOS 27 reports memory exceptions.
                documents += [("one diagnostic", "MXDiagnosticPayload.json", payload_diagnostic(stack, **metadata)),
                              ("a whole payload", "MXDiagnosticPayload.json",
                               {stem + "Diagnostics": [payload_diagnostic(stack, **metadata)]})]
            for label, name, document in documents:
                with self.subTest(f"{kind} in {label}"):
                    result = self.summarize(document, "--offline", name=name).stdout
                    self.assertIn(f"Diagnostic 1 of 1, {kind}: 1 call stack, one per thread\n", result)
                    whole = "    Heaviest path, outermost first, 3 frames:\n"
                    self.assertIn((whole if path == turned else TREE) + path, result)

    def test_the_summary_names_the_thread_to_read_first_and_lists_those_without_frames(self):
        def head(kind, *stacks, **options):
            """Return the lines between a diagnostic's title and its first thread with frames."""
            result = self.summarize(report(kind + "Diagnostic", *stacks, **options), "--offline").stdout
            return re.search(r"\nDiagnostic 1 of 1, .*\n((?:  (?!Thread|Call).*\n)*)", result)[1]

        main, waiting, empty = MAIN_THREAD[1], WAITING_THREAD[1], (False, [])
        first = MAIN_FIRST.replace("thread 0", "thread 2")
        self.assertEqual(head("hang", (True, waiting), empty, (False, main)), first + "  Without frames: thread 1\n")
        crashed, idle = CRASHED_THREAD[1], (False, [chain((KERNEL, 0x200), ("App", 0x2000), ("dyld", 0x1000))])
        for kind, name in (("crash", "crash"), ("memoryException", "memory exception")):
            self.assertEqual(head(kind, idle, empty, (True, crashed), empty),
                             ATTRIBUTED_FIRST.format(2, name) + "  Without frames: threads 1, 3\n")
            self.assertEqual(head(kind, idle, (True, [])),
                             f"  Read first: no thread, since MetricKit attributes the {name} to none with frames\n"
                             "  Without frames: thread 1 (attributed)\n")
        self.assertEqual(head("hang", (True, waiting)),
                         "  Read first: no thread, since none has a heaviest path that starts in dyld, as the main "
                         "one's does\n")
        # MetricKit samples a CPU exception over all threads, so none comes first.
        self.assertEqual(head("cpuException", (True, main), per_thread=False), "")
        self.assertEqual(head("hang", (True, main), per_thread=False), first.replace("thread 2", "call stack 0"))

    def test_the_events_stack_names_the_system_frames_that_sentry_kept(self):
        # Sentry gives a caller's address as its call, 4 bytes before MetricKit's return address, and the running
        # frame's as it is. It cut SwiftUI's frame, and atos names the app's frames.
        event = symbolicated_event(
            ("UIKitCore", 0x3000 - 4, "-[UITextField becomeFirstResponder]\x1b[2J"), ("dyld", 0x1000 - 4, "start"),
            ("App", 0x4000 - 4, "not atos's name"), (KERNEL, 0x8000, "mach_msg2_trap"), ("SwiftUI", 0x9999, None))
        named = MAIN_SUMMARY.format(**SYMBOLS).replace(
            "dyld  0x1000  100\n", "dyld  0x1000  100  start\n").replace(
            "UIKitCore  0x3000  100\n", "UIKitCore  0x3000  100  -[UITextField becomeFirstResponder] [2J\n").replace(
            f"{KERNEL}  0x8000  25\n", f"{KERNEL}  0x8000  25  mach_msg2_trap\n")
        for name, document in (
                ("MXDiagnosticPayload.json", payload_diagnostic(MAIN_THREAD, hangDuration="9.9 sec")),
                ("DiagnosticReport.json", report("hangDiagnostic", MAIN_THREAD))):
            with self.subTest(name):
                self.lookup()
                self.assertEqual(self.summarize(document, name=name, event=event).stdout, (
                    f"{name}: 1 diagnostic\n{SYMBOLIZED}"
                    "System frames named from the event's stack: 3 of 5; Sentry keeps at most 250 frames of a stack\n"
                    "Diagnostic 1 of 1, hang: 1 call stack, one per thread\n" + MAIN_FIRST + named))
        # A crash's stack, rooted at the frame that was running, joins the same way.
        crash = self.summarize(payload_diagnostic(CRASHED_THREAD, IDLE_THREAD, signal=11), "--offline", event=(
            symbolicated_event(("UIKitCore", 0x3000 - 4, "-[UIView layout]"), (KERNEL, 0x200, "__ulock_wait")))).stdout
        self.assertIn("System frames named from the event's stack: 2 of 5; ", crash)
        self.assertIn("        2  UIKitCore  0x3000  1  -[UIView layout]\n", crash)
        self.assertIn("        1  libsystem_kernel.dylib  0x200  1  __ulock_wait\n", crash)
        # A frame without a binary has no place to compare, and neither has a binary without an ID.
        bare = {"address": 0x5000, "offsetIntoBinaryTextSegment": 0x10, "sampleCount": 100}
        hang = self.summarize(payload_diagnostic((True, [frame("dyld", 0x1000, 100, bare)]), hangDuration="1 sec"),
                              "--offline", event=symbolicated_event(("dyld", 0x1000 - 4, "start"))).stdout
        self.assertIn("System frames named from the event's stack: 1 of 2; ", hang)

    def test_a_hangs_summary_shows_where_its_samples_divide(self):
        def under(samples, *places, callees=()):
            """Return a frame at the first place, each next place's called by it, all with the samples given."""
            (binary, offset), *rest = places
            return frame(binary, offset, samples, *([under(samples, *rest, callees=callees)] if rest else callees))

        # Under the run loop, the samples divide three ways, and each branch ends in a tail of one sample a frame.
        tail = [under(1, *((KERNEL, 0x900 + number) for number in range(30)))]
        keyboard = under(40, *(("UIKitCore", 0x100 + number) for number in range(6)), callees=[
            under(22, ("TextInputUI", 0x200), callees=tail), under(9, ("UIKitCore", 0x210)),
            under(9, ("UIKitCore", 0x220))])
        access = under(26, ("AXRuntime", 0x300), ("AXRuntime", 0x301), callees=tail)
        layout = under(18, ("QuartzCore", 0x400), ("App", 0x500), ("App", 0x501), ("App", 0x502), callees=[
            under(15, ("SwiftUI", 0x600), callees=tail)])
        few = [under(4, ("CFNetwork", 0x700 + number)) for number in range(4)]
        document = payload_diagnostic((True, [under(100, ("dyld", 0x1000), ("App", 0x2000), ("CoreFoundation", 0x10), (
            "CoreFoundation", 0x11), ("CoreFoundation", 0x12), callees=[access, *few, keyboard, layout])]),
            hangDuration="9.9 sec")
        event = symbolicated_event(
            ("UIKitCore", 0x100 - 4, "-[UIPeripheralHost queueDelayedTask]"), ("AXRuntime", 0x300 - 4, "_AXXMIG"),
            ("QuartzCore", 0x400 - 4, "CA::Transaction::commit"), ("TextInputUI", 0x200 - 4, "candidates"),
            (KERNEL, 0x900 - 4, "the tail"))
        result = self.summarize(document, "--offline", event=event).stdout
        self.assertIn(MAIN_FIRST, result)
        self.assertIn(TREE + (
            "        0  dyld  0x1000  100\n"
            "        1  App  0x2000  100\n"
            "        2  CoreFoundation  0x10  100\n"
            "        4  CoreFoundation  0x12  100\n"
            "          5  UIKitCore  0x100  40  -[UIPeripheralHost queueDelayedTask]\n"
            "         10  UIKitCore  0x105  40\n"
            "         11  TextInputUI  0x200  22  candidates\n"
            "          5  AXRuntime  0x300  26  _AXXMIG\n"
            "          6  AXRuntime  0x301  26\n"
            "          5  QuartzCore  0x400  18  CA::Transaction::commit\n"
            "          6  App  0x500  18\n"
            "          7  App  0x501  18\n"
            "          8  App  0x502  18\n"
            "          9  SwiftUI  0x600  15\n"
            "      Left out: 5 frames with the binary and samples of those around it, and 96 frames with under 10% of "
            "the samples\n"
            "    App frames, "), result)
        self.assertNotIn("the tail", result)
        # The same call stack as a crash's keeps its heaviest path to the frame that was running.
        crash = (True, [chain(*((KERNEL, 0x900 + number) for number in range(30)), ("dyld", 0x1000))])
        result = self.summarize(payload_diagnostic(crash, signal=11), "--offline").stdout
        self.assertIn("    Heaviest path, outermost first, 31 frames:\n", result)
        self.assertIn("       30  libsystem_kernel.dylib  0x900  1\n", result)
        # So does a stack that counts no samples.
        uncounted = frame("dyld", 0x1000, None, frame("UIKitCore", 0x3000, None))
        result = self.summarize(payload_diagnostic((True, [uncounted]), hangDuration="1 sec"), "--offline").stdout
        self.assertIn("    Heaviest path, outermost first, 2 frames:\n", result)

    def test_a_diagnostic_reads_the_same_once_the_cli_has_printed_it_again(self):
        # The CLI indents a JSON attachment and rounds integers beyond 2^53, such as a kernel frame's address.
        kernel = {**frame("kernel", 0x200, 100), "address": 0xFFFF_FE00_1234_5200}
        document = payload_diagnostic((True, [frame("dyld", 0x1000, 100, frame("App", 0x2000, 100, kernel))]),
                                      hangDuration="9.9 sec")
        raw = json.dumps(document, separators=(",", ":")).encode()
        attachments = f"projects/{ORG}/app-ios/events/e1/attachments/"
        self.write_sentry({
            "api": {attachments: [{"id": "7", "name": "MXDiagnosticPayload.json", "mimetype": "application/json",
                                   "size": len(raw)}]},
            "raw": {f"{attachments}7/?download=1": base64.b64encode(raw).decode()}})
        (self.work / "issue.json").write_text(json.dumps({"project": {"slug": "app-ios"}}))
        self.run_command(".agents/scripts/sentry-cli/download_event_attachments.py", "--event", "e1", "--issue-json",
                         str(self.work / "issue.json"), "--all", "--dir", str(self.work / "downloaded"))
        downloaded = (self.work / "downloaded/MXDiagnosticPayload.json").read_bytes()
        self.assertGreater(len(downloaded), len(raw))
        self.assertNotEqual(json.loads(downloaded), document)

        event = symbolicated_event(("dyld", 0x1000 - 4, "start"))
        event["entries"][2]["data"]["images"].append(
            {"debug_id": binary_uuid("kernel").lower(), "image_addr": hex(0xFFFF_FE00_1234_5000)})
        summary = self.summarize(downloaded, "--offline", event=event).stdout
        self.assertEqual(summary, self.summarize(raw, "--offline", event=event).stdout)
        self.assertIn("System frames named from the event's stack: 1 of 2; ", summary)

    def test_an_event_that_is_not_the_diagnostics_names_nothing(self):
        plain = self.summarize(payload_diagnostic(MAIN_THREAD), "--offline").stdout
        kept = (("UIKitCore", 0x3000 - 4, "wrong"), (KERNEL, 0x8000, "wrong"))
        # The second event's kernel is where the diagnostic's is, as in another launch since the phone started, though
        # its app isn't. The last two hold no stack or no list of binaries.
        same_boot = symbolicated_event(*kept)
        same_boot["entries"][2]["data"]["images"].append(
            {"debug_id": APP_ID, "image_addr": hex(0x1_0000_0000 + 0x4000)})
        elsewhere = "its binaries were loaded at other addresses, so it isn't this diagnostic's event"
        for event, reason in ((symbolicated_event(*kept, moved=0x4000), elsewhere), (same_boot, elsewhere),
                              ({}, "it gives no function for one"),
                              ({"entries": symbolicated_event(*kept)["entries"][:1]}, "it gives no function for one")):
            with self.subTest(reason):
                line = f"System frames named from the event's stack: none of 5, since {reason}\n"
                result = self.summarize(payload_diagnostic(MAIN_THREAD), "--offline", event=event).stdout
                self.assertIn(line, result)
                self.assertEqual(result.replace(line, ""), plain)

    def test_a_crash_stack_that_branches_or_lacks_counts_still_turns_around(self):
        # The crashed frame's two callers, both under dyld, merge under that one outermost frame.
        branched = (True, [frame("App", 0x4000, 2, frame("SwiftUI", 0x5000, 1, frame("dyld", 0x1000, 1)),
                                 frame("UIKitCore", 0x3000, 1, frame("dyld", 0x1000, 1)))])
        uncounted = (False, [frame("App", 0x6000, None, frame("dyld", 0x1000, None))])
        broken = (False, [frame("App", 0x2000, 1, {**frame("dyld", 0x1000, 1), "subFrames": "bad"})])
        result = self.summarize(payload_diagnostic(branched, uncounted, broken, signal=11), "--offline").stdout
        self.assertEqual(result, (
            "MXDiagnosticPayload.json: 1 diagnostic\n"
            f"Symbols for App {APP_ID}: unavailable, not looked up with --offline; showing offsets only\n"
            "Diagnostic 1 of 1, crash: 3 call stacks, one per thread\n"
            + ATTRIBUTED_FIRST.format(0, "crash")
            + "  Counted as 0 samples, frames without a sample count: 2\n"
            "  Skipped unreadable frames and their callers: 1\n"
            "  Thread 0, attributed: 2 samples, 5 frames\n"
            "    Samples by binary, in its own frames and anywhere on the stack:\n"
            "      App  2 own, 2 on the stack\n"
            "      3 more binaries on the stack, with no samples of their own\n"
            "    Heaviest path, outermost first, 3 frames:\n"
            "        0  dyld  0x1000  2\n"
            "        1  SwiftUI  0x5000  1\n"
            "        2  App  0x4000  1\n"
            "    App frames, 1 offset, most samples on the stack first:\n"
            "      0x4000  2 on the stack, 2 own\n"
            "  Thread 1: 0 samples, 2 frames\n"
            "    Samples by binary, in its own frames and anywhere on the stack:\n"
            "      App  0 own, 0 on the stack\n"
            "      1 more binary on the stack, with no samples of its own\n"
            "    Heaviest path, outermost first, 2 frames:\n"
            "        0  dyld  0x1000  0\n"
            "        1  App  0x6000  0\n"
            "    App frames, 1 offset, most samples on the stack first:\n"
            "      0x6000  0 on the stack, 0 own\n"
            "  Thread 2: 1 sample, 1 frame\n"
            "    Samples by binary, in its own frames and anywhere on the stack:\n"
            "      App  1 own, 1 on the stack\n"
            "    Heaviest path, outermost first, 1 frame:\n"
            "        0  App  0x2000  1\n"
            "    App frames, 1 offset, most samples on the stack first:\n"
            "      0x2000  1 on the stack, 1 own\n"))

    def test_binaries_without_samples_of_their_own_are_counted_unless_the_apps(self):
        # An idle main thread: the app only started it, and the kernel holds every sample.
        idle = (True, [frame("dyld", 0x1000, 9, frame("App", 0x2000, 9, frame("SwiftUI", 0x5000, 9, frame(
            "UIKitCore", 0x3000, 9, frame(KERNEL, 0x8000, 9)))))])
        result = self.summarize(payload_diagnostic(idle, hangDuration="1 sec"), "--offline").stdout
        self.assertIn("    Samples by binary, in its own frames and anywhere on the stack:\n"
                      "      libsystem_kernel.dylib  9 own, 9 on the stack\n"
                      "      App  0 own, 9 on the stack\n"
                      "      3 more binaries on the stack, with no samples of their own\n" + TREE, result)

    def test_malformed_frames_are_counted_and_untrusted_names_neutralized(self):
        document = payload_diagnostic((True, [frame("dyld", 0x1, 5, frame("Hostile\x1b[2J", 0x10, 5),
                                                    frame("App", 0x20, None), "not a frame",
                                                    {**frame("App", 0x30, 1), "subFrames": "bad"})]),
                                      (False, []), WAITING_THREAD)
        document["callStackTree"]["callStacks"][1] = "not a call stack"
        result = self.summarize(document, "--offline").stdout
        self.assertIn("Diagnostic 1 of 1, unknown kind: 3 call stacks, one per thread\n"
                      "  Counted as 0 samples, frames without a sample count: 1\n"
                      "  Skipped unreadable call stacks: 1\n"
                      "  Skipped unreadable frames and their callees: 2\n"
                      "  Thread 0, attributed: 5 samples, 3 frames\n", result)
        self.assertIn("      Hostile [2J  5 own, 5 on the stack\n", result)
        self.assertIn("      0x20  0 on the stack, 0 own\n", result)
        self.assertIn("  Thread 2: 40 samples, 2 frames\n", result)
        self.assertNotIn("0x30", result)

        # iOS 27's report names an unknown kind from its result, and its binaries in binaryInfo, which may lack one.
        modern = report("futureDiagnostic", (True, [frame("Hostile\x1b[2J", 0x10, 5)]),
                        (False, [frame("Lost", 0x20, 3)]), per_thread=False)
        info = modern["futureDiagnostic"]["callStackTree"]["binaryInfo"]
        info[:] = [entry for entry in info if entry["name"] != "Lost"] + ["not an entry", {"uuid": "bad", "name": "X"}]
        result = self.summarize(modern, "--offline", name="DiagnosticReport.json").stdout
        self.assertIn("Frames that name only a binary UUID: 1, unmatched, not looked up with --offline; "
                      "App's frames may be among them\n"
                      "Diagnostic 1 of 1, future: 2 call stacks, all threads together\n", result)
        self.assertIn("      Hostile [2J  5 own, 5 on the stack\n", result)
        self.assertIn("      (no binary)  3 own, 3 on the stack\n", result)
        self.assertEqual(self.calls(self.sentry_state), [])

    def test_unreadable_files_and_settings_stop_clearly_before_any_lookup(self):
        self.lookup()
        for document, message in (
                (b"not json", "is not readable JSON"),
                (b"\x80\x81 not UTF-8", "is not readable JSON"),
                (b"[" * 100_000, "is not readable JSON"),
                ([], "holds no MetricKit diagnostic"),
                ({"timeStampBegin": "2026-11-09 23:00:00"}, "holds no MetricKit diagnostic"),
                ({"hangDiagnostics": "bad"}, "has a hangDiagnostics that is not a list"),
                ({"hangDiagnostics": ["bad"]}, "has a diagnostic without a readable callStackTree"),
                ({"callStackTree": {"callStacks": "bad"}}, "has a diagnostic without a readable callStackTree"),
                ({"hangDiagnostic": {"callStackTree": {"callStackThreads": "bad"}}},
                 "has a diagnostic without a readable callStackTree")):
            with self.subTest(repr(document)[:40]):
                result = self.summarize(document, code=1)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("Traceback", result.stderr)
        missing = str(self.work / "missing.json")
        self.assertIn("no such diagnostic", self.run_command(HELPER, missing, code=2).stderr)
        diagnostic = self.work / "MXDiagnosticPayload.json"
        diagnostic.write_text(json.dumps(payload_diagnostic(MAIN_THREAD)))
        self.assertIn("no such event", self.run_command(HELPER, "--event-json", missing, str(diagnostic), code=2).stderr)
        self.assertIn("is not an event's readable JSON", self.run_command(
            HELPER, "--event-json", str(Path(__file__)), str(diagnostic), code=1).stderr)
        self.assertEqual((self.calls(self.sentry_state), self.calls(self.atos_state)), ([], []))

        help_text = self.run_command(HELPER, "--help").stdout
        for term in ("DiagnosticReport.json", "MXDiagnosticPayload.json", "appBinary", "sentryProjects",
                     "<deduplicated_symbol>", "exits 1"):
            self.assertIn(term, help_text)

        # Without a Sentry project, the app's frames show their offsets.
        self.edit_settings(sentryProjects=[], sentryLabels={})
        self.assertIn(f"Symbols for App {APP_ID}: unavailable, sentryProjects lists no Sentry project; showing "
                      "offsets only\n", self.summarize(payload_diagnostic(MAIN_THREAD)).stdout)
        self.edit_settings(appBinary="ios/App")
        self.assertIn("appBinary must be the app's executable name",
                      self.summarize(payload_diagnostic(MAIN_THREAD), code=1).stderr)
        self.edit_settings(appBinary=None)
        self.assertIn("lacks the ios-app bundle's setting appBinary",
                      self.summarize(payload_diagnostic(MAIN_THREAD), code=1).stderr)
        self.assertEqual(self.calls(self.sentry_state), [])


if __name__ == "__main__":
    unittest.main()
