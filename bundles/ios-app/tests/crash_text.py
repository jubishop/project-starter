"""Check what real crashes send. For test-swift, this builds CrashText, a small Release program on the AppTelemetry
package, for the Mac, crashes it with text wherever a crash can hold text, starts it again to send the crash to a
server here, and looks for the text in everything it sent.

AppTelemetryTests builds the events of its crashes by hand, so it passes even when a sentry-cocoa update sends a crash's
text in a new field. Here the SDK's own crash handler and report converter make them. With .drop no text may arrive.
With .keep all of it must, or a crash that lost its text on the way would pass for one that dropped it.

Each crash also leaves what the package did before Project Starter 4.34.0: a hash of the device's ID in the crash, and
an open session, which holds Sentry's ID for the install. The next launch may send neither, unless the app asks for
sessions, as the program does with .keep, where the session must arrive.

Then it crashes the program under each choice about its reports. AppTelemetryTests can't let Sentry's crash handler run,
so only this shows that a crash with reports off leaves nothing to send, that a launch with them off deletes the crash
of one with them on, and that the handler catches crashes again once they are turned back on.
"""
import gzip
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socketserver
import subprocess
import tempfile
import time

# Each crash the program knows, and the texts it takes, named for where the crash holds them. A register holds 8 bytes,
# and 6 fit in an address.
CRASHES = {
    "exception": {"the exception's reason": "OatMilkIsOnScreen", "the exception's user info": "RyeBreadIsInTheCart"},
    "fatal-error": {"the Swift runtime's message": "NoStoreHasGoatCheese"},
    "registers": {"the registers": "PlumJams", "memory near the crash": "FigsAreInTheFridge"},
    "address": {"the address of a bad access": "Quince"},
}
# The session that a run leaves open, in the form Sentry keeps it.
SESSION = {"sid": "7D0B4B8C-3C0E-4E5B-9E0A-0C1D2E3F4A5B", "did": "1F2E3D4C-5B6A-4978-8695-A4B3C2D1E0F9", "init": True,
           "started": "2026-12-23T18:00:00.000Z", "status": "ok", "seq": 1, "errors": 0,
           "attrs": {"release": "com.example.crash-text@1.0+1"}}
# What a crash carries of all the program sets before it turns its reports off and on again: the user, the environment,
# and of the tags, only the one it starts with.
KEPT = {"user": {"id": "user-7f3a"}, "environment": "testflight", "tags": {"git-commit-hash": "0000000"}}
# Only a hang takes this long. A crash and its sending take under a second.
HANG_SECONDS = 300
# A build takes under a minute, but it may first wait in line for hours where a wrapper on PATH limits builds.
BUILD_SECONDS = 3 * 60 * 60


class Server(socketserver.TCPServer):
    """Sentry's server as far as the SDK can tell. It takes a request only inside handle_request, so it needs no thread,
    which could take a stop meant for test-swift."""

    # How long handle_request waits for a request.
    timeout = 0.1

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.bodies = []

    @property
    def dsn(self):
        return "http://public@127.0.0.1:" + str(self.server_address[1]) + "/1"


class Handler(BaseHTTPRequestHandler):
    # A connection that sends nothing can't hold up the next one for longer than this. The SDK drops a request after 15
    # seconds without progress, so on a busy Mac this never gives up on one first.
    timeout = 60

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.bodies.append(gzip.decompress(body) if self.headers["Content-Encoding"] == "gzip" else body)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_):
        pass


def build(package, cache):
    """Build the program for release, as apps ship, and return its path."""
    print("Building " + package.name + " for the Mac.", flush=True)
    subprocess.run(["xcodebuild", "build", "-quiet", "-scheme", package.name, "-configuration", "Release",
                    "-destination", "platform=macOS,arch=arm64", "-derivedDataPath", str(cache / "DerivedData"),
                    "-clonedSourcePackagesDirPath", str(cache / "SourcePackages")], cwd=package, check=True,
                   timeout=BUILD_SECONDS)
    return cache / "DerivedData/Build/Products/Release" / package.name


def lines(bodies):
    """Yield each object among the lines sent. Each line of an envelope is JSON, other than those of an attachment."""
    for line in b"\n".join(bodies).split(b"\n"):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def crash_event(bodies):
    """Return the event of the crash among what was sent, or None."""
    return next((item for item in lines(bodies) if item.get("level") == "fatal" and "exception" in item), None)


def feedback(bodies):
    """Report whether feedback is among what was sent."""
    return any(item.get("type") == "feedback" for item in lines(bodies))


def crash_program(command, crash, texts):
    """Crash the program, and raise an error unless that ended it."""
    try:
        crashed = subprocess.run([*command, crash, *texts], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 errors="replace", timeout=HANG_SECONDS)
    except subprocess.TimeoutExpired:
        raise RuntimeError("The " + crash + " crash left the program running.") from None
    # The program has its crash's signal end it with 128 and the signal's number, but the signal itself will do.
    if 0 <= crashed.returncode <= 128:
        raise RuntimeError("The " + crash + " crash didn't end the program, which exited with "
                           + str(crashed.returncode) + ". " + crashed.stderr.strip())


def launch(command, server, arrived):
    """Start the program again as the next launch, let it send everything, and return its exit status. The server's
    bodies pass to arrived, which reports whether what this launch must send is among them."""
    server.bodies = []
    began = time.monotonic()
    with subprocess.Popen([*command, "send"], stdin=subprocess.PIPE) as sender:
        try:
            # Once that is here, a closed standard input has the program send whatever is left and exit. The SDK keeps
            # what a failed request carried, as one can fail on a busy Mac, and sends it again only then, so half the
            # time is left for that.
            while sender.poll() is None and (waited := time.monotonic() - began) < HANG_SECONDS:
                server.handle_request()
                if not sender.stdin.closed and (waited > HANG_SECONDS / 2 or arrived(server.bodies)):
                    sender.stdin.close()
        finally:
            sender.kill()
    return sender.returncode


