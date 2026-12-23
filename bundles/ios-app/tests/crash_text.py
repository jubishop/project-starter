"""Check what real crashes send. For test-swift, this builds CrashText, a small Release program on the AppTelemetry
package, for the Mac, crashes it with text wherever a crash can hold text, starts it again to send the crash to a
server here, and looks for the text in everything it sent.

AppTelemetryTests builds the events of its crashes by hand, so it passes even when a sentry-cocoa update sends a crash's
text in a new field. Here the SDK's own crash handler and report converter make them. With .drop no text may arrive.
With .keep all of it must, or a crash that lost its text on the way would pass for one that dropped it.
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


def crash_event(bodies):
    """Return the event of the crash among what was sent, or None. Each line of an envelope is JSON, other than those of
    an attachment."""
    for line in b"\n".join(bodies).split(b"\n"):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("level") == "fatal" and "exception" in item:
            return item
    return None


def crash_and_send(program, server, crash_text, crash, texts):
    """Crash the program, start it again as the next launch, and return the crash's event and all that was sent."""
    server.bodies = []
    with tempfile.TemporaryDirectory(prefix="crash-text ") as folder:
        command = [str(program), crash_text, server.dsn, folder]
        try:
            crashed = subprocess.run([*command, crash, *texts], stdin=subprocess.DEVNULL, capture_output=True,
                                     text=True, errors="replace", timeout=HANG_SECONDS)
        except subprocess.TimeoutExpired:
            raise RuntimeError("The " + crash + " crash left the program running.") from None
        # The program has its crash's signal end it with 128 and the signal's number, but the signal itself will do.
        if 0 <= crashed.returncode <= 128:
            raise RuntimeError("The " + crash + " crash didn't end the program, which exited with "
                               + str(crashed.returncode) + ". " + crashed.stderr.strip())
        began = time.monotonic()
        with subprocess.Popen([*command, "send"], stdin=subprocess.PIPE) as sender:
            try:
                # Once the crash is here, a closed standard input has the program send whatever is left and exit. The SDK
                # keeps a crash whose request failed, as one can on a busy Mac, and sends it again only then, so half the
                # time is left for that.
                while sender.poll() is None and (waited := time.monotonic() - began) < HANG_SECONDS:
                    server.handle_request()
                    if not sender.stdin.closed and (waited > HANG_SECONDS / 2 or crash_event(server.bodies)):
                        sender.stdin.close()
            finally:
                sender.kill()
    event = crash_event(server.bodies)
    if event is None or sender.returncode:
        raise RuntimeError("The program's next launch sent " + ("the " if event else "no ") + crash
                           + " crash and exited with " + str(sender.returncode) + ".")
    return event, b"\n".join(server.bodies)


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
    that .keep lost."""
    wrong = []
    with Server() as server:
        for crash_text in ("keep", "drop"):
            for crash, texts in CRASHES.items():
                event, sent = crash_and_send(program, server, crash_text, crash, texts.values())
                # A crash that lost its stack too would hold no text either.
                frames = event["exception"]["values"][0].get("stacktrace", {}).get("frames", [])
                if not any(Path(frame.get("package") or "").name == program.name for frame in frames):
                    wrong.append("With ." + crash_text + ", the " + crash + " crash arrived without its stack.")
                for place, text in texts.items():
                    part = found(text, sent)
                    if crash_text == "keep" and part is None:
                        wrong.append("With .keep, the text in " + place + " never arrived, so nothing shows that "
                                     ".drop removes it.")
                    elif crash_text == "drop" and part is not None:
                        wrong.append("With .drop, the text in " + place + " arrived: " + part)
    if wrong:
        raise RuntimeError("\n".join(wrong))
    print("Real crashes sent their text with .keep and none of it with .drop: " + ", ".join(CRASHES) + ".")


def run(package, cache):
    """Build the package's program and check what its crashes send."""
    check(build(package, cache))
