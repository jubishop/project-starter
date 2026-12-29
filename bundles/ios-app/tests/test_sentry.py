"""Run the ios-app bundle's Sentry intake, triage commands, and helpers in a fixture adopter.

bin/sync installs the bundle from this checkout into a disposable repository whose settings list two Sentry
projects, and each test runs the adopter's copies against fake sentry, gh, and claude commands and a fake Sentry API.
"""

import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlencode

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fakes  # noqa: E402
from ios_fixture import HANG_GUARD  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
ORG, REPO = "example-org", "owner/app"
SETTINGS = {"sentryOrg": ORG, "sentryProjects": ["app-ios", "app-server"],
            "sentryLabels": {"app-ios": ["area: ios", "investigation"], "app-server": ["area: server"]},
            "sentryIntakePriority": "p2", "appBinary": "App"}
SHA = "0123456789abcdef0123456789abcdef01234567"
GIT = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "Test",
       "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_NAME": "Test",
       "GIT_COMMITTER_EMAIL": "test@example.invalid"}
BOT = {"__typename": "Bot", "login": "github-actions"}
# Longer ago than Sentry keeps events, but not their issue or feedback item.
EXPIRED = "2026-01-05T00:00:00Z"
FINDINGS = "<!-- analyze-sentry-issue-findings:start -->\n## Findings\n<!-- analyze-sentry-issue-findings:end -->"


def issue(number, body, state="OPEN", author=BOT, labels=(), title="Tracking"):
    return {"number": number, "title": title, "state": state, "stateReason": "COMPLETED" if state == "CLOSED" else None,
            "body": body, "author": author, "labels": {"nodes": [{"name": name} for name in labels]}}


# The repository's issues: #1 an intake issue missing its label and instructions, #2 the owner's analyzed issue that
# only links its error, #3 a closed issue whose error recurred, #4 a stranger's copy of a marker, #5 closed feedback,
# and #6 an intake issue that already has its instructions.
GITHUB_ISSUES = [
    issue(1, "<!-- sentry-issue:1001 -->\nAn unresolved Sentry issue needs triage."),
    issue(2, f"See https://{ORG}.sentry.io/issues/1002/ for the crash.\n{FINDINGS}",
          author={"__typename": "User", "login": "Owner"}, labels=["sentry-issue"]),
    issue(3, "<!-- sentry-issue:1003 -->\n## Sentry closeout\n", state="CLOSED", labels=["sentry-issue"]),
    issue(4, "<!-- sentry-issue:1004 -->", author={"__typename": "User", "login": "stranger"}),
    issue(5, "<!-- sentry-feedback:app-ios:2001 -->", state="CLOSED", labels=["sentry-feedback"]),
    issue(6, "<!-- sentry-issue:1005 -->", labels=["sentry-issue"]),
]
COMMENTS = {"6": [{"body": "<!-- snissue:1005 -->\nanalyze first", "author": BOT}]}
LABELS = ["sentry-issue", "sentry-feedback", "area: ios", "area: server", "investigation", "p2"]


def frame(function, binary, in_app=False, line=None):
    """Return a stack frame as Sentry's API gives it, whose package is the binary's path on the device."""
    return {"function": function, "package": f"/private/var/{binary}.app/{binary}", "inApp": in_app,
            "filename": f"{binary}.swift" if line else None, "lineNo": line, "instructionAddr": "0x1"}


def event(event_id, entries=(), tags=None, **fields):
    """Return an event as Sentry's API gives it, with entries of (type, values)."""
    return {"id": event_id, "dateCreated": "2026-12-14T00:00:00Z",
            "entries": [{"type": kind, "data": {"values": values}} for kind, values in entries],
            "tags": [{"key": key, "value": value} for key, value in (tags or {}).items()], **fields}


def breadcrumb(second, category, message=None, level="info", **data):
    return {"timestamp": f"2026-12-14T00:{second // 60:02d}:{second % 60:02d}.500000Z", "type": "default",
            "category": category, "level": level, "message": message, "data": data or None}


def make_fake(directory, name, source):
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{source}")
    path.chmod(0o755)


class AdopterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="ios-app sentry ")
        cls.base = Path(cls.temporary.name).resolve()
        cls.adopter = cls.base / "adopter"
        cls.adopter.mkdir()
        env = dict(os.environ, **GIT)
        for command in (["git", "init", "-q", "-b", "main"], ["git", "commit", "-q", "--allow-empty", "-m", "Start"],
                        [str(ROOT / "bin/sync"), "--init", "--ref", "WORKTREE", "--bundle", "ios-app", "."]):
            subprocess.run(command, cwd=cls.adopter, env=env, check=True, capture_output=True, timeout=HANG_GUARD)
        manifest_path = cls.adopter / ".project-starter.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["bundles"]["ios-app"] = SETTINGS
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        # The adopter links the bundle's page, as its documents check requires.
        index = cls.adopter / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")
        subprocess.run(["git", "remote", "add", "origin", f"git@github.com:{REPO}.git"], cwd=cls.adopter, env=env,
                       check=True)
        for command in (["git", "add", "-A"], ["git", "commit", "-q", "-m", "Adopt with ios-app"]):
            subprocess.run(command, cwd=cls.adopter, env=env, check=True, timeout=HANG_GUARD)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="run ", dir=self.base)
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        fake = self.work / "bin"
        fake.mkdir()
        for name, source in (("sentry", fakes.SENTRY), ("gh", fakes.GH), ("claude", fakes.CLAUDE)):
            make_fake(fake, name, source)
        # Only these commands are on PATH, so no real fzf, sentry, or gh can answer.
        (fake / "python3").symlink_to(sys.executable)
        (fake / "git").symlink_to(shutil.which("git"))
        self.sentry_state, self.gh_state = self.work / "sentry.json", self.work / "gh.json"
        self.write_sentry({})
        self.write_gh()
        self.env = {"PATH": f"{fake}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(self.work),
                    "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "FAKE_SENTRY": str(self.sentry_state),
                    "FAKE_GH": str(self.gh_state), "FAKE_CLAUDE": str(self.work / "claude.json"), **GIT}

    def write_sentry(self, state):
        self.sentry_state.write_text(json.dumps({"org": ORG, **state}))

    def write_gh(self, issues=GITHUB_ISSUES, comments=COMMENTS):
        self.gh_state.write_text(json.dumps({"issues": issues, "comments": comments, "labels": LABELS}))

    def run_command(self, *args, cwd=None, input=None, env=None, code=0):
        """Run one of the adopter's commands, which must exit with the code given, or one of those given."""
        result = subprocess.run([str(self.adopter / args[0]), *args[1:]], cwd=cwd or self.adopter,
                                env={**self.env, **(env or {})}, input=input, capture_output=True, text=True,
                                timeout=HANG_GUARD)
        self.assertIn(result.returncode, code if isinstance(code, tuple) else (code,),
                      (args, result.stdout, result.stderr))
        return result

    def calls(self, path):
        calls = path.with_name(path.name + ".calls")
        return [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []

    def gh_writes(self):
        return [call for call in self.calls(self.gh_state) if call["args"][0] == "issue"]


class InstallTests(AdopterTests):
    def test_sync_installs_commands_skills_and_workflow_that_pass_the_adopters_checks(self):
        manifest = json.loads((self.adopter / ".project-starter.json").read_text())
        for relative in ("bin/sentry-intake", "bin/snissue", "bin/snfeedback", "bin/_sentry.py",
                         ".github/workflows/sentry-intake.yml", ".agents/skills/analyze-sentry-issue/SKILL.md",
                         ".agents/skills/analyze-sentry-feedback/SKILL.md",
                         ".agents/scripts/sentry-cli/close_sentry_issue.py"):
            self.assertIn(relative, manifest["managed"])
        # Only the AppTelemetry package builds into the app; the Sentry tooling runs beside it.
        self.assertEqual([path for path in manifest.get("production", [])
                          if not path.startswith("Packages/AppTelemetry/")], [])
        check = ("import sys; sys.path.insert(0, 'bin'); from pathlib import Path; "
                 "from _checks import validate, skill_errors; root = Path('.').resolve(); "
                 "print('\\n'.join(validate(root) + skill_errors(root)))")
        result = subprocess.run([sys.executable, "-c", check], cwd=self.adopter, capture_output=True, text=True,
                                env={**self.env, "PATH": os.environ["PATH"]}, timeout=HANG_GUARD)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, ""), result.stderr)
        helpers = sorted(path.relative_to(self.adopter).as_posix()
                         for path in (self.adopter / ".agents/scripts/sentry-cli").glob("*.py"))
        self.assertEqual(len(helpers), 9)
        for command in ("bin/sentry-intake", "bin/snissue", "bin/snfeedback", *helpers):
            self.assertIn("sage", self.run_command(command, "--help").stdout)

    def test_the_location_rule_reaches_events_and_spans(self):
        # Sentry takes the rules as JSON inside a JSON string, which a slip in an edit would break.
        body = json.loads((self.adopter / ".agents/scripts/sentry-cli/sender_location_rule.json").read_text())
        rules = json.loads(body["relayPiiConfig"])
        self.assertIn("$user.geo.**", rules["applications"])
        self.assertIn("$span.sentry_tags.'user.geo.city'", rules["applications"])
        for names in rules["applications"].values():
            self.assertEqual([rules["rules"][name] for name in names],
                             [{"type": "anything", "redaction": {"method": "remove"}}])

    def test_commands_name_missing_settings_and_bad_values(self):
        manifest_path = self.adopter / ".project-starter.json"
        original = manifest_path.read_text()
        self.addCleanup(manifest_path.write_text, original)
        manifest = json.loads(original)

        def record(settings):
            manifest["bundles"]["ios-app"] = settings
            manifest_path.write_text(json.dumps(manifest))

        def without(name):
            return {key: value for key, value in SETTINGS.items() if key != name}

        record({"sentryOrg": ORG})
        missing = self.run_command("bin/snissue", "--list", code=1).stderr
        self.assertIn("lacks the ios-app bundle's setting sentryProjects", missing)
        record(without("sentryOrg"))
        self.assertIn("lacks the ios-app bundle's setting sentryOrg",
                      self.run_command("bin/snissue", "--list", code=1).stderr)
        record(without("sentryIntakePriority"))
        self.assertIn("lacks the ios-app bundle's setting sentryIntakePriority",
                      self.run_command("bin/sentry-intake", env={"SENTRY_AUTH_TOKEN": "token"}, code=1).stderr)
        record(dict(SETTINGS, sentryLabels={"other": ["x"]}))
        wrong = self.run_command("bin/sentry-intake", env={"SENTRY_AUTH_TOKEN": "token"}, code=1).stderr
        self.assertIn("sentryLabels must map projects in sentryProjects", wrong)

        # A project without Sentry yet records only the empty project list, and the intake has nothing to track.
        record({"sentryProjects": []})
        self.assertEqual(self.run_command("bin/sentry-intake").stdout,
                         "bundles.ios-app in .project-starter.json lists no Sentry projects, so there is nothing to "
                         "track.\n")
        # Without projects, the triage commands list nothing rather than the whole organization's items.
        self.write_sentry({"lists": {"issue": [{"id": "1001", "project": {"slug": "elsewhere"}}],
                                     "feedback": [{"id": "2002", "project": {"slug": "elsewhere"}}]}})
        self.assertEqual(self.run_command("bin/snissue", "--list").stdout, "No unresolved Sentry error issues.\n")
        self.assertEqual(self.run_command("bin/snfeedback", "--list").stdout,
                         "No unresolved Sentry feedback items.\n")
        self.assertEqual(self.run_command("bin/snfeedback", input="").stdout, "No unresolved Sentry feedback items.\n")
        # What reads a Sentry item of the projects fails naming the setting.
        for command in (("bin/snissue", "1001"), (".agents/scripts/sentry-cli/find_tracking_issues.py", "--issue",
                                                  "1001")):
            failed = self.run_command(*command, env={"GH_REPO": REPO}, code=1).stderr
            self.assertEqual(failed, "Error: .project-starter.json's bundles.ios-app.sentryProjects must list a "
                                     "Sentry project for this command\n")
        self.assertFalse((self.work / "claude.json").exists())
        self.assertEqual((self.calls(self.sentry_state), self.calls(self.gh_state)), ([], []))