def crash_and_send(program, server, crash_text, crash, texts):
    """Crash the program, start it again as the next launch, and return the crash's event and all that was sent."""
    with tempfile.TemporaryDirectory(prefix="crash-text ") as folder:
        command = [str(program), crash_text, server.dsn, folder]
        crash_program(command, crash, texts)
        for project in Path(folder).glob("io.sentry/*/"):
            (project / "session.current").write_text(json.dumps(SESSION))
        status = launch(command, server, crash_event)
    event = crash_event(server.bodies)
    if event is None or status:
        raise RuntimeError("The program's next launch sent " + ("the " if event else "no ") + crash
                           + " crash and exited with " + str(status) + ".")
    return event, b"\n".join(server.bodies)


def crash_with_choice(program, server, choice, next_choice, sends_crash):
    """Crash the program under one choice about its reports and start it again under another. Return whether the crash
    left a report, whether the next launch did, and the crash's event if that launch sent it."""
    def arrived(bodies):
        return feedback(bodies) and (crash_event(bodies) or not sends_crash)

    with tempfile.TemporaryDirectory(prefix="crash-text ") as folder:
        def reports():
            # Where the SDK keeps a crash until it is sent.
            return any(Path(folder).glob("SentryCrash/*/Reports/*"))

        # Most Swift crashes end this way, in the handler of Mach exceptions, which each start installs anew.
        crash_program([str(program), choice, server.dsn, folder], "fatal-error", ["A message"])
        left = reports()
        status = launch([str(program), next_choice, server.dsn, folder], server, arrived)
        if status or not feedback(server.bodies):
            raise RuntimeError("With reports " + next_choice + ", the program sent "
                               + ("its" if feedback(server.bodies) else "no") + " feedback and exited with "
                               + str(status) + ".")
        return left, reports(), crash_event(server.bodies)


def found(text, sent):
    """Return the end of what was sent up to the text, or None without it. A register or address holds the text's first
    8 bytes, which can arrive as a number, in hex or decimal, or in memory's order, and in a stack as only the low 36
    bits of an address."""
    start = text.encode()[:8]
    number = int.from_bytes(start, "little")
    low = number & 0xFFFFFFFFF
    for form in (text.lower(), format(low, "09x"), str(number), str(low), start.hex()):
        at = sent.lower().find(form.encode())
        if at >= 0:
            return sent[max(at - 100, 0):at + len(form)].decode(errors="replace")
    return None


def check(program):
    """Crash the program each way with each setting, and raise an error that names each text .drop let through and each
    that .keep lost, and each ID that arrived though the app never asked to send it."""
    wrong = []
    with Server() as server:
        for crash_text in ("keep", "drop"):
            for crash, texts in CRASHES.items():
                event, sent = crash_and_send(program, server, crash_text, crash, texts.values())
                # A crash that lost its stack too would hold no text either.
                frames = event["exception"]["values"][0].get("stacktrace", {}).get("frames", [])
                if not any(Path(frame.get("package") or "").name == program.name for frame in frames):
                    wrong.append("With ." + crash_text + ", the " + crash + " crash arrived without its stack.")
                if b'"device_app_hash"' in sent:
                    wrong.append("With ." + crash_text + ", the " + crash + " crash arrived with the device's hash.")
                session = SESSION["did"].encode() in sent
                if crash_text == "keep" and not session:
                    wrong.append("With sessions on, the " + crash + " crash arrived without its run's, so nothing "
                                 "shows that they are off otherwise.")
                elif crash_text == "drop" and b'"did"' in sent:
                    wrong.append("With sessions off, the " + crash + " crash arrived with a session.")
                for place, text in texts.items():
                    part = found(text, sent)
                    if crash_text == "keep" and part is None:
                        wrong.append("With .keep, the text in " + place + " never arrived, so nothing shows that "
                                     ".drop removes it.")
                    elif crash_text == "drop" and part is not None:
                        wrong.append("With .drop, the text in " + place + " arrived: " + part)
    if wrong:
        raise RuntimeError("\n".join(wrong))
    print("Real crashes sent their text with .keep and none of it with .drop, and no ID the app didn't ask to send: "
          + ", ".join(CRASHES) + ".")


def check_choices(program):
    """Crash the program under each choice about its reports, and raise an error that names each it didn't heed."""
    wrong = []
    with Server() as server:
        left, still_left, event = crash_with_choice(program, server, "on", "off", sends_crash=False)
        off_left, _, off_event = crash_with_choice(program, server, "turned-off", "on", sends_crash=False)
        _, _, on_event = crash_with_choice(program, server, "turned-on", "on", sends_crash=True)
    if not left:
        wrong.append("With reports on, a crash left no report where this looks for one, so nothing shows that one with "
                     "them off leaves none.")
    if still_left or event:
        wrong.append("A launch with reports off " + ("sent" if event else "kept") + " the crash of one with them on.")
    if off_left or off_event:
        wrong.append("After reports were turned off, a crash was " + ("sent." if off_event else "kept."))
    if on_event is None:
        wrong.append("After reports were turned on again, a crash was never sent.")
    elif (kept := {name: on_event.get(name) for name in KEPT}) != KEPT:
        wrong.append("After reports were turned on again, a crash was sent with " + json.dumps(kept) + ".")
    if wrong:
        raise RuntimeError("\n".join(wrong))
    print("Real crashes were kept and sent with reports on, and neither with them off.")


def run(package, cache):
    """Build the package's program and check what its crashes send."""
    program = build(package, cache)
    check(program)
    check_choices(program)
