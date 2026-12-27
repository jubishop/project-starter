"""Hold the ios-app bundle's Sentry analysis skills to the helpers they call, in a fixture adopter."""

from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_sentry import ORG, SHA, AdopterTests  # noqa: E402


class SkillTests(AdopterTests):
    """The helper calls that the analysis skills give, which agents make without reading a helper's help first."""

    VALUES = {"reference": "1001", "numeric-id": "1001", "slug": "app-ios:2002", "event-id": "e1", "id": "1001",
              "attachment": "MXDiagnosticPayload.json", "query": "os:27", "key": "screen", "n": "5", "depth": "3",
              "related numeric-id": "1003", "SHA": SHA, "VERSION": "com.example.App@1.0+8"}

    def modes(self, helper):
        """Return the modes that a helper's help explains, each with a placeholder for the value it takes."""
        shown = self.run_command(f".agents/scripts/sentry-cli/{helper}", "--help").stdout
        found = re.findall(r"(?m)^  (--[a-z]+)(?: ([A-Z]+))? {2,}\S", shown)
        self.assertGreater(len(found), 1, shown)
        return [mode + (f" <{value}>" if value else "") for mode, value in found]

    def calls_given(self, skill):
        """Return each helper call a skill gives, in a code span or a line of a sh block, as [helper, its arguments,
        the options that spans after it add, or that its help gives when the skill leaves its mode to that]."""
        text = (self.adopter / f".agents/skills/{skill}/SKILL.md").read_text()
        text = re.sub(r"```sh\n(.*?)```", lambda block: re.sub(r"(?m)^(.+)$", r"`\1`", block[1]), text, flags=re.S)
        given = []
        for span in re.findall(r"`([^`]+)`", re.sub(r"(?m)^```.*$", "", text)):
            call = re.fullmatch(r"(?:\.agents/scripts/sentry-cli/)?([a-z_]+\.py)\b(.*)", " ".join(span.split()))
            if call and (self.adopter / ".agents/scripts/sentry-cli" / call[1]).exists():
                given.append([call[1], call[2], []])
            elif span == "--help" and given:
                given[-1][2] += self.modes(given[-1][0])
            elif span.startswith("--") and span != "--help":
                given[-1][2].append(" ".join(span.split()))
        return given

    def test_each_helper_takes_the_calls_the_skills_give(self):
        named = set()
        for skill in ("analyze-sentry-issue", "analyze-sentry-feedback"):
            for helper, arguments, added in self.calls_given(skill):
                named.add(helper)
                for option in added or [""]:
                    call = f"{arguments} {option}".strip()
                    with self.subTest(skill=skill, helper=helper, call=call):
                        directory = Path(tempfile.mkdtemp(dir=self.work))
                        files = directory / "attachments/e1"
                        files.mkdir(parents=True)
                        (files / "MXDiagnosticPayload.json").write_text("{}")
                        (directory / "issue").mkdir()
                        (directory / "issue/event_e1.json").write_text("{}")
                        values = {**self.VALUES, "dir": shlex.quote(str(directory))}
                        filled = re.sub(r"<([^<>]+)>", lambda placeholder: values[placeholder[1]], call)
                        # A call that lacks an argument, or gives one the helper doesn't take, exits 2.
                        self.run_command(f".agents/scripts/sentry-cli/{helper}", *shlex.split(filled), code=(0, 1))
        self.assertEqual(named, {path.name for path in (self.adopter / ".agents/scripts/sentry-cli").glob("*.py")})


