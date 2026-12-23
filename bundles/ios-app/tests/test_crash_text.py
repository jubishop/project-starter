"""Check that crash_text.py, which test-swift runs on the Mac, tells a crash that sent its text from one that didn't.

A fake CrashText leaves its crash in the folder it is given and sends it from its next launch, as the real one does.
With .keep it sends the crash's texts, and with .drop none, unless FAKE_LEAK names a form to send the first one in.
"""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import crash_text
from ios_fixture import write_tool

PROGRAM = r'''
import gzip, json, os, sys, urllib.request
setting, dsn, folder, crash, *texts = sys.argv[1:]
left = os.path.join(folder, "crash.json")
if crash != "send":
    with open(left, "w") as stream:
        json.dump(texts, stream)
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

    def test_fails_when_a_crash_proves_nothing(self):
        with mock.patch.object(crash_text, "CRASHES", {"exception": crash_text.CRASHES["exception"]}):
            for fault, value, message in (
                    ("FAKE_LOSS", "1", "With .keep, the text in the exception's reason never arrived"),
                    ("FAKE_NO_STACK", "1", "With .drop, the exception crash arrived without its stack."),
                    ("FAKE_CRASH_STATUS", "0", "The exception crash didn't end the program, which exited with 0."),
                    ("FAKE_SILENCE", "1", "The program's next launch sent no exception crash and exited with 0.")):
                with self.subTest(fault):
                    self.assertIn(message, self.check(**{fault: value}) or "")


if __name__ == "__main__":
    unittest.main()
