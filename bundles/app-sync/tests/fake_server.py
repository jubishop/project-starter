"""A stand-in for the server of an app whose people read different feeds, for bin/smoke-server to run.

It keeps one JSON file in its data directory. The setting CHORES_FAULT names one thing it gets wrong, which the smoke
test should catch. The app-sync workflow runs the smoke test on real servers.
"""
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import signal
import sys
import threading
from urllib.parse import parse_qs, urlsplit
import uuid

from _local_server import LocalServer

MEMBERS = {"1A000000-0000-4000-8000-000000000000": "ann", "2B000000-0000-4000-8000-000000000000": "ben"}
FAULT = os.environ.get("CHORES_FAULT", "")
STATE = Path(os.environ["CHORES_DATA_DIRECTORY"]) / "state.json"
changed = threading.Condition()
stopping = False
state = (json.loads(STATE.read_text()) if STATE.is_file() else
         {"feeds": {feed: str(uuid.uuid4()).upper() for feed in MEMBERS.values()}, "records": {}, "photos": {}})


def save():
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state))


def carried(feed):
    """Return the entries of a feed: a person's own chores, and every other but the private ones."""
    return [entry for entry in state["records"].values()
            if MEMBERS[entry["record"]["fields"]["list"]["value"]] == feed
            or not entry["record"]["fields"]["private"]["value"]]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        if status not in (204, 304):
            cut = 5 if FAULT == "breaks off" and self.path != "/health" else 0
            self.send_header("Content-Length", str(len(body) + cut))
        self.end_headers()
        if status not in (204, 304):
            self.wfile.write(body)

    def handle_request(self):
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if url.path == "/health":
            return self.answer(200, b"ok")
        if self.headers["Chores-App-Key"] != os.environ["CHORES_APP_KEY"] and FAULT != "takes any key":
            return self.answer(401)
        feed = MEMBERS.get(self.headers["Chores-Member"], "ann" if FAULT == "takes any member" else None)
        if not feed:
            return self.answer(403)
        address = url.path.rpartition("/")[2]
        with changed:
            if self.command == "PUT":
                state["photos"][address] = body.hex()
                save()
                return self.answer(204)
            if self.command == "POST":
                return self.push(json.loads(body)["records"])
            if url.path == "/v1/changes":
                return self.pull(feed, {name: values[0] for name, values in parse_qs(url.query).items()})
            named = any(entry["record"]["fields"]["photo"]["value"] == address for entry in carried(feed))
            if not named or FAULT == "loses photos":
                return self.answer(404)
            photo = bytes.fromhex(state["photos"][address])
            return self.answer(200, photo[1:] if FAULT == "cuts photos" else photo)

    do_GET = do_PUT = do_POST = handle_request

    def push(self, records):
        rejections = [{"type": record["type"], "id": record["id"], "reason": "INVALID_VALUE", "current": None}
                      for record in records if FAULT == "rejects records"]
        for record in [] if rejections else records:
            state["records"][record["id"]] = {"record": record, "seq": 1 + max(
                [entry["seq"] for entry in state["records"].values()], default=0)}
        save()
        if FAULT != "wakes no one":
            changed.notify_all()
        self.answer(200, json.dumps({"rejections": rejections}).encode())

    def pull(self, feed, query):
        feed_id, _, after = query.get("after", ":0").partition(":")

        def tag():
            return f'"{state["feeds"][feed]}:{max([entry["seq"] for entry in carried(feed)], default=0)}"'

        def unchanged():
            return self.headers["If-None-Match"] == tag() and FAULT != "repeats itself"

        if unchanged():
            if "wait" in query and FAULT != "never waits":
                changed.wait_for(lambda: stopping and FAULT != "keeps waiting" or not unchanged(), int(query["wait"]))
            if unchanged():
                return self.answer(304, ETag=tag())
        if feed_id and feed_id != state["feeds"][feed]:
            return self.answer(410)
        changes = [entry["record"] for entry in carried(feed) if entry["seq"] > int(after)]
        body = {"changes": changes, "cursor": tag().strip('"'), "more": False}
        return self.answer(200, json.dumps(body).encode(), ETag=tag())


def main():
    if sys.argv[1:] == ["rotate-feed"]:
        if FAULT == "can't rotate":
            sys.exit("there is no database")
        if FAULT != "keeps its feeds":
            state["feeds"] = {feed: str(uuid.uuid4()).upper() for feed in state["feeds"]}
        if FAULT == "loses records":
            state["records"] = {}
        save()
        print("The feeds have new IDs.")
        return
    if FAULT == "doesn't start":
        sys.exit("CHORES_OWNER is required.")
    if FAULT == "crashes":
        # Not a SIGSEGV, for which macOS would write a crash report at each run of the tests.
        os.kill(os.getpid(), signal.SIGKILL)
    if FAULT == "never answers":
        print("Starting.", flush=True)
        signal.pause()
    server = LocalServer(("127.0.0.1", int(os.environ["PORT"])), Handler)
    # So that closing the server waits for the requests it is answering.
    server.daemon_threads = False

    def stop():
        global stopping
        with changed:
            stopping = True
            changed.notify_all()
        server.shutdown()

    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=stop).start())
    server.serve_forever()
    server.server_close()
    sys.exit(3 if FAULT == "stops badly" else 0)


if __name__ == "__main__":
    main()