class IntakeTests(AdopterTests):
    """bin/sentry-intake against a fake Sentry API that holds two projects' feedback and errors."""

    def setUp(self):
        super().setUp()
        self.puts = {}
        self.failing = set()
        self.spam_detection = {"app-ios": False, "app-server": False}
        self.api = fakes.SentryApi(self.respond)
        self.addCleanup(self.api.close)
        self.env.update(SENTRY_API_URL=self.api.url + "/api/0", SENTRY_AUTH_TOKEN="token", GH_REPO=REPO)

    def respond(self, method, path, params, body):
        full, path = path, path.removeprefix(f"/api/0/organizations/{ORG}/")
        if path in self.failing:
            return 500, {"detail": "a person's text"}, None
        if method == "PUT":
            self.puts[path] = body
            return 200, {"status": body["status"]}, None
        project = path.removeprefix(f"/api/0/projects/{ORG}/").rstrip("/")
        if project in self.spam_detection:
            return 200, {"slug": project, "options": {
                "feedback:branding": True, "sentry:feedback_ai_spam_detection": self.spam_detection[project]}}, None
        if path == "projects/":
            return 200, [{"slug": "other", "id": "33"}, {"slug": "app-ios", "id": "11"},
                         {"slug": "app-server", "id": "22"}], None
        if path == "issues/":
            kind = "feedback" if params["query"].startswith("issue.category:feedback") else "issue"
            self.assertEqual(params["statsPeriod"], "90d")
            if kind == "issue":
                self.assertIn("!has:diagnostic-run", params["query"])
            rows = {("feedback", "11"): [{"id": "2002", "shortId": "APP-IOS-9", "firstSeen": "2026-12-16T03:30:00Z"},
                                         {"id": "2001", "shortId": "APP-IOS-8", "firstSeen": "2026-12-01T20:00:00Z"}],
                    ("issue", "11"): [{"id": i, "shortId": f"APP-IOS-{i[-1]}"} for i in ("1001", "1002", "1005",
                                                                                         "1006")],
                    ("issue", "22"): [{"id": i, "shortId": f"APP-SERVER-{i[-1]}"} for i in ("1003", "1004", "1007")],
                    }.get((kind, params["project"]), [])
            if (kind, params["project"]) == ("issue", "22"):  # Two pages.
                if params.get("cursor"):
                    return 200, rows[2:], None
                return 200, rows[:2], full + "?" + urlencode(dict(params, cursor="next"))
            return 200, rows, None
        if path == "issues/2002/events/latest/":
            return 200, {"tags": [{"key": "release", "value": "com.example.App@1.0+7"},
                                  {"key": "dist", "value": "7"}, {"key": "user", "value": "id:secret"}]}, None
        if path == "issues/1006/activities/":
            return 200, {"activity": [{"type": "note"},
                                      {"type": "set_regression", "dateCreated": "2026-12-10T00:00:00Z"},
                                      {"type": "set_resolved_in_release", "dateCreated": "2026-12-01T00:00:00Z",
                                       "data": {"version": "com.example.App@1.0+5"}}]}, None
        if path == "issues/1007/activities/":
            return 200, {"activity": [{"type": "set_regression", "dateCreated": "2026-12-10T00:00:00Z"},
                                      {"type": "set_resolved", "dateCreated": "2026-12-01T00:00:00Z"}]}, None
        if path.endswith("/activities/"):
            return 200, {"activity": []}, None
        if path in ("issues/1006/events/", "issues/1007/events/"):
            self.assertEqual(params["query"], "!has:diagnostic-run")
            self.assertTrue(params["start"].startswith("2026-12-01T00:00:00"))
            return 200, [] if "1006" in path else [{"id": "e1"}], None
        if path == "issues/1006/":
            return 200, {"status": "resolved" if path in self.puts else "unresolved"}, None
        return 404, {}, None

    def test_files_labels_comments_and_restores_probe_only_regressions(self):
        output = self.run_command("bin/sentry-intake").stdout
        self.assertTrue(all(call["authorization"] == "Bearer token" for call in self.api.calls))
        created = {call["args"][call["args"].index("--title") + 1]: call
                   for call in self.gh_writes() if call["args"][1] == "create"}
        self.assertEqual(sorted(created), ["Triage Sentry feedback APP-IOS-9", "Triage Sentry issue APP-SERVER-4",
                                           "Triage Sentry issue APP-SERVER-7",
                                           "Triage recurrence of Sentry issue APP-SERVER-3"])
        feedback = created["Triage Sentry feedback APP-IOS-9"]
        labels = [value for flag, value in zip(feedback["args"], feedback["args"][1:]) if flag == "--label"]
        self.assertEqual(labels, ["sentry-feedback", "area: ios", "investigation", "p2"])
        self.assertEqual(feedback["body"].splitlines()[:4], [
            "<!-- sentry-feedback:app-ios:2002 -->",
            f"- **Feedback:** [APP-IOS-9](https://{ORG}.sentry.io/feedback/?feedbackSlug=app-ios%3A2002&project=11)",
            "- **Date:** 2026-12-15 (Pacific)", "- **Build:** `com.example.App@1.0+7` (dist `7`)"])
        self.assertNotIn("secret", feedback["body"])
        recurrence = created["Triage recurrence of Sentry issue APP-SERVER-3"]
        self.assertIn("- **Earlier tracking issues:** #3", recurrence["body"])
        self.assertIn(f"[APP-SERVER-3](https://{ORG}.sentry.io/issues/1003/)", recurrence["body"])
        server_labels = [value for flag, value in zip(recurrence["args"], recurrence["args"][1:]) if flag == "--label"]
        self.assertEqual(server_labels, ["sentry-issue", "area: server", "p2"])
        # The stranger's #4 tracks nothing, so 1004 gets its own issue.
        self.assertIn("<!-- sentry-issue:1004 -->", created["Triage Sentry issue APP-SERVER-4"]["body"])

        self.assertEqual([call["args"][2:] for call in self.gh_writes() if call["args"][1] == "edit"],
                         [["1", "--repo", REPO, "--add-label", "sentry-issue"]])
        comments = {call["args"][2]: call["body"] for call in self.gh_writes() if call["args"][1] == "comment"}
        self.assertEqual(sorted(comments, key=int), ["1", "7", "8", "9", "10"])
        self.assertEqual(comments["1"].splitlines()[:2], [
            "<!-- snissue:1001 -->", "<!-- fix-issue-prerequisite: analyze-sentry-issue 1001 -->"])
        feedback_comment = comments[next(number for number, body in comments.items() if "sfeedback" in body)]
        self.assertIn("Run `bin/snfeedback app-ios:2002` from a checkout of this repository", feedback_comment)

        self.assertEqual(self.puts, {"issues/1006/": {"status": "resolved",
                                                      "statusDetails": {"inRelease": "com.example.App@1.0+5"}}})
        self.assertIn("Skipped probe-only regression: APP-IOS-6", output)
        self.assertIn("Found 2 unresolved feedback item(s) and 7 unresolved error issue(s); 4 already tracked.", output)
        self.assertIn("Filed 1 feedback issue(s), 2 error issue(s), and 1 recurrence issue(s); added 1 label(s) and "
                      "5 instruction comment(s).", output)
        self.assertIn("Skipped 1 probe-only regression(s); restored 1 resolution(s).", output)

        # A second run finds everything tracked and instructed, and changes nothing.
        before = len(self.gh_writes())
        self.puts.clear()
        again = self.run_command("bin/sentry-intake").stdout
        self.assertEqual(len(self.gh_writes()), before)
        self.assertIn("8 already tracked", again)

    def test_dry_run_writes_nothing_and_reports_what_it_would(self):
        summary = self.work / "summary.md"
        output = self.run_command("bin/sentry-intake", "--dry-run", env={"GITHUB_STEP_SUMMARY": str(summary)}).stdout
        self.assertEqual(self.gh_writes(), [])
        self.assertEqual(self.puts, {})
        self.assertIn("Would file: Triage Sentry feedback APP-IOS-9, labeled sentry-feedback, area: ios, "
                      "investigation, p2", output)
        self.assertIn("Would resolve APP-IOS-6 again in release com.example.App@1.0+5", output)
        self.assertTrue(summary.read_text().startswith("## Sentry intake\n\nFound 2 unresolved feedback item(s)"))

    def test_a_failed_read_acts_on_nothing_and_a_failed_restore_fails_the_run(self):
        self.failing.add("issues/")
        failed = self.run_command("bin/sentry-intake", code=1).stderr
        self.assertIn("Sentry returned HTTP 500 for GET /api/0/organizations/example-org/issues/", failed)
        self.assertNotIn("a person's text", failed)
        self.assertEqual(self.calls(self.gh_state), [])
        self.failing, self.api.cut_short = set(), True
        failed = self.run_command("bin/sentry-intake", code=1).stderr
        self.assertEqual(failed, "Error: Sentry gave no readable response for GET /api/0/organizations/example-org/"
                                 "projects/.\n")
        self.failing, self.api.cut_short = {"issues/1006/"}, False
        output = self.run_command("bin/sentry-intake", code=1)
        self.assertIn("could not restore APP-IOS-6's resolution", output.stderr)
        self.assertIn("1 probe-only regression(s) stay unresolved", output.stdout)
        self.assertIn("SENTRY_AUTH_TOKEN is required",
                      self.run_command("bin/sentry-intake", env={"SENTRY_AUTH_TOKEN": ""}, code=1).stderr)

    def test_spam_detection_left_on_fails_the_run_after_tracking(self):
        self.spam_detection["app-server"] = True
        summary = self.work / "summary.md"
        output = self.run_command("bin/sentry-intake", env={"GITHUB_STEP_SUMMARY": str(summary)}, code=1)
        self.assertIn("Filed 1 feedback issue(s), 2 error issue(s), and 1 recurrence issue(s)", output.stdout)
        self.assertEqual(list(self.puts), ["issues/1006/"])
        for text in (output.stderr, summary.read_text()):
            self.assertIn("spam detection is on for app-server,", text)
            self.assertIn(".agents/scripts/sentry-cli/README.md", text)

    def test_unreadable_spam_detection_acts_on_nothing(self):
        self.spam_detection["app-server"] = None
        failed = self.run_command("bin/sentry-intake", code=1).stderr
        self.assertIn("whether spam detection is on for app-server", failed)
        self.failing.add(f"/api/0/projects/{ORG}/app-server/")
        failed = self.run_command("bin/sentry-intake", code=1).stderr
        self.assertIn("Sentry returned HTTP 500 for GET /api/0/projects/example-org/app-server/", failed)
        self.assertEqual((self.calls(self.gh_state), self.puts), ([], {}))


