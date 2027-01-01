"""Test the starter in disposable repositories; no network or models."""

from contextlib import suppress
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from _hang_guard import HANG_GUARD

SOURCE = Path(__file__).resolve().parents[1] / "starter"


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="project starter tests ")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "main checkout"
        # The starter is the fixture: tests never depend on an adopter's documents.
        shutil.copytree(SOURCE, self.repo, ignore=shutil.ignore_patterns("__pycache__", ".cache"))
        self.tools = self.base / "fake tools"
        self.tools.mkdir()
        for name, target in (("python3", sys.executable), ("git", shutil.which("git"))):
            (self.tools / name).symlink_to(target)
        self.events = self.base / "events.jsonl"
        # CI's own GitHub Actions variables would describe this repository's run, not the fixture's.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_"))}
        self.env.update(PATH=str(self.tools), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        HOME=str(self.base / "home"),
                        PYTHONDONTWRITEBYTECODE="1", EVENTS=str(self.events), APPROVALS=str(self.base / "approvals.jsonl"),
                        OLD_HOOKS=str(self.base / "old-hooks.jsonl"), QMD_CONFIG_DIR="/wrong-config",
                        XDG_CACHE_HOME="/wrong-cache", INDEX_PATH="/wrong-index")
        self.tool("qmd", '''
import hashlib, json, os, subprocess, sys, time
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    if os.environ.get("BROKEN_QMD"):
        sys.exit(9)
    version = os.environ.get("QMD_TEST_VERSION", "2.1.0")
    revision = os.environ.get("QMD_TEST_REVISION", "test")
    if os.environ.get("QMD_TEST_GIT_VERSION"):
        revision = subprocess.check_output(
            ["git", "-C", str(Path(__file__).parent), "rev-parse", "--short", "HEAD"], text=True).strip()
    print(f"qmd {version} ({revision})")
    sys.exit(0)
record = {"command": sys.argv[1], "cwd": os.getcwd(),
          "config": os.environ["QMD_CONFIG_DIR"], "cache": os.environ["XDG_CACHE_HOME"],
          "index": os.environ["INDEX_PATH"], "arguments": sys.argv[2:],
          "variables": {name: os.environ[name] for name in ("QMD_FORCE_CPU", "GGML_METAL_DEVICES") if name in os.environ}}
record["collections"] = json.loads((Path(record["config"]) / "index.yml").read_text())["collections"]
if os.environ.get("REWRITE_QMD_CONFIG"):
    (Path(record["config"]) / "index.yml").write_text("models:\\n  embed: upstream-default\\n")
# As in a macOS sandbox that denies GPU access, where QMD_FORCE_CPU alone still starts Metal; "always" models a
# runtime where GGML_METAL_DEVICES=0 no longer avoids it.
metal_fails = os.environ.get("METAL_UNAVAILABLE") == "always" or (
    os.environ.get("METAL_UNAVAILABLE") and os.environ.get("GGML_METAL_DEVICES") != "0")
# node-llama-cpp's logger colors its lines, as chalk does, whenever FORCE_COLOR asks for color.
if os.environ.get("FORCE_COLOR", "0") not in ("0", "false"):
    metal_error = ("\\x1b[90m[node-llama-cpp]\\x1b[39m "
                   "\\x1b[31mggml_metal_init: error: failed to create command queue\\x1b[39m")
else:
    metal_error = "[node-llama-cpp] ggml_metal_init: error: failed to create command queue"
with open(os.environ["EVENTS"], "a") as stream:
    stream.write(json.dumps(record) + "\\n")
if sys.argv[1] in ("update", "embed", "cleanup"):
    time.sleep(float(os.environ.get("QMD_TEST_DELAY", "0.02")))
    end = time.monotonic() + HANG_GUARD
    while (sys.argv[1] == "cleanup" and Path(os.environ.get("CLEANUP_GATE", "/nonexistent")).exists()
           and time.monotonic() < end):
        time.sleep(0.01)
    if sys.argv[1] == "update" and os.environ.get("FAIL_UPDATE"):
        sys.exit(23)
    if sys.argv[1] == "embed" and metal_fails:
        # QMD hides the cursor just before its backend reports the error.
        print("\\x1b[?25l" + metal_error, flush=True)
        print("Failed to create any embedding context", file=sys.stderr)
        sys.exit(1)
    if sys.argv[1] == "embed" and os.environ.get("FAIL_EMBED"):
        sys.exit(24)
    if sys.argv[1] == "cleanup" and os.environ.get("FAIL_CLEANUP"):
        sys.exit(26)
    if not os.environ.get("NO_INDEX"):
        # Model QMD's content-addressed vectors by collection: replaced pages leave orphans until cleanup, and
        # a collection the configuration drops keeps its pages and vectors through update, embed, and cleanup.
        index = Path(record["index"])
        state = json.loads(index.read_text()) if index.exists() else {"documents": {}, "vectors": {}}
        documents, vectors = state["documents"], state["vectors"]
        if sys.argv[1] == "update":
            for name, collection in record["collections"].items():
                documents[name] = sorted(hashlib.sha256(path.read_bytes()).hexdigest()
                                         for path in Path(collection["path"]).glob(collection["pattern"])
                                         if path.is_file() and ".cache" not in path.parts)
        for name in documents:
            if sys.argv[1] == "embed":
                vectors[name] = sorted(set(vectors.get(name, [])) | set(documents[name]))
            elif sys.argv[1] == "cleanup":
                vectors[name] = sorted(set(vectors.get(name, [])) & set(documents[name]))
        index.write_text(json.dumps(state))
else:
    if os.environ.get("FAIL_QUERY"):
        print("partial results must not escape")
        sys.exit(25)
    if sys.argv[1] in ("vsearch", "query"):
        if metal_fails:
            # The backend reports the error on stderr, for query after a progress line QMD left unfinished, then
            # QMD exits 0 with no results or lexical results only.
            progress = "Expanding query..." if sys.argv[1] == "query" else ""
            sys.stderr.write(progress + metal_error + "\\n")
            sys.stderr.write("Failed to create any embedding context\\n")
        # QMD echoes the query and its expansions, or a structured query's lines, on stderr.
        lines = [line.strip() for line in sys.argv[2].splitlines() if line.strip()]
        if sys.argv[1] == "query" and all(line.startswith(("lex:", "vec:", "hyde:")) for line in lines):
            *echo, last = lines + ["Searching..."]
        else:
            *echo, last = sys.argv[2], "vec: how to fix " + sys.argv[2], "hyde: " + sys.argv[2]
        sys.stderr.write("".join("├─ " + line + "\\n" for line in echo) + "└─ " + last + "\\n")
    if os.environ.get("EDIT_DURING_QUERY"):
        with (Path.cwd() / "docs/README.md").open("a") as stream:
            stream.write("Changed during lookup.\\n")
    if sys.argv[1] == "status":
        state = json.loads(Path(record["index"]).read_text())
        record.update(documents=state["documents"], vectors=state["vectors"],
                      orphaned=sum(len(set(hashes) - set(state["documents"][name]))
                                   for name, hashes in state["vectors"].items()))
    print(os.environ.get("NO_RESULTS", json.dumps(record)))
''')
        self.tool("direnv", '''
import json, os, sys
from pathlib import Path
if sys.argv[1:] == ["status", "--json"]:
    print(json.dumps({"state": {"foundRC": {"allowed": int(os.environ.get("DIRENV_ALLOWED", "0")), "path": str(Path.cwd() / ".envrc")}}}))
elif sys.argv[1:] == ["version"]:
    print("2.37.1")
else:
    with open(os.environ["APPROVALS"], "a") as stream:
        stream.write(json.dumps(sys.argv[1:]) + "\\n")
''')
        self.tool("shellcheck", "import sys\nif sys.argv[1:] == ['--version']:\n    print('version: 0.11.0')\n")
        self.run_command("git", "init", "-b", "main")
        self.run_command("git", "config", "user.name", "Starter test")
        self.run_command("git", "config", "user.email", "test@example.invalid")

    def tool(self, name, body):
        """Write a fake Python tool whose code, body, can use HANG_GUARD."""
        path = self.tools / name
        path.write_text(f"#!{sys.executable}\nHANG_GUARD = {HANG_GUARD}\n{body}")
        path.chmod(0o755)

    def run_command(self, *args, root=None, extra=None, check=True, input=None):
        result = subprocess.run(args, cwd=root or self.repo, env=self.env | (extra or {}),
                                text=True, capture_output=True, input=input, timeout=HANG_GUARD)
        if check:
            self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def assert_document_references(self, text):
        """Guidance printed by the helpers must name pages and headings that exist in the starter."""
        references = re.findall(r"(docs/[\w/.-]+\.md)(?:#([\w-]+))?", text)
        self.assertTrue(references, text)
        for page, anchor in references:
            self.assertTrue((self.repo / page).is_file(), page)
            if anchor:
                headings = {re.sub(r"[^\w\- ]", "", line.lstrip("#").strip().lower()).replace(" ", "-")
                            for line in (self.repo / page).read_text().splitlines() if line.startswith("#")}
                self.assertIn(anchor, headings, page + "#" + anchor)

    def assert_defers_to_home_rule(self, result):
        """A failed lookup points to the home rule and the starter's repair steps; it never pauses for approval."""
        self.assertIn("~/AGENTS.md", result.stderr)
        self.assertIn("bin/doctor", result.stderr)
        self.assertNotIn("approv", result.stderr)
        self.assert_document_references(result.stderr)

    def assert_fails_naming(self, command, message):
        """The command fails, naming the problem and a starter page that explains it."""
        result = self.run_command(command, check=False)
        self.assertNotEqual(result.returncode, 0, (command, result.stdout, result.stderr))
        self.assertIn(message, result.stdout + result.stderr)
        self.assert_document_references(result.stdout + result.stderr)

    def records(self):
        return [json.loads(line) for line in self.events.read_text().splitlines()] if self.events.exists() else []

    def drain(self, root=None):
        self.run_command("bin/qmd-index", root=root)

    def commit(self):
        self.run_command("git", "add", ".")
        self.run_command("git", "commit", "-m", "Fixture")
        self.drain()

    def wait_for_command(self, count):
        deadline = time.monotonic() + HANG_GUARD
        while len(self.records()) < count:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def tree_state(self):
        result = {}
        for base in (self.repo / ".cache", self.repo / ".config", self.repo / "bin"):
            if base.exists():
                for path in base.rglob("*"):
                    if path.is_file():
                        stat = path.stat()
                        result[str(path)] = (stat.st_mtime_ns, stat.st_size, path.read_bytes())
        return result

    def test_fresh_copy_setup_from_subdirectory_and_search_routing(self):
        self.run_command("../bin/setup", root=self.repo / "docs")
        record = self.records()[0]
        self.assertEqual(record["cwd"], str(self.repo))
        self.assertEqual(record["index"], str(self.repo / ".cache/qmd/index.sqlite"))
        self.assertEqual(set(record["collections"]), {"readme", "memory", "docs", "foundation"})
        self.assertIn("context", record["collections"]["docs"])
        result = self.run_command("../bin/knowledge", "search", "reference", root=self.repo / "docs")
        self.assertEqual(json.loads(result.stdout)["index"], record["index"])
        result = self.run_command("git", "knowledge", "search", "reference", root=self.repo / "docs")
        self.assertEqual(json.loads(result.stdout)["index"], record["index"])
        self.assertEqual(self.env["XDG_CACHE_HOME"], "/wrong-cache")
        if (self.repo / ".envrc").exists():
            self.assertNotIn("export XDG_CACHE_HOME", (self.repo / ".envrc").read_text())

    def test_default_setup_needs_no_environment_file(self):
        self.assertFalse((self.repo / ".envrc").exists())
        self.run_command("bin/setup")
        self.assertFalse((self.repo / ".envrc").exists())
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["freshness"], "current")

    def test_qmd_configuration_writes_do_not_change_project_settings(self):
        self.env["REWRITE_QMD_CONFIG"] = "1"
        self.run_command("bin/setup")
        for command in ("search", "query"):
            result = self.run_command("bin/knowledge", command, "reference", "--json")
            self.assertEqual(set(json.loads(result.stdout)["collections"]),
                             set(json.loads((self.repo / ".config/knowledge.json").read_text())["collections"]))
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["freshness"], "current")
        self.drain()
        self.assertEqual([r["command"] for r in self.records()], ["update", "embed", "cleanup", "search", "query"])

    def test_lookup_recovers_configuration_rewritten_by_an_external_qmd(self):
        self.run_command("bin/setup")
        (self.repo / ".config/qmd/index.yml").write_text("models:\n  embed: upstream-default\n")
        result = self.run_command("bin/knowledge", "search", "reference", "--json")
        self.assertEqual(set(json.loads(result.stdout)["collections"]),
                             set(json.loads((self.repo / ".config/knowledge.json").read_text())["collections"]))
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["freshness"], "current")

    def test_repeat_setup_and_code_only_changes_skip_qmd_work(self):
        self.run_command("bin/setup")
        before = list(self.records())
        self.run_command("bin/setup")
        (self.repo / "app.py").write_text("print('new code')\n")
        self.drain()
        self.assertEqual(self.records(), before)

    def test_a_missing_qmd_fails_setup_refresh_and_doctor(self):
        (self.tools / "qmd").unlink()
        for command in ("bin/setup", "bin/qmd-index", "bin/doctor"):
            with self.subTest(command=command):
                self.assert_fails_naming(command, "QMD is required")
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)["last_refresh"]["status"],
                         "failed")

    def test_a_missing_direnv_fails_setup_and_doctor_only_in_a_checkout_with_an_environment_file(self):
        (self.tools / "direnv").unlink()
        self.run_command("bin/setup")
        self.run_command("bin/doctor")
        (self.repo / ".envrc").write_text("export APPLICATION_MODE=development\n")
        for command in ("bin/setup", "bin/prep-worktree", "bin/doctor"):
            with self.subTest(command=command):
                self.assert_fails_naming(command, "direnv is required")

    def test_a_missing_shellcheck_is_a_doctor_issue(self):
        self.run_command("bin/setup")
        self.run_command("bin/doctor")
        (self.tools / "shellcheck").unlink()
        self.assert_fails_naming("bin/doctor", "ShellCheck is required")

    def test_unrelated_git_revision_does_not_invalidate_search(self):
        self.env["QMD_TEST_REVISION"] = "abc1234"
        self.run_command("bin/setup")
        self.env["QMD_TEST_REVISION"] = "def5678"
        report = json.loads(self.run_command("bin/doctor", "--json").stdout)
        self.assertEqual(report["freshness"], "current")
        self.assertEqual(report["qmd_version"], "qmd 2.1.0 (def5678)")
        result = self.run_command("git", "knowledge", "search", "reference")
        self.assertNotIn("freshness", result.stderr)
        self.drain()
        self.assertEqual([r["command"] for r in self.records() if r["command"] in ("update", "embed")],
                         ["update", "embed"])

    def test_qmd_release_changes_still_require_refresh(self):
        self.env["QMD_TEST_REVISION"] = "abc1234"
        self.run_command("bin/setup")
        for version in ("2.1.1", "2.2.0-rc.1", "2.2.0-rc.2", "2.2.0+custom.1", "2.2.0+custom.2"):
            with self.subTest(version=version):
                self.env["QMD_TEST_VERSION"] = version
                report = json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)
                self.assertEqual(report["freshness"], "stale")
                initial = len(self.records())
                self.assertIn("freshness", self.run_command("bin/knowledge", "search", "reference").stderr)
                self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed", "cleanup", "search"])
                initial = len(self.records())
                self.drain()
                self.assertEqual(self.records()[initial:], [])
                self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["freshness"], "current")

    def test_hook_git_environment_does_not_change_qmd_version(self):
        # Reproduce a global QMD install nested inside an unrelated Git checkout.
        self.run_command("git", "init", "-b", "main", root=self.base)
        self.run_command("git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                         "commit", "--allow-empty", "-m", "Surrounding checkout", root=self.base)
        self.run_command("git", "commit", "--allow-empty", "-m", "Project checkout")
        self.env["QMD_TEST_GIT_VERSION"] = "1"
        self.run_command("bin/setup")
        hook_environment = {"GIT_DIR": str(self.repo / ".git"), "GIT_WORK_TREE": str(self.repo)}
        self.run_command("bin/qmd-index", "--force", extra=hook_environment)
        report = json.loads(self.run_command("bin/doctor", "--json").stdout)
        self.assertEqual(report["last_refresh"]["qmd_version"], report["qmd_version"])
        self.assertEqual(report["freshness"], "current")
        result = self.run_command("git", "knowledge", "search", "reference", extra=hook_environment)
        self.assertNotIn("freshness", result.stderr)

    def test_doctor_accepts_any_qmd_release_without_a_tested_pin(self):
        self.run_command("bin/setup")
        for version in ("2.1.0", "2.8.30", "3.0.0-rc.1", "9.0.0"):
            with self.subTest(version=version):
                report = json.loads(self.run_command("bin/doctor", "--json", extra={"QMD_TEST_VERSION": version},
                                                     check=False).stdout)
                self.assertNotIn("tested_qmd", report)
                self.assertFalse([item for item in report["notices"] if "tested" in item], report["notices"])

    def test_setup_runs_application_setup_after_foundation_setup(self):
        calls = self.base / "setup calls"
        application = self.repo / "bin/setup-application"
        application.write_text("#!" + sys.executable + "\nimport os, sys\n"
                               "from pathlib import Path\n"
                               "open(os.environ['SETUP_CALLS'], 'a').write(os.getcwd() + ' ' + str(Path('.cache/qmd/state.json').is_file()) + '\\n')\n"
                               "sys.exit(int(os.environ.get('SETUP_EXIT', '0')))\n")
        self.env["SETUP_CALLS"] = str(calls)
        application.chmod(0o644)
        result = self.run_command("bin/setup", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bin/setup-application must be executable", result.stderr)
        self.assertFalse(calls.exists())
        application.chmod(0o755)
        self.run_command("bin/setup")
        self.assertEqual(calls.read_text(), str(self.repo) + " True\n")
        self.assertNotEqual(self.run_command("bin/setup", extra={"SETUP_EXIT": "4"}, check=False).returncode, 0)
        calls.unlink()
        with (self.repo / "docs/README.md").open("a") as stream:
            stream.write("\nChanged so setup must refresh.\n")
        self.assertNotEqual(self.run_command("bin/setup", extra={"FAIL_UPDATE": "1"}, check=False).returncode, 0)
        self.assertFalse(calls.exists(), "Application setup ran after a failed foundation setup")

    def test_installed_broken_qmd_is_not_reported_as_absent(self):
        result = self.run_command("bin/setup", extra={"BROKEN_QMD": "1"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        report = json.loads(self.run_command("bin/doctor", "--json", extra={"BROKEN_QMD": "1"}, check=False).stdout)
        self.assertTrue(any("installed" in message for message in report["issues"]))

    def test_doctor_is_read_only_and_detects_uncommitted_edits(self):
        self.run_command("bin/setup")
        before = self.tree_state()
        report = json.loads(self.run_command("bin/doctor", "--json").stdout)
        self.assertEqual(report["freshness"], "current")
        self.assertEqual(before, self.tree_state())
        with (self.repo / "docs/development-workflow.md").open("a") as stream:
            stream.write("\nUncommitted change.\n")
        report = json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)
        self.assertEqual(report["freshness"], "stale")
        result = self.run_command("bin/knowledge", "search", "change")
        self.assertIn("freshness", result.stderr)
        self.drain()
        self.run_command("bin/doctor")

    def test_refresh_log_sections_record_time_and_qmd_version(self):
        self.run_command("bin/setup")
        self.run_command("bin/qmd-index", "--force", extra={"QMD_TEST_VERSION": "2.2.0"})
        starts = [line for line in (self.repo / ".cache/qmd/index.log").read_text().splitlines()
                  if "Refresh started" in line]
        self.assertEqual(len(starts), 2)
        self.assertRegex(starts[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S* Refresh started with qmd 2\.1\.0")
        self.assertIn("qmd 2.2.0", starts[1])

    def test_missing_database_forces_rebuild(self):
        self.run_command("bin/setup")
        (self.repo / ".cache/qmd/index.sqlite").unlink()
        self.drain()
        self.assertEqual([r["command"] for r in self.records()], ["update", "embed", "cleanup"] * 2)

    def test_refresh_reclaims_vectors_of_replaced_pages(self):
        self.run_command("bin/setup")
        page = self.repo / "docs/README.md"
        page.write_text(page.read_text() + "\nReplacement guidance.\n")
        self.drain()
        self.assertEqual(json.loads(self.run_command("bin/knowledge", "status").stdout)["orphaned"], 0)
        cleanups = [r for r in self.records() if r["command"] == "cleanup"]
        self.assertTrue(cleanups)
        for record in cleanups:
            self.assertEqual(record["index"], str(self.repo / ".cache/qmd/index.sqlite"))
            self.assertEqual(Path(record["config"]).parent, self.repo / ".cache/qmd")

    def test_refresh_drops_the_pages_and_vectors_of_collections_the_configuration_no_longer_lists(self):
        self.run_command("bin/setup")
        source = self.repo / ".config/knowledge.json"
        original = json.loads(source.read_text())
        index = self.repo / ".cache/qmd/index.sqlite"
        (self.repo / "notes").mkdir()
        (self.repo / "notes/page.md").write_text("# Notes\n")

        def refresh(collections, failure=None):
            source.write_text(json.dumps(dict(original, collections=collections)))
            self.run_command("bin/qmd-index", extra={failure: "1"} if failure else None, check=not failure)

        def contents():
            status = json.loads(self.run_command("bin/knowledge", "status").stdout)
            return status["documents"], status["vectors"]

        collections = original["collections"]
        remaining = {name: value for name, value in collections.items() if name != "foundation"}
        state = self.repo / ".cache/qmd/state.json"
        for case, steps, earlier_release in (
                ("removed", [(remaining, None)], False),
                ("renamed", [(dict(remaining, shared=collections["foundation"]), None)], False),
                ("indexed only by a failed refresh",
                 [(dict(collections, notes={"path": "notes", "pattern": "**/*.md"}), "FAIL_EMBED"), (collections, None)],
                 False),
                ("removed after an earlier release's refresh", [(remaining, None)], True)):
            with self.subTest(case=case):
                refresh(collections)
                if earlier_release:
                    state.write_text(json.dumps({k: v for k, v in json.loads(state.read_text()).items() if k != "indexed"}))
                # A write-ahead log a crashed QMD left beside the index could be replayed into a new one.
                leftovers = [Path(str(index) + suffix) for suffix in ("-wal", "-shm")]
                for path in leftovers:
                    path.write_text("left by a crashed QMD")
                for step in steps:
                    refresh(*step)
                refreshed, left = contents(), [path.name for path in leftovers if path.exists()]
                index.unlink()
                self.drain()
                self.assertEqual(refreshed, contents())
                self.assertEqual(left, [])

    def test_lookup_during_cleanup_waits_for_verified_results(self):
        self.run_command("bin/setup")
        page = self.repo / "docs/README.md"
        page.write_text(page.read_text() + "\nReplacement guidance.\n")
        gate = self.base / "cleanup gate"
        gate.touch()
        initial = len(self.records())
        self.run_command("bin/qmd-index", "--background", extra={"CLEANUP_GATE": str(gate)})
        self.wait_for_command(initial + 3)
        process = subprocess.Popen(["bin/knowledge", "search", "reference"], cwd=self.repo, env=self.env,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                process.communicate(timeout=0.5)
        finally:
            gate.unlink()
            stdout, stderr = process.communicate(timeout=HANG_GUARD)
        self.assertEqual(process.returncode, 0, (stdout, stderr))
        self.assertEqual(json.loads(stdout)["command"], "search")
        self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed", "cleanup", "search"])

    def test_lookups_refresh_uncommitted_changes_without_polluting_stdout(self):
        self.run_command("bin/setup")
        for command in ("search", "query", "vsearch", "get", "multi-get", "ls"):
            with self.subTest(command=command):
                note = self.repo / "docs/README.md"
                note.write_text(note.read_text() + "\nNew " + command + " guidance.\n")
                initial = len(self.records())
                result = self.run_command("bin/knowledge", command, "reference")
                self.assertEqual(json.loads(result.stdout)["command"], command)
                self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed", "cleanup", command])
                initial = len(self.records())
                self.run_command("bin/knowledge", command, "reference")
                self.assertEqual([r["command"] for r in self.records()[initial:]], [command])

    def test_lookup_refuses_failed_refresh_and_recovers_on_next_attempt(self):
        self.run_command("bin/setup")
        for failure in ("FAIL_UPDATE", "FAIL_EMBED", "FAIL_CLEANUP"):
            with self.subTest(failure=failure):
                note = self.repo / "docs/README.md"
                note.write_text(note.read_text() + "\nChanged.\n")
                initial = len(self.records())
                result = self.run_command("bin/knowledge", "search", "reference", extra={failure: "1"}, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("search", [r["command"] for r in self.records()[initial:]])
                self.assert_defers_to_home_rule(result)
                self.assertEqual(json.loads(self.run_command("bin/knowledge", "search", "reference").stdout)["command"], "search")

    def test_lookup_repairs_missing_database_and_changed_configuration(self):
        self.run_command("bin/setup")
        for missing in (".cache/qmd/index.sqlite", ".config/qmd/index.yml"):
            with self.subTest(missing=missing):
                (self.repo / missing).unlink()
                self.run_command("bin/knowledge", "search", "reference")
                self.assertTrue((self.repo / missing).is_file())
        source = self.repo / ".config/knowledge.json"
        config = json.loads(source.read_text())
        config["collections"]["docs"]["context"]["/"] = "Updated collection"
        source.write_text(json.dumps(config))
        record = json.loads(self.run_command("bin/knowledge", "search", "reference").stdout)
        self.assertEqual(record["collections"]["docs"]["context"]["/"], "Updated collection")

    def test_lookup_requires_database_after_successful_refresh(self):
        self.run_command("bin/setup")
        (self.repo / ".cache/qmd/index.sqlite").unlink()
        initial = len(self.records())
        result = self.run_command("bin/knowledge", "search", "reference", extra={"NO_INDEX": "1"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertNotIn("search", [r["command"] for r in self.records()[initial:]])

    def test_lookup_refresh_timeout_returns_no_results(self):
        self.run_command("bin/setup")
        self.run_command("git", "config", "knowledge.searchRefreshTimeout", "0.1")
        (self.repo / ".cache/qmd/index.sqlite").unlink()
        initial = len(self.records())
        result = self.run_command("bin/knowledge", "search", "reference", extra={"QMD_TEST_DELAY": "0.4"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("timed out", result.stderr)
        self.assertNotIn("search", [r["command"] for r in self.records()[initial:]])
        self.drain()
        self.run_command("bin/knowledge", "search", "reference")

    def test_lookup_discards_results_when_sources_change_or_qmd_fails(self):
        self.run_command("bin/setup")
        for failure in ("EDIT_DURING_QUERY", "FAIL_QUERY", "BROKEN_QMD"):
            with self.subTest(failure=failure):
                result = self.run_command("bin/knowledge", "search", "reference", extra={failure: "1"}, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assert_defers_to_home_rule(result)
                self.run_command("bin/knowledge", "search", "reference")

    def test_model_lookups_retry_on_the_cpu_when_metal_is_unavailable(self):
        for name in ("QMD_FORCE_CPU", "GGML_METAL_DEVICES", "FORCE_COLOR"):
            self.env.pop(name, None)
        self.run_command("bin/setup")
        cpu = {"QMD_FORCE_CPU": "1", "GGML_METAL_DEVICES": "0"}
        for command in ("vsearch", "query"):
            # node-llama-cpp colors its lines when FORCE_COLOR asks it to.
            for color in ({}, {"FORCE_COLOR": "1"}):
                with self.subTest(command=command, color=color):
                    initial = len(self.records())
                    result = self.run_command("bin/knowledge", command, "reference",
                                              extra={"METAL_UNAVAILABLE": "1", **color})
                    self.assertEqual(json.loads(result.stdout)["variables"], cpu)
                    self.assertEqual([(r["command"], r["variables"]) for r in self.records()[initial:]],
                                     [(command, {}), (command, cpu)])
                    self.assertIn("ggml_metal_init: error: failed to create command queue", result.stderr)
                    self.assertIn("retrying on the CPU", result.stderr)
        # A caller that chose either variable gets no retry, and a retry that fails on Metal too returns nothing.
        for extra, runs in (({"METAL_UNAVAILABLE": "1", "QMD_FORCE_CPU": "1"}, 1),
                            ({"METAL_UNAVAILABLE": "1", "GGML_METAL_DEVICES": "1"}, 1),
                            ({"METAL_UNAVAILABLE": "always"}, 2)):
            with self.subTest(extra=extra):
                initial = len(self.records())
                result = self.run_command("bin/knowledge", "vsearch", "reference", extra=extra, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("could not load its models on Metal", result.stderr)
                self.assert_defers_to_home_rule(result)
                self.assertEqual([r["command"] for r in self.records()[initial:]], ["vsearch"] * runs)

    def test_lookups_that_quote_a_metal_error_run_once(self):
        for name in ("QMD_FORCE_CPU", "GGML_METAL_DEVICES"):
            self.env.pop(name, None)
        self.run_command("bin/setup")
        error = "ggml_metal_init: error: failed to create command queue"
        # Neither results nor QMD's echo of a query and its expansions that quote a Metal error are one, even with the
        # backend's own prefix.
        for command, text in (("search", error), ("vsearch", error), ("vsearch", "[node-llama-cpp] " + error),
                              ("query", "why does " + error + " appear in the index log"),
                              ("query", "lex: " + error + "\nvec: how to fix " + error)):
            with self.subTest(command=command, text=text):
                initial = len(self.records())
                result = self.run_command("bin/knowledge", command, text)
                self.assertEqual(json.loads(result.stdout)["arguments"], [text])
                self.assertEqual([r["variables"] for r in self.records()[initial:]], [{}])
                self.assertNotIn("retrying", result.stderr)
                if command != "search":
                    self.assertIn("─ " + text.splitlines()[0], result.stderr)

    def test_a_search_for_several_words_that_finds_nothing_names_the_query_to_make_instead(self):
        self.run_command("bin/setup")
        # What QMD prints for no results in each format.
        for nothing, *options in (("No results found.",), ("[]", "--json"), ("<results></results>", "--format=xml"),
                                  ("docid,score,file,title,context,line,snippet", "--format", "csv"),
                                  ("", "--files")):
            for words in (["rotate the logs"], ["rotate", "logs"]):
                with self.subTest(options=options, words=words):
                    search = [*words, "-c", "docs", *options]
                    result = self.run_command("bin/knowledge", "search", *search, extra={"NO_RESULTS": nothing})
                    self.assertEqual(result.stdout, nothing + "\n")
                    (line,) = result.stderr.splitlines()
                    self.assertIn("every word", line)
                    query = shlex.split(line[line.index("bin/knowledge"):])
                    self.assertEqual(query, ["bin/knowledge", "query", *search, "--no-rerank"])
                    self.assertEqual(json.loads(self.run_command(*query).stdout)["command"], "query")
        for command, *arguments in (("search", "logs"), ("search", "-c", "docs", "logs", "-n", "5"),
                                    ("search", "--help"), ("query", "rotate the logs"), ("ls", "docs")):
            with self.subTest(command=command, arguments=arguments):
                result = self.run_command("bin/knowledge", command, *arguments, extra={"NO_RESULTS": "[]"})
                self.assertNotIn("every word", result.stderr)
        self.assertEqual(self.run_command("bin/knowledge", "search", "rotate the logs").stderr, "")

    def test_lookup_missing_tool_reports_failure_without_fallback(self):
        self.run_command("bin/setup")
        (self.tools / "qmd").unlink()
        result = self.run_command("bin/knowledge", "search", "reference", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("QMD is required", result.stderr)
        self.assertNotIn("without QMD", result.stderr)
        self.assert_defers_to_home_rule(result)

    def test_code_elsewhere_runs_the_engine_on_the_root_cache_and_configuration_it_passes(self):
        # A tool outside the checkout, such as home's knowledge search, imports the engine and passes its own paths.
        root, cache, config = self.base / "outside root", self.base / "outside cache", self.base / "outside config"
        note = root / "notes/guide.md"
        note.parent.mkdir(parents=True)
        note.write_text("# Guide\n\nOutside guidance.\n")
        self.run_command("git", "init", "-b", "main", root=root)
        config.mkdir()
        (config / "knowledge.json").write_text(json.dumps(
            {"schema_version": 1, "collections": {"notes": {"path": "notes", "pattern": "**/*.md"}}}))
        caller = self.base / "outside tool.py"
        caller.write_text(f'''
import json, sys
sys.path.insert(0, {str(self.repo / "bin")!r})
from _knowledge import Knowledge
class Outside(Knowledge):
    doctor_command, refresh_command, prepare_command = "tool doctor", "tool refresh", "tool refresh"
engine = Outside({str(root)!r}, cache={str(cache)!r}, config={str(config)!r},
                 worker=[sys.executable, __file__, "worker"])
command, arguments = sys.argv[1], sys.argv[2:]
try:
    if command == "worker":
        sys.exit(engine.worker(int(arguments[0])))
    if command == "refresh":
        sys.exit(engine.wait_for(engine.enqueue()))
    if command == "doctor":
        print(json.dumps(engine.diagnose_index()))
        sys.exit(0)
    sys.exit(engine.lookup(sys.argv[1:]))
except RuntimeError as error:
    sys.exit(str(error))
''')
        def tool(*args, **options):
            return self.run_command(sys.executable, "-B", str(caller), *args, root=self.base, **options)

        tool("refresh")
        self.assertEqual([r["command"] for r in self.records()], ["update", "embed", "cleanup"])
        for record in self.records():
            self.assertEqual((record["cwd"], Path(record["config"]).parent, record["cache"], record["index"]),
                             (str(root), cache / "qmd", str(cache), str(cache / "qmd/index.sqlite")))
            self.assertEqual(record["collections"], {"notes": {"path": str(root / "notes"), "pattern": "**/*.md"}})
        self.assertTrue((config / "qmd/index.yml").is_file())
        self.assertEqual(json.loads(tool("search", "guidance").stdout)["index"], str(cache / "qmd/index.sqlite"))
        self.assertTrue(tool("search", "outside guidance", extra={"NO_RESULTS": "[]"}).stderr.endswith(
            shlex.join([str(caller), "query", "outside guidance", "--no-rerank"]) + "\n"))
        # A stale index refreshes through the caller's own worker command before the lookup.
        note.write_text(note.read_text() + "Changed guidance.\n")
        initial = len(self.records())
        self.assertEqual(json.loads(tool("search", "guidance").stdout)["command"], "search")
        self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed", "cleanup", "search"])
        report = json.loads(tool("doctor").stdout)
        self.assertEqual((report["freshness"], report["collections"], report["index"], report["issues"]),
                         ("current", {"notes": str(root / "notes")}, str(cache / "qmd/index.sqlite"), []))
        result = tool("search", "guidance", extra={"FAIL_QUERY": "1"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run tool doctor and tool refresh.", result.stderr)
        # The engine's own checkout gains no index, cache, or QMD configuration.
        self.assertFalse((self.repo / ".cache").exists())
        self.assertFalse((self.repo / ".config/qmd").exists())

    def test_code_elsewhere_names_its_own_pages_and_settings_in_engine_messages(self):
        # The starter's pages and Git settings do not exist under another root, such as home's.
        root, cache = self.base / "outside root", self.base / "outside cache"
        root.mkdir()
        caller = self.base / "outside tool.py"
        caller.write_text(f'''
import json, sys
sys.path.insert(0, {str(self.repo / "bin")!r})
from _knowledge import Knowledge
class Outside(Knowledge):
    required_tools_page, models_page = "outside.md#tools", "outside.md#models"
    def setting(self, name):
        path = self.root / "settings.json"
        return json.loads(path.read_text()).get(name, "") if path.exists() else ""
    def setting_name(self, name):
        return name + " in settings.json"
try:
    sys.exit(Outside({str(root)!r}, cache={str(cache)!r}).lookup(["search", "guidance"]))
except (RuntimeError, ValueError) as error:
    sys.exit(str(error))
''')
        def failure():
            result = self.run_command(sys.executable, "-B", str(caller), root=self.base, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("docs/foundation", result.stderr)
            self.assertNotIn("knowledge.", result.stderr)
            return result.stderr

        models = cache / "qmd/models"
        models.mkdir(parents=True)
        self.assertIn("so it can link to the shared models; see outside.md#models", failure())
        models.rmdir()
        (self.tools / "qmd").unlink()
        self.assertIn("Restore it, or point qmdPath in settings.json at it; see outside.md#tools", failure())
        (root / "settings.json").write_text(json.dumps({"qmdPath": "missing-qmd"}))
        self.assertIn("qmdPath in settings.json is not executable: missing-qmd", failure())

    def test_preserve_existing_configured_and_default_hooks(self):
        for configured in (False, True):
            with self.subTest(configured=configured):
                directory = self.repo / ("existing-hooks" if configured else ".git/hooks")
                directory.mkdir(exist_ok=True)
                hook = directory / "post-commit"
                hook.write_text("#!/bin/sh\nexit 0\n")
                hook.chmod(0o755)
                if configured:
                    self.run_command("git", "config", "core.hooksPath", "existing-hooks")
                result = self.run_command("bin/setup", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Existing hooks preserved", result.stderr)
                self.assert_document_references(result.stderr)
                setting = self.run_command("git", "config", "--get", "core.hooksPath", check=False).stdout.strip()
                self.assertEqual(setting, "existing-hooks" if configured else "")
                self.assertEqual(hook.read_text(), "#!/bin/sh\nexit 0\n")

    def test_another_checkouts_bundled_hooks_stay_active_in_every_checkout(self):
        # Checkouts share the clone's configuration, so one checkout's bin/hooks can serve them all.
        self.run_command("bin/setup")
        self.commit()
        shared = self.repo / "bin/hooks"
        self.run_command("git", "config", "core.hooksPath", str(shared))
        worktree = self.base / "linked checkout"
        self.run_command("git", "worktree", "add", "-b", "feature", str(worktree))
        self.drain(root=worktree)

        def setting():
            return self.run_command("git", "config", "--get", "core.hooksPath").stdout.strip()

        for root in (worktree, self.repo):
            with self.subTest(root=root.name):
                report = json.loads(self.run_command("bin/doctor", "--json", root=root).stdout)
                self.assertEqual((report["hooks_path"], report["issues"]), (str(shared), []))
                self.run_command("bin/setup", root=root)
                self.assertEqual(setting(), str(shared))
        # A hook there that differs from the checkout's own is not its bundled hook.
        (shared / "pre-push").write_text("#!/bin/sh\nexit 0\n")
        for command in ("bin/doctor", "bin/setup"):
            with self.subTest(command=command):
                result = self.run_command(command, root=worktree, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(shared) + ", another checkout's bin/hooks, differs from this checkout's for: pre-push",
                              result.stdout + result.stderr)
                self.assert_document_references(result.stdout + result.stderr)
                self.assertEqual(setting(), str(shared))
        # The same files outside the clone's checkouts are another project's hooks.
        other = self.base / "other clone/bin/hooks"
        shutil.copytree(SOURCE / "bin/hooks", other)
        self.run_command("git", "config", "core.hooksPath", str(other))
        self.assertIn("Bundled hooks are not active",
                      self.run_command("bin/doctor", root=worktree, check=False).stdout)
        result = self.run_command("bin/setup", root=worktree, check=False)
        self.assertIn("Existing hooks preserved", result.stderr)
        self.assertEqual(setting(), str(other))

    def test_external_hook_integration_preserves_behavior_arguments_and_stdin(self):
        hooks = self.repo / "custom hooks"
        hooks.mkdir()
        for event in ("post-checkout", "post-commit", "post-merge", "post-rewrite", "pre-push"):
            path = hooks / event
            path.write_text("#!" + sys.executable + '''
import json, os, subprocess, sys
from pathlib import Path
event = Path(__file__).name
payload = sys.stdin.read() if event in ("post-rewrite", "pre-push") else ""
with open(os.environ["OLD_HOOKS"], "a") as log:
    log.write(json.dumps({"event": event, "args": sys.argv[1:], "stdin": payload}) + "\\n")
subprocess.run([str(Path.cwd() / "bin/knowledge-hook"), event, *sys.argv[1:]], input=payload, text=True, check=True)
sys.exit(int(os.environ.get("OLD_HOOK_EXIT", "0")))
''')
            path.chmod(0o755)
        self.run_command("git", "config", "core.hooksPath", "custom hooks")
        self.run_command("git", "config", "knowledge.hooks", "external")
        self.assert_document_references(self.run_command("bin/setup").stdout)
        report = json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)
        self.assert_document_references("\n".join(report["issues"]))
        self.commit()
        head = self.run_command("git", "rev-parse", "HEAD").stdout.strip()
        stdin_file = self.base / "hook input"
        inputs = {"post-rewrite": "old new\n", "pre-push": "refs/heads/main " + head + " refs/heads/main " + "0" * 40 + "\n"}
        for event, args in (("post-checkout", ["1" * 40, "2" * 40, "1"]), ("post-commit", []), ("post-merge", ["0"]),
                            ("post-rewrite", ["amend"]), ("pre-push", ["origin", "/remote"])):
            stdin_file.write_text(inputs.get(event, ""))
            self.run_command("git", "hook", "run", "--to-stdin=" + str(stdin_file), event, "--", *args)
        self.drain()
        originals = {entry["event"]: entry for entry in map(json.loads, (self.base / "old-hooks.jsonl").read_text().splitlines())}
        self.assertEqual(originals["post-rewrite"]["args"], ["amend"])
        self.assertEqual(originals["post-rewrite"]["stdin"], "old new\n")
        self.assertEqual(originals["pre-push"]["stdin"], inputs["pre-push"])
        self.run_command("bin/doctor")
        # The forwarded pre-push refuses a push whose pages fail the document checks.
        (self.repo / "docs/broken.md").write_text("# Missing status\n")
        self.commit()
        stdin_file.write_text("refs/heads/main " + self.run_command("git", "rev-parse", "HEAD").stdout.strip() +
                              " refs/heads/main " + head + "\n")
        result = self.run_command("git", "hook", "run", "--to-stdin=" + str(stdin_file), "pre-push", "--",
                                  "origin", "/remote", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("docs/broken.md: missing frontmatter", result.stderr)
        result = self.run_command("git", "hook", "run", "post-commit", extra={"OLD_HOOK_EXIT": "7"}, check=False)
        self.assertEqual(result.returncode, 7)
        self.drain()
        self.assertEqual(self.run_command("git", "config", "--get", "core.hooksPath").stdout.strip(), "custom hooks")

    def test_pre_push_hook_checks_the_pushed_revision_when_the_push_changes_markdown(self):
        remote = self.base / "remote.git"
        self.run_command("git", "init", "--bare", "-b", "main", str(remote))
        self.run_command("git", "remote", "add", "origin", str(remote))
        self.addCleanup(self.drain)
        self.run_command("bin/setup")
        self.commit()
        self.run_command("git", "push", "--set-upstream", "origin", "main")

        def remote_main():
            return self.run_command("git", "rev-parse", "main", root=remote).stdout.strip()

        def refused(*args):
            before = remote_main()
            result = self.run_command("git", "push", *args, check=False)
            self.assertNotEqual(result.returncode, 0, result.stderr)
            self.assertEqual(remote_main(), before)
            return result.stderr

        # The index links a page left out of the commit: the working tree passes, the pushed revision fails.
        page = self.repo / "docs/probe.md"
        page.write_text("---\nstatus: current\n---\n\n# Probe\n")
        with (self.repo / "docs/README.md").open("a") as stream:
            stream.write("\n- [Probe](probe.md)\n")
        self.run_command("bin/check", "--documents-only")
        self.run_command("git", "commit", "--all", "--message", "Link a page left out of the commit")
        self.assertIn("docs/README.md: missing link destination probe.md", refused())

        # Committing the page lets the push through, even with a broken draft left uncommitted.
        self.run_command("git", "add", "docs/probe.md")
        self.run_command("git", "commit", "--message", "Add the page")
        draft = self.repo / "docs/draft.md"
        draft.write_text("# A draft without metadata\n")
        self.assertNotEqual(self.run_command("bin/check", "--documents-only", check=False).returncode, 0)
        self.run_command("git", "push")
        self.assertEqual(remote_main(), self.run_command("git", "rev-parse", "HEAD").stdout.strip())
        draft.unlink()

        # Renaming a page away from Markdown changes Markdown.
        self.run_command("git", "mv", "docs/probe.md", "docs/probe.txt")
        self.run_command("git", "commit", "--message", "Rename the page")
        self.assertIn("docs/README.md: missing link destination probe.md", refused())

        # A push that changes no Markdown isn't checked, even on top of failing pages it didn't touch.
        self.run_command("git", "push", "--no-verify")
        (self.repo / "notes.txt").write_text("Not Markdown.\n")
        self.run_command("git", "add", "notes.txt")
        self.run_command("git", "commit", "--message", "Add notes")
        self.run_command("git", "push")

        # Git passes the local ref as typed, so a refspec naming a commit by its message holds spaces.
        (self.repo / "notes.txt").write_text("More notes.\n")
        self.run_command("git", "commit", "--all", "--message", "Add more notes")
        self.run_command("git", "push", "origin", ":/Add more notes:refs/heads/main")
        self.assertEqual(remote_main(), self.run_command("git", "rev-parse", "HEAD").stdout.strip())

        # A new branch is checked when a commit no remote-tracking branch holds changes Markdown.
        self.run_command("git", "push", "origin", "HEAD:refs/heads/same")
        (self.repo / "docs/README.md").write_text((self.repo / "docs/README.md").read_text() + "\nMore.\n")
        self.run_command("git", "commit", "--all", "--message", "Edit the index")
        self.assertIn("docs/README.md: missing link destination probe.md", refused("origin", "HEAD:refs/heads/edited"))
        self.assertIn("docs/README.md: missing link destination probe.md",
                      refused("origin", ":/Edit the index:refs/heads/by-message"))

        # Input the hook can't read still refuses the push.
        head = self.run_command("git", "rev-parse", "HEAD").stdout.strip()
        for line in ("refs/heads/main " + head + " refs/heads/main",
                     "refs/heads/main " + head + " refs/heads/main not-an-object",
                     "refs/heads/main not-an-object refs/heads/main " + head,
                     "refs/heads/main " + head + " " + "0" * 40):
            with self.subTest(line=line):
                result = self.run_command("bin/knowledge-hook", "pre-push", "origin", str(remote),
                                          input=line + "\n", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unexpected pre-push input: " + line, result.stderr)

    def test_pre_push_hook_checks_the_pushed_revision_when_the_push_changes_the_manifest(self):
        remote = self.base / "remote.git"
        self.run_command("git", "init", "--bare", "-b", "main", str(remote))
        self.run_command("git", "remote", "add", "origin", str(remote))
        self.addCleanup(self.drain)
        self.run_command("bin/setup")
        self.commit()
        self.run_command("git", "push", "--set-upstream", "origin", "main")
        manifest = self.repo / ".project-starter.json"

        def remote_main():
            return self.run_command("git", "rev-parse", "main", root=remote).stdout.strip()

        def push_manifest(value, *others, message):
            manifest.write_text(json.dumps(value))
            self.run_command("git", "add", ".project-starter.json", *others)
            self.run_command("git", "commit", "--message", message)
            return self.run_command("git", "push", check=False)

        def refused(result, error):
            self.assertNotEqual(result.returncode, 0, result.stderr)
            self.assertNotEqual(remote_main(), self.run_command("git", "rev-parse", "HEAD").stdout.strip())
            self.assertIn(error, result.stderr)
            self.assertIn("Fix what it names, commit, and push again.", result.stderr)

        # A manifest-only push whose override has no reason, or that records the wrong hash, is refused.
        local = self.repo / "bin/doctor"
        local.write_text(local.read_text() + "# local change\n")
        recorded = {"version": "1.2.3", "managed": {"bin/doctor": hashlib.sha256(b"upstream").hexdigest()}}
        refused(push_manifest(recorded | {"overrides": {"bin/doctor": ""}}, "bin/doctor", message="Override doctor"),
                ".project-starter.json: override for bin/doctor needs a reason")
        refused(push_manifest(recorded, message="Drop the override"),
                "bin/doctor: managed file differs from Project Starter 1.2.3")

        # A valid manifest lets the push through.
        recorded["managed"]["bin/doctor"] = hashlib.sha256(local.read_bytes()).hexdigest()
        self.assertEqual(push_manifest(recorded, message="Record the local doctor").returncode, 0)
        self.assertEqual(remote_main(), self.run_command("git", "rev-parse", "HEAD").stdout.strip())

        # Deleting the manifest is checked too, so failing pages already on the remote refuse it.
        (self.repo / "docs/broken.md").write_text("# Missing status\n")
        self.commit()
        self.run_command("git", "push", "--no-verify")
        self.run_command("git", "rm", "--quiet", ".project-starter.json")
        self.run_command("git", "commit", "--message", "Remove the manifest")
        refused(self.run_command("git", "push", check=False), "docs/broken.md: missing frontmatter")

        # Only the root manifest counts: a push that changes neither it nor Markdown skips the check.
        self.run_command("git", "reset", "--quiet", "--hard", "HEAD~1")
        (self.repo / "notes").mkdir()
        (self.repo / "notes/.project-starter.json").write_text("{}\n")
        self.run_command("git", "add", "notes")
        self.run_command("git", "commit", "--message", "Add notes")
        self.run_command("git", "push")

    def test_pre_push_hook_runs_the_project_pre_push_application_after_the_document_checks(self):
        remote = self.base / "remote.git"
        self.run_command("git", "init", "--bare", "-b", "main", str(remote))
        self.run_command("git", "remote", "add", "origin", str(remote))
        self.addCleanup(self.drain)
        calls = self.base / "pre-push calls"
        application = self.repo / "bin/pre-push-application"
        application.write_text("#!" + sys.executable + "\nimport json, os, sys\n"
                               "open(os.environ['PUSH_CALLS'], 'a').write(json.dumps({'args': sys.argv[1:], "
                               "'stdin': sys.stdin.read(), 'cwd': os.getcwd()}) + '\\n')\n"
                               "sys.exit(int(os.environ.get('PUSH_EXIT', '0')))\n")
        application.chmod(0o755)
        self.env["PUSH_CALLS"] = str(calls)
        self.run_command("bin/setup")
        self.commit()
        head = self.run_command("git", "rev-parse", "HEAD").stdout.strip()
        self.run_command("git", "push", "origin", "main")
        call = json.loads(calls.read_text())
        self.assertEqual(call["args"], ["origin", str(remote)])
        self.assertEqual(call["stdin"], "refs/heads/main " + head + " refs/heads/main " + "0" * 40 + "\n")
        self.assertEqual(Path(call["cwd"]).resolve(), self.repo.resolve())

        # Its failure refuses the push.
        (self.repo / "notes.txt").write_text("Not Markdown.\n")
        self.commit()
        result = self.run_command("git", "push", "origin", "main", extra={"PUSH_EXIT": "5"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.run_command("git", "rev-parse", "main", root=remote).stdout.strip(), head)

        # It runs only after the document checks pass, and must be executable.
        calls.unlink()
        (self.repo / "docs/broken.md").write_text("# Missing status\n")
        self.commit()
        self.assertIn("docs/broken.md", self.run_command("git", "push", "origin", "main", check=False).stderr)
        self.assertFalse(calls.exists())
        self.run_command("git", "rm", "--quiet", "docs/broken.md")
        self.commit()
        application.chmod(0o644)
        result = self.run_command("git", "push", "origin", "main", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bin/pre-push-application must be executable", result.stderr)
        self.assertFalse(calls.exists())

    def test_worktree_with_separate_git_directory_shares_only_models(self):
        (self.repo / ".envrc").write_text("export APPLICATION_MODE=development\n")
        metadata = self.base / "metadata" / "repository.git"
        metadata.parent.mkdir()
        self.run_command("git", "init", "--separate-git-dir", str(metadata))
        self.run_command("bin/setup")
        self.commit()
        worktree = self.base / "linked checkout"
        self.run_command("git", "worktree", "add", "-b", "feature", str(worktree))
        self.drain(root=worktree)
        self.assertEqual((self.repo / ".cache/qmd/models").resolve(), (worktree / ".cache/qmd/models").resolve())
        self.assertEqual((worktree / ".cache/qmd/models").resolve(), self.base / "home/.cache/qmd/models")
        self.assertFalse(os.path.samefile(self.repo / ".cache/qmd/index.sqlite", worktree / ".cache/qmd/index.sqlite"))
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json", root=worktree).stdout)["freshness"], "current")
        approvals = Path(self.env["APPROVALS"])
        before = approvals.read_text()
        (worktree / ".envrc").write_text("# Different environment\n")
        self.run_command("bin/prep-worktree", root=worktree)
        self.assertEqual(approvals.read_text(), before)
        (worktree / ".envrc").write_bytes((self.repo / ".envrc").read_bytes())
        self.run_command("bin/prep-worktree", root=worktree, extra={"DIRENV_ALLOWED": "1"})
        self.assertEqual(approvals.read_text(), before)
        self.run_command("git", "worktree", "remove", "--force", str(worktree))

    def test_new_worktree_runs_application_setup_without_stopping_git(self):
        calls = self.base / "setup calls"
        application = self.repo / "bin/setup-application"
        application.write_text("#!" + sys.executable + "\nimport os, sys\n"
                               "open(os.environ['SETUP_CALLS'], 'a').write(os.getcwd() + '\\n')\n"
                               "sys.exit(int(os.environ.get('SETUP_EXIT', '0')))\n")
        application.chmod(0o755)
        self.env["SETUP_CALLS"] = str(calls)
        self.run_command("bin/setup")
        self.commit()
        calls.unlink()
        worktree = self.base / "linked checkout"
        self.run_command("git", "worktree", "add", "-b", "feature", str(worktree))
        self.assertEqual(calls.read_text(), str(worktree) + "\n")
        # Switching branches in an existing checkout doesn't run it.
        self.run_command("git", "checkout", "-b", "other", root=worktree)
        self.assertEqual(calls.read_text(), str(worktree) + "\n")
        self.run_command("bin/prep-worktree", root=worktree)
        self.assertEqual(calls.read_text().splitlines(), [str(worktree)] * 2)
        self.assertNotEqual(self.run_command("bin/prep-worktree", root=worktree, extra={"SETUP_EXIT": "4"},
                                             check=False).returncode, 0)
        # A failed setup reports itself but still leaves Git a usable worktree.
        failed = self.base / "failed checkout"
        result = self.run_command("git", "worktree", "add", "-b", "failed", str(failed), extra={"SETUP_EXIT": "4"})
        self.assertIn("bin/setup-application", result.stderr)
        self.assertTrue((failed / "bin/check").is_file())
        self.drain(root=worktree)
        self.drain(root=failed)

    def test_unrelated_repositories_share_home_models_and_keep_local_indexes(self):
        self.run_command("bin/setup")
        models = self.base / "home/.cache/qmd/models"
        self.assertTrue(models.is_dir())
        (models / "existing.gguf").write_text("downloaded once")
        other = self.base / "unrelated project"
        shutil.copytree(self.repo, other, ignore=shutil.ignore_patterns(".git", ".cache", "qmd"))
        self.run_command("git", "init", "-b", "main", root=other)
        self.run_command("bin/setup", root=other)
        self.assertEqual((other / ".cache/qmd/models").resolve(), models)
        self.assertEqual((other / ".cache/qmd/models/existing.gguf").read_text(), "downloaded once")
        self.assertFalse(os.path.samefile(self.repo / ".cache/qmd/index.sqlite", other / ".cache/qmd/index.sqlite"))

    def test_setup_links_and_repairs_the_shared_models_but_stops_at_a_folder_in_their_place(self):
        local = self.repo / ".cache/qmd/models"
        models = self.base / "home/.cache/qmd/models"
        self.run_command("bin/setup")
        self.assertTrue(local.is_symlink())
        self.assertEqual(local.resolve(), models)
        # A broken link, or one to another folder, is repaired, and the other folder is left alone.
        elsewhere = self.base / "other models"
        elsewhere.mkdir()
        (elsewhere / "kept.gguf").write_text("kept")
        for target in (self.base / "missing", elsewhere):
            with self.subTest(target=target.name):
                local.unlink()
                local.symlink_to(target)
                self.run_command("bin/setup")
                self.assertEqual(local.resolve(), models)
        self.assertEqual((elsewhere / "kept.gguf").read_text(), "kept")
        # A folder there may hold models, so setup stops and deletes nothing.
        local.unlink()
        local.mkdir()
        (local / "existing.gguf").write_text("preserve")
        self.assert_fails_naming("bin/setup", str(local))
        self.assertFalse(local.is_symlink())
        self.assertEqual((local / "existing.gguf").read_text(), "preserve")
        self.assertIn("bin/prep-worktree", "\n".join(json.loads(
            self.run_command("bin/doctor", "--json", check=False).stdout)["issues"]))

    def test_burst_requests_coalesce_without_duplicate_qmd_pairs(self):
        self.run_command("bin/setup")
        self.events.unlink()
        (self.repo / ".cache/qmd/index.sqlite").unlink()
        processes = [subprocess.Popen([str(self.repo / "bin/qmd-index"), "--background"], cwd=self.repo,
                                      env=self.env | {"QMD_TEST_DELAY": "0.2"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(8)]
        for process in processes:
            output = process.communicate(timeout=HANG_GUARD)
            self.assertEqual(process.returncode, 0, output)
        self.drain()
        self.assertEqual([r["command"] for r in self.records()], ["update", "embed", "cleanup"])

    def test_lookup_waits_for_worker_lock_release_after_completed_refresh(self):
        self.run_command("bin/setup")
        document = self.repo / "docs/README.md"
        document.write_text(document.read_text() + "\nChanged reference.\n")
        gate = self.base / "release gate"
        gate.touch()
        ready = self.base / "worker releasing"
        shim = self.base / "os boundary"
        shim.mkdir()
        # Hold the OS unlock boundary after the worker records completion.
        (shim / "sitecustomize.py").write_text(f'''
import fcntl, os, sys, time
from pathlib import Path
original = fcntl.flock
def flock(file, operation):
    if "--worker" in sys.argv and operation == fcntl.LOCK_UN:
        Path(os.environ["RELEASE_READY"]).touch()
        end = time.monotonic() + {HANG_GUARD}
        while Path(os.environ["RELEASE_GATE"]).exists() and time.monotonic() < end:
            time.sleep(0.01)
    return original(file, operation)
fcntl.flock = flock
''')
        env = self.env | {"PYTHONPATH": str(shim), "RELEASE_READY": str(ready), "RELEASE_GATE": str(gate)}
        process = subprocess.Popen(["bin/knowledge", "search", "reference"], cwd=self.repo, env=env,
                                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + HANG_GUARD
            while not ready.exists():
                self.assertLess(time.monotonic(), deadline, "Worker never reached the unlock boundary")
                time.sleep(0.01)
            with self.assertRaises(subprocess.TimeoutExpired):
                process.communicate(timeout=0.5)
        finally:
            gate.unlink(missing_ok=True)
            stdout, stderr = process.communicate(timeout=HANG_GUARD)
        self.assertEqual(process.returncode, 0, (stdout, stderr))
        self.assertEqual(json.loads(stdout)["command"], "search")

    def test_edits_during_refresh_are_not_lost_without_another_hook(self):
        self.run_command("bin/setup")
        self.events.unlink()
        document = self.repo / "docs/development-workflow.md"
        document.write_text(document.read_text() + "\nFirst edit.\n")
        self.run_command("bin/qmd-index", "--background", extra={"QMD_TEST_DELAY": "0.3"})
        self.wait_for_command(1)
        document.write_text(document.read_text() + "\nSecond edit during refresh.\n")
        # Wait for the worker's own follow-up before enqueuing any foreground request.
        self.wait_for_command(4)
        self.drain()
        self.assertEqual([r["command"] for r in self.records()], ["update", "embed", "cleanup"] * 2)
        self.run_command("bin/doctor")

    def test_update_failure_skips_embed_and_releases_worker(self):
        result = self.run_command("bin/setup", extra={"FAIL_UPDATE": "1"}, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([r["command"] for r in self.records()], ["update"])
        report = json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)
        self.assertEqual(report["last_refresh"]["status"], "failed")
        self.run_command("bin/qmd-index", "--force")
        self.run_command("bin/doctor")

    def test_embed_retries_on_the_cpu_when_metal_is_unavailable(self):
        for name in ("QMD_FORCE_CPU", "GGML_METAL_DEVICES", "FORCE_COLOR"):
            self.env.pop(name, None)
        self.run_command("bin/setup", extra={"METAL_UNAVAILABLE": "1"})
        cpu = {"QMD_FORCE_CPU": "1", "GGML_METAL_DEVICES": "0"}
        self.assertEqual([(r["command"], r["variables"]) for r in self.records()],
                         [("update", {}), ("embed", {}), ("embed", cpu), ("cleanup", {})])
        log = (self.repo / ".cache/qmd/index.log").read_text()
        self.assertIn("ggml_metal_init: error: failed to create command queue", log)
        self.assertIn("Failed to create any embedding context", log)
        self.assertIn("retrying on the CPU", log)
        # The backend's colored lines count too.
        initial = len(self.records())
        self.run_command("bin/qmd-index", "--force", extra={"METAL_UNAVAILABLE": "1", "FORCE_COLOR": "1"})
        self.assertEqual([(r["command"], r["variables"]) for r in self.records()[initial:]],
                         [("update", {}), ("embed", {}), ("embed", cpu), ("cleanup", {})])
        # A caller that chose either variable, and an embed that fails without a Metal error, get no retry.
        for extra in ({"METAL_UNAVAILABLE": "1", "QMD_FORCE_CPU": "1"},
                      {"METAL_UNAVAILABLE": "1", "GGML_METAL_DEVICES": "1"}, {"FAIL_EMBED": "1"}):
            with self.subTest(extra=extra):
                initial = len(self.records())
                result = self.run_command("bin/qmd-index", "--force", extra=extra, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed"])

    def test_collection_config_changes_and_archive_edits(self):
        self.run_command("bin/setup")
        initial = len(self.records())
        archive = self.repo / "memory/archive"
        archive.mkdir(exist_ok=True)
        (archive / "old.md").write_text("# Excluded\n")
        self.drain()
        self.assertEqual(len(self.records()), initial)
        path = self.repo / ".config/knowledge.json"
        config = json.loads(path.read_text())
        config["collections"]["docs"]["context"]["/"] = "Changed description"
        path.write_text(json.dumps(config))
        self.drain()
        self.assertEqual(len(self.records()), initial + 3)

    def test_root_readme_is_indexed_without_other_markdown(self):
        self.run_command("bin/setup")
        readme = self.records()[0]["collections"]["readme"]
        self.assertEqual((readme["path"], readme["pattern"]), (str(self.repo), "README.md"))
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["document_counts"]["readme"], 1)
        initial = len(self.records())
        for name in ("NOTES.md", "AGENTS.md", "notes/README.md", "worktrees/feature/README.md"):
            page = self.repo / name
            page.parent.mkdir(parents=True, exist_ok=True)
            with page.open("a") as stream:
                stream.write("\n# Unindexed page\n")
        report = json.loads(self.run_command("bin/doctor", "--json").stdout)
        self.assertEqual((report["freshness"], report["document_counts"]["readme"]), ("current", 1))
        self.drain()
        self.assertEqual(len(self.records()), initial)
        with (self.repo / "README.md").open("a") as stream:
            stream.write("\nReadme-only guidance.\n")
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)["freshness"], "stale")
        self.drain()
        self.assertEqual([r["command"] for r in self.records()[initial:]], ["update", "embed", "cleanup"])
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["freshness"], "current")

    def test_missing_single_file_indexes_nothing_until_it_returns(self):
        readme = self.repo / "README.md"
        content = readme.read_text()
        readme.unlink()
        self.run_command("bin/setup")
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json").stdout)["document_counts"]["readme"], 0)
        readme.write_text(content)
        self.assertEqual(json.loads(self.run_command("bin/doctor", "--json", check=False).stdout)["freshness"], "stale")
        self.drain()
        report = json.loads(self.run_command("bin/doctor", "--json").stdout)
        self.assertEqual((report["freshness"], report["document_counts"]["readme"]), ("current", 1))

    def test_single_file_collections_need_one_markdown_name(self):
        path = self.repo / ".config/knowledge.json"
        original = path.read_text()
        for pattern in ("*.md", "**/README.md", "docs/README.md", ".hidden.md", "README.txt", None, ["README.md"]):
            with self.subTest(pattern=pattern):
                config = json.loads(original)
                config["collections"]["readme"]["pattern"] = pattern
                path.write_text(json.dumps(config))
                result = self.run_command("bin/setup", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("readme", result.stderr)
        self.assertEqual(self.records(), [])

    def test_only_full_check_runs_application_checks_after_foundation_checks(self):
        self.assertIn("no bin/check-application", self.run_command("bin/check", "--full").stdout)
        calls = self.base / "application calls"
        application = self.repo / "bin/check-application"
        application.write_text("#!" + sys.executable + "\nimport os, sys\n"
                               "open(os.environ['APP_CALLS'], 'a').write('called\\n')\n"
                               "sys.exit(int(os.environ.get('APP_EXIT', '0')))\n")
        self.env["APP_CALLS"] = str(calls)
        self.assertIn("Fast foundation checks passed", self.run_command("bin/check").stdout)
        self.run_command("bin/check", "--documents-only")
        self.assertFalse(calls.exists())
        application.chmod(0o644)
        result = self.run_command("bin/check", "--full", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bin/check-application must be executable", result.stderr)
        self.assertFalse(calls.exists())
        application.chmod(0o755)
        self.assertIn("Full foundation and application checks passed", self.run_command("bin/check", "--full").stdout)
        self.assertEqual(calls.read_text(), "called\n")
        self.assertNotEqual(self.run_command("bin/check", "--full", extra={"APP_EXIT": "3"}, check=False).returncode, 0)
        (self.repo / "docs/broken.md").write_text("# Missing status\n")
        calls.unlink()
        self.assertNotEqual(self.run_command("bin/check", "--full", check=False).returncode, 0)
        self.assertFalse(calls.exists())

    def test_full_check_reuses_a_recent_application_pass_for_the_same_clean_tree_and_environment(self):
        calls = self.base / "application calls"
        application = self.repo / "bin/check-application"
        application.write_text("#!" + sys.executable + "\nimport os, sys\n"
                               "open(os.environ['APP_CALLS'], 'a').write('called\\n')\n"
                               "sys.exit(int(os.environ.get('APP_EXIT', '0')))\n")
        application.chmod(0o755)
        self.env["APP_CALLS"] = str(calls)
        (self.repo / ".git/info/exclude").write_text(".venv/\n")
        self.commit()

        def runs(*args, reused=False, extra=None):
            result = self.run_command("bin/check", "--full", *args, extra=extra)
            self.assertIn("Full foundation and application checks passed", result.stdout)
            self.assertEqual("Reused the application checks that passed" in result.stdout, reused, result.stdout)
            return len(calls.read_text().splitlines())

        self.assertEqual(runs(), 1)
        self.assertEqual(runs(reused=True), 1)
        self.assertEqual(runs("--no-reuse"), 2)
        # A failed run records nothing and doesn't clear the earlier pass for another tree.
        self.assertNotEqual(self.run_command("bin/check", "--full", "--no-reuse", extra={"APP_EXIT": "3"},
                                             check=False).returncode, 0)
        self.assertEqual(runs(reused=True), 3)

        # Uncommitted changes always run, and a new tree runs once.
        with (self.repo / "docs/README.md").open("a") as stream:
            stream.write("\nAnother line.\n")
        self.assertEqual(runs(), 4)
        self.assertEqual(runs(), 5)
        self.commit()
        self.assertEqual(runs(), 6)
        self.assertEqual(runs(reused=True), 6)

        # A linked worktree at the same commit shares the record.
        worktree = self.base / "linked checkout"
        self.run_command("git", "worktree", "add", "-b", "feature", str(worktree))
        result = self.run_command("bin/check", "--full", root=worktree)
        self.assertIn("Reused the application checks that passed", result.stdout)

        # Installed packages are part of the environment.
        packages = self.repo / ".venv/lib/python3/site-packages"
        (packages / "example-1.0.dist-info").mkdir(parents=True)
        self.assertEqual(runs(), 7)
        self.assertEqual(runs(reused=True), 7)
        (packages / "example-1.0.dist-info").rename(packages / "example-2.0.dist-info")
        self.assertEqual(runs(), 8)

        # A pass older than 12 hours runs again.
        records = list(Path(self.run_command("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
                            .stdout.strip(), "project-starter/check-passes").glob("*.json"))
        self.assertTrue(records)
        for record in records:
            data = json.loads(record.read_text())
            data["passed_at"] = "2000-01-01T00:00:00+00:00"
            record.write_text(json.dumps(data))
        self.assertEqual(runs(), 9)

        # GitHub Actions runs them despite a pass and records none, since a self-hosted runner's checkout keeps .git.
        ci = {"GITHUB_ACTIONS": "true"}
        self.assertEqual(runs(reused=True), 9)
        self.assertEqual(runs(extra=ci), 10)
        with (self.repo / "docs/README.md").open("a") as stream:
            stream.write("\nOne more line.\n")
        self.commit()
        self.assertEqual(runs(extra=ci), 11)
        self.assertEqual(runs(), 12)

    def test_full_check_reruns_application_checks_when_a_variable_they_read_changes(self):
        # The application records the value it ran with, as a host's tests run only when a variable names its Python.
        calls = self.base / "application calls"
        application = self.repo / "bin/check-application"
        application.write_text("#!" + sys.executable + "\nimport os\n"
                               "open(os.environ['APP_CALLS'], 'a').write(os.environ.get('HOST_PYTHON', 'unset') + '\\n')\n")
        application.chmod(0o755)
        self.env["APP_CALLS"] = str(calls)
        for name in ("HOST_PYTHON", "UNLISTED"):
            self.env.pop(name, None)
        path = self.repo / ".config/knowledge.json"
        config = json.loads(path.read_text())
        config["checks"]["applicationEnvironment"] = ["HOST_PYTHON"]
        path.write_text(json.dumps(config))
        self.commit()

        def runs(reused=False, **variables):
            result = self.run_command("bin/check", "--full", extra=variables)
            self.assertIn("Full foundation and application checks passed", result.stdout)
            self.assertEqual("Reused the application checks that passed" in result.stdout, reused, result.stdout)
            return calls.read_text().splitlines()

        self.assertEqual(runs(), ["unset"])
        self.assertEqual(runs(reused=True), ["unset"])
        # A pass recorded with the variable unset doesn't stand for a run that sets it, or sets it otherwise.
        self.assertEqual(runs(HOST_PYTHON="/opt/python3.12"), ["unset", "/opt/python3.12"])
        self.assertEqual(runs(reused=True, HOST_PYTHON="/opt/python3.12"), ["unset", "/opt/python3.12"])
        self.assertEqual(runs(HOST_PYTHON="/opt/python3.13")[-1], "/opt/python3.13")
        self.assertEqual(runs(HOST_PYTHON="")[-1], "")
        self.assertEqual(runs()[-1], "unset")
        # A variable the project doesn't list leaves the pass reusable.
        self.assertEqual(len(runs(reused=True, UNLISTED="1")), 5)
        # The record keeps only a digest, since a listed value may be a secret.
        self.assertEqual(runs(HOST_PYTHON="private value")[-1], "private value")
        records = Path(self.run_command("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
                       .stdout.strip(), "project-starter/check-passes")
        self.assertTrue(list(records.glob("*.json")))
        for record in records.glob("*.json"):
            self.assertNotIn("private value", record.read_text())

        # A malformed list fails before the application checks run.
        for setting in ("HOST_PYTHON", ["HOST PYTHON"], [3], {"HOST_PYTHON": True}):
            with self.subTest(setting=setting):
                config["checks"]["applicationEnvironment"] = setting
                path.write_text(json.dumps(config))
                self.commit()
                result = self.run_command("bin/check", "--full", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("checks.applicationEnvironment", result.stderr)
                self.assertEqual(len(calls.read_text().splitlines()), 6)

    def test_every_stop_lets_each_layer_clean_up(self):
        # Ctrl-C and a closed terminal send their signal to the whole process group; another stop may reach one process.
        # The application notes each signal it gets, takes the first as its stop, and cleans up until it is released.
        note = ("import os, signal, sys, time\n"
                "def note(text):\n"
                "    with open(os.environ['STOP_EVENTS'], 'a') as stream:\n"
                "        stream.write(text + '\\n')\n")
        for name, text in (
                ("check-application", note +
                 "stops = []\n"
                 # A handler that raised could lose the note of a signal that another came right after.
                 "def stop(number, frame):\n"
                 "    stops.append(number)\n"
                 "    note(signal.Signals(number).name)\n"
                 "for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):\n"
                 "    signal.signal(number, stop)\n"
                 "end = time.monotonic() + " + str(HANG_GUARD) + "\n"
                 "note('started')\n"
                 "while not stops and time.monotonic() < end:\n"
                 "    time.sleep(0.02)\n"
                 "note('cleaning up')\n"
                 "while not os.path.exists(os.environ['STOP_RELEASE']) and time.monotonic() < end:\n"
                 "    time.sleep(0.02)\n"
                 "note('cleaned up')\n"),
                ("pre-push-application", note +
                 "sys.path.insert(0, 'bin')\n"
                 "import _checks\n"
                 "try:\n"
                 "    _checks.run_with_cleanup(['bin/check', '--full'], _checks.CLEANUP_SECONDS + 60)\n"
                 "finally:\n"
                 "    note('gate cleaned up')\n")):
            script = self.repo / "bin" / name
            script.write_text("#!" + sys.executable + "\n" + text)
            script.chmod(0o755)
        self.commit()
        # Each layer runs the one before it.
        layers = {"check": ["bin/check", "--full"], "push gate": ["bin/pre-push-application"],
                  "pre-push hook": ["bin/knowledge-hook", "pre-push", "origin", "url"]}
        # What the application gets from each stop. bin/check can't tell whether a SIGHUP reached it too.
        stops = ((signal.SIGINT, os.killpg, ["SIGINT"]), (signal.SIGHUP, os.killpg, ["SIGHUP", "SIGTERM"]),
                 (signal.SIGTERM, os.kill, ["SIGTERM"]), (signal.SIGHUP, os.kill, ["SIGTERM"]))
        # A run would inherit a signal this suite ignores, SIGHUP under nohup or SIGINT in a shell's background job; it
        # starts with the default for one handled here.
        for number, handler in ((signal.SIGHUP, lambda *_: None), (signal.SIGINT, signal.default_int_handler)):
            self.addCleanup(signal.signal, number, signal.signal(number, handler))

        def end(process):
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()

        def lines(events):
            return events.read_text().splitlines() if events.exists() else []

        def wait_for(process, events, wanted):
            deadline = time.monotonic() + HANG_GUARD
            while not set(wanted) <= set(lines(events)):
                self.assertIsNone(process.poll(), lines(events))
                self.assertLess(time.monotonic(), deadline, lines(events))
                time.sleep(0.02)

        # All at once, since each mostly waits.
        runs = []
        for layer, command in layers.items():
            for number, send, received in stops:
                name = layer + ", " + number.name + (" to its group" if send is os.killpg else " alone")
                events, release = self.base / (name + " events"), self.base / (name + " release")
                process = subprocess.Popen(
                    command, cwd=self.repo, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    text=True, env=self.env | {"STOP_EVENTS": str(events), "STOP_RELEASE": str(release)},
                    start_new_session=True)
                self.addCleanup(end, process)
                runs.append((name, layer, process, events, release, number, send, received))
        for _, _, process, events, _, number, send, _ in runs:
            wait_for(process, events, ["started"])
            send(process.pid, number)
        for _, _, process, events, _, _, _, received in runs:
            wait_for(process, events, ["cleaning up", *received])
        # Later stops change nothing: none that one process gets is passed on, and every layer ignores its own.
        for later, send in ((signal.SIGINT, os.kill), (signal.SIGTERM, os.kill), (signal.SIGHUP, os.kill),
                            (signal.SIGHUP, os.killpg)):
            for _, _, process, *_ in runs:
                send(process.pid, later)
            time.sleep(0.2)
        for name, layer, process, events, release, number, _, received in runs:
            with self.subTest(name):
                self.assertIsNone(process.poll())
                release.touch()
                _, errors = process.communicate(timeout=HANG_GUARD)
                self.assertCountEqual([line for line in lines(events) if line.startswith("SIG")], [*received, "SIGHUP"])
                self.assertEqual([line for line in lines(events) if not line.startswith("SIG")],
                                 ["started", "cleaning up", "cleaned up"] + ["gate cleaned up"] * (layer != "check"))
                self.assertEqual(process.returncode, -number if number == signal.SIGINT else 128 + number, errors)
                self.assertIn("Waiting for check-application to clean up.", errors)
        # A stopped run is no pass.
        self.assertFalse(list((self.repo / ".git/project-starter/check-passes").glob("*.json")))

    def test_a_command_that_outlasts_its_cleanup_time_is_killed(self):
        # A Ctrl-C may not have reached it, so it gets a SIGTERM first, with as long again to clean up.
        events = self.base / "command events"
        command = ("import os, signal, time\n"
                   "def note(text):\n"
                   "    with open(os.environ['APP_EVENTS'], 'a') as stream:\n"
                   "        stream.write(text + '\\n')\n"
                   "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
                   "signal.signal(signal.SIGTERM, lambda number, frame: note('SIGTERM'))\n"
                   "note('started')\n"
                   "while True:\n"
                   "    time.sleep(60)\n")
        # The command creates the events file before it writes to it, so the stop waits for its line.
        runner = ("import os, signal, sys, threading, time\n"
                  "from pathlib import Path\n"
                  "sys.path.insert(0, 'bin')\n"
                  "import _checks\n"
                  "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
                  "def stop():\n"
                  "    events = Path(os.environ['APP_EVENTS'])\n"
                  "    while not (events.exists() and 'started\\n' in events.read_text()):\n"
                  "        time.sleep(0.02)\n"
                  "    os.kill(os.getpid(), int(sys.argv[2]))\n"
                  "threading.Thread(target=stop).start()\n"
                  "try:\n"
                  "    _checks.run_with_cleanup([sys.executable, '-c', sys.argv[1]], 0.5)\n"
                  "except BaseException as error:\n"
                  "    print(repr(error), signal.getsignal(signal.SIGTERM) == signal.SIG_DFL)\n")
        for number, raised in ((signal.SIGINT, "KeyboardInterrupt()"), (signal.SIGTERM, "SystemExit(143)")):
            with self.subTest(number.name):
                result = self.run_command(sys.executable, "-c", runner, command, str(int(number)),
                                          extra={"APP_EVENTS": str(events)})
                self.assertEqual(result.stdout, raised + " True\n")
                self.assertEqual(events.read_text(), "started\nSIGTERM\n")
                events.unlink()

    def test_a_gate_with_a_longer_limit_outlasts_the_check_it_runs(self):
        # The application never ends by itself, so bin/check ends it at its own limit, shortened here, and the gate waits
        # for that: a gate with the same limit would end bin/check first and leave the application running.
        module = self.repo / "bin/_checks.py"
        module.write_text(module.read_text().replace("CLEANUP_SECONDS = 5 * 60\n", "CLEANUP_SECONDS = 0.5\n"))
        application, pid = self.repo / "bin/check-application", self.base / "application pid"
        application.write_text("#!" + sys.executable + "\nimport os, signal, time\n"
                               "for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):\n"
                               "    signal.signal(number, lambda *_: None)\n"
                               "with open(os.environ['APP_PID'] + '.new', 'w') as stream:\n"
                               "    stream.write(str(os.getpid()))\n"
                               "os.rename(stream.name, os.environ['APP_PID'])\n"
                               "end = time.monotonic() + " + str(HANG_GUARD) + "\n"
                               "while time.monotonic() < end:\n"
                               "    time.sleep(1)\n")
        application.chmod(0o755)
        self.commit()
        gate = ("import sys\n"
                "sys.path.insert(0, 'bin')\n"
                "import _checks\n"
                "_checks.run_with_cleanup(['bin/check', '--full'], " + str(HANG_GUARD) + ")\n")
        with subprocess.Popen([sys.executable, "-c", gate], cwd=self.repo, env=self.env | {"APP_PID": str(pid)},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
            deadline = time.monotonic() + HANG_GUARD
            while not pid.exists():
                self.assertIsNone(process.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            process.terminate()
            self.assertEqual(process.wait(timeout=HANG_GUARD), 128 + signal.SIGTERM)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.read_text()), signal.SIGKILL)

    def test_a_stop_while_the_command_starts_ends_it_too(self):
        # The command stops this process just before it begins, so an unstopped one would run on past the check's end. A
        # Ctrl-C may be lost on it then, so it gets a SIGTERM at once either way.
        command = "import time; time.sleep(10); print('ran to its end')"
        runner = ("import os, signal, sys\n"
                  "sys.path.insert(0, 'bin')\n"
                  "import _checks\n"
                  "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
                  "try:\n"
                  "    _checks.run_with_cleanup([sys.executable, '-c', sys.argv[1]],\n"
                  "                             preexec_fn=lambda: os.kill(os.getppid(), int(sys.argv[2])))\n"
                  "except BaseException as error:\n"
                  "    print(repr(error))\n")
        for number, raised in ((signal.SIGINT, "KeyboardInterrupt()"), (signal.SIGTERM, "SystemExit(143)")):
            with self.subTest(number.name):
                result = self.run_command(sys.executable, "-c", runner, command, str(int(number)))
                self.assertEqual(result.stdout, raised + "\n")

    def test_a_caller_that_ignores_later_stops_goes_on_ignoring_them(self):
        # As a push gate does that has something of its own to clean up once its bin/check --full has ended.
        command = "import os, signal, time; os.kill(os.getppid(), signal.SIGTERM); time.sleep(10)"
        runner = ("import os, signal, sys\n"
                  "sys.path.insert(0, 'bin')\n"
                  "import _checks\n"
                  "def stop(number, frame):\n"
                  "    signal.signal(number, signal.SIG_IGN)\n"
                  "    raise SystemExit(0)\n"
                  "signal.signal(signal.SIGTERM, stop)\n"
                  "try:\n"
                  "    _checks.run_with_cleanup([sys.executable, '-c', sys.argv[1]])\n"
                  "finally:\n"
                  "    os.kill(os.getpid(), signal.SIGTERM)\n"
                  "    print('cleaned up')\n")
        self.assertEqual(self.run_command(sys.executable, "-c", runner, command).stdout, "cleaned up\n")

    def test_nohup_keeps_a_check_running_past_its_closed_terminal(self):
        started, release = self.base / "started", self.base / "release"
        application = self.repo / "bin/check-application"
        application.write_text('#!/bin/sh\n: >"$STARTED"\nn=0\n'
                               f'until [ -e "$RELEASE" ] || [ $((n += 1)) -gt {HANG_GUARD * 20} ]; '
                               'do /bin/sleep 0.05; done\n')
        application.chmod(0o755)
        self.commit()
        self.addCleanup(signal.signal, signal.SIGHUP, signal.signal(signal.SIGHUP, signal.SIG_IGN))
        with subprocess.Popen(["bin/check", "--full"], cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=self.env | {"STARTED": str(started), "RELEASE": str(release)}, text=True) as process:
            try:
                deadline = time.monotonic() + HANG_GUARD
                while not started.exists():
                    self.assertIsNone(process.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                process.send_signal(signal.SIGHUP)
            finally:
                release.touch()
            output, _ = process.communicate(timeout=HANG_GUARD)
        self.assertEqual(process.returncode, 0, output)

    def test_fast_check_still_rejects_syntax_and_lint_errors(self):
        (self.repo / "tests").mkdir()
        for folder in (self.repo / "bin", self.repo / "tests"):
            with self.subTest(folder=folder):
                broken = folder / "invalid_syntax.py"
                broken.write_text("def broken(\n")
                self.run_command("bin/check", "--documents-only")
                result = self.run_command("bin/check", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid_syntax.py", result.stderr)
                broken.unlink()
        self.tool("shellcheck", "import sys\nprint('shell lint failed', file=sys.stderr)\nsys.exit(1)\n")
        self.run_command("bin/check", "--documents-only")
        result = self.run_command("bin/check", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("shell lint failed", result.stderr)

    def test_fast_check_lints_shell_scripts_in_bin_by_their_shebang(self):
        # The fake reports each file that holds "finding", with the dialect it was linted as.
        self.tool("shellcheck", '''
import os, sys
shell = sys.argv[1].removeprefix("--shell=")
found = [path for path in sys.argv[2:] if "finding" in open(path).read()]
for path in found:
    print(os.path.basename(path) + " has a " + shell + " finding", file=sys.stderr)
sys.exit(1 if found else 0)
''')
        script = self.repo / "bin/deploy"
        for shebang, shell in (("#!/usr/bin/env bash", "bash"), ("#!/bin/bash -e", "bash"),
                               ("#!/usr/bin/env -S bash -e", "bash"), ("#!/bin/sh", "sh"),
                               ("#!/usr/bin/env sh", "sh"), ("#!/bin/dash", "dash"), ("#!/bin/ksh", "ksh")):
            with self.subTest(shebang=shebang):
                script.write_text(shebang + "\necho $1  # finding\n")
                result = self.run_command("bin/check", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("deploy has a " + shell + " finding", result.stderr)
        # ShellCheck cannot lint these, so bin/check leaves them alone.
        for shebang in ("#!/usr/bin/env zsh", "#!/bin/bashful", "#!/usr/bin/env python3"):
            with self.subTest(shebang=shebang):
                script.write_text(shebang + "\n# finding\n")
                self.run_command("bin/check")
        script.write_text("#!/usr/bin/env bash\necho \"$1\"\n")
        self.run_command("bin/check")

    def test_fast_check_still_rejects_staged_whitespace(self):
        (self.repo / "whitespace.txt").write_text("trailing space \n")
        self.run_command("git", "add", "whitespace.txt")
        result = self.run_command("bin/check", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("trailing whitespace", result.stdout)

    def test_fast_check_rejects_whitespace_in_untracked_files(self):
        (self.repo / "fixture.txt").write_text("published trailing space \n")
        outside = self.repo / "outside"
        outside.mkdir()
        (outside / "kept.txt").write_text("kept\n")
        self.run_command("git", "add", ".")
        self.run_command("git", "commit", "-m", "Fixture")
        self.run_command("git", "update-ref", "refs/remotes/origin/main", "HEAD")
        self.run_command("git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        # A move that isn't staged yet keeps whitespace already on the default branch, which passes, as it will in CI.
        (self.repo / "fixture.txt").rename(self.repo / "moved.txt")
        # An embedded repository holds none of this repository's file content.
        self.run_command("git", "init", "--quiet", "nested")
        self.run_command("bin/check")
        index = self.repo / ".git/index"
        before = index.read_bytes()
        (self.repo / "new.service").write_text("[Unit]\n\n")
        result = self.run_command("bin/check", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("new.service:2: new blank line at EOF.", result.stdout)
        self.assertNotIn("moved.txt", result.stdout)
        self.assertEqual(index.read_bytes(), before)
        # Untracked files in a GitHub Actions job are its own steps' artifacts.
        self.run_command("bin/check", extra={"GITHUB_ACTIONS": "true"})
        # The starter's .gitignore ignores .cache.
        (self.repo / ".cache").mkdir(exist_ok=True)
        (self.repo / "new.service").rename(self.repo / ".cache/new.service")
        self.run_command("bin/check")
        # Outside a sparse checkout's patterns, an untracked file is still checked.
        self.run_command("git", "sparse-checkout", "set", "--no-cone", "/*", "!/outside/")
        outside.mkdir(exist_ok=True)
        (outside / "new.txt").write_text("trailing space \n")
        result = self.run_command("bin/check", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside/new.txt:1: trailing whitespace.", result.stdout)

    def test_fast_check_rejects_whitespace_committed_since_the_default_branch(self):
        (self.repo / "fixture.txt").write_text("published trailing space \n")
        self.run_command("git", "add", ".")
        self.run_command("git", "commit", "-m", "Fixture")
        # Before anything is fetched or pushed, every commit is the project's own change.
        result = self.run_command("bin/check", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fixture.txt:1: trailing whitespace", result.stdout)
        remote = self.base / "remote.git"
        self.run_command("git", "init", "--bare", "-b", "main", str(remote))
        self.run_command("git", "push", str(remote), "main")
        clone = self.base / "clone"
        self.run_command("git", "clone", str(remote), str(clone))
        for key, value in (("user.name", "Starter test"), ("user.email", "test@example.invalid")):
            self.run_command("git", "config", key, value, root=clone)
        # Content already on the default branch, such as a fixture, isn't the branch's change.
        self.run_command("bin/check", root=clone)
        self.run_command("git", "switch", "--create", "feature", root=clone)
        (clone / "change.txt").write_text("new trailing space \n")
        self.run_command("git", "add", "change.txt", root=clone)
        self.run_command("git", "commit", "-m", "Change", root=clone)
        result = self.run_command("bin/check", root=clone, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("change.txt:1: trailing whitespace", result.stdout)
        self.assertNotIn("fixture.txt", result.stdout)
        # A fix counts once it is in the working tree, as the other checks read it.
        (clone / "change.txt").write_text("fixed\n")
        self.run_command("bin/check", root=clone)
        # Without origin's default branch, as in CI's shallow checkout, only uncommitted changes are checked.
        self.run_command("git", "checkout", "--", "change.txt", root=clone)
        self.run_command("git", "remote", "set-head", "origin", "--delete", root=clone)
        self.run_command("bin/check", root=clone)

    def test_fast_check_reads_whitespace_since_a_github_actions_events_base(self):
        (self.repo / "fixture.txt").write_text("published trailing space \n")
        self.run_command("git", "add", ".")
        self.run_command("git", "commit", "-m", "Fixture")
        before = self.run_command("git", "rev-parse", "HEAD").stdout.strip()
        remote = self.base / "remote.git"
        self.run_command("git", "init", "--bare", "-b", "main", str(remote))
        self.run_command("git", "push", str(remote), "main")
        # GitHub checks out a pull request's merge into its base branch.
        for number, name, text in ((1, "change.txt", "new trailing space \n"), (2, "clean.txt", "clean\n")):
            self.run_command("git", "switch", "--create", "branch-" + name, "main")
            (self.repo / name).write_text(text)
            self.run_command("git", "add", name)
            self.run_command("git", "commit", "-m", "Change")
            self.run_command("git", "switch", "--detach", "main")
            self.run_command("git", "merge", "--no-ff", "-m", "Merge", "branch-" + name)
            self.run_command("git", "push", str(remote), "HEAD:refs/pull/%d/merge" % number)
        event = self.base / "event.json"

        def checkout(name, ref, *depth):
            """Check out ref as actions/checkout does, with remote-tracking branches only for full history and no origin/HEAD."""
            ci = self.base / name
            self.run_command("git", "init", "--quiet", str(ci))
            self.run_command("git", "remote", "add", "origin", str(remote), root=ci)
            branches = () if depth else ("+refs/heads/*:refs/remotes/origin/*",)
            self.run_command("git", "fetch", "--quiet", "--no-tags", *depth, "origin", *branches, "+" + ref + ":refs/remotes/checkout", root=ci)
            self.run_command("git", "checkout", "--quiet", "--detach", "refs/remotes/checkout", root=ci)
            return ci

        def github(name, **payload):
            event.write_text(json.dumps(payload))
            return {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": name, "GITHUB_EVENT_PATH": str(event),
                    "GITHUB_BASE_REF": "main" if name == "pull_request" else ""}

        pull_request = github("pull_request", number=1)
        result = self.run_command("bin/check", root=checkout("pull 1", "refs/pull/1/merge"), extra=pull_request, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("change.txt:1: trailing whitespace", result.stdout)
        self.assertNotIn("fixture.txt", result.stdout)
        # Whitespace already on the base branch passes.
        self.run_command("bin/check", root=checkout("pull 2", "refs/pull/2/merge"), extra=pull_request)
        shallow = checkout("shallow", "refs/pull/1/merge", "--depth=1")
        self.assertEqual(self.run_command("git", "rev-parse", "--is-shallow-repository", root=shallow).stdout.strip(), "true")
        result = self.run_command("bin/check", root=shallow, extra=pull_request, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("fetch-depth: 0", result.stderr)
        self.assert_document_references(result.stderr)
        # A push to the default branch is checked from the commit it replaced.
        self.run_command("git", "update-ref", "refs/heads/main", "refs/pull/1/merge", root=remote)
        pushed = checkout("push", "refs/heads/main")
        result = self.run_command("bin/check", root=pushed, extra=github("push", before=before), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("change.txt:1: trailing whitespace", result.stdout)
        self.assertNotIn("fixture.txt", result.stdout)
        # A push that created the branch, or rewrote history past what it replaced, checks only uncommitted changes.
        for replaced in ("0" * 40, "1" * 40):
            self.run_command("bin/check", root=pushed, extra=github("push", before=replaced))

    def test_check_rejects_unknown_or_combined_modes(self):
        for args in (("--unknown",), ("--full", "--documents-only"), ("--no-reuse",), ("--no-reuse", "--full"),
                     ("--help", "--full")):
            with self.subTest(args=args):
                result = self.run_command("bin/check", *args, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Usage:", result.stderr)

    def test_help_prints_usage_and_runs_nothing(self):
        # A page every check rejects shows that bin/check --help checks nothing.
        (self.repo / "memory/broken.md").write_text("# No frontmatter\n")
        for tool in ("bin/knowledge", "bin/qmd-index", "bin/doctor", "bin/setup", "bin/prep-worktree", "bin/check",
                     "bin/knowledge-hook"):
            for flag in ("-h", "--help"):
                with self.subTest(tool=tool, flag=flag):
                    result = self.run_command(tool, flag)
                    self.assertTrue(result.stdout.startswith("Usage: " + tool), result.stdout)
                    self.assertNotIn("passed", result.stdout)
                    self.assertEqual(result.stderr, "")
                    self.assert_document_references(result.stdout)
        self.assertEqual(self.records(), [])
        self.assertFalse((self.repo / ".cache").exists())
        self.assertEqual(self.run_command("git", "config", "--local", "--get-regexp",
                                          r"^(core\.hookspath|alias\.knowledge|knowledge\.)", check=False).stdout, "")

    def test_other_arguments_still_fail_with_usage(self):
        for command in (("bin/knowledge", "--unknown"), ("bin/knowledge", "--help", "search"),
                        ("bin/qmd-index", "--unknown"), ("bin/qmd-index", "-h", "--force"),
                        ("bin/doctor", "--unknown"), ("bin/doctor", "--help", "--json"), ("bin/setup", "--unknown"),
                        ("bin/prep-worktree", "--help", ".")):
            with self.subTest(command=command):
                result = self.run_command(*command, check=False)
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stderr.startswith("Usage: " + command[0]), result.stderr)
                self.assertEqual(result.stdout, "")
                if command[0] == "bin/knowledge":
                    self.assert_defers_to_home_rule(result)
        result = self.run_command("bin/knowledge-hook", "--unknown")
        self.assertTrue(result.stderr.startswith("Usage: bin/knowledge-hook"), result.stderr)
        self.assertIn("Knowledge hook failed; Git can continue.", result.stderr)
        # A lookup's own help still reaches QMD.
        result = self.run_command("bin/knowledge", "search", "--help")
        record = json.loads(result.stdout)
        self.assertEqual((record["command"], record["arguments"]), ("search", ["--help"]))

    def test_document_schema_names_and_index_coverage(self):
        self.run_command("bin/check", "--documents-only")
        page = self.repo / "memory/example.md"
        page.write_text('---\nname: wrong\ndescription: "A description: with punctuation."\ntype: reference\n---\n\n# Example\n')
        result = self.run_command("bin/check", "--documents-only", check=False)
        self.assertIn("must match", result.stderr)
        page.write_text(page.read_text().replace("name: wrong", "name: example"))
        result = self.run_command("bin/check", "--documents-only", check=False)
        self.assertIn("missing from", result.stderr)
        with (self.repo / "memory/README.md").open("a") as stream:
            stream.write("\n- [Example](example.md)\n")
        self.run_command("bin/check", "--documents-only")

    def test_readme_pages_need_a_link_from_the_index_outside_archives(self):
        # A README.md, such as a bundle's page, needs no frontmatter, but readers of the index must still reach it,
        # as must a README that only an unlinked README links.
        for relative in ("docs/service/README.md", "docs/service/details/README.md", "memory/topic/README.md"):
            (self.repo / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / relative).write_text("# " + relative + "\n")
        (self.repo / "docs/service/README.md").write_text("# Service\n\n- [Details](details/README.md)\n")
        result = self.run_command("bin/check", "--documents-only", check=False)
        for relative, index in (("docs/service/README.md", "docs/README.md"),
                                ("docs/service/details/README.md", "docs/README.md"),
                                ("memory/topic/README.md", "memory/README.md")):
            self.assertIn(relative + ": active page missing from " + index + " or a linked README index", result.stderr)
        with (self.repo / "docs/README.md").open("a") as stream:
            stream.write("\n- [Service](service/README.md)\n")
        with (self.repo / "memory/README.md").open("a") as stream:
            stream.write("\n- [Topic](topic/README.md)\n")
        # An archive's own README is no active page.
        (self.repo / "docs/archive").mkdir()
        (self.repo / "docs/archive/README.md").write_text("# Archive\n")
        self.run_command("bin/check", "--documents-only")

    def test_archived_pages_cannot_remain_in_active_indexes(self):
        archive = self.repo / "memory/archive"
        archive.mkdir(exist_ok=True)
        (archive / "incident.md").write_text("---\nname: incident\ndescription: Resolved incident.\ntype: project\nstatus: resolved\n---\n\n# Incident\n")
        with (self.repo / "memory/README.md").open("a") as stream:
            stream.write("\n- [Old incident](archive/incident.md)\n")
        result = self.run_command("bin/check", "--documents-only", check=False)
        self.assertIn("archived page in active index", result.stderr)

    def test_heading_anchors_spaces_parentheses_and_reference_links(self):
        page = self.repo / "docs/notes (v2).md"
        page.write_text("---\nstatus: current\n---\n\n# Notes\n\n## Details\n\n## Details\n\n<a id=\"explicit\"></a>\n")
        index = self.repo / "docs/README.md"
        with index.open("a") as stream:
            stream.write('\n- [Notes](<notes (v2).md#details-1>)\n- [Details][note]\n\n[note]: <notes (v2).md#explicit> "Reference"\n')
        self.run_command("bin/check", "--documents-only")
        index.write_text(index.read_text().replace("#details-1", "#missing"))
        self.assertIn("missing heading anchor", self.run_command("bin/check", "--documents-only", check=False).stderr)

    def test_unsupported_metadata_and_generated_exclusions(self):
        page = self.repo / "docs/invalid.md"
        for content in ("status: current\nstatus: draft", "status: current\n  nested: value", "status: |\n  current"):
            with self.subTest(content=content):
                page.write_text("---\n" + content + "\n---\n\n# Invalid\n")
                self.assertNotEqual(self.run_command("bin/check", "--documents-only", check=False).returncode, 0)
        page.unlink()
        generated = self.repo / "docs/generated"
        generated.mkdir()
        (generated / "automatic.md").write_text("No metadata. [bad](missing.md)\n")
        path = self.repo / ".config/knowledge.json"
        config = json.loads(path.read_text())
        config["checks"]["exclude"].append("docs/generated/**")
        config["collections"]["docs"]["ignore"].append("generated/**")
        path.write_text(json.dumps(config))
        self.run_command("bin/check", "--documents-only")


if __name__ == "__main__":
    unittest.main()
