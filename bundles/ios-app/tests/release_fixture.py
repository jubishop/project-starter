"""A fixture adopter for the ios-app bundle's release commands, with fakes at every boundary.

setUpClass syncs the bundle into a template adopter with release tags, a committed release gate, and a bare origin
that stands in for GitHub, and each test copies it. Fake xcodebuild, dwarfdump, sentry, gh, and llm commands come
first on PATH and append each call, as JSON, to the file FAKE_EVENTS names; the gate does too. asc_fake serves App
Store Connect, real openssl signs and verifies its tokens, and real Git pushes to the bare origin.

The template's history, oldest first: the app at 0.9.1, tagged v0.9.1b8, the build its TestFlight group's testers
have; a version change to 1.0, tagged v1.0b9, the live App Store build; an app change; and a documentation change.
"""

from contextlib import suppress
import json
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asc_fake  # noqa: E402
import ios_fixture  # noqa: E402

ROOT, HANG_GUARD = ios_fixture.ROOT, ios_fixture.HANG_GUARD
BUNDLE_ID = "com.example.App"
VERSION_FILE = "ios/Config/Version.xcconfig"
SETTINGS = {**ios_fixture.SETTINGS, "sentryOrg": "example-org", "sentryProjects": ["app-ios", "app-server"],
            "sentryLabels": {}, "sentryIntakePriority": "p2", "bundleId": BUNDLE_ID, "versionFile": VERSION_FILE,
            "releaseGate": ["bin/release-gate", "--fast"], "appBinary": "App", "tagPrefix": "v",
            "testflightGroup": "Everyone", "appStore": True, "buildSecrets": "",
            "versionTrailers": {"App-Deploy": "skip", "App-Deploy-Reason": "Only the app's version changed."}}
KEY_ID, ISSUER_ID = "KEY123", "issuer-1"
SEARCH = "✨ feat(ios): Add search\n\nPeople can search their saved items."
GATE = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
text = open("ios/Config/Version.xcconfig").read()
with open(os.environ["FAKE_EVENTS"], "a") as stream:
    stream.write(json.dumps({"tool": "gate", "args": sys.argv[1:], "head": head,
                             "version": re.search(r"MARKETING_VERSION = (\S+)", text)[1]}) + "\n")
if os.environ.get("FAKE_CHECK_REPORT"):
    # What bin/check-ios leaves of a run that failed.
    os.makedirs(".build/xcode/check/20270101-000000-now", exist_ok=True)
    with open(".build/xcode/check/20270101-000000-now/run.json", "w") as stream:
        stream.write(os.environ["FAKE_CHECK_REPORT"])
sys.exit(int(os.environ.get("FAKE_GATE_STATUS", "0")))
'''
FAKES = r'''
import json, os, plistlib, re, signal, subprocess, sys, tempfile, time, urllib.parse, urllib.request, uuid
from pathlib import Path
tool, args = Path(sys.argv[0]).name, sys.argv[1:]
event = {"tool": tool, "args": args}


def setting(name, default=""):
    return os.environ.get("FAKE_" + name, default)


def option(name):
    return args[args.index(name) + 1]


def debug_id(path):
    # Another build of the same app has another one, as FAKE_BUILD stands for.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, Path(path).name + setting("BUILD", ""))).upper()


def state(name):
    path = Path(setting(name))
    return json.loads(path.read_text()) if path.exists() else {}


def save(name, value):
    Path(setting(name)).write_text(json.dumps(value))


def finish(status=0):
    with open(setting("EVENTS"), "a") as stream:
        stream.write(json.dumps(event) + "\n")
    sys.exit(status)