class TriageCommandTests(AdopterTests):
    """bin/snissue and bin/snfeedback against the fake sentry CLI and GitHub."""

    def setUp(self):
        super().setUp()
        self.write_sentry({"lists": {
            "issue": [{"id": "1001", "shortId": "APP-IOS-1", "title": "Crash\tin\x1b[31m view", "level": "error",
                       "count": "3", "userCount": 2, "project": {"slug": "app-ios"}},
                      {"id": "1003", "shortId": "APP-SERVER-3", "title": "Timeout", "level": "error", "count": "1",
                       "userCount": 0, "project": {"slug": "app-server"}}],
            "feedback": [{"id": "2002", "shortId": "APP-IOS-9", "title": "Sentry's paraphrase",
                          "metadata": {"message": "It broke\nagain", "contact_email": "person@example.com"},
                          "project": {"slug": "app-ios"}}]}})

    def launched(self):
        return json.loads((self.work / "claude.json").read_text())

    def test_snissue_lists_picks_and_starts_the_skill_in_the_checkout_root(self):
        listed = self.run_command("bin/snissue", "--list").stdout.splitlines()
        self.assertEqual(listed, [
            "APP-SERVER-3  1003 — Timeout  (error; 1 events; GitHub: owner/app#3 closed)",
            "APP-IOS-1  1001 — Crash in [31m view  (error; 3 events; 2 users; GitHub: owner/app#1 intake)"])
        list_call = self.calls(self.sentry_state)[0]
        self.assertEqual(list_call[:3], ["issue", "list", f"{ORG}/app-ios,app-server"])
        self.assertIn("!has:diagnostic-run", list_call[list_call.index("--query") + 1])

        picked = self.run_command("bin/snissue", cwd=self.adopter / "docs", input="2\n")
        self.assertIn("2. \x1b[1;36mAPP-IOS-1", picked.stdout)
        self.assertEqual(self.launched(), {"args": ["--dangerously-skip-permissions", "/analyze-sentry-issue 1001"],
                                           "cwd": str(self.adopter)})
        self.run_command("bin/snissue", f"https://{ORG}.sentry.io/issues/1003/?project=22")
        self.assertEqual(self.launched()["args"][1], "/analyze-sentry-issue 1003")
        self.run_command("bin/snissue", "app-ios-1")
        self.assertEqual(self.launched()["args"][1], "/analyze-sentry-issue APP-IOS-1")
        os.remove(self.work / "claude.json")
        self.assertIn("names no error issue", self.run_command("bin/snissue", "OTHER-1", code=1).stderr)
        self.assertIn("not a number", self.run_command("bin/snissue", input="9\n", code=1).stderr)
        self.assertFalse((self.work / "claude.json").exists())
        self.assertEqual(self.run_command("bin/snissue", "--list", "extra", code=2).stdout, "")

        self.write_sentry({"lists": {"issue": []}, "hasMore": True})
        self.assertIn("refusing to show a partial list", self.run_command("bin/snissue", "--list", code=1).stderr)

    def test_snfeedback_shows_contacts_only_in_the_picker_and_passes_the_slug(self):
        listed = self.run_command("bin/snfeedback", "--list").stdout
        self.assertEqual(listed, 'APP-IOS-9  app-ios:2002 — "It broke again"  (GitHub: untracked)\n')
        picked = self.run_command("bin/snfeedback", input="1\n").stdout
        self.assertIn("person@example.com; GitHub: untracked", picked)
        self.assertEqual(self.launched()["args"][1], "/analyze-sentry-feedback app-ios:2002")
        self.run_command("bin/snfeedback", f"https://{ORG}.sentry.io/feedback/?feedbackSlug=app-ios%3A2002&project=11")
        self.assertEqual(self.launched()["args"][1], "/analyze-sentry-feedback app-ios:2002")
        self.run_command("bin/snfeedback", "2002")
        self.assertEqual(self.launched()["args"][1], "/analyze-sentry-feedback 2002")
        self.assertIn("names no feedback item", self.run_command("bin/snfeedback", "other:1", code=1).stderr)

    def test_find_tracking_issues_trusts_only_the_bot_and_owner(self):
        report = self.run_command(".agents/scripts/sentry-cli/find_tracking_issues.py", "--issue", "1001", "1002",
                                  "1004", env={"GH_REPO": REPO}).stdout
        self.assertIn("  #1  open  marker, not analyzed  Tracking", report)
        self.assertIn("  #2  open  link only, analyzed  Tracking", report)
        self.assertIn("Ignored #4, opened by stranger, who is neither the intake bot nor owner.", report)
        states = self.run_command(".agents/scripts/sentry-cli/find_tracking_issues.py", "--states", "--feedback",
                                  "app-ios:2001", "2002").stdout
        self.assertEqual(states, "2001\t#5 closed\n2002\tuntracked\n")
        closed = self.run_command(".agents/scripts/sentry-cli/find_tracking_issues.py", "--issue", "1003").stdout
        self.assertIn("  #3  closed (completed)  marker, not analyzed", closed)


