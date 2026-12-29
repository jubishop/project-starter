"""Fake sentry, gh, claude, and atos commands and a fake Sentry API for the ios-app bundle's Sentry tests.

The commands keep their state in JSON files that the tests write and read, and append each call to a .calls file.
Nothing here reaches the network.
"""

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import sys
import threading
from urllib.parse import parse_qsl, urlsplit

sys.path.append(str(Path(__file__).resolve().parents[3] / "tests"))
from _local_server import LocalServer  # noqa: E402

SENTRY = r'''
import base64, json, os, sys
from decimal import Decimal
state_path = os.environ["FAKE_SENTRY"]
state = json.load(open(state_path))
args = sys.argv[1:]
with open(state_path + ".calls", "a") as calls:
    calls.write(json.dumps(args) + "\n")


def save():
    with open(state_path, "w") as stream:
        json.dump(state, stream)


def option(name, default=None):
    return args[args.index(name) + 1] if name in args else default


def issue(reference):
    found = state.get("issues", {})
    key = reference.rpartition("/")[2]
    for item in found.values():
        if key in (item["id"], item.get("shortId")):
            return item
    print(f"Error: Issue {key} not found." if key.isdigit() else
          f"Error: Short ID '{key}' not found in organization '{state['org']}'", file=sys.stderr)
    sys.exit(23 if key.isdigit() else 30)


def reprinted(endpoint, data):
    """Return a download as the CLI prints it: JSON indented, with each integer rounded to a double, and anything else
    as it is. An event's attachment list gives the type that Sentry serves each one as."""
    listing, _, rest = endpoint.partition("/attachments/")
    row = next((row for row in state.get("api", {}).get(listing + "/attachments/", [])
                if row["id"] == rest.partition("/")[0]), {})
    if row.get("mimetype") != "application/json":
        return data
    document = json.loads(data, parse_int=lambda digits: int(Decimal(repr(float(digits)))))
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode()


# fail gives the status and standard error that a command fails with, by its first two words.
if " ".join(args[:2]) in state.get("fail", {}):
    status, message = state["fail"][" ".join(args[:2])]
    sys.stderr.write(message)
    sys.exit(status)
if args[:2] == ["auth", "status"]:
    if state.get("auth", True):
        sys.exit(0)
    print("Error: Not authenticated. Run 'sentry auth login' first.", file=sys.stderr)
    sys.exit(10)
if args[0] == "api":
    endpoint = args[1]
    # api_fail lists parts of endpoints whose requests fail, as the CLI does, naming the request.
    if any(part in endpoint for part in state.get("api_fail", [])):
        sys.exit("synthetic failure for " + endpoint)
    if "--json" not in args:
        sys.stdout.buffer.write(reprinted(endpoint, base64.b64decode(state["raw"][endpoint])))
        sys.exit(0)
    if endpoint not in state.get("api", {}):
        print(json.dumps({"status": 404, "statusText": "Not Found", "body": {"detail": "secret detail"}}))
        sys.exit(0)
    print(json.dumps({"status": state.get("api_status", {}).get(endpoint, 200), "statusText": "OK",
                      "body": state["api"][endpoint]}))
    sys.exit(0)
if args[:2] == ["issue", "view"]:
    print(json.dumps(dict(issue(args[2]), org=state["org"])))
    sys.exit(0)
if args[:2] == ["issue", "events"]:
    print(json.dumps({"data": state.get("events", {}).get(issue(args[2])["id"], []), "hasMore": False}))
    sys.exit(0)
if args[:2] == ["issue", "list"]:
    kind = "feedback" if option("--query").startswith("issue.category:feedback") else "issue"
    projects = args[2].partition("/")[2].split(",")
    # An org/ target, with no project after the slash, lists every project's issues.
    rows = [row for row in state.get("lists", {}).get(kind, [])
            if row["project"]["slug"] in projects or projects == [""]]
    print(json.dumps({"data": rows, "hasMore": state.get("hasMore", False), "hasPrev": False}))
    sys.exit(0)
if args[0] == "issue" and args[1] in ("resolve", "unresolve", "archive"):
    item = issue(args[2])
    spec = option("--in", "")
    if state.get("stuck"):
        sys.exit(0)
    # As in Sentry, only reopening or archiving drops a link to a fixing commit, and an issue that is already resolved
    # stays as it is.
    link = item.pop("linkedCommit", None) if args[1] != "resolve" else item.get("linkedCommit")
    if args[1] == "unresolve":
        item.update(status="unresolved", substatus="ongoing", statusDetails={})
    elif args[1] == "archive":
        item.update(status="ignored", substatus="archived_until_escalating", statusDetails={})
    elif item["status"] == "resolved":
        pass
    elif spec.startswith("@commit:"):
        if state.get("reject_commit"):
            sys.exit("Sentry has no commit in repository")
        commit = spec.rpartition("@")[2]
        details = {"inRelease": state["commit_release"]} if state.get("commit_release") else {
            "inCommit": {"id": commit}}
        item.update(status="resolved", substatus=None, statusDetails=details)
    else:
        details = {"inNextRelease": True} if spec == "@next" else {"inRelease": spec} if spec else {
            "inCommit": {"id": link}} if link else {}
        item.update(status="resolved", substatus=None, statusDetails=details)
    save()
    sys.exit(0)
if args[0] == "explore":
    query, period = option("--query"), option("--period")
    fields = [args[index + 1] for index, value in enumerate(args) if value == "--field"]
    if any(entry == [query, fields[0]] for entry in state.get("explore_fail", [])):
        sys.exit("explore failed")
    for entry in state.get("explore", []):
        if (entry["query"] == query and entry.get("period", period) == period
                and entry.get("field", fields[0]) == fields[0]):
            print(json.dumps({"data": entry["rows"]}))
            sys.exit(0)
    print(json.dumps({"data": []}))
    sys.exit(0)
sys.exit("unexpected sentry call: " + " ".join(args))
'''