if tool == "xcodebuild" and "archive" in args:
    archive = Path(option("-archivePath"))
    build = next(arg.split("=", 1)[1] for arg in args if arg.startswith("CURRENT_PROJECT_VERSION="))
    values = []
    derived = Path(option("-derivedDataPath"))
    derived.mkdir()
    if "-xcconfig" in args:
        event["xcconfig"] = Path(option("-xcconfig")).read_text()
        # Like the real xcodebuild, it reads a comment from // on, drops a final semicolon, logs the settings, and
        # escapes the values it puts in a command, a script it runs prints them plain, and its derived data records
        # them.
        print(f"Build settings from configuration file '{option('-xcconfig')}':")
        for line in event["xcconfig"].splitlines():
            line = re.sub(r";$", "", line.partition("//")[0])
            print("    " + line)
            values.append(line.partition(" = ")[2].replace("$()", ""))
        print("    swiftc", *("-D" + re.sub(r"([^A-Za-z0-9_@%+:,./-])", r"\\\1", value) for value in values))
        print("The script read", *values)
        (derived / "manifest.json").write_text(json.dumps(values))
    if setting("ARCHIVE_HANGS"):
        # Like the real one, it stops at a SIGINT even when it inherited an ignored one, as a shell's background job does.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        Path(setting("ARCHIVE_HANGS")).touch()
        try:
            if setting("ARCHIVE_CLOSES_OUTPUT"):
                sys.stdout.flush()
                os.close(1)
                os.close(2)
            time.sleep(HANG_GUARD)
        except KeyboardInterrupt:
            # Its compilers can still write derived data until it exits.
            time.sleep(1)
            (derived / "late.json").write_text(json.dumps(values))
            event["interrupted"] = True
            finish(130)
    version = re.search(r"MARKETING_VERSION = (\S+)", Path(setting("VERSION_FILE")).read_text())[1]
    if setting("TOUCH"):
        Path(setting("TOUCH")).write_text("changed during the archive\n")
    if setting("MEANWHILE"):
        # What another session does in the checkout that the release started from.
        subprocess.run(["sh", "-ec", setting("MEANWHILE")], check=True, capture_output=True)
    app = archive / "Products/Applications/App.app"
    (app / "PlugIns/Widget.appex").mkdir(parents=True)
    (app / "App").write_text("binary")
    (app / "PlugIns/Widget.appex/Widget").write_text("binary")
    (archive / "Info.plist").write_bytes(plistlib.dumps({"ApplicationProperties": {
        "CFBundleIdentifier": "com.example.App", "CFBundleShortVersionString": version, "CFBundleVersion": build,
        "Team": "TEAM1234"}}))
    print("** ARCHIVE SUCCEEDED **" if not setting("ARCHIVE_STATUS") else
          " ".join(["error: Signing failed", *values]) + "\n** ARCHIVE FAILED **")
    finish(int(setting("ARCHIVE_STATUS", "0")))
if tool == "xcodebuild" and "-exportArchive" in args:
    event["options"] = plistlib.loads(Path(option("-exportOptionsPlist")).read_bytes())
    event["path"] = os.environ["PATH"].split(os.pathsep)[0]
    temporary, log_folder = Path(setting("TEMPORARY")), "-IDEDistributionLogDirectory="
    logs = Path(next((arg.removeprefix(log_folder) for arg in args if arg.startswith(log_folder)), temporary))
    logs /= f"App_{time.time_ns()}.xcdistributionlogs"
    logs.mkdir()
    print(f'Created bundle at path "{logs}".')
    failed = int(setting("EXPORT_STATUS", "0"))
    if setting("OTHER_EXPORT"):
        # Like the real one, it leaves the two folders it worked in, of which its logs name only the one it built the
        # app in, once it has. Another release's export leaves its own, begun this many seconds after this one.
        def leave(seconds):
            folders = [Path(tempfile.mkdtemp(prefix="XcodeDistPipeline.~~~", dir=temporary)) for _ in range(2)]
            (folders[1] / "App.ipa").write_text("app")
            for folder in folders:
                # On a Mac, a modification time before a folder's creation moves its creation there too.
                os.utime(folder, (began + seconds,) * 2)
            return [folder.name for folder in folders]

        began = time.time() - 3600
        event["ours"], event["others"] = leave(0.1), leave(float(setting("OTHER_EXPORT")))
        built = "" if failed else f"Built {temporary}/{event['ours'][1]}/App.ipa"
        (logs / "IDEDistributionPipeline.log").write_text(built)
        os.utime(logs, (began,) * 2)
    if failed:
        print("error: exportArchive No signing certificate found\n** EXPORT FAILED **")
        finish(failed)
    details = plistlib.loads((Path(option("-archivePath")) / "Info.plist").read_bytes())["ApplicationProperties"]
    body = json.dumps({"version": details["CFBundleShortVersionString"], "build": details["CFBundleVersion"],
                       "polls": int(setting("UPLOAD_POLLS", "1"))})
    urllib.request.urlopen(urllib.request.Request(setting("ASC_URL") + "/fake/upload", data=body.encode(),
                                                  method="POST", headers={"Content-Type": "application/json"}))
    print("** EXPORT SUCCEEDED **")
    finish()
if tool == "getconf":
    print(setting("TEMPORARY") if args == ["DARWIN_USER_TEMP_DIR"] else "")
    sys.exit()
if tool == "dwarfdump":
    for path in args[1:]:
        print(f"UUID: {debug_id(path)} (arm64) {path}")
    finish()