class HelperTests(AdopterTests):
    """The analysis skills' helpers against the fake sentry CLI."""

    ISSUE = {"id": "1001", "shortId": "APP-IOS-1", "title": "Crash", "status": "unresolved", "level": "error",
             "count": 5, "userCount": 3, "firstSeen": "2026-12-01T00:00:00Z", "lastSeen": "2026-12-15T00:00:00Z",
             "project": {"slug": "app-ios"}, "issueCategory": "error", "statusDetails": {}}
    FEEDBACK = {"id": "2002", "shortId": "APP-IOS-9", "status": "unresolved", "project": {"slug": "app-ios"},
                "issueCategory": "feedback", "firstSeen": "2026-12-16T03:30:00Z",
                "metadata": {"message": "Line one\n\x1b[2Jline two", "contact_email": "person@example.com"}}

    def helper(self, name, *args, code=0):
        return self.run_command(f".agents/scripts/sentry-cli/{name}", *args, code=code)

    def digest(self, *events):
        """Return the digests of these events that fetch_issue_bundle.py prints."""
        self.write_sentry({"issues": {"1001": self.ISSUE}, "events": {"1001": events}})
        self.digested = Path(tempfile.mkdtemp(dir=self.work)) / "digest"
        summary = self.helper("fetch_issue_bundle.py", "1001", "--out", str(self.digested), "--events",
                              str(len(events))).stdout
        return summary.partition("Representative events:\n")[2].partition("\nTag distribution")[0]

    def whole(self, part, event_id="e1"):
        """Return the digest's line with the call that prints an event's whole breadcrumbs, or the call for its stack."""
        call = f"show_event.py --{part} {shlex.quote(str(self.digested / f'event_{event_id}.json'))}"
        return f"      For all: {call}" if part == "breadcrumbs" else call

    def show(self, *args, code=0):
        """Run show_event.py on what digest() saved, or on the file given last, without letting it reach Sentry."""
        asked = len(self.calls(self.sentry_state))
        result = self.helper("show_event.py", *args, code=code)
        self.assertEqual(len(self.calls(self.sentry_state)), asked)
        return result.stderr if code else result.stdout

    def test_fetch_issue_bundle_leaves_probes_out_and_marks_unavailable_evidence(self):
        scope = "issue.id:1001 !has:diagnostic-run"
        self.write_sentry({
            "issues": {"1001": self.ISSUE, "3001": dict(self.ISSUE, id="3001", project={"slug": "other"})},
            "events": {"1001": [{"id": "e1", "dateCreated": "2026-12-14T00:00:00Z",
                                 "entries": [{"type": "exception", "data": {"values": [{"type": "NSError",
                                                                                       "value": "boom"}]}}],
                                 "tags": [{"key": "release", "value": "com.example.App@1.0+7"}]}]},
            "explore": [
                {"query": "issue.id:1001 has:diagnostic-run", "field": "count()",
                 "rows": [{"count()": 2, "count_unique(user)": 1, "min(timestamp)": "a", "max(timestamp)": "b"}]},
                {"query": scope, "field": "count()",
                 "rows": [{"count()": 3, "count_unique(user)": 1, "min(timestamp)": "c", "max(timestamp)": "d"}]},
                {"query": scope, "field": "user", "rows": [{"user": None, "count()": 2},
                                                           {"user": "id:abc", "count()": 1}]}],
            "explore_fail": [[scope, "release"]]})
        out = self.work / "evidence/issue"
        summary = self.helper("fetch_issue_bundle.py", "APP-IOS-1", "--out", str(out), "--tag", "screen").stdout
        self.assertEqual(sorted(path.name for path in out.iterdir()), sorted([
            "issue.json", "events.json", "event_e1.json", "counts.json", "probe_counts.json", "tags_environment.json",
            "tags_device.json", "tags_os.json", "tags_user.json", "tags_screen.json"]))
        self.assertEqual(json.loads((out / "tags_user.json").read_text()),
                         [{"value": None, "count": 2}, {"value": "id:abc", "count": 1}])
        self.assertIn("  Field events Sentry retains: 3  Users: at least 1, with none on 2 of 3 events\n", summary)
        # Sentry's own user count covers only the events it retains, so the lifetime line gives none.
        self.assertIn("  Sentry's lifetime events, probes included: 5\n", summary)
        self.assertIn("  Probe events left out: 2", summary)
        self.assertIn("  - e1  2026-12-14T00:00:00Z  NSError: boom  release=com.example.App@1.0+7", summary)
        self.assertIn("  user: (not set) (2), id:abc (1)", summary)
        self.assertIn("  release: unavailable", summary)
        self.assertIn("  device: none", summary)
        events_call = next(call for call in self.calls(self.sentry_state) if call[:2] == ["issue", "events"])
        self.assertEqual(events_call[events_call.index("--query") + 1], "!has:diagnostic-run")
        self.assertEqual(events_call[events_call.index("--period") + 1], ">=2026-12-01T00:00:00Z")

        self.assertIn("must be empty", self.helper("fetch_issue_bundle.py", "1001", "--out", str(out), code=1).stderr)
        self.assertIn("which sentryProjects doesn't list",
                      self.helper("fetch_issue_bundle.py", "3001", "--out", str(self.work / "x"), code=1).stderr)
        self.write_sentry({"issues": {"1001": self.ISSUE}, "explore": [
            {"query": "issue.id:1001 has:diagnostic-run", "field": "count()",
             "rows": [{"count()": 4, "count_unique(user)": 1, "min(timestamp)": "a", "max(timestamp)": "b"}]}]})
        probes_only = self.helper("fetch_issue_bundle.py", "1001", "--out", str(self.work / "y"), code=1).stderr
        self.assertIn("left out the issue's 4 probe event(s) tagged diagnostic-run", probes_only)

    def test_a_user_count_says_when_events_carry_no_user(self):
        def users(events, users, distribution):
            """Return what the summary says of an issue's users, given its counts and its user distribution."""
            scope = "issue.id:1001 !has:diagnostic-run"
            self.write_sentry({"issues": {"1001": self.ISSUE}, "events": {"1001": [event("e1")]}, "explore": [
                {"query": scope, "field": "count()", "rows": [{
                    "count()": events, "count_unique(user)": users, "min(timestamp)": "c", "max(timestamp)": "d"}]},
                {"query": scope, "field": "user", "rows": [{"user": user, "count()": count}
                                                           for user, count in distribution]}]})
            out = Path(tempfile.mkdtemp(dir=self.work)) / "issue"
            summary = self.helper("fetch_issue_bundle.py", "1001", "--out", str(out)).stdout
            return re.search(rf"  Field events Sentry retains: {events}  Users: (.*)\n", summary)[1]

        self.assertEqual(users(2, 0, [(None, 2)]), "unknown, since no event carries one")
        self.assertEqual(users(5, 2, [("id:a", 3), (None, 1), ("id:b", 1)]), "at least 2, with none on 1 of 5 events")
        self.assertEqual(users(4, 2, [("id:a", 3), ("id:b", 1)]), "2")

    def test_fetch_feedback_bundle_downloads_every_attachment_safely_and_keeps_contact_details_out(self):
        attachments = f"projects/{ORG}/app-ios/events/f1/attachments/"
        files = {"a1": b"\xff\xd8jpeg", "a2": b"{\"line\": 1}\n", "a3": b"second"}
        self.write_sentry({
            "issues": {"2002": self.FEEDBACK, "1001": self.ISSUE},
            "api": {f"organizations/{ORG}/issues/2002/events/?full=true&limit=1": [
                        {"id": "f1", "dateCreated": "2026-12-16T03:30:00Z",
                         "user": {"id": "u-1", "email": "person@example.com"},
                         "contexts": {"trace": {"trace_id": "a" * 32}},
                         "tags": [{"key": "release", "value": "com.example.App@1.0+7"},
                                  {"key": "environment", "value": "production"},
                                  {"key": "log-session-id", "value": "6382645A"},
                                  # What Sentry adds to feedback, with the form's contact address as the user's email.
                                  {"key": "user.email", "value": "person@example.com"},
                                  {"key": "ai_categorization.label.0", "value": "Sync"},
                                  {"key": "ai_categorization.labels", "value": '["Sync"]'},
                                  {"key": "associated_event_id", "value": "b" * 32},
                                  {"key": "has_linked_error", "value": "true"}]}],
                    f"organizations/{ORG}/issues/2002/activities/": {"activity": [{"type": "note"}]},
                    f"organizations/{ORG}/issues/2002/notes/": [],
                    attachments: [{"id": "a1", "name": "screenshot-1.jpg", "size": 6},
                                  {"id": "a2", "name": "../evil log.ndjson"},
                                  {"id": "a3", "name": "screenshot-1.jpg"}]},
            "api_status": {f"organizations/{ORG}/issues/2002/notes/": 500},
            "raw": {f"{attachments}{key}/?download=1": base64.b64encode(data).decode() for key, data in files.items()}})
        out = self.work / "bundle"
        summary = self.helper("fetch_feedback_bundle.py", "app-ios:2002", "--out", str(out)).stdout
        downloaded = out / "attachments"
        self.assertEqual({path.name: path.read_bytes() for path in downloaded.iterdir()},
                         {"screenshot-1.jpg": files["a1"], "a2-evil_log.ndjson": files["a2"],
                          "a3-screenshot-1.jpg": files["a3"]})
        # What its errors and logs are searched by, as an error's digest gives it.
        self.assertIn(f"  Tags: log-session-id=6382645A\n  User: u-1\n  Trace: {'a' * 32}\n  Contact details: left\n",
                      summary)
        self.assertIn("  Breadcrumbs: none recorded", summary)
        self.assertIn("  Release: com.example.App@1.0+7  Environment: production  Commit: unknown", summary)
        self.assertIn("  Activities: 1", summary)
        self.assertIn("  Notes: unavailable", summary)
        self.assertTrue(summary.endswith("Message:\n> Line one\n> [2Jline two\n"))
        for private in ("person@example.com", "\x1b"):
            self.assertNotIn(private, summary)
        self.assertFalse((out / "notes.json").exists())

        self.assertIn("is not app-ios feedback",
                      self.helper("fetch_feedback_bundle.py", "1001", "--out", str(self.work / "x"), code=1).stderr)
        self.assertIn("must not exist yet",
                      self.helper("fetch_feedback_bundle.py", "2002", "--out", str(out), code=1).stderr)
        listed = self.helper("download_event_attachments.py", "--event", "f1", "--issue-json",
                             str(out / "issue.json")).stdout
        self.assertIn("  - a2  ../evil log.ndjson  (unknown size)", listed)
        named = self.helper("download_event_attachments.py", "--event", "f1", "--issue-json", str(out / "issue.json"),
                            "--dir", str(self.work / "named"), "--name", "../evil log.ndjson", "--name", "gone").stderr
        self.assertIn("no attachment is named gone", named)
        self.assertEqual([path.name for path in (self.work / "named").iterdir()], ["a2-evil_log.ndjson"])

        # The person's errors near the submission: none in the narrow window, so the wider one.
        query = "project:[app-ios,app-server] user.id:u-1"
        self.write_sentry({"explore": [
            {"query": query, "period": "2026-12-16T03:20:00Z..2026-12-16T03:31:00Z", "rows": []},
            {"query": query, "period": "2026-12-16T03:00:00Z..2026-12-16T03:31:00Z",
             "rows": [{"timestamp": "2026-12-16T03:10:00Z", "project": "app-server", "issue": "APP-SERVER-3",
                       "issue.id": 1003, "title": "Timeout", "user.id": "u-1", "release": "abc"},
                      {"timestamp": "2026-12-16T03:29:00+00:00", "project": "app-ios", "issue": "APP-IOS-1",
                       "issue.id": 1001, "title": "Crash", "user.id": "u-1", "release": "1.0"}]}]})
        related = self.helper("search_related_errors.py", "--bundle", str(out), "--out",
                              str(self.work / "related.json")).stdout.splitlines()
        self.assertEqual(related[1:4], ["Query: user.id:u-1 (the same person)",
                                        "Window: 2026-12-16T03:20:00Z..2026-12-16T03:31:00Z, then "
                                        "2026-12-16T03:00:00Z..2026-12-16T03:31:00Z",
                                        "Matched 2 event(s), nearest the submission first:"])
        self.assertTrue(related[4].startswith("  -1m00s  2026-12-16T03:29:00+00:00  app-ios  APP-IOS-1 (1001)  Crash"))
        self.assertTrue(related[5].startswith("  -20m00s"))
        saved = json.loads((self.work / "related.json").read_text())
        self.assertEqual((saved["query"], len(saved["data"])), ("user.id:u-1", 2))
        explore = [call for call in self.calls(self.sentry_state) if call[0] == "explore"][-1]
        self.assertEqual(explore[1], f"{ORG}/")
        self.assertIn("issue.id", explore)
        self.assertIn("must not exist yet", self.helper("search_related_errors.py", "--period", "1d", "--query", "x",
                                                   "--out", str(self.work / "related.json"), code=1).stderr)

    def test_a_later_download_adds_to_the_directory_an_earlier_one_completed(self):
        listing = f"projects/{ORG}/app-ios/events/e1/attachments/"
        names = {"a1": "metrickit.json", "a2": "recent-log.ndjson", "a3": "widget-log.ndjson"}
        state = {"api": {listing: [{"id": key, "name": name} for key, name in names.items()]},
                 "raw": {f"{listing}{key}/?download=1": base64.b64encode(name.encode()).decode()
                         for key, name in names.items()}}
        (self.work / "issue.json").write_text(json.dumps(self.ISSUE))
        directory = self.work / "attachments/e1"

        def download(*chosen, into=directory, code=0, **fake):
            self.write_sentry({**state, **fake})
            result = self.helper("download_event_attachments.py", "--event", "e1", "--issue-json",
                                 str(self.work / "issue.json"), "--dir", str(into),
                                 *(argument for name in chosen for argument in ("--name", name)), code=code)
            return result.stderr if code else result.stdout

        def held():
            return {path.name: path.read_text() for path in directory.iterdir()}

        download("metrickit.json")
        self.assertIn("Downloaded recent-log.ndjson\n", download("recent-log.ndjson"))
        both = {"metrickit.json": "metrickit.json", "recent-log.ndjson": "recent-log.ndjson"}
        self.assertEqual(held(), both)

        # It replaces no file, and then downloads none of the others named either.
        (directory / "recent-log.ndjson").write_text("the first download's")
        both["recent-log.ndjson"] = "the first download's"
        self.assertIn("already holds recent-log.ndjson, ", download("widget-log.ndjson", "recent-log.ndjson", code=1))
        self.assertEqual(held(), both)

        # What a failed download left stays marked, and takes no other download.
        download("widget-log.ndjson", code=1, api_fail=["/a3/"])
        self.assertEqual(set(held()), {*both, ".incomplete"})
        self.assertIn("choose a fresh directory", download("widget-log.ndjson", code=1))
        self.assertEqual(set(held()), {*both, ".incomplete"})
        link = self.work / "link"
        link.symlink_to(self.work)
        for path in (link, self.work / "issue.json"):
            self.assertIn("not a link or a file", download("widget-log.ndjson", into=path, code=1))

    def test_fetch_issue_bundle_digests_each_events_stack_breadcrumbs_and_build(self):
        # Sentry lists a stack's frames outermost first.
        crash = [frame("main", "App", True, 9), frame("UIApplicationMain", "UIKitCore"),
                 frame("Store.save()", "App", True, 42),
                 *(frame(f"system{number}", "libdispatch") for number in range(5)), frame(None, "libswiftCore")]
        captured = [frame("start", "dyld"), frame("Uploader.send()", "App", True, 7), frame("capture", "App", True)]
        shown = self.digest(
            event("crash", [
                ("exception", [{"type": "EXC_BREAKPOINT", "value": "Index out of range",
                                "mechanism": {"type": "mach", "handled": False,
                                              "meta": {"signal": {"number": 5, "name": "SIGTRAP"}}},
                                "stacktrace": {"frames": crash}}]),
                ("threads", [{"id": 0, "stacktrace": {"frames": captured}},
                             {"id": 3, "crashed": True, "stacktrace": {"frames": crash}}]),
                ("breadcrumbs", [breadcrumb(1, "app.lifecycle", state="foreground"),
                                 breadcrumb(2, "touch", "tapped\x1b[2J\nFORGED: a line", level="warning")])],
                {"release": "com.example.App@1.0+7", "git-commit-hash": SHA}, dist="7",
                dateCreated="2026-12-14T00:00:02Z",
                contexts={"app": {}, "os": {}, "sync_state": {"queue": 4}, "\x1b]0;evil": {}}),
            event("captured", [("exception", [{"type": "SyncError", "value": None, "mechanism": None,
                                               "stacktrace": None}]),
                               ("threads", [{"id": 0, "name": "main", "current": True,
                                             "stacktrace": {"frames": captured}}])]),
            event("hang", [("exception", [{"type": "MXHangDiagnostic", "value": "hung",
                                           "mechanism": {"type": "mx_hang_diagnostic", "handled": True},
                                           "stacktrace": {"frames": [frame("misleading", "App", True)]}}]),
                           ("threads", [{"id": 0, "current": True,
                                         "stacktrace": {"frames": [frame("misleading", "App", True)]}}])]),
            event("message", [("breadcrumbs", None)], title="A message without an exception"))
        self.assertEqual(shown, f"""\
  - crash  2026-12-14T00:00:02Z  EXC_BREAKPOINT: Index out of range  release=com.example.App@1.0+7
    Dist: 7  Commit: {SHA}
    Exception: EXC_BREAKPOINT: Index out of range  (mechanism mach, unhandled, signal SIGTRAP)
    Exception's stack, innermost first, 9 frames, 2 in the app (*):
      #0  libswiftCore  (no function name)
      #1  libdispatch  system4
      #2  libdispatch  system3
      #3  libdispatch  system2
      #4  libdispatch  system1
      #5  libdispatch  system0
      #6*  App  Store.save()  App.swift:42
      #7  UIKitCore  UIApplicationMain
      #8*  App  main  App.swift:9
    Crashed thread 3's stack: the exception's
    App contexts:
      sync_state: queue=4
      ]0;evil
    Breadcrumbs: 2, no requests recorded
      2026-12-14T00:00:01Z  app.lifecycle  state=foreground
      2026-12-14T00:00:02Z  touch  warning  tapped [2J FORGED: a line
  - captured  2026-12-14T00:00:00Z  SyncError
    Dist: unknown  Commit: unknown
    Exception: SyncError  (mechanism unknown)
    Current thread 0's stack (main), innermost first, 3 frames, 2 in the app (*):
      #0*  App  capture
      #1*  App  Uploader.send()  App.swift:7
      #2  dyld  start
    Breadcrumbs: none recorded
  - hang  2026-12-14T00:00:00Z  MXHangDiagnostic: hung
    Dist: unknown  Commit: unknown
    Exception: MXHangDiagnostic: hung  (mechanism mx_hang_diagnostic, handled)
    Stack: download the raw MetricKit diagnostic the event attaches, then run summarize_metrickit_diagnostic.py \
--event-json '{self.digested}/event_hang.json' FILE
    Breadcrumbs: none recorded
  - message  2026-12-14T00:00:00Z  A message without an exception
    Dist: unknown  Commit: unknown
    Stack: none recorded
    Breadcrumbs: none recorded
""")

    def test_the_digest_gives_the_tags_the_app_set_and_the_user_and_trace(self):
        # Sentry adds a tag for each of these to an event of PodHaven's.
        derived = {"app.device": "a1b2", "device": "iPhone18,1", "device.family": "iPhone", "dist": "7",
                   "environment": "production", "handled": "no", "interface_type": "cocoa", "level": "error",
                   "mechanism": "mach", "os": "iOS 27.3", "os.name": "iOS", "release": "com.example.App@1.0+7",
                   "user": "id:u-1"}
        shown = self.digest(
            event("own", tags={**derived, "log-session-id": "6382645A", "git-commit-hash": SHA,
                               "request_id": "r-1\nFORGED: a line", "osmosis": "on", "empty": None},
                  user={"id": "u-1", "email": "person@example.com"}, contexts={"trace": {"trace_id": "a" * 32}}),
            event("none", tags=derived, user=None, contexts={"trace": {"op": "ui.load"}}),
            event("many", tags={f"tag{number}": "x" * 200 for number in range(50)}, user={"id": "y" * 5000}))
        own, none, many = (part.partition("\n")[2] for part in re.split(r"(?m)^  - ", shown)[1:])
        self.assertEqual(own, f"""\
    Dist: 7  Commit: {SHA}
    Tags: log-session-id=6382645A, request_id=r-1 FORGED: a line, osmosis=on
    User: u-1
    Trace: {"a" * 32}
    Stack: none recorded
    Breadcrumbs: none recorded
""")
        self.assertEqual(none, """\
    Dist: 7  Commit: unknown
    Stack: none recorded
    Breadcrumbs: none recorded
""")
        self.assertIn(f"    Tags: tag0={'x' * 97}..., tag1=", many)
        self.assertLess(max(map(len, many.splitlines())), 700)

    def test_a_stack_fills_its_cap_with_the_frames_nearest_the_innermost(self):
        def shown(stack):
            exception = {"type": "Hang", "stacktrace": {"frames": stack[::-1]}}
            digest = self.digest(event("e1", [("exception", [exception])]))
            return re.findall(r"^      (#\d+\*?|\.\.\. [^;]*)", digest, re.M)

        def system(count):
            return [frame(f"system{number}", "CoreFoundation") for number in range(count)]

        few = shown([*system(12), frame("App.main", "App", True), frame("main", "App", True), frame("start", "dyld")])
        self.assertEqual(few, [*(f"#{number}" for number in range(10)), "#12*", "#13*", "... 3 more frames"])
        between = shown([*system(6), frame("save", "App", True), *system(20), frame("main", "App", True)])
        self.assertEqual(between, [*(f"#{number}" for number in range(6)), "#6*",
                                   *(f"#{number}" for number in range(7, 11)), "#27*", "... 16 more frames"])
        # The app's frames past the innermost 4 already fill this one's.
        self.assertEqual(shown([*system(6), *[frame("recurse", "App", True)] * 10]),
                         [*(f"#{number}" for number in range(4)), *(f"#{number}*" for number in range(6, 14)),
                          "... 4 more frames, 2 in the app"])

    def test_what_a_digest_leaves_out_prints_with_the_call_it_gives(self):
        # As in a real crash, whose cause was in the system frames between the innermost and the app's entry point.
        stack = [frame(f"system{number}", "UIKitCore") for number in range(77)]
        stack += [frame("SampleApp.$main", "App", True), frame("main", "App", True, 9), frame("start", "dyld")]
        crumbs = [breadcrumb(second, "touch", f"tap {second}\x1b[2J") for second in range(40)]
        shown = self.digest(event("e1", [
            ("exception", [{"type": "NSInternalInconsistencyException", "mechanism": {"type": "nsexception"},
                            "stacktrace": {"frames": stack[::-1]}}]), ("breadcrumbs", crumbs)],
            dateCreated="2026-12-14T00:00:30Z"))
        self.assertIn(f"      #78*  App  main  App.swift:9\n      ... 68 more frames; for all: {self.whole('stack')}\n",
                      shown)
        self.assertIn("; the last 10 up to the event, then the first 5 after it, leaving out 21 before and 4 after\n",
                      shown)
        self.assertTrue(shown.endswith(self.whole("breadcrumbs") + "\n"), shown)

        saved = str(self.digested / "event_e1.json")
        whole = self.show("--stack", saved)
        self.assertEqual(whole.splitlines(), [
            "Exception's stack, innermost first, 80 frames, 2 in the app (*):",
            *(f"  #{number}  UIKitCore  system{number}" for number in range(77)),
            "  #77*  App  SampleApp.$main", "  #78*  App  main  App.swift:9", "  #79  dyld  start"])
        rows = self.show("--breadcrumbs", saved)
        self.assertEqual(rows.splitlines(), [
            "Breadcrumbs: 40, no requests recorded; the last 31 up to the event, then the first 9 after it",
            *(f"  2026-12-14T00:00:{second:02d}Z  touch  tap {second} [2J" for second in range(31)),
            "  2026-12-14T00:00:30Z  (the event)",
            *(f"  2026-12-14T00:00:{second:02d}Z  touch  tap {second} [2J" for second in range(31, 40))])
        self.assertEqual(self.show(saved), whole + rows)
        self.assertEqual(self.show("--stack", "--breadcrumbs", saved), whole + rows)

        # A digest that leaves nothing out gives no call.
        self.assertNotIn("show_event.py", self.digest(event("e1", [
            ("exception", [{"type": "Crash", "stacktrace": {"frames": stack[-12:]}}]),
            ("breadcrumbs", crumbs[:15])], dateCreated="2026-12-14T00:00:30Z")))
        for wrong in ("events.json", "issue.json", "missing.json"):
            path = self.digested / wrong
            self.assertEqual(self.show(str(path), code=1), f"Error: {path} is not an event's readable JSON\n")

    def test_a_whole_stack_has_the_sdks_frames_and_what_sentry_kept_of_metrickits(self):
        capture = [frame("SentryReporter.report", "App", True), frame("SentrySDK.capture", "App"),
                   frame("-[SentryHubInternal captureEvent:]", "App")]
        self.digest(event("sent", [("threads", [{"id": 0, "current": True, "stacktrace": {"frames": capture}}])]),
                    event("hang", [("exception", [{"type": "MXHangDiagnostic", "mechanism": {
                        "type": "mx_hang_diagnostic"}, "stacktrace": {"frames": [
                            frame("main", "App", True), frame(None, "UIKitCore", True)]}}])]))
        self.assertEqual(self.show("--stack", str(self.digested / "event_sent.json")), """\
Current thread 0's stack, innermost first, 3 frames, 1 in the app (*):
  #0  App  -[SentryHubInternal captureEvent:]
  #1  App  SentrySDK.capture
  #2*  App  SentryReporter.report
""")
        self.assertEqual(self.show("--stack", str(self.digested / "event_hang.json")), """\
Sentry keeps at most 250 frames of a MetricKit stack, and marks those without a name as the app's.
Exception's stack, innermost first, 2 frames, 2 in the app (*):
  #0*  UIKitCore  (no function name)
  #1*  App  main
""")

    def test_an_event_the_app_captured_starts_its_stack_after_the_sentry_sdks_frames(self):
        # The SDK is linked into the app, so its frames carry the app's binary too. Sentry lists the innermost last.
        capture = [frame(name, "App") for name in (
            "SentrySDK.capture", "closure #1 in SentrySDK.capture", "+[SentrySDKInternal captureEvent:]",
            "__42-[SentryHubInternal captureEvent:]_block_invoke", "SentryDefaultThreadInspector.getCurrentThreads",
            "-[SentryStacktraceBuilder buildStacktraceForCurrentThread]")]
        app = [frame("main", "App", True, 9), frame("SentryMenu.show", "MenuKit"),
               frame("SentryReporter.report", "App", True, 12)]

        def shown(stack, state="current", **mechanism):
            exception = {"type": "SyncError", "mechanism": mechanism or None}
            digest = self.digest(event("e1", [("exception", [exception]), ("threads", [
                {"id": 0, state: True, "stacktrace": {"frames": stack}}])]))
            return digest.partition("stack, ")[2].partition("    Breadcrumbs")[0]

        self.assertEqual(shown(app + capture), """\
innermost first, 9 frames, 2 in the app (*), after 6 of the Sentry SDK's own:
      #6*  App  SentryReporter.report  App.swift:12
      #7  MenuKit  SentryMenu.show
      #8*  App  main  App.swift:9
""")
        # A crash or hang in the SDK itself is at its frames, which stay.
        for whole in (shown(app + capture, "crashed"), shown(app + capture, type="AppHang"),
                      shown(app + capture, type="mach", handled=False)):
            self.assertIn("2 in the app (*):\n      #0  App  -[SentryStacktraceBuilder build", whole)

    def test_breadcrumbs_that_run_past_the_event_are_those_around_it(self):
        def shown(crumbs, **fields):
            """Return the digest's breadcrumbs for an event at 00:00:20."""
            return self.digest(event("e1", [("breadcrumbs", crumbs)], dateCreated="2026-12-14T00:00:20Z", **fields)
                               ).partition("    Breadcrumbs: ")[2].splitlines()

        def started(second):
            return {"contexts": {"app": {"app_start_time": f"2026-12-14T00:00:{second:02d}Z"}}}

        def taps(*seconds):
            return [breadcrumb(second, "touch") for second in seconds]

        def rows(*seconds):
            return [f"      2026-12-14T00:00:{second:02d}Z  touch" for second in seconds]

        failure = breadcrumb(0, "http", url="https://example.com/early", status_code=500)
        # Sentry cuts the event's time to a whole second, so 20.5 may be before it.
        around = shown([failure, *taps(*range(1, 40))], **started(0))
        self.assertEqual(around[0], "40, 1 failed request; the last 10 up to the event, after 1 earlier failed "
                                    "request, then the first 5 after it, leaving out 10 before and 14 after")
        self.assertIn("  http  failed request  ", around[1])
        self.assertEqual(around[2:], [*rows(*range(11, 21)), "      2026-12-14T00:00:20Z  (the event)",
                                      *rows(*range(21, 26)), self.whole("breadcrumbs")])
        self.assertEqual(shown(taps(19, 22))[1:], [*rows(19), "      2026-12-14T00:00:20Z  (the event)", *rows(22)])

        # Sentry's start shows that later breadcrumbs come from the launch that failed only when it is before the event:
        # one after it can be in that launch or a later one.
        for fields, launch in ((started(30), ", perhaps from a later launch"), (started(5), ""),
                               ({}, ", perhaps from a later launch")):
            later = shown(taps(*range(31, 38)), **fields)
            self.assertIn(f", all after the event{launch}; the first 5, leaving out 2", later[0])
            self.assertEqual(later[1:], [*rows(*range(31, 36)), self.whole("breadcrumbs")])
        self.assertTrue(shown(taps(31))[0].endswith(", all after the event, perhaps from a later launch"))

        # Any other event's breadcrumbs end at it.
        ordinary = shown(taps(*range(1, 21)), **started(0))
        self.assertTrue(ordinary[0].endswith("; the last 15, leaving out 5"))
        self.assertEqual(ordinary[1:], [*rows(*range(6, 21)), self.whole("breadcrumbs")])

    def test_the_digest_gives_the_apps_and_devices_state(self):
        def shown(app, device, mechanism=None, crumbs=()):
            """Return the digest's line after the build's, for an event at 00:01:00."""
            lines = self.digest(event("e1", [("exception", [{"type": "Failure", "mechanism": {"type": mechanism}}]),
                                             ("breadcrumbs", crumbs)], dateCreated="2026-12-14T00:01:00Z",
                                      platform="cocoa", contexts={"app": app, "device": device})).splitlines()
            return lines[2].strip()

        app = {"app_start_time": "2026-12-14T00:00:21Z", "in_foreground": True, "is_active": False, "app_memory": 5}
        device = {"thermal_state": "nominal", "low_power_mode": False, "free_memory": 641056768, "model": "iPhone18,1"}
        cool = "Device: thermal nominal, Low Power Mode off, 641 MB free"
        normal = f"Sentry started 39 s before the event  App: foreground, inactive  {cool}"
        self.assertEqual(shown(app, device), normal)
        self.assertEqual(shown(app, device, "mx_hang_diagnostic"), "From when the report was made:  " + normal)
        # A crash is never from the launch that reports it. Of anything else, a start after the event can't tell.
        restarted = {**app, "app_start_time": "2026-12-14T00:33:13Z", "in_foreground": False}
        after = f"Sentry started 1933 s after the event  App: background, inactive  {cool}"
        self.assertEqual(shown(restarted, device, "MXCrashDiagnostic"), "From a later launch:  " + after)
        self.assertEqual(shown(restarted, device), "From after the event, perhaps a later launch:  " + after)
        # From an earlier run, the SDK keeps only the Low Power Mode, which MetricKit recorded with the failure.
        self.assertEqual(shown({"app_version": "1.0"}, {"low_power_mode": True}, "mx_hang_diagnostic"),
                         "Device: Low Power Mode on")
        # Sentry leaves out what it doesn't have, and a server's event has neither context.
        self.assertEqual(shown({"app_start_time": None}, {"low_power_mode": True}), "Device: Low Power Mode on")
        self.assertEqual(shown({"is_active": True}, None), "App: active")
        self.assertTrue(shown({}, {}).startswith("Exception: "))
        # The next launch sends a crash, with the free memory from when Sentry started and no thermal state.
        self.assertEqual(shown({}, {"low_power_mode": False, "free_memory": 143851520}, "mach"),
                         "Device: Low Power Mode off, 143 MB free when Sentry started")

        # The SDK's hang tracker always calls the app active in the foreground, so only its breadcrumbs can tell.
        started = breadcrumb(22, "started", "Breadcrumb Tracking")
        start = "Sentry started 39 s before the event"
        for crumbs, lifecycle in (
                ([started], "  App: no app.lifecycle breadcrumb since Sentry started, so launched in the background, "
                            "hung before becoming active, or restarted Sentry while open"),
                ([started, breadcrumb(23, "app.lifecycle", state="active"),
                  breadcrumb(24, "app.lifecycle", state="background")],
                 "  App: last app.lifecycle breadcrumb background"),
                ([breadcrumb(40, "touch")], "")):  # The oldest breadcrumbs are gone.
            self.assertEqual(shown(app, None, "AppHang", crumbs), start + lifecycle)

    def test_the_digest_says_when_a_development_kernel_places_the_device_inside_apple(self):
        def shown(**system):
            return self.digest(event("e1", contexts={"device": {"low_power_mode": False}, "os": system}))

        version = "Darwin Kernel Version 27.3.0: Sat Nov 14 17:59:20 PST 2026; root:"
        self.assertIn("    Device: development kernel, so a device inside Apple, Low Power Mode off\n",
                      shown(kernel_version=version + "xnu_development-13432.62.1~10/DEVELOPMENT_ARM64_T8030"))
        for system in ({"kernel_version": version + "xnu-13432.42.3~28/RELEASE_ARM64_T8140"}, {"name": "iOS"},
                       {"kernel_version": None}):
            self.assertIn("    Device: Low Power Mode off\n", shown(**system))

    def test_the_digest_says_when_unrelated_hangs_can_share_a_hangs_issue(self):
        entry = [frame("main", "App", True), frame("SampleApp.$main", "App", True),
                 frame("UIApplicationMain", "UIKitCore")]
        wait = frame("mach_msg", "libsystem_kernel.dylib")
        # The tracker's own thread, whose frames Sentry marks as the app's, since the SDK is linked into it.
        tracker = {"id": 7, "stacktrace": {"frames": [frame("SentryANRTrackerV2.detectANRs", "App", True)]}}

        def shown(mechanism, *own):
            return self.digest(event("e1", [
                ("exception", [{"type": "App Hang", "mechanism": {"type": mechanism},
                                "stacktrace": {"frames": [*entry, *own, wait]}}]),
                ("threads", [tracker])]))

        line = ("    Shared issue: the stack's only frames in the app are its entry point, by which Sentry groups "
                "unrelated hangs too, so never archive it\n")
        self.assertIn("(mechanism AppHang)\n" + line, shown("AppHang"))
        self.assertNotIn("Shared issue", shown("AppHang", frame("Library.scan()", "App", True)))
        # Its own work that only a name like the entry point's gives away.
        self.assertNotIn("Shared issue", shown("AppHang", frame("Importer.main", "App", True)))

        # Sentry groups MetricKit's by their system frames, and marks those without a name as the app's too.
        line = ("    Not shared: Sentry groups MetricKit's hangs by their system frames, so only similar hangs join "
                "this issue\n")
        unnamed = frame(None, "UIKitCore", True)
        for own in ((), (unnamed,)):
            self.assertIn("(mechanism mx_hang_diagnostic)\n" + line, shown("mx_hang_diagnostic", *own))
        # A frame of the app's own gives the issue another title, which asks no such question.
        self.assertNotIn("hared", shown("mx_hang_diagnostic", unnamed, frame("Library.scan()", "App", True)))
        self.assertNotIn("hared", shown("mx_cpu_exception_diagnostic"))
        # The tracker's frame without a name may be the app's own, so nothing says that its issue is shared.
        self.assertNotIn("hared", shown("AppHang", unnamed))

    def test_metrickits_report_dated_before_sentry_started_says_only_that_and_shows_both_ends_of_its_breadcrumbs(self):
        def shown(mechanism, version, start="2026-12-14T00:00:06Z", last=40):
            """Return the digest of an event at 00:00:00, whose breadcrumbs start with Sentry, by default 6 s later."""
            return self.digest(event(
                "e1", [("exception", [{"type": "Failure", "mechanism": {"type": mechanism}}]),
                       ("breadcrumbs", [breadcrumb(6, "started", "Breadcrumb Tracking"),
                                        breadcrumb(7, "app.lifecycle", state="active"),
                                        *(breadcrumb(second, "touch") for second in range(8, 20)),
                                        breadcrumb(20, "http", status_code=500),
                                        *(breadcrumb(second, "touch") for second in range(21, last + 1))])],
                sdk={"name": "sentry.cocoa", "version": version},
                contexts={"app": {"app_start_time": start, "in_foreground": True}})).splitlines()

        def taps(*seconds):
            return [f"      2026-12-14T00:00:{second:02d}Z  touch" for second in seconds]

        # Since 9.31.0, the SDK gives its start and breadcrumbs only to a report of the launch that sends it. A slow
        # launch is dated from before the app starts Sentry, so the breadcrumbs nearest it are the first.
        for mechanism in ("mx_app_launch_diagnostic", "mx_hang_diagnostic"):
            with self.subTest(mechanism=mechanism):
                own = shown(mechanism, "9.37.0")
                self.assertEqual(own[2:4], [
                    "    Time: from before Sentry started. The failure came before that, such as early in the launch, "
                    "or later if the report covers a longer period; the event can't tell which",
                    "    From when the report was made:  Sentry started 6 s after the event  App: foreground"])
                first = next(number for number, line in enumerate(own) if "Breadcrumbs: " in line)
                self.assertEqual(own[first:], [
                    "    Breadcrumbs: 35, 1 failed request, from the launch that failed, up to when the report was "
                    "made; the first 5 and the last 10, with 1 failed request from between them, leaving out 19",
                    "      2026-12-14T00:00:06Z  started  Breadcrumb Tracking",
                    "      2026-12-14T00:00:07Z  app.lifecycle  state=active", *taps(8, 9, 10),
                    "      2026-12-14T00:00:20Z  http  failed request  status_code=500", *taps(*range(31, 41)),
                    self.whole("breadcrumbs")])
                self.assertNotRegex("\n".join(own), "later launch|launched|doesn't place")
        few = shown("mx_app_launch_diagnostic", "9.37.0", last=20)
        self.assertEqual(few[-16:-14], [
            "    Breadcrumbs: 15, 1 failed request, from the launch that failed, up to when the report was made",
            "      2026-12-14T00:00:06Z  started  Breadcrumb Tracking"])
        self.assertNotIn("later launch", "\n".join(shown("mx_hang_diagnostic", "9.31.0", None)))

        # An older SDK adds those of whatever launch sends the report, as does an app that sends one itself. Only a
        # crash's is known to be a later one.
        for mechanism, version, state, crumbs in (
                ("MXCrashDiagnostic", "9.37.0", "From a later launch:", "from a later launch"),
                ("mx_hang_diagnostic", "9.30.3", "From after the event, perhaps a later launch:",
                 "perhaps from a later launch"),
                ("mx_hang_diagnostic", None, "From after the event, perhaps a later launch:",
                 "perhaps from a later launch")):
            with self.subTest(mechanism=mechanism, version=version):
                other = "\n".join(shown(mechanism, version))
                self.assertIn(f"    {state}  Sentry started 6 s after the event  App: foreground\n", other)
                self.assertIn(f", all after the event, {crumbs}; the first 5, leaving out 30\n", other)
                self.assertNotIn("Time: ", other)

    def test_breadcrumbs_without_a_request_dont_say_that_none_failed(self):
        def title(*crumbs):
            return self.digest(event("e1", [("breadcrumbs", crumbs)], dateCreated="2026-12-14T00:00:09Z")
                               ).partition("    Breadcrumbs: ")[2].splitlines()[0]

        fine = breadcrumb(2, "http", url="https://example.com", status_code=200)
        self.assertEqual(title(breadcrumb(1, "touch", level="error")), "1, no requests recorded")
        self.assertEqual(title(breadcrumb(1, "touch"), fine), "2, 0 failed requests")
        self.assertEqual(title({**fine, "category": "sync", "type": "http"}), "1, 0 failed requests")

    def test_a_breadcrumbs_time_keeps_its_zone(self):
        # Sentry gives the first form; a reader that takes a time without a zone as local time would look hours away.
        times = {"2026-12-14T00:00:01.500000Z": "2026-12-14T00:00:01Z", "2026-12-14T00:00:02": "2026-12-14T00:00:02Z",
                 "2026-12-14T02:00:03.25+02:00": "2026-12-14T02:00:03+02:00", None: "no time",
                 "soon\n" + "x" * 500: "soon " + "x" * 32 + "..."}
        shown = self.digest(event("e1", [("breadcrumbs", [
            {"timestamp": time, "category": "touch"} for time in times])], dateCreated="2026-12-14T00:00:09Z"))
        self.assertEqual(shown.partition("no requests recorded\n")[2].splitlines(),
                         [f"      {time}  touch" for time in times.values()])

    def test_a_screens_breadcrumb_gives_its_title_and_not_its_window(self):
        # Sentry's SDK adds these to every screen, as strings, the title last.
        screen = {"screen": "NavigationStackHostingController<AnyView>", "beingPresented": "false",
                  "is_window_rootViewController": "false", "parentViewController": "UIKitNavigationController",
                  "window": "<UIWindow: 0x0000000105954000; opaque = true>", "window_isKeyWindow": "true",
                  "window_windowLevel": "0.000000", "title": "Up Next"}
        shown = self.digest(event("e1", [("breadcrumbs", [
            breadcrumb(1, "ui.lifecycle", **screen),
            breadcrumb(2, "ui.lifecycle", **{**screen, "beingPresented": "true", "parentViewController": None,
                                             "is_window_rootViewController": "true"}),
            breadcrumb(3, "app.window", window="main", beingPresented="false")])],
            dateCreated="2026-12-14T00:00:09Z"))
        self.assertEqual(shown.partition("no requests recorded\n")[2], """\
      2026-12-14T00:00:01Z  ui.lifecycle  screen=NavigationStackHostingController<AnyView> \
parentViewController=UIKitNavigationController title=Up Next
      2026-12-14T00:00:02Z  ui.lifecycle  screen=NavigationStackHostingController<AnyView> beingPresented=true \
is_window_rootViewController=true title=Up Next
      2026-12-14T00:00:03Z  app.window  window=main beingPresented=false
""")
        saved = json.loads((self.digested / "event_e1.json").read_text())
        self.assertEqual(saved["entries"][0]["data"]["values"][0]["data"], screen)

    def test_the_digest_gives_the_values_of_the_contexts_the_app_added(self):
        shown = self.digest(event("e1", contexts={
            "failure": {"error": "TimeoutError", "event": "catalog request\nfailed", "folded": 2, "retried": False,
                        "code": None, "request": {"path": "/secret"}, "attempts": [1, 2], "type": "default"},
            "log": {"tail": "x" * 200, "lines": 3}, "trace": {"op": "ui.load"}, "empty": {"type": "default"}}))
        self.assertEqual(shown.partition("    App contexts:\n")[2].partition("    Breadcrumbs")[0], f"""\
      failure: error=TimeoutError, event=catalog request failed, folded=2, retried=False, request, attempts
      log: tail={'x' * 97}..., lines=3
      empty
""")

    def test_an_events_digest_stays_short_whatever_the_event_holds(self):
        long = "x" * 5000
        meta = {f"{number}{long}": {"name": long} for number in range(50)}
        stacks = [{"frames": [frame(f"{side}{number}{long}", long, True, 1) for number in range(200)]}
                  for side in ("exception", "thread")]
        shown = self.digest(
            event("e1", [("exception", [{"type": long, "value": long, "mechanism": {"type": long, "meta": meta},
                                         "stacktrace": stacks[0]}] * 20),
                         ("threads", [{"id": long, "name": long, "crashed": True, "stacktrace": stacks[1]}]),
                         ("breadcrumbs", [breadcrumb(number, long, long, "error", **{
                             f"{key}{long}": long for key in range(20)}) for number in range(100)]
                          + [breadcrumb(100, "http", status_code="5" * 5000)])],
                  {"release": long, "git-commit-hash": long}, title=long, dist=long, dateCreated="2026-12-14T00:01:40Z",
                  contexts={f"{number}{long}": {f"{key}{long}": long for key in range(20)} for number in range(50)}))
        self.assertLess(len(shown), 17_000)
        self.assertIn("... 188 more frames, 188 in the app; for all: show_event.py --stack ", shown)
        self.assertIn("      ... 45 more\n    Breadcrumbs: 101, ", shown)
        self.assertIn("    Exceptions: 17 more", shown)

    def test_fetch_feedback_bundle_digests_the_breadcrumbs_before_the_report(self):
        endpoint = f"organizations/{ORG}/issues/2002/"
        crumbs = [breadcrumb(0, "http", method="POST", url="https://example.com/early", status_code=503, reason="down"),
                  breadcrumb(1, "http", level="error", method="GET", url="https://example.com/no-answer"),
                  breadcrumb(2, "http", method="GET", url="https://example.com/fine", status_code=200),
                  *(breadcrumb(number, "ui.lifecycle", screen=f"Screen{number}") for number in range(3, 17)),
                  breadcrumb(17, "http", "sent\r\x1b[31mred", method="PUT", url="https://example.com/late",
                             status_code="404")]
        self.write_sentry({"issues": {"2002": self.FEEDBACK}, "api": {
            endpoint + "events/?full=true&limit=1": [
                event("f1", [("breadcrumbs", crumbs)], dateCreated="2026-12-14T00:00:17Z")],
            endpoint + "activities/": {"activity": []}, endpoint + "notes/": [],
            f"projects/{ORG}/app-ios/events/f1/attachments/": []}})
        summary = self.helper("fetch_feedback_bundle.py", "2002", "--out", str(self.work / "bundle")).stdout
        self.assertIn("  User ID: none  Contact details: left\n", summary)
        digest = summary.partition("  Breadcrumbs: ")[2].partition("\n\nMessage:")[0].splitlines()
        self.assertEqual(digest[0], "18, 3 failed requests; the last 15, after 2 earlier failed requests, leaving out 1")
        self.assertEqual(digest[1:4], [
            "    2026-12-14T00:00:00Z  http  failed request  method=POST status_code=503 reason=down "
            "url=https://example.com/early",
            "    2026-12-14T00:00:01Z  http  failed request  method=GET url=https://example.com/no-answer",
            "    2026-12-14T00:00:03Z  ui.lifecycle  screen=Screen3"])
        self.assertEqual(digest[17], "    2026-12-14T00:00:17Z  http  failed request  sent [31mred  method=PUT "
                                     "status_code=404 url=https://example.com/late")
        self.assertEqual(digest[18:], [
            f"    For all: show_event.py --breadcrumbs {shlex.quote(str(self.work / 'bundle/event_f1.json'))}"])

    def test_an_item_whose_events_expired_keeps_what_sentry_still_holds(self):
        # Once its last event is gone, Sentry gives an item no lastSeen and counts none of its users.
        old = {"firstSeen": EXPIRED, "lastSeen": None, "userCount": 0,
               "firstRelease": {"version": "com.example.App@1.0+7"},
               "lastRelease": {"version": "com.example.App@1.1+9"}}
        endpoint = f"organizations/{ORG}/issues/2002/"
        rest = {endpoint + "events/?full=true&limit=1": [], endpoint + "activities/": {"activity": [{"type": "note"}]},
                endpoint + "notes/": [{"id": "1"}]}
        self.write_sentry({"issues": {"2002": dict(self.FEEDBACK, **old), "1001": dict(self.ISSUE, **old)},
                           "api": rest})
        bundle = self.work / "feedback"
        summary = self.helper("fetch_feedback_bundle.py", "2002", "--out", str(bundle)).stdout
        self.assertEqual(sorted(path.name for path in bundle.iterdir()),
                         ["activities.json", "events.json", "issue.json", "notes.json"])
        self.assertEqual(summary, f"""\
Feedback app-ios:2002 — APP-IOS-9
  Submitted: {EXPIRED}
  Release: com.example.App@1.0+7
  Event: expired from Sentry, with its attachments, breadcrumbs, user ID, tags, and contexts
  Contact details: left
  Activities: 1
  Notes: 1
  Output: {bundle}

Message:
> Line one
> [2Jline two
""")
        near = self.helper("search_related_errors.py", "--bundle", str(bundle), "--out", str(self.work / "near.json"),
                           code=1).stderr
        self.assertIn("the feedback's event expired from Sentry, and any errors near it with it", near)

        issue_out = self.work / "issue"
        summary = self.helper("fetch_issue_bundle.py", "1001", "--out", str(issue_out)).stdout
        self.assertIn("  Field events Sentry retains: 0  Users: 0\n    First seen: none  Last seen: none\n"
                      "  Sentry's lifetime events: 5\n"
                      "    First seen: 2026-01-05T00:00:00Z  Last seen: unknown\n", summary)
        self.assertIn("  Releases: first com.example.App@1.0+7, last com.example.App@1.1+9\n", summary)
        self.assertTrue(summary.endswith("\nRepresentative events: none, since every event expired from Sentry, with "
                                         "its stacks, breadcrumbs, tags, and attachments\n"), summary)
        self.assertEqual(sorted(path.name for path in issue_out.iterdir()),
                         ["counts.json", "events.json", "issue.json", "probe_counts.json"])
        # A search can match nothing for its own reasons, unless Sentry counts no events at all.
        self.assertIn("since every event expired from Sentry",
                      self.helper("fetch_issue_bundle.py", "1001", "--out", str(self.work / "narrowed"),
                                  "--event-query", "os:27").stdout)
        scope = {"query": "issue.id:1001 !has:diagnostic-run", "field": "count()",
                 "rows": [{"count()": 3, "count_unique(user)": 2, "min(timestamp)": "c", "max(timestamp)": "d"}]}
        self.write_sentry({"issues": {"1001": dict(self.ISSUE, **old)}, "explore": [scope]})
        filtered = self.helper("fetch_issue_bundle.py", "1001", "--out", str(self.work / "filtered"), "--event-query",
                               "os:27", code=1).stderr
        self.assertIn("no representative events matched the issue and the requested filters", filtered)
        self.assertNotIn("expired", filtered)
        self.assertIn("no representative events matched", self.helper(
            "fetch_issue_bundle.py", "1001", "--out", str(self.work / "unlisted"), code=1).stderr)

        # An item too new for its events to have expired has some that Sentry hasn't listed.
        new = {"firstSeen": datetime.now(timezone.utc).isoformat(), "lastSeen": None}
        self.write_sentry({"issues": {"2002": dict(self.FEEDBACK, **new), "1001": dict(self.ISSUE, **new)},
                           "api": rest})
        for helper, item in (("fetch_feedback_bundle.py", "2002"), ("fetch_issue_bundle.py", "1001")):
            missing = self.helper(helper, item, "--out", str(self.work / f"new-{item}"), code=1).stderr
            self.assertIn("too recent to have expired", missing)

    def test_a_related_errors_numeric_id_finds_its_tracking_issue(self):
        self.write_sentry({"explore": [{"query": "project:[app-ios,app-server] is:unhandled", "rows": [
            {"timestamp": "2026-12-16T03:10:00Z", "project": "app-ios", "issue": "APP-IOS-1", "issue.id": 1001,
             "title": "Crash"}]}]})
        printed = self.helper("search_related_errors.py", "--period", "7d", "--query", "is:unhandled", "--out",
                              str(self.work / "matches.json")).stdout
        found = re.search(r"  APP-IOS-1 \((\d+)\)  Crash  user.id=none", printed)
        self.assertIsNotNone(found, printed)
        self.assertIn("  #1  open  marker, not analyzed  Tracking",
                      self.helper("find_tracking_issues.py", "--issue", found[1]).stdout)

    def test_a_release_wide_search_says_the_event_has_no_user_id(self):
        bundle = self.work / "bundle"
        bundle.mkdir()
        (bundle / "events.json").write_text(json.dumps({"data": [event("f1", tags={"release": "1.0"})]}))
        printed = self.helper("search_related_errors.py", "--bundle", str(bundle), "--out",
                              str(self.work / "wide.json")).stdout
        self.assertIn("Query: release:1.0 (release-wide, since the event has no user ID)\n", printed)

    def test_a_search_near_feedback_gives_the_call_that_finds_metrickits_report(self):
        # MetricKit's report of the freeze the person wrote about is dated the day before, without a user. It has the
        # environment the app started with, not the one it had learned by the time of the feedback.
        tags = {"release": "com.example.App@1.0+7", "environment": "testflight"}
        scope, person = "release:com.example.App@1.0+7", "(!has:user.id OR user.id:u-1)"
        for number, (user, found, query) in enumerate((
                ({"id": "u-1"}, tags, f"{scope} {person}"), (None, tags, scope),
                # Without a release that a search can hold, the person's is all it can narrow to.
                ({"id": "u-1"}, {"release": "1.0 (7)"}, person))):
            with self.subTest(query=query):
                bundle = self.work / f"bundle {number}"
                bundle.mkdir()
                (bundle / "events.json").write_text(json.dumps({"data": [event("f1", tags=found, user=user)]}))
                self.write_sentry({"explore": [{
                    "query": f"project:[app-ios,app-server] {query}",
                    "period": "2026-12-12T00:00:00Z..2026-12-14T00:01:00Z",
                    "rows": [{"timestamp": "2026-12-13T02:00:00Z", "project": "app-ios", "issue": "APP-IOS-4",
                              "issue.id": 1004, "title": "MXHangDiagnostic"}]}]})
                printed = self.helper("search_related_errors.py", "--bundle", str(bundle), "--out",
                                      str(bundle / "related.json")).stdout
                self.assertIn("Matched 0 event(s)\nThis can miss MetricKit's report of a hang or crash, ", printed)
                call = shlex.split(re.search(r"freeze or a crash, also run:\n  (.+)\n", printed)[1])
                wider = self.run_command(*call).stdout
                self.assertIn("Matched 1 event(s)\n  2026-12-13T02:00:00Z  app-ios  APP-IOS-4 (1004)  MXHang", wider)
                self.assertNotIn("This can miss", wider)

    def test_the_helpers_cut_every_value_an_app_sets(self):
        long, endpoint = "x" * 5000, f"organizations/{ORG}/issues/2002/"
        tags = {key: long for key in ("release", "environment", "git-commit-hash", "device", "os")}
        self.write_sentry({
            "issues": {"2002": self.FEEDBACK, "1001": self.ISSUE}, "events": {"1001": [event("e1")]},
            "api": {endpoint + "events/?full=true&limit=1": [event("f1", tags=tags)],
                    endpoint + "activities/": {"activity": []}, endpoint + "notes/": [],
                    f"projects/{ORG}/app-ios/events/f1/attachments/": []},
            "explore": [{"query": "issue.id:1001 !has:diagnostic-run", "field": "release",
                         "rows": [{"release": long, "count()": 1}]},
                        {"query": "project:[app-ios,app-server] x", "rows": [
                            {"issue.id": 1001, "title": long, "user.id": long, "release": long, "screen": long}]}]})
        for helper, *args in (("fetch_feedback_bundle.py", "2002"), ("fetch_issue_bundle.py", "1001"),
                              ("search_related_errors.py", "--period", "7d", "--query", "x", "--tag", "screen")):
            printed = self.helper(helper, *args, "--out", str(self.work / f"cut-{helper}")).stdout
            self.assertIn("xxx...", printed)
            self.assertLess(max(map(len, printed.splitlines())), 1000, helper)

    def close(self, state, *args, code=0):
        """Run close_sentry_issue.py on an issue in the given state, whose "fake" configures the fake CLI instead."""
        fake = state.pop("fake", {})
        self.write_sentry({"issues": {"1001": dict(self.ISSUE, **state)},
                           "api": {f"organizations/{ORG}/issues/1001/activities/": {"activity": [
                               {"type": "set_resolved_in_commit", "data": {"commit": {"id": SHA}}}]}},
                           **fake})
        return self.helper("close_sentry_issue.py", "1001", *args, code=code)

    def saved(self):
        """Return the issue as the fake Sentry CLI left it."""
        return json.loads(self.sentry_state.read_text())["issues"]["1001"]

    def test_close_sentry_issue_records_each_mode_and_fails_without_readback(self):
        close = self.close
        resolved = close({"status": "resolved"}, "--commit", SHA).stdout
        self.assertEqual(resolved, f"Sentry issue 1001 is resolved in commit {SHA}.\n")
        self.assertEqual([call[:2] for call in self.calls(self.sentry_state)[-3:-1]],
                         [["issue", "unresolve"], ["issue", "resolve"]])
        self.assertIn(f"@commit:{REPO}@{SHA}", self.calls(self.sentry_state)[-2])
        rejected = close({"fake": {"reject_commit": True}}, "--commit", SHA)
        self.assertIn("resolved in the next release, because Sentry rejected", rejected.stdout)
        released = close({"fake": {"commit_release": "1.0+8"}}, "--commit", SHA).stdout
        self.assertIn("resolved in release 1.0+8, the first release that contains", released)
        self.assertIn("resolved in release 2.0.", close({}, "--release", "2.0").stdout)
        # Sentry leaves a resolved issue as it is, so one resolved plainly or in a commit is reopened first. One
        # resolved in a release stays, since a later next release would hide a failure in the releases between.
        for earlier, now in (({}, {"inNextRelease": True}), ({"inCommit": {"id": SHA}}, {"inNextRelease": True}),
                             ({"inRelease": "1.0"}, {"inRelease": "1.0"}), ({"inNextRelease": True},) * 2):
            output = close({"status": "resolved", "statusDetails": earlier}, "--next").stdout
            self.assertEqual(self.saved()["statusDetails"], now)
            self.assertIn("was already resolved in " if earlier == now else "is resolved in the next release", output)
        # A commit that named the issue, which Sentry shows only once the issue is resolved, holds back no later event.
        for mode in (["--release", "2.0"], ["--next"]):
            close({"linkedCommit": SHA}, *mode)
            self.assertNotIn("linkedCommit", self.saved())
        self.assertIn("is archived until it escalates", close({}, "--archive").stdout)
        already = close({"status": "ignored", "substatus": "archived_until_escalating"}, "--archive").stdout
        self.assertIn("was already archived", already)
        self.assertNotIn(["issue", "archive"], [call[:2] for call in self.calls(self.sentry_state)[-2:]])
        stuck = close({"fake": {"stuck": True}}, "--resolve", code=1).stderr
        self.assertIn("Sentry did not record the closure: issue 1001 reads status unresolved", stuck)
        self.assertIn("which sentryProjects doesn't list", close({"project": {"slug": "other"}}, "--next",
                                                                 code=1).stderr)
        self.assertIn("full 40-character", close({}, "--commit", "abc", code=2).stderr)
        self.assertIn("one of the arguments", close({}, code=2).stderr)

    def test_a_failed_sentry_command_reports_the_cli_s_error_and_not_its_hint(self):
        def failed(command, status, message):
            """Return what the helper prints when a CLI command fails with this message, and then the CLI's hint."""
            hint = ("If this took several tries or was hard to figure out, tell the Sentry CLI team why once you're "
                    'done: sentry cli feedback "<what you tried and what got in the way>"\n')
            return self.close({"fake": {"fail": {command: [status, message + hint]}}}, "--next", code=1).stderr

        missing = ("Error: Issue 1001 not found.\n\nTry:\n  sentry issue view example-org/1001\n\nOr:\n"
                   "  - If this is a short ID suffix, try: sentry issue view <project>-1001\n")
        self.assertEqual(failed("issue view", 23, missing),
                         "Error: sentry issue view failed: Error: Issue 1001 not found.\n")
        # As the CLI prints it when FORCE_COLOR asks for color.
        self.assertEqual(failed("issue view", 23, missing.replace("Error:", "\x1b[91mError:\x1b[39m")),
                         "Error: sentry issue view failed: Error: Issue 1001 not found.\n")
        # Some errors, such as a bad argument's, start with other words.
        self.assertEqual(failed("issue view", 252, "Reading the issue\nIssue ID is required.\n\n"),
                         "Error: sentry issue view failed: Issue ID is required.\n")
        self.assertEqual(failed("issue view", 1, ""), "Error: sentry issue view failed\n")
        # Only the CLI's own word that no one is signed in asks for a login.
        self.assertEqual(failed("auth status", 1, "Error: Can't open the local database.\n"),
                         "Error: sentry auth status failed: Error: Can't open the local database.\n")
        signed_out = self.close({"fake": {"auth": False}}, "--next", code=1).stderr
        self.assertIn("Sentry authentication is required: run sentry auth login", signed_out)
        self.assertIn("Error: Not authenticated. Run 'sentry auth login' first.", signed_out)

    def test_close_sentry_issue_keeps_a_service_failure_that_returns_from_staying_resolved(self):
        def changes():
            return [call[1] for call in self.calls(self.sentry_state)
                    if call[0] == "issue" and call[1] in ("resolve", "unresolve", "archive")]

        def closed(state, mode):
            output = self.close({"project": {"slug": "app-server"}, **state}, mode).stdout
            issue = self.saved()
            return output, issue["status"], issue["statusDetails"]

        for mode in (["--commit", SHA], ["--next"]):
            refused = self.close({"project": {"slug": "app-server"}}, *mode, code=1).stderr
            self.assertIn(f"{mode[0]} fits only the app's project, app-ios, the first of sentryProjects: in app-server",
                          refused)
            self.assertIn("--resolve", refused)
        self.assertEqual(changes(), [])
        plainly = ("Sentry issue 1001 is resolved.\n", "resolved", {})
        self.assertEqual(closed({}, "--resolve"), plainly)
        self.assertEqual(closed({}, "--archive"),
                         ("Sentry issue 1001 is archived until it escalates.\n", "ignored", {}))
        # A resolution in a commit or the next release, or a commit that named the issue, gives way to a plain one.
        for guard in ({"inCommit": {"id": SHA}}, {"inNextRelease": True}, {"inRelease": "abc"}):
            self.assertEqual(closed({"status": "resolved", "statusDetails": guard}, "--resolve"), plainly)
        self.assertEqual(closed({"linkedCommit": SHA}, "--resolve"), plainly)
        before = changes()
        self.assertEqual(closed({"status": "resolved"}, "--resolve"),
                         ("Sentry issue 1001 was already resolved.\n", "resolved", {}))
        self.assertEqual(changes(), before)

        # The app's project is the first the settings list, whatever its name.
        manifest_path = self.adopter / ".project-starter.json"
        original = manifest_path.read_text()
        self.addCleanup(manifest_path.write_text, original)
        manifest = json.loads(original)
        manifest["bundles"]["ios-app"] = dict(SETTINGS, sentryProjects=["app-server", "app-ios"])
        manifest_path.write_text(json.dumps(manifest))
        self.assertIn("fits only the app's project, app-server", self.close({}, "--next", code=1).stderr)
        self.assertIn("in the next release", closed({}, "--next")[0])


if __name__ == "__main__":
    unittest.main()
