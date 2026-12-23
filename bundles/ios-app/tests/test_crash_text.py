"""Check that crash_text.py, which test-swift runs on the Mac, tells a crash that sent its text from one that didn't.

A fake CrashText leaves its crash in the folder it is given and sends it from its next launch, as the real one does.
With .keep it sends the crash's texts and the session its last run left, and with .drop neither, unless FAKE_LEAK names
a form to send the first text in or FAKE_SESSIONS has it send the session. FAKE_HASH has it send the device's hash.
FAKE_HANG names the launch that hangs, and with FAKE_LOST_REQUEST the crash goes only once standard input closes, as the
SDK sends one whose first request failed.
"""

from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import crash_text
from ios_fixture import HANG_GUARD, write_tool

PROGRAM = r'''
import gzip, json, os, sys, time, urllib.request
setting, dsn, folder, crash, *texts = sys.argv[1:]
if os.environ.get("FAKE_HANG") == ("send" if crash == "send" else "crash"):
    time.sleep(''' + str(HANG_GUARD) + r''')
left = os.path.join(folder, "crash.json")
project = os.path.join(folder, "io.sentry", "1")
if crash != "send":
    with open(left, "w") as stream:
        json.dump(texts, stream)
    os.makedirs(project)
    os._exit(int(os.environ.get("FAKE_CRASH_STATUS", "134")))
with open(left) as stream:
    texts = json.load(stream)
start = texts[0].encode()[:8]
number = int.from_bytes(start, "little")
forms = {"text": texts[0], "register": f"0x{number:016x}", "stack address": f"0x{number & 0xFFFFFFFFF:016x}",
         "bad address": number, "stack memory": start.hex().upper()}
leak = os.environ.get("FAKE_LEAK")
sent = texts if setting == "keep" else [forms[leak]] if leak else []
if "FAKE_LOSS" in os.environ:
    sent = sent[1:]
frames = [] if "FAKE_NO_STACK" in os.environ else [{"package": "/tmp/CrashText"}]
event = {"level": "fatal", "exception": {"values": [{"stacktrace": {"frames": frames}}]}}
# The text goes in an item of its own, since it counts wherever it is.
lines = [{"event_id": "1"}, {"type": "event"}, event, {"type": "new"}, {"sent": sent}]
if os.environ.get("FAKE_SESSIONS", setting) in ("keep", "all"):
    with open(os.path.join(project, "session.current")) as stream:
        lines += [{"type": "session"}, json.load(stream)]
if "FAKE_HASH" in os.environ:
    lines.append({"contexts": {"app": {"device_app_hash": "0123abc"}}})
if "FAKE_LOST_REQUEST" in os.environ:
    sys.stdin.read()
if "FAKE_SILENCE" not in os.environ:
    body = gzip.compress("\n".join(map(json.dumps, lines)).encode())
    request = urllib.request.Request(dsn.replace("public@", ""), body, {"Content-Encoding": "gzip"})
    urllib.request.urlopen(request).read()
    sys.stdin.read()
'''


class CrashTextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="crash-text tests ")
        self.addCleanup(temporary.cleanup)
        self.program = write_tool(Path(temporary.name), "CrashText", PROGRAM)

    def check(self, **env):
        """Check the fake program, and return the error, or None once it passes."""
        with mock.patch.dict("os.environ", env), mock.patch("builtins.print"):
            try:
                crash_text.check(self.program)
            except RuntimeError as error:
                return str(error)
        return None

    def test_passes_when_only_keep_sends_the_text(self):
        self.assertIsNone(self.check())

    def test_fails_when_drop_sends_the_text_in_any_form(self):
        crashes = {"registers": crash_text.CRASHES["registers"]}
        with mock.patch.object(crash_text, "CRASHES", crashes):
            for form in ("text", "register", "stack address", "bad address", "stack memory"):
                with self.subTest(form):
                    error = self.check(FAKE_LEAK=form)
                    self.assertRegex(error or "", r'(?s)^With \.drop, the text in the registers arrived: .*"sent": \[')

    def test_fails_when_an_id_the_app_never_asked_to_send_arrives(self):
        with mock.patch.object(crash_text, "CRASHES", {"exception": crash_text.CRASHES["exception"]}):
            self.assertEqual(self.check(FAKE_SESSIONS="all"),
                             "With sessions off, the exception crash arrived with a session.")
            self.assertEqual(self.check(FAKE_HASH="1"),
                             "With .keep, the exception crash arrived with the device's hash.\n"
                             "With .drop, the exception crash arrived with the device's hash.")

    def test_fails_when_a_crash_proves_nothing(self):
        with mock.patch.object(crash_text, "CRASHES", {"exception": crash_text.CRASHES["exception"]}):
            for fault, value, message in (
                    ("FAKE_LOSS", "1", "With .keep, the text in the exception's reason never arrived"),
                    ("FAKE_SESSIONS", "none", "With sessions on, the exception crash arrived without its run's"),
                    ("FAKE_NO_STACK", "1", "With .drop, the exception crash arrived without its stack."),
                    ("FAKE_CRASH_STATUS", "0", "The exception crash didn't end the program, which exited with 0."),
                    ("FAKE_SILENCE", "1", "The program's next launch sent no exception crash and exited with 0.")):
                with self.subTest(fault):
                    self.assertIn(message, self.check(**{fault: value}) or "")

    def send(self, waited, **env):
        """Crash the fake program, send the crash from a launch that has seemed to run for this many seconds, and return
        the server's count of requests."""
        def clock():
            yield time.monotonic() - waited
            while True:
                yield time.monotonic()

        texts = crash_text.CRASHES["exception"].values()
        with (mock.patch.dict("os.environ", env), crash_text.Server() as server,
              mock.patch.object(crash_text, "time", mock.Mock(monotonic=mock.Mock(side_effect=clock())))):
            crash_text.crash_and_send(self.program, server, "keep", "exception", texts)
            return len(server.bodies)

    def test_a_crash_whose_request_failed_is_sent_again(self):
        self.assertEqual(self.send(crash_text.HANG_SECONDS / 2, FAKE_LOST_REQUEST="1"), 1)

    def test_a_hang_ends_the_program_and_fails(self):
        with self.subTest("crash"), mock.patch.object(crash_text, "HANG_SECONDS", 0.5):
            with self.assertRaisesRegex(RuntimeError, "The exception crash left the program running."):
                self.send(0, FAKE_HANG="crash")
        with self.subTest("send"), self.assertRaisesRegex(RuntimeError, "sent no exception crash and exited with -9"):
            self.send(crash_text.HANG_SECONDS, FAKE_HANG="send")
        with self.subTest("build"), mock.patch.object(crash_text, "BUILD_SECONDS", 0.5):
            tools = self.program.parent
            write_tool(tools, "xcodebuild", "import time; time.sleep(" + str(HANG_GUARD) + ")")
            with (mock.patch.dict("os.environ", PATH=str(tools)), mock.patch("builtins.print"),
                  self.assertRaises(subprocess.TimeoutExpired)):
                crash_text.build(tools, tools)


if __name__ == "__main__":
    unittest.main()