if tool == "sentry":
    found = state("SENTRY_STATE")
    if args[:2] == ["auth", "status"]:
        if "auth_failure" in found:
            status, message = found["auth_failure"]
            print(message, file=sys.stderr)
            finish(status)
        finish()
    if args[:2] == ["debug-files", "upload"]:
        event["env"] = {name: os.environ.get(name) for name in ("SENTRY_ORG", "SENTRY_PROJECT", "SENTRY_NO_CACHE")}
        if not found.get("skip"):
            binaries = Path(args[2]).glob("Products/Applications/*.app/**/*")
            found.setdefault("uploaded", []).extend(debug_id(path).lower() for path in binaries
                                                    if path.is_file() and not path.suffix)
            save("SENTRY_STATE", found)
        finish()
    if args[0] == "api" and "/releases/" in args[1]:
        # Like the real CLI, a request that Sentry answers with an error prints the response and exits nonzero.
        version = urllib.parse.unquote(args[1].rstrip("/").rpartition("/")[2])
        event["release"] = version
        if found.get("release_api_fail"):
            found["release_api_fail"] -= 1
            save("SENTRY_STATE", found)
            print(json.dumps({"status": 502, "statusText": "Bad Gateway", "body": {"detail": "Bad Gateway"}}))
            finish(60)
        if version not in found.get("releases", {}):
            print(json.dumps({"status": 404, "statusText": "Not Found",
                              "body": {"detail": "The requested resource does not exist"}}))
            finish(60)
        body = {"version": version, "commitCount": len(found["releases"][version])}
        print(json.dumps({"status": 200, "statusText": "OK", "body": body}))
        finish()
    if args[0] == "api":
        wanted = args[1].rpartition("=")[2]
        body = [{"debugId": wanted, "data": {"type": "dbg", "features": ["debug", "symtab"]}}] \
            if wanted in found.get("uploaded", []) else []
        print(json.dumps({"status": 200, "statusText": "OK", "body": body}))
        finish()
    if args[0] == "release":
        event["head"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        version = args[2].partition("/")[2]
        releases = found.setdefault("releases", {})
        if args[1] == "set-commits":
            if found.get("fail_commits"):
                found["fail_commits"] -= 1
                save("SENTRY_STATE", found)
                print("error: Could not reach Sentry", file=sys.stderr)
                finish(1)
            # set-commits replaces the release's commits with the range --from reads, or else recent history.
            revisions = [f"{option('--from')}..HEAD"] if "--from" in args else ["--max-count=20", "HEAD"]
            releases[version] = subprocess.run(["git", "rev-list", *revisions], capture_output=True, text=True,
                                               check=True).stdout.split()
        else:
            releases.setdefault(version, [])
        save("SENTRY_STATE", found)
        finish()
if tool == "gh":
    found = state("GH_STATE")
    if args[:2] == ["auth", "status"]:
        finish(int("signed_out" in found))
    if args[:2] == ["issue", "list"]:
        if found.get("issues_fail"):
            print("HTTP 502: Bad Gateway", file=sys.stderr)
            finish(1)
        if found.get("issues_hang"):
            Path(found["issues_hang"]).touch()
            time.sleep(HANG_GUARD)
        print(json.dumps(found.get("issues", [])))
        finish()
    if args[:2] == ["label", "list"]:
        print(json.dumps([{"name": name} for name in found.get("labels", [])]))
        finish()
    if args[:2] in (["issue", "create"], ["issue", "comment"]):
        event["body"] = sys.stdin.read()
        if args[1] == "create":
            url = "https://github.com/example/app/issues/7"
            found.setdefault("issues", []).append({"url": url, "body": event["body"]})
            save("GH_STATE", found)
            print(url)
        finish()
    if args[:2] == ["release", "view"]:
        finish(0 if args[2] in found.get("releases", {}) else 1)
    if args[:2] == ["api", "graphql"]:
        # bin/deployment-decision's read of the repository's production deployments.
        if found.get("api_fails"):
            print("HTTP 502: Bad Gateway", file=sys.stderr)
            finish(1)
        nodes = [{"commitOid": found["deployed"], "latestStatus": {"state": "SUCCESS"}}] if "deployed" in found else []
        print(json.dumps({"data": {"repository": {"deployments": {"nodes": nodes}}}}))
        finish()
    if args[:2] == ["release", "create"]:
        if found.get("fail_create"):
            found["fail_create"] -= 1
            save("GH_STATE", found)
            print("HTTP 502: Bad Gateway", file=sys.stderr)
            finish(1)
        found.setdefault("releases", {})[args[2]] = option("--notes")
        save("GH_STATE", found)
        finish()
if tool == "llm":
    event["prompt"], event["input"] = option("-s"), sys.stdin.read()
    print(setting("LLM_OUTPUT", "Try the new 🎉 search screen."))
    finish()
event["unexpected"] = True
finish(97)
'''
TOOLS = ("xcodebuild", "getconf", "dwarfdump", "sentry", "gh", "llm")


class Fixture(unittest.TestCase):
    """A copy of the template adopter at self.repo with its bare origin, a fake App Store Connect in self.asc, and
    fakes in self.env."""

    # The bundles the adopter enables beside ios-app, with their settings.
    bundles = {}

    @classmethod
    def setUpClass(cls):
        cls.template = tempfile.TemporaryDirectory(prefix="ios-app release ")
        base = Path(cls.template.name).resolve()
        cls.template_base = base
        repo, tools, home = base / "app", base / "tools", base / "home"
        for folder in (repo, tools, home):
            folder.mkdir()
        for name in TOOLS:
            ios_fixture.write_tool(tools, name, FAKES)
        (tools / "python3").symlink_to(sys.executable)
        gitconfig = base / "gitconfig"
        # Git's automatic maintenance would repack the template in the background while a test copies it.
        gitconfig.write_text("[user]\n\tname = Fixture\n\temail = fixture@example.invalid\n"
                             "[init]\n\tdefaultBranch = main\n[advice]\n\tdetachedHead = false\n"
                             "[maintenance]\n\tauto = false\n")
        cls.base_env = {key: value for key, value in os.environ.items()
                        if not key.startswith(("GIT_", "FAKE_", "IOS_APP_", "ASC_", "SENTRY_")) and key != "SDKROOT"}
        cls.base_env.update(PATH=os.pathsep.join([str(tools), "/usr/bin", "/bin"]), HOME=str(home),
                            GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(gitconfig), PYTHONDONTWRITEBYTECODE="1",
                            ASC_KEY_ID=KEY_ID, ASC_ISSUER_ID=ISSUER_ID, ASC_KEY_PATH=str(base / "AuthKey.p8"),
                            IOS_APP_RELEASE_POLL_SECONDS="0.01", FAKE_VERSION_FILE=VERSION_FILE)
        for command in (["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "ec.pem"],
                        ["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", "ec.pem", "-out", "AuthKey.p8"],
                        ["openssl", "ec", "-in", "ec.pem", "-pubout", "-out", "public.pem"]):
            subprocess.run(command, cwd=base, check=True, capture_output=True)

        def git(*args):
            return subprocess.run(["git", *args], cwd=repo, env=cls.base_env, check=True, capture_output=True,
                                  text=True).stdout.strip()

        git("init", "--quiet")
        enabled = [word for name in ("ios-app", *cls.bundles) for word in ("--bundle", name)]
        subprocess.run([str(ROOT / "bin/sync"), "--init", "--ref", "WORKTREE", *enabled, str(repo)],
                       env=cls.base_env, check=True, capture_output=True, timeout=HANG_GUARD)
        manifest = json.loads((repo / ".project-starter.json").read_text())
        manifest["bundles"].update({"ios-app": dict(SETTINGS), **cls.bundles})
        (repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for relative, text in {**ios_fixture.APP_FILES, VERSION_FILE: "MARKETING_VERSION = 0.9.1\n",
                               "bin/release-gate": GATE}.items():
            (repo / relative).parent.mkdir(parents=True, exist_ok=True)
            (repo / relative).write_text(text)
        (repo / "bin/release-gate").chmod(0o755)
        git("add", "--all")
        git("commit", "--quiet", "--message", "Start the app")
        git("tag", "--annotate", "--message", "The first build for testers.", "v0.9.1b8")
        (repo / VERSION_FILE).write_text("MARKETING_VERSION = 1.0\n")
        git("commit", "--quiet", "--all", "--message", "🔧 chore(ios): Set the app version to 1.0")
        git("tag", "--annotate", "--message", "• The first App Store release.", "v1.0b9")
        (repo / "ios/App/App.swift").write_text("struct App { let search = true }\n")
        git("commit", "--quiet", "--all", "--message", SEARCH)
        (repo / "ios/README.md").write_text("# App\n\nSearch is new.\n")
        git("commit", "--quiet", "--all", "--message", "📝 docs(ios): Describe search")
        subprocess.run(["git", "init", "--quiet", "--bare", str(base / "origin.git")], env=cls.base_env, check=True)
        git("remote", "add", "origin", str(base / "origin.git"))
        git("push", "--quiet", "origin", "main", "--tags")
        git("fetch", "--quiet", "origin")

    @classmethod
    def tearDownClass(cls):
        cls.template.cleanup()

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="run ", dir=self.template_base)
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.repo, self.origin = self.base / "app", self.base / "origin.git"
        shutil.copytree(self.template_base / "app", self.repo, symlinks=True)
        shutil.copytree(self.template_base / "origin.git", self.origin, symlinks=True)
        self.asc = asc_fake.AppStoreConnect(str(self.template_base / "public.pem"), KEY_ID, ISSUER_ID, BUNDLE_ID)
        self.addCleanup(self.asc.close)
        self.events_file = self.base / "events.jsonl"
        # What getconf says is the user's temporary folder.
        self.temporary = self.base / "temporary"
        self.temporary.mkdir()
        self.env = dict(self.base_env, FAKE_EVENTS=str(self.events_file), FAKE_ASC_URL=self.asc.url,
                        ASC_API_URL=self.asc.url, FAKE_SENTRY_STATE=str(self.base / "sentry.json"),
                        FAKE_GH_STATE=str(self.base / "gh.json"), FAKE_TEMPORARY=str(self.temporary))
        self.git("remote", "set-url", "origin", str(self.origin))
        self.group = self.asc.add_group("Everyone")
        self.asc.add_build("0.9.1", 8, external="IN_BETA_TESTING", internal="IN_BETA_TESTING", groups=[self.group])
        self.asc.add_version("1.0", "READY_FOR_DISTRIBUTION", self.asc.add_build("1.0", 9), "• The first release.")

    def run_command(self, *args, code=0, env=None):
        result = subprocess.run([str(self.repo / args[0]), *args[1:]], cwd=self.repo, env={**self.env, **(env or {})},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=HANG_GUARD)
        if code is not None:
            self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        return result

    def run_in_terminal(self, answer, *args):
        """Run a command in a terminal where someone types this answer, and return its exit status and output."""
        ours, terminal = pty.openpty()
        self.addCleanup(os.close, ours)
        os.write(ours, answer.encode())
        process = subprocess.Popen([str(self.repo / args[0]), *args[1:]], cwd=self.repo, env=self.env,
                                   stdin=terminal, stdout=terminal, stderr=terminal)
        os.close(terminal)
        guard, output = threading.Timer(HANG_GUARD, process.kill), b""
        guard.start()
        # Linux ends the output of a terminal that the command has closed with an error.
        with suppress(OSError):
            while part := os.read(ours, 4096):
                output += part
        status = process.wait()
        guard.cancel()
        return status, output.decode()

    def git(self, *args, git_dir=None):
        command = ["git", *(["--git-dir", str(git_dir)] if git_dir else []), *args]
        return subprocess.run(command, cwd=self.repo, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def origin_git(self, *args):
        return self.git(*args, git_dir=self.origin)

    def commit(self, message, files):
        for relative, text in files.items():
            (self.repo / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / relative).write_text(text)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", message)
        self.git("push", "--quiet", "origin", "main")
        return self.git("rev-parse", "HEAD")

    def events(self, tool=None):
        if not self.events_file.exists():
            return []
        found = [json.loads(line) for line in self.events_file.read_text().splitlines()]
        return [event for event in found if tool is None or event["tool"] == tool]

    def calls(self, tool, *prefix):
        return [event for event in self.events(tool) if event["args"][:len(prefix)] == list(prefix)]

    def filed(self):
        """The arguments and body of each issue and comment that a release wrote."""
        return [(event["args"], event["body"]) for event in self.events("gh") if "body" in event]

    def archives(self):
        return [event for event in self.events("xcodebuild") if "archive" in event["args"]]

    def uploads(self):
        return [event for event in self.events("xcodebuild") if "-exportArchive" in event["args"]]

    def gh_state(self):
        path = self.base / "gh.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def sentry_releases(self):
        """Each Sentry release the fake holds, mapped to the commits it lists."""
        path = self.base / "sentry.json"
        return json.loads(path.read_text()).get("releases", {}) if path.exists() else {}

    def write_state(self, name, value):
        (self.base / name).write_text(json.dumps(value))

    def version(self, revision="HEAD"):
        return self.git("show", f"{revision}:{VERSION_FILE}").split("=")[1].strip()

    def writes(self):
        """The requests that changed App Store Connect."""
        return [f"{call['method']} {call['path']}" for call in self.asc.calls if call["method"] != "GET"]
