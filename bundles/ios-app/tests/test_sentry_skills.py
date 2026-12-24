"""Hold the ios-app bundle's Sentry analysis skills to the helpers they call, in a fixture adopter."""

from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_sentry import SHA, AdopterTests  # noqa: E402


class SkillTests(AdopterTests):
    """The helper calls that the analysis skills give, which agents make without reading a helper's help first."""

    VALUES = {"reference": "1001", "numeric-id": "1001", "slug": "app-ios:2002", "event-id": "e1", "id": "1001",
              "attachment": "MXDiagnosticPayload.json", "query": "os:27", "key": "screen", "n": "5", "depth": "3",
              "merge-commit-sha": SHA, "related numeric-id": "1003"}

    def calls_given(self, skill):
        """Return each helper call a skill gives, in a code span or a line of a sh block, as [helper, its arguments,
        the options that spans after it add]."""
        text = (self.adopter / f".agents/skills/{skill}/SKILL.md").read_text()
        text = re.sub(r"```sh\n(.*?)```", lambda block: re.sub(r"(?m)^(.+)$", r"`\1`", block[1]), text, flags=re.S)
        given = []
        for span in re.findall(r"`([^`]+)`", re.sub(r"(?m)^```.*$", "", text)):
            call = re.fullmatch(r"(?:\.agents/scripts/sentry-cli/)?([a-z_]+\.py)\b(.*)", " ".join(span.split()))
            if call and (self.adopter / ".agents/scripts/sentry-cli" / call[1]).exists():
                given.append([call[1], call[2], []])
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


if __name__ == "__main__":
    unittest.main()