class ResolveTests(AdopterTests):
    """The helper that resolves the reference a triage starts from."""

    AUDIT_LOG = f"https://sentry.io/api/0/organizations/{ORG}/audit-logs/?event=issue.delete&per_page=100"
    ISSUE = {"id": "1001", "shortId": "APP-IOS-1", "status": "unresolved", "substatus": "regressed",
             "project": {"slug": "app-ios"}, "issueCategory": "error",
             "permalink": f"https://{ORG}.sentry.io/issues/1001/"}
    FEEDBACK = {**ISSUE, "id": "2002", "shortId": "APP-IOS-9", "status": "resolved", "substatus": None,
                "issueCategory": "feedback", "permalink": f"https://{ORG}.sentry.io/issues/2002/"}

    def resolve(self, kind, reference, code=0, **state):
        self.write_sentry({"issues": {"1001": self.ISSUE, "2002": self.FEEDBACK,
                                      "3001": {**self.ISSUE, "id": "3001", "project": {"slug": "elsewhere"}}}, **state})
        result = self.run_command(".agents/scripts/sentry-cli/resolve_sentry_reference.py", f"--{kind}", reference,
                                  code=code)
        return result.stderr if code else result.stdout

    def test_an_item_sentry_has_prints_its_ids_status_and_link(self):
        shown = f"Sentry issue APP-IOS-1 (1001) in app-ios: unresolved, regressed\n  {self.ISSUE['permalink']}\n"
        for reference in ("1001", "app-ios-1", f"https://{ORG}.sentry.io/issues/1001/?project=11&query=is%3Aunresolved"):
            self.assertEqual(self.resolve("issue", reference), shown)
        shown = f"Sentry feedback APP-IOS-9 (app-ios:2002): resolved\n  {self.FEEDBACK['permalink']}\n"
        for reference in ("2002", "app-ios:2002",
                          f"https://{ORG}.sentry.io/feedback/?feedbackSlug=app-ios%3A2002&project=11"):
            self.assertEqual(self.resolve("feedback", reference), shown)

    def test_an_item_of_another_kind_or_project_fails(self):
        self.assertEqual(self.resolve("feedback", "1001", code=1),
                         "Error: Sentry item 1001 is an error issue, which the analyze-sentry-issue skill analyzes\n")
        self.assertEqual(self.resolve("issue", "APP-IOS-9", code=1),
                         "Error: Sentry item 2002 is feedback, which the analyze-sentry-feedback skill analyzes\n")
        self.assertIn("belongs to elsewhere, which sentryProjects doesn't list", self.resolve("issue", "3001", code=1))
        self.assertIn("is in app-ios, not app-server", self.resolve("feedback", "app-server:2002", code=1))
        self.assertIn("names no error issue in app-ios, app-server", self.resolve("issue", "OTHER-1", code=1))

    def test_an_item_sentry_lacks_says_what_its_audit_log_shows(self):
        deleted = {"rows": [{"targetObject": 9009, "dateCreated": "2026-12-23T21:51:16Z", "note": "Another item"},
                            {"targetObject": 9001, "dateCreated": "2026-12-22T21:51:16Z",
                             "note": "Deleted issue 9001 for\nproject app-ios"}]}
        log = {"api": {self.AUDIT_LOG: deleted}}
        gone = "Deleted 2026-12-22T21:51:16Z: Deleted issue 9001 for project app-ios\n"
        self.assertEqual(self.resolve("issue", "9001", **log), "Sentry has no error issue 9001.\n  " + gone)
        self.assertEqual(self.resolve("feedback", "app-ios:9001", **log),
                         "Sentry has no feedback item app-ios:9001.\n  " + gone)
        self.assertEqual(self.resolve("issue", "9002", **log),
                         "Sentry has no error issue 9002.\n  Its audit log's newest 100 deletions don't name it, so it "
                         "most likely expired, as an item does about 90 days after its last event.\n")
        # Neither a request that fails nor one Sentry refuses says whether the item was deleted.
        for state in ({**log, "api_fail": ["audit-logs"]}, {**log, "api_status": {self.AUDIT_LOG: 403}},
                      {"api": {self.AUDIT_LOG: {}}}):
            shown = self.resolve("issue", "9001", **state)
            self.assertIn("  Its audit log couldn't be read, which says nothing of whether it was deleted: ", shown)
            self.assertNotIn("expired", shown)
        # The log names an item only by its numeric ID.
        self.assertIn("  Its audit log names deleted items only by numeric ID, ", self.resolve("issue", "APP-IOS-7", **log))
        # Any other failure isn't a missing item.
        self.assertEqual(self.resolve("issue", "9001", code=1, fail={"issue view": [1, "Error: No connection.\n"]}),
                         "Error: sentry issue view failed: Error: No connection.\n")


if __name__ == "__main__":
    unittest.main()