GH = r'''
import json, os, sys
state_path = os.environ["FAKE_GH"]
state = json.load(open(state_path))
args = sys.argv[1:]
body = sys.stdin.read() if "--body-file" in args else None
with open(state_path + ".calls", "a") as calls:
    calls.write(json.dumps({"args": args, "body": body}) + "\n")


def option(name):
    return args[args.index(name) + 1]


def save():
    with open(state_path, "w") as stream:
        json.dump(state, stream)


def find(number):
    return next(issue for issue in state["issues"] if issue["number"] == int(number))


if args[:2] == ["api", "graphql"]:
    fields = dict(value.split("=", 1) for value in args[3:] if "=" in value)
    page = {"hasNextPage": False, "endCursor": None}
    if "comments(" in fields["query"]:
        nodes = state.get("comments", {}).get(fields["number"], [])
        data = {"repository": {"issue": {"comments": {"nodes": nodes, "pageInfo": page}}}}
    else:
        data = {"repository": {"issues": {"nodes": state["issues"], "pageInfo": page}}}
    print(json.dumps([{"data": data}]))
elif args[:2] == ["issue", "create"]:
    number = max([issue["number"] for issue in state["issues"]] + [0]) + 1
    labels = [args[index + 1] for index, value in enumerate(args) if value == "--label"]
    missing = sorted(set(labels) - set(state.get("labels", labels)))
    if missing:
        sys.exit("could not add label: '" + missing[0] + "' not found")
    state["issues"].append({"number": number, "title": option("--title"), "state": "OPEN", "stateReason": None,
                            "body": body, "author": {"__typename": "Bot", "login": "github-actions"},
                            "labels": {"nodes": [{"name": name} for name in labels]}})
    save()
    print("https://github.com/" + option("--repo") + "/issues/" + str(number))
elif args[:2] == ["issue", "edit"]:
    find(args[2])["labels"]["nodes"].append({"name": option("--add-label")})
    save()
elif args[:2] == ["issue", "comment"]:
    state.setdefault("comments", {}).setdefault(args[2], []).append(
        {"body": body, "author": {"__typename": "Bot", "login": "github-actions"}})
    save()
else:
    sys.exit("unexpected gh call: " + " ".join(args))
'''

CLAUDE = r'''
import json, os, sys
with open(os.environ["FAKE_CLAUDE"], "w") as stream:
    json.dump({"args": sys.argv[1:], "cwd": os.getcwd()}, stream)
'''

# Answers each offset on standard input with its function in the state's functions, or repeats it, as atos does with
# one outside the binary, once -o names a file holding the state's binary.
ATOS = r'''
import json, os, sys
state_path = os.environ["FAKE_ATOS"]
state = json.load(open(state_path))
offsets = sys.stdin.read().split()
with open(state_path + ".calls", "a") as calls:
    calls.write(json.dumps({"args": sys.argv[1:], "offsets": offsets}) + "\n")
with open(sys.argv[sys.argv.index("-o") + 1], "rb") as stream:
    if stream.read() != bytes.fromhex(state["binary"]):
        sys.exit("atos: not the downloaded debug file")
for offset in offsets:
    print(state["functions"].get(offset, offset))
'''


class SentryApi:
    """A fake Sentry REST API: respond(method, path, params, body) gives each answer, calls records requests, and each
    answer is cut short while cut_short is true."""

    def __init__(self, respond):
        self.calls, self.cut_short = [], False

        class Handler(BaseHTTPRequestHandler):
            def handle_request(handler, method):
                parts = urlsplit(handler.path)
                length = int(handler.headers.get("Content-Length") or 0)
                body = json.loads(handler.rfile.read(length)) if length else None
                params = dict(parse_qsl(parts.query))
                self.calls.append({"method": method, "path": parts.path, "params": params, "body": body,
                                   "authorization": handler.headers.get("Authorization")})
                status, payload, following = respond(method, parts.path, params, body)
                data = json.dumps(payload).encode()
                handler.send_response(status)
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(data) + (5 if self.cut_short else 0)))
                if following:
                    handler.send_header("Link", f'<{self.url}{following}>; rel="next"; results="true"; cursor="1"')
                handler.end_headers()
                handler.wfile.write(data)

            def do_GET(handler):
                handler.handle_request("GET")

            def do_PUT(handler):
                handler.handle_request("PUT")

            def log_message(handler, *args):
                pass

        self.server = LocalServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
