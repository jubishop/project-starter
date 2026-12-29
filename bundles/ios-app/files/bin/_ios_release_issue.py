"""Track a failed bin/testflight in a GitHub issue of the app's repository, so an agent can fix what stopped it.

file() opens an issue, or comments on the open one that tracks the same failure, which a marker in its body names. The
repository may be public, so an issue leaves out email addresses and home folders and quotes no log beyond the errors
that the release and bin/check-ios report.
"""

from datetime import datetime, timedelta
import hashlib
import json
import re

import _ios_app as app
import _sentry

CHECK_RUNS = app.XCODE_OUTPUT / "check"
MARKER = "<!-- ios-app-release-failure: {} -->"
LABELS = ("bug", "p1")
TITLE_LIMIT = 110
# The most of an error, and of a check's findings, that an issue quotes, from the end, where the problems are.
QUOTE_LIMIT = 6000
EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
HOME = re.compile(r"/(?:Users|home)/[^/\s\"']+")
# What differs between two runs that fail alike: paths, commits, and numbers.
VARYING = re.compile(r"\S*/\S*/\S*|\b[0-9a-f]{7,40}\b|\d+")


def scrubbed(text):
    """Leave out of the text what a public repository shouldn't show."""
    return HOME.sub("~", EMAIL.sub("<email>", str(text).replace(f"{app.ROOT}/", ""))).strip()


def quoted(text):
    """Quote the end of the text as a code block, in which GitHub notifies no one and renders nothing."""
    text = text if len(text) <= QUOTE_LIMIT else "[…]\n" + text[-QUOTE_LIMIT:].partition("\n")[2]
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def headline(error):
    """The error's first sentence, for a title."""
    first = re.split(r"(?<=[.:;])\s", scrubbed(error).partition("\n")[0], maxsplit=1)[0].rstrip(".:; ")
    return first if len(first) <= TITLE_LIMIT else first[:TITLE_LIMIT].rpartition(" ")[0] + "…"


def failed_check(since):
    """The report of the newest bin/check-ios that failed since then, and its evidence folder, or None."""
    reports = []
    for path in CHECK_RUNS.glob("*/run.json"):
        try:
            report = json.loads(path.read_text())
            # A check on the second Mac is dated by its clock.
            if (report["result"] == "failed" and not report.get("stopped")
                    and datetime.fromisoformat(report["startedAt"]) >= since - timedelta(minutes=1)):
                reports.append((report["startedAt"], path.parent, report))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not reports:
        return None
    _, folder, report = max(reports, key=lambda found: found[0])
    return report, folder


def description(command, error, since, step, commit, version):
    now = datetime.now().astimezone()
    lines = [f"`{command}` failed on {now:%Y-%m-%d} at {now:%H:%M %Z}, releasing version {version} from {commit}. Its "
             f"last step was: {scrubbed(step)}", "", quoted(scrubbed(error))]
    found = failed_check(since)
    if found:
        report, folder = found
        lines += ["", "`bin/check-ios` found:", "",
                  quoted(scrubbed(report.get("detail") or report.get("error") or "It recorded no error.")), "",
                  f"Its logs and result bundles are in `{scrubbed(folder)}` of the checkout that ran the release, until "
                  "newer checks replace them, or until that checkout is removed, as bin/refresh-testflight's is."]
    return "\n".join(lines)


def file(command, error, since, step, commit, version):
    """File the failure, or add it to the open issue that tracks it, and return that issue's URL."""
    title = headline(error)
    marker = MARKER.format(hashlib.sha256(VARYING.sub("#", title).encode()).hexdigest()[:12])
    body = description(command, error, since, step, commit, version)
    # Only this login's issues count, since anyone can write a marker into an issue of a public repository.
    issues = json.loads(_sentry.gh("issue", "list", "--state", "open", "--author", "@me", "--limit", "1000", "--json",
                                   "url,body"))
    tracking = next((issue["url"] for issue in issues if marker in issue["body"]), None)
    if tracking:
        _sentry.gh("issue", "comment", tracking, "--body-file", "-", body=f"It failed this way again.\n\n{body}\n")
        return tracking
    known = {label["name"] for label in json.loads(_sentry.gh("label", "list", "--limit", "1000", "--json", "name"))}
    body += (f"\n\n## Done when\n\n- What stopped the release is fixed at its cause, a flaky test included.\n"
             f"- `{command}` releases the app again.\n\n{marker}\n")
    return _sentry.gh("issue", "create", "--title", f"Fix the failed TestFlight release: {title}", "--body-file", "-",
                      *(word for name in LABELS if name in known for word in ("--label", name)), body=body).strip()
