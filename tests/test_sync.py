"""Exercise bin/sync and adopter hash checks in disposable repositories."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from _hang_guard import HANG_GUARD

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(repo):
    return {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}


# A sample bundle: a script that reads its settings through the managed helper, and a production file.
SERVICE = {
    "bin/service-address": "#!/usr/bin/env python3\n"
                           "from _checks import bundle_settings\n"
                           "settings = bundle_settings('service', 'name', 'port')\n"
                           "print(settings['name'] + ' listens on ' + str(settings['port']))\n",
    "ops/service.conf": "Restart=always\n",
}
SERVICE_DETAILS = {"description": "A sample service", "production": ["ops/*"],
                   "settings": {"name": "The service's name", "port": "Its loopback port"}}

# A bundle's rules for agents, in the managed block of a page that the project extends.
END = "<!-- project-starter:end -->\n"
APP_RULES = ("# App rules\n\n<!-- project-starter:begin -->\nThe app bundle's rules.\n\n- Build from the command line.\n"
             + END + "\n## This app\n")


class SyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="project starter sync ")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PYTHONDONTWRITEBYTECODE="1",
                        GIT_AUTHOR_NAME="Sync test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Sync test", GIT_COMMITTER_EMAIL="test@example.invalid")
        # A fake GitHub CLI keeps every test off the network: it answers `gh api repos/<owner>/<name>` from
        # self.repositories and fails any other call, as gh does for a repository it cannot read.
        fake = self.base / "fake bin"
        fake.mkdir()
        self.repositories = self.base / "repositories.json"
        self.repositories.write_text("{}")
        self.gh_calls = self.base / "gh-calls.jsonl"
        gh = fake / "gh"
        gh.write_text(f"#!{sys.executable}\n"
                      "import json,sys\n"
                      f"with open({str(self.gh_calls)!r}, 'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
                      f"repositories = json.load(open({str(self.repositories)!r}))\n"
                      "path = sys.argv[2] if sys.argv[1:2] == ['api'] and len(sys.argv) == 3 else None\n"
                      "if path not in repositories:\n"
                      " sys.exit('gh: Not Found (HTTP 404)')\n"
                      "print(json.dumps(repositories[path]))\n")
        gh.chmod(0o755)
        self.env["PATH"] = str(fake) + os.pathsep + self.env["PATH"]

    def run_command(self, *args, cwd, check=True, input=None):
        result = subprocess.run(args, cwd=cwd, env=self.env, text=True, capture_output=True, timeout=HANG_GUARD,
                                input=input)
        if check:
            self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def target(self, name="adopter"):
        repo = self.base / name
        repo.mkdir()
        self.run_command("git", "init", "-b", "main", cwd=repo)
        self.run_command("git", "commit", "--allow-empty", "-m", "Start", cwd=repo)
        return repo

    def commit(self, repo, message="Change"):
        self.run_command("git", "add", "-A", cwd=repo)
        self.run_command("git", "commit", "-m", message, cwd=repo)

    def commits(self, repo):
        return int(self.run_command("git", "rev-list", "--count", "HEAD", cwd=repo).stdout)

    def sync(self, *args, source=ROOT, check=True):
        return self.run_command(str(source / "bin/sync"), *args, cwd=self.base, check=check)

    def source(self):
        """Copy this checkout, without its bundles, which sample bundles replace, into a disposable source repository
        that can be tagged."""
        source = self.base / "starter source"
        skipped = shutil.ignore_patterns(".git", ".cache", "__pycache__", ".build", ".swiftpm", "bundles")
        shutil.copytree(ROOT, source, ignore=skipped)
        self.run_command("git", "init", "-b", "main", cwd=source)
        self.commit(source, "Release")
        self.run_command("git", "tag", "v2.0.0", cwd=source)
        return source

    def release(self, source, tag, edits):
        for relative, text in edits.items():
            path = source / "starter" / relative
            path.write_text(path.read_text() + text)
        self.commit(source, tag)
        self.run_command("git", "tag", tag, cwd=source)

    def set_version(self, source, version):
        path = source / "starter/.project-starter.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "version": version}, indent=2) + "\n")

    def status(self, root, source):
        """Return each adopter's own line of the status report, by name."""
        report = self.sync("--status", "--root", str(root), source=source).stdout
        return {line.split()[0]: line for line in report.splitlines() if not line.startswith(" ")}

    def check_documents(self, repo, check=True):
        return self.run_command("bin/check", "--documents-only", cwd=repo, check=check)

    def manifest(self, repo):
        return json.loads((repo / ".project-starter.json").read_text())

    def write_manifest(self, repo, manifest, message):
        (repo / ".project-starter.json").write_text(json.dumps(manifest, indent=2) + "\n")
        self.commit(repo, message)

    def references(self, output):
        """Return each page#anchor the output names, after checking that its heading exists here."""
        found = re.findall(r"([\w./-]+\.md)#([\w-]+)", output)
        for page, anchor in found:
            headings = re.findall(r"^#+ (.+)$", (ROOT / page).read_text(), re.M)
            self.assertIn(anchor, {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}, page)
        return {page + "#" + anchor for page, anchor in found}

    def add_bundle(self, source, name, files, details, tag=None, rules=None):
        """Write a bundle into a disposable source, with files that start with #! executable, and commit it."""
        folder = source / "bundles" / name
        folder.mkdir(parents=True, exist_ok=True)
        for relative, text in files.items():
            path = folder / "files" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(0o755 if text.startswith("#!") else 0o644)
        (folder / "bundle.json").write_text(json.dumps(details))
        if rules is not None:
            (folder / "AGENTS.md").write_text(rules)
        self.commit(source, "Bundle " + name)
        if tag:
            self.run_command("git", "tag", tag, cwd=source)

    def edit_bundle(self, source, name, relative, text, tag):
        path = source / "bundles" / name / "files" / relative
        path.write_text(path.read_text() + text)
        self.commit(source, tag)
        self.run_command("git", "tag", tag, cwd=source)

    def test_init_copies_the_starter_records_hashes_and_never_commits(self):
        repo = self.target()
        self.sync("--init", "--ref", "WORKTREE", str(repo))
        self.assertEqual(self.commits(repo), 1)
        starter = [p.relative_to(ROOT / "starter") for p in (ROOT / "starter").rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts]
        for relative in starter:
            self.assertTrue((repo / relative).is_file(), relative)
            self.assertEqual(os.access(repo / relative, os.X_OK), os.access(ROOT / "starter" / relative, os.X_OK), relative)
        manifest = json.loads((repo / ".project-starter.json").read_text())
        template = json.loads((ROOT / "starter/.project-starter.json").read_text())
        self.assertEqual(manifest["version"], template["version"])
        self.assertEqual(manifest["managed"]["bin/_checks.py"], digest(repo / "bin/_checks.py"))
        self.assertNotIn("README.md", manifest["managed"])
        self.assertEqual(set(manifest["blocks"]), {"AGENTS.md", ".gitignore"})
        self.assertEqual(manifest["overrides"], {})
        self.assertIn("run: bin/check --full\n", (repo / ".github/workflows/check.yml").read_text())
        self.check_documents(repo)
        result = self.sync("--init", "--ref", "WORKTREE", str(repo), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already", result.stderr)

    def test_check_enforces_managed_hashes_blocks_and_overrides(self):
        repo = self.target()
        self.sync("--init", "--ref", "WORKTREE", str(repo))
        agents = repo / "AGENTS.md"
        agents.write_text(agents.read_text() + "\nProject rule outside the managed block.\n")
        self.check_documents(repo)
        helper = repo / "bin/_knowledge.py"
        helper.write_text(helper.read_text() + "# local change\n")
        result = self.check_documents(repo, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bin/_knowledge.py", result.stderr)
        manifest_path = repo / ".project-starter.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["overrides"] = {"bin/_knowledge.py": ""}
        manifest_path.write_text(json.dumps(manifest))
        self.assertIn("reason", self.check_documents(repo, check=False).stderr)
        manifest["overrides"] = {"bin/_knowledge.py": "Local diagnostics"}
        manifest_path.write_text(json.dumps(manifest))
        self.check_documents(repo)
        text = agents.read_text()
        start = text.index("project-starter:begin")
        agents.write_text(text[:start] + text[start:].replace("\n", "\nEdited inside the block.\n", 1))
        self.assertIn("AGENTS.md", self.check_documents(repo, check=False).stderr)
        agents.write_text(text)
        (repo / "bin/doctor").unlink()
        self.assertIn("bin/doctor", self.check_documents(repo, check=False).stderr)

    def test_sync_updates_releases_and_refuses_conflicts_without_writing(self):
        source = self.source()
        repo = self.target()
        self.sync("--init", "--ref", "v2.0.0", str(repo), source=source)
        readme = repo / "README.md"
        readme.write_text("# Adopter\n\nProject-owned introduction.\n")
        agents = repo / "AGENTS.md"
        agents.write_text(agents.read_text() + "\nProject rule.\n")
        self.commit(repo, "Adopt")
        template = source / "starter/AGENTS.md"
        text = template.read_text()
        marker = text.index("\n", text.index("project-starter:begin"))
        template.write_text(text[:marker] + "\nNew managed rule." + text[marker:])
        self.release(source, "v2.0.1", {"bin/setup": "# release note\n", "bin/doctor": "# upstream change\n",
                                        "README.md": "\nUpstream template change.\n"})
        old_setup = (repo / "bin/setup").read_bytes()
        doctor = repo / "bin/doctor"
        doctor.write_text(doctor.read_text() + "# adopter change\n")
        self.commit(repo, "Local doctor")
        before = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}

        planned = self.sync("--dry-run", str(repo), source=source, check=False)
        self.assertIn("bin/doctor", planned.stdout + planned.stderr)
        conflict = self.sync(str(repo), source=source, check=False)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("conflict", conflict.stderr.lower())
        self.assertIn("bin/doctor", conflict.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts})

        manifest_path = repo / ".project-starter.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["overrides"]["bin/doctor"] = "Adopter diagnostics"
        manifest_path.write_text(json.dumps(manifest))
        dirty = self.sync(str(repo), source=source, check=False)
        self.assertNotEqual(dirty.returncode, 0)
        self.assertIn("uncommitted", dirty.stderr)
        self.commit(repo, "Declare override")
        result = self.sync(str(repo), source=source)
        self.assertIn("bin/doctor is overridden (Adopter diagnostics); upstream changed since v2.0.0", result.stdout)
        self.assertIn("diff v2.0.0 v2.0.1 -- starter/bin/doctor", result.stdout)
        self.assertNotEqual((repo / "bin/setup").read_bytes(), old_setup)
        self.assertTrue((repo / "bin/doctor").read_text().endswith("# adopter change\n"))
        self.assertEqual(readme.read_text(), "# Adopter\n\nProject-owned introduction.\n")
        self.assertIn("New managed rule.", agents.read_text())
        self.assertTrue(agents.read_text().endswith("\nProject rule.\n"))
        manifest = json.loads(manifest_path.read_text())
        self.assertEqual(manifest["ref"], "v2.0.1")
        self.assertEqual(manifest["overrides"], {"bin/doctor": "Adopter diagnostics"})
        self.check_documents(repo)

        self.commit(repo, "Sync")
        del manifest["overrides"]["bin/doctor"]
        manifest_path.write_text(json.dumps(manifest))
        self.commit(repo, "Drop override")
        self.assertNotEqual(self.sync(str(repo), source=source, check=False).returncode, 0)
        self.sync("--force", str(repo), source=source)
        self.assertEqual((repo / "bin/doctor").read_bytes(), (source / "starter/bin/doctor").read_bytes())
        self.assertEqual(self.commits(repo), 6)

    def test_releases_that_add_or_drop_a_starter_file_never_overwrite_project_work(self):
        source = self.source()
        repo = self.target()
        self.sync("--init", str(repo), source=source)
        own = repo / "bin/example"
        own.write_text("# The project's own example\n")
        self.commit(repo, "Adopt beside the project's own example")
        tool = source / "starter/bin/example"
        tool.write_text("#!/bin/sh\necho example\n")
        tool.chmod(0o755)
        self.commit(source, "Add the example")
        self.run_command("git", "tag", "v2.1.0", cwd=source)

        # A new starter file whose path holds a file sync does not manage conflicts until the project moves it.
        before = snapshot(repo)
        conflict = self.sync(str(repo), source=source, check=False)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("bin/example: exists but is not managed", conflict.stderr)
        self.assertEqual(snapshot(repo), before)
        own.unlink()
        self.commit(repo, "Remove the project's own example")
        self.sync(str(repo), source=source)
        self.assertEqual(own.read_bytes(), tool.read_bytes())
        self.assertEqual(self.manifest(repo)["managed"]["bin/example"], digest(own))
        self.commit(repo, "Sync")

        # A release that drops a starter file refuses to remove a changed copy, then removes the unchanged one.
        tool.unlink()
        self.commit(source, "Drop the example")
        self.run_command("git", "tag", "v2.2.0", cwd=source)
        original = own.read_bytes()
        own.write_text(own.read_text() + "# local change\n")
        self.commit(repo, "Local change")
        before = snapshot(repo)
        refused = self.sync(str(repo), source=source, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("bin/example: no longer part of the starter but has local changes", refused.stderr)
        self.assertEqual(snapshot(repo), before)
        own.write_bytes(original)
        self.commit(repo, "Restore")
        result = self.sync(str(repo), source=source)
        self.assertIn("removed: bin/example", result.stdout)
        self.assertFalse(own.exists())
        self.assertNotIn("bin/example", self.manifest(repo)["managed"])

    def test_sync_keeps_validates_and_prints_sync_commit_trailers(self):
        repo = self.target()
        self.sync("--init", "--ref", "WORKTREE", str(repo))
        self.commit(repo, "Adopt")
        plain = self.sync("--ref", "WORKTREE", str(repo))
        self.assertNotIn("trailer", plain.stdout)
        self.assertNotIn("syncCommitTrailers", self.manifest(repo))

        trailers = {"Screenr-Deploy": "skip",
                    "Screenr-Deploy-Reason": "Project Starter sync; nothing it changes runs in production."}
        manifest = self.manifest(repo)
        manifest["syncCommitTrailers"] = trailers
        (repo / ".project-starter.json").write_text(json.dumps(manifest))
        self.commit(repo, "Record sync commit trailers")
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                result = self.sync("--ref", "WORKTREE", *args, str(repo))
                self.assertEqual(self.manifest(repo)["syncCommitTrailers"], trailers)
                # The closing advice ends with the trailer lines, unindented so Git reads them as written.
                lines = result.stdout.splitlines()
                self.assertIn("docs/releases.md#sync-commit-trailers", lines[-3])
                self.assertEqual(lines[-2:], [name + ": " + value for name, value in trailers.items()])
                message = "Sync Project Starter\n\nThe manifest records the release.\n\n" + "\n".join(lines[-2:]) + "\n"
                parsed = self.run_command("git", "interpret-trailers", "--parse", cwd=repo, input=message).stdout
                self.assertEqual(parsed, "\n".join(lines[-2:]) + "\n")

        for invalid in (["Screenr-Deploy: skip"], {"Bad name": "skip"}, {"Deploy": "two\nlines"}, {"Deploy": ""},
                        {"Deploy": " padded"}, {"Deploy": 1}):
            with self.subTest(invalid=invalid):
                manifest["syncCommitTrailers"] = invalid
                (repo / ".project-starter.json").write_text(json.dumps(manifest))
                self.commit(repo, "Invalid trailers")
                before = snapshot(repo)
                for args in (("--dry-run",), ()):
                    result = self.sync("--ref", "WORKTREE", *args, str(repo), check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(".project-starter.json: syncCommitTrailers must map trailer names", result.stderr)
                    self.assertEqual(snapshot(repo), before)

    def test_closing_advice_gives_adoption_checks_after_init_and_the_sync_only_path_after_an_update(self):
        repo = self.target()
        adopted = self.sync("--init", "--ref", "WORKTREE", str(repo)).stdout
        self.assertEqual(self.references(adopted), {"GUIDE.md#adopt-a-repository"})
        for command in ("bin/setup", "bin/check --full", "bin/doctor"):
            self.assertIn(command, adopted)
        self.assertNotIn("[skip ci]", adopted)

        self.commit(repo, "Adopt")
        updated = self.sync("--ref", "WORKTREE", str(repo)).stdout
        self.assertEqual(self.references(updated), {"docs/releases.md#sync-only-releases"})
        for text in ("manual follow-up", "[skip ci]", "bin/check --full", "bin/check --documents-only"):
            self.assertIn(text, updated)
        self.assertNotIn("bin/doctor", updated)

    def test_an_adopter_enables_updates_overrides_and_removes_a_bundle(self):
        source = self.source()
        tests = source / "bundles/service/tests/test_service.py"
        tests.parent.mkdir(parents=True)
        tests.write_text("# A bundle's own tests stay in Project Starter.\n")
        self.add_bundle(source, "service", SERVICE, SERVICE_DETAILS, tag="v2.1.0")
        plain, repo = self.target("plain"), self.target()

        # An adopter that enables no bundle syncs as before.
        plain_output = self.sync("--init", str(plain), source=source).stdout
        self.assertNotIn("service", plain_output)
        self.assertNotIn("production", plain_output)
        self.assertEqual(set(self.manifest(plain)), {"version", "source", "ref", "managed", "blocks", "overrides"})
        self.assertFalse((plain / "bin/service-address").exists())

        adopted = self.sync("--init", "--bundle", "service", str(repo), source=source).stdout
        self.assertIn("  production: ops/service.conf\n", adopted)
        self.assertIn("bundles.service: name (The service's name), port (Its loopback port)\n", adopted)
        self.assertEqual(self.references(adopted),
                         {"GUIDE.md#adopt-a-repository", "docs/releases.md#production-files-in-bundles"})
        manifest = self.manifest(repo)
        self.assertEqual(manifest["bundles"], {"service": {}})
        self.assertEqual(manifest["production"], ["ops/service.conf"])
        for relative, text in SERVICE.items():
            self.assertEqual((repo / relative).read_text(), text)
            self.assertEqual(manifest["managed"][relative], digest(repo / relative))
        self.assertTrue(os.access(repo / "bin/service-address", os.X_OK))
        self.assertFalse((repo / "tests/test_service.py").exists())
        self.assertFalse((repo / "bundle.json").exists())
        self.commit(repo, "Adopt with the service bundle")

        # A bundle script names the settings it needs and lacks, then reads them once they are recorded.
        missing = self.run_command(str(repo / "bin/service-address"), cwd=repo, check=False)
        self.assertEqual(missing.returncode, 1)
        self.assertIn(".project-starter.json lacks the service bundle's settings name, port", missing.stderr)
        self.assertIn("docs/foundation/engineering-policy.md#project-starter-bundles", missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)
        manifest["bundles"]["service"] = {"name": "api", "port": 8080}
        manifest["syncCommitTrailers"] = {"Deploy": "skip"}
        self.write_manifest(repo, manifest, "Configure the service bundle")
        self.assertEqual(self.run_command(str(repo / "bin/service-address"), cwd=repo).stdout, "api listens on 8080\n")
        self.check_documents(repo)

        # A release that changes only a bundle's development files takes the sync-only path; one that changes a
        # production file doesn't, and withholds the deploy-skip trailers.
        self.edit_bundle(source, "service", "bin/service-address", "# upstream change\n", "v2.1.1")
        updated = self.sync(str(repo), source=source).stdout
        self.assertIn("  updated: bin/service-address\n", updated)
        self.assertNotIn("production", updated)
        self.assertNotIn("bundles.service", updated)
        self.assertEqual(self.references(updated), {"docs/releases.md#sync-only-releases",
                                                    "docs/releases.md#sync-commit-trailers"})
        self.assertTrue(updated.endswith("\nDeploy: skip\n"))
        self.assertEqual(self.manifest(repo)["bundles"], {"service": {"name": "api", "port": 8080}})
        self.commit(repo, "Sync")
        self.edit_bundle(source, "service", "ops/service.conf", "MemoryMax=256M\n", "v2.1.2")
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                production = self.sync(*args, str(repo), source=source).stdout
                self.assertIn("  updated: ops/service.conf\n  production: ops/service.conf\n", production)
                self.assertEqual(self.references(production), {"docs/releases.md#production-files-in-bundles"})
                self.assertIn("pull request", production)
                self.assertNotIn("Deploy: skip", production)
        self.commit(repo, "Sync a production change")

        # A bundle file takes an override like a foundation file, and sync names its upstream source.
        script = repo / "bin/service-address"
        script.write_text(script.read_text() + "# local change\n")
        self.assertIn("bin/service-address: managed file differs", self.check_documents(repo, check=False).stderr)
        manifest = self.manifest(repo)
        manifest["overrides"] = {"bin/service-address": "Local logging"}
        self.write_manifest(repo, manifest, "Override the service script")
        self.check_documents(repo)
        self.edit_bundle(source, "service", "bin/service-address", "# second upstream change\n", "v2.1.3")
        overridden = self.sync(str(repo), source=source).stdout
        self.assertIn("bin/service-address is overridden (Local logging); upstream changed since v2.1.2", overridden)
        self.assertIn("diff v2.1.2 v2.1.3 -- bundles/service/files/bin/service-address\n", overridden)
        self.assertTrue(script.read_text().endswith("# local change\n"))
        self.commit(repo, "Sync")

        status = self.sync("--status", "--root", str(self.base), source=source).stdout
        lines = {line.split()[0]: line for line in status.splitlines() if line.strip() and line[0] != " "}
        self.assertEqual(set(lines), {"plain", "adopter"})
        self.assertIn("  overrides 1  bundles service", lines["adopter"])
        self.assertNotIn("bundles", lines["plain"])

        # Removing a bundle removes its unchanged files, its settings, and its production record.
        script.write_bytes((source / "bundles/service/files/bin/service-address").read_bytes())
        manifest = self.manifest(repo)
        manifest["overrides"] = {}
        self.write_manifest(repo, manifest, "Drop the override")
        removed = self.sync("--remove-bundle", "service", str(repo), source=source).stdout
        self.assertIn("  removed: bin/service-address, ops/service.conf\n  production: ops/service.conf\n", removed)
        self.assertFalse(script.exists())
        self.assertFalse((repo / "ops").exists())
        manifest = self.manifest(repo)
        self.assertNotIn("bundles", manifest)
        self.assertNotIn("production", manifest)
        self.assertFalse(set(SERVICE) & set(manifest["managed"]))
        self.check_documents(repo)

    def test_sync_sums_up_a_long_list_of_files_from_one_folder(self):
        source, repo = self.source(), self.target()
        pictures = {"pictures/" + str(number) + ".svg": "picture\n" for number in range(10, 21)}
        icons = {"pictures/icons/" + str(number) + ".svg": "icon\n" for number in range(10, 20)}
        self.add_bundle(source, "pictures", {"bin/show": "#!/bin/sh\n", **pictures, **icons},
                        {"description": "Pictures", "production": ["pictures/*"]}, tag="v2.1.0")
        named = ", ".join(sorted(icons))
        adopted = self.sync("--init", "--bundle", "pictures", str(repo), source=source).stdout
        # Ten files from one folder are named, and more are counted, whatever its subfolders hold.
        self.assertIn(", bin/show, ", adopted)
        self.assertIn(", pictures/ (11 files), " + named, adopted)
        self.assertIn("  production: pictures/ (11 files), " + named + "\n", adopted)
        self.assertNotIn("pictures/10.svg", adopted)
        manifest = self.manifest(repo)
        self.assertEqual(manifest["production"], sorted({**pictures, **icons}))
        self.assertLessEqual({*pictures, *icons}, set(manifest["managed"]))
        self.commit(repo, "Adopt with the pictures bundle")

        self.edit_bundle(source, "pictures", "pictures/12.svg", "changed\n", "v2.1.1")
        self.assertIn("  updated: pictures/12.svg\n  production: pictures/12.svg\n",
                      self.sync("--dry-run", str(repo), source=source).stdout)
        removed = self.sync("--remove-bundle", "pictures", str(repo), source=source).stdout
        self.assertIn("  removed: bin/show, pictures/ (11 files), " + named + "\n", removed)
        self.assertFalse((repo / "pictures").exists())

    def art_bundle(self, source, tag, rules=None, **changes):
        """Write a bundle whose setting offers a choice of parts, each with a drawing and its part of a catalog, with
        any changes to its files by path, and rules beside the path of the setting named, and tag it."""
        folder = source / "bundles/art"
        shutil.rmtree(folder, ignore_errors=True)
        other = {"name": "Other"}
        details = {"description": "Sample art", "production": ["art/*"], "settings": {
            "parts": {"description": "The parts the app takes", "choices": {"food": "Food", "home": "Home supplies",
                                                                           "places": "Places"}}}}
        files = {"files/art/catalog.json": json.dumps({"revision": 3}), "files/art/draw": "#!/bin/sh\n"}
        for part, items in (("food", ["apple", "bag"]), ("home", ["mop"]), ("places", ["beach"])):
            files.update({f"choices/parts/{part}/art/{item}.svg": item + "\n" for item in items})
            files[f"choices/parts/{part}/art/catalog.json"] = json.dumps({
                "fallback": items[-1], "groups": [{"name": part}] + [other] * (part != "places"),
                "items": [{"key": item} for item in items]})
        if rules:
            details["settings"]["project"] = "The project's path"
            details["rules"] = rules
            files["AGENTS.md"] = APP_RULES
        files.update(changes)
        for relative, text in files.items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        (folder / "bundle.json").write_text(json.dumps(details))
        self.commit(source, tag)
        self.run_command("git", "tag", tag, cwd=source)

    def test_an_adopter_gets_only_the_choices_its_setting_lists(self):
        source, repo = self.source(), self.target()
        self.art_bundle(source, "v2.1.0")

        def drawings():
            return sorted(path.stem for path in (repo / "art").glob("*.svg"))

        def choose(parts):
            manifest = self.manifest(repo)
            manifest["bundles"]["art"] = {"parts": parts}
            self.write_manifest(repo, manifest, "Choose parts")

        # An adopter that has chosen none gets them all, and is asked to choose.
        adopted = self.sync("--init", "--bundle", "art", str(repo), source=source).stdout
        self.assertIn("note: the art bundle syncs every choice of its setting parts (The parts the app takes) until"
                      " .project-starter.json lists some under bundles.art; list any of food (Food),"
                      " home (Home supplies), places (Places), and sync again\n", adopted)
        self.assertNotIn("needs settings", adopted)
        self.assertEqual(drawings(), ["apple", "bag", "beach", "mop"])

        # Choosing some removes the rest, and the parts of the catalog join in the order chosen: the first value of
        # anything but a list wins, and an entry two parts list keeps its last place.
        choose(["food", "home"])
        self.assertIn("  2 files don't match v2.1.0; run bin/sync to update them", self.status(self.base, source)["adopter"])
        chosen = self.sync(str(repo), source=source).stdout
        self.assertIn("  updated: art/catalog.json\n  removed: art/beach.svg\n"
                      "  production: art/beach.svg, art/catalog.json\n", chosen)
        self.assertNotIn("every choice", chosen)
        self.assertEqual(drawings(), ["apple", "bag", "mop"])
        self.assertEqual((repo / "art/catalog.json").read_text(), """{
  "revision": 3,
  "fallback": "bag",
  "groups": [
    {"name": "food"},
    {"name": "home"},
    {"name": "Other"}
  ],
  "items": [
    {"key": "apple"},
    {"key": "bag"},
    {"key": "mop"}
  ]
}
""")
        manifest = self.manifest(repo)
        self.assertEqual(manifest["bundles"], {"art": {"parts": ["food", "home"]}})
        self.assertEqual(manifest["production"],
                         ["art/apple.svg", "art/bag.svg", "art/catalog.json", "art/draw", "art/mop.svg"])
        self.check_documents(repo)
        self.commit(repo, "Sync")
        self.assertNotIn("match", self.status(self.base, source)["adopter"])
        choose(["places"])
        self.sync(str(repo), source=source)
        self.assertEqual(drawings(), ["beach"])
        self.assertEqual(json.loads((repo / "art/catalog.json").read_text()),
                         {"revision": 3, "fallback": "beach", "groups": [{"name": "places"}], "items": [{"key": "beach"}]})
        self.commit(repo, "Sync")

        # A joined file's override names each part, and only a change to one of them counts as upstream's.
        choose(["food", "home"])
        self.sync(str(repo), source=source)
        manifest = self.manifest(repo)
        manifest["overrides"] = {"art/catalog.json": "Local names"}
        self.write_manifest(repo, manifest, "Override the catalog")
        self.assertNotIn("upstream changed", self.sync("--dry-run", str(repo), source=source).stdout)
        self.art_bundle(source, "v2.1.1", **{"choices/parts/home/art/catalog.json": '{"items": [{"key": "mop"}]}'})
        parts = " ".join("bundles/art/" + part + "/art/catalog.json"
                         for part in ("files", "choices/parts/food", "choices/parts/home"))
        self.assertIn("upstream changed since v2.1.0: git -C " + str(source) + " diff v2.1.0 v2.1.1 -- " + parts + "\n",
                      self.sync("--dry-run", str(repo), source=source).stdout)

        # A setting that names no choice, or none this release has, would drop files the app needs.
        before = snapshot(repo)
        for parts in ([], "food", ["food", "food"], ["food", "drink"], [1]):
            with self.subTest(parts=parts):
                choose(parts)
                refused = self.sync(str(repo), source=source, check=False)
                self.assertNotEqual(refused.returncode, 0)
                self.assertEqual(refused.stderr, ".project-starter.json: bundles.art.parts must list one or more of food,"
                                                 " home, places, each once\n")
                self.assertIn("files not compared: .project-starter.json: bundles.art.parts must list",
                              self.status(self.base, source)["adopter"])
        choose(["food", "home"])
        self.assertEqual(snapshot(repo), before)

        # Removing the bundle removes the chosen files.
        manifest = self.manifest(repo)
        manifest["overrides"] = {}
        self.write_manifest(repo, manifest, "Drop the override")
        self.sync("--remove-bundle", "art", str(repo), source=source)
        self.assertFalse((repo / "art").exists())

    def test_sync_refuses_a_bundle_whose_choices_could_not_sync(self):
        source = self.source()
        for number, (message, changes) in enumerate((
                ("bundles/art/choices/parts/toys/art/doll.svg: bundle.json lists no such choice",
                 {"choices/parts/toys/art/doll.svg": "doll\n"}),
                ("bundles/art/choices/sizes/food/art/pear.svg: bundle.json lists no such choice",
                 {"choices/sizes/food/art/pear.svg": "pear\n"}),
                ("bundles/art/choices/parts/food/art/apple.svg and bundles/art/choices/parts/home/art/apple.svg can't"
                 " join: only the parts of a .json file join", {"choices/parts/home/art/apple.svg": "apple\n"}),
                ("can't join: items is a list in only some of them", {"files/art/catalog.json": '{"items": {}}'}),
                ("can't join: each must be a JSON object", {"files/art/catalog.json": "[]"}),
                ("can't join: ", {"files/art/catalog.json": "{"}),
                ("bundles/art/choices/parts/food/bin/doctor: the foundation already syncs bin/doctor",
                 {"choices/parts/food/bin/doctor": "# doctor\n"}))):
            with self.subTest(message):
                self.art_bundle(source, "v2.1." + str(number), **changes)
                refused = self.sync("--list-bundles", source=source, check=False)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(message, refused.stderr)

    def test_one_bundle_can_offer_choices_and_share_rules(self):
        source, repo = self.source(), self.target()
        # The path that says where rules go can't come from a setting that lists choices.
        self.art_bundle(source, "v2.1.0", rules="parts")
        refused = self.sync("--list-bundles", source=source, check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("bundles/art/bundle.json: rules must name one of its settings that has no choices", refused.stderr)

        # Until the adopter records either setting, every choice syncs and the rules wait.
        self.art_bundle(source, "v2.1.1", rules="project")
        adopted = self.sync("--init", "--bundle", "art", str(repo), source=source).stdout
        self.assertIn("note: the art bundle syncs every choice of its setting parts", adopted)
        self.assertIn("note: the art bundle needs settings that .project-starter.json lacks under bundles.art:"
                      " project (The project's path)\n", adopted)
        self.assertIn("note: the art bundle's rules go in the AGENTS.md beside its setting project", adopted)
        self.assertFalse((repo / "ios").exists())
        manifest = self.manifest(repo)
        manifest["bundles"]["art"] = {"parts": ["home"], "project": "ios/App.xcodeproj"}
        self.write_manifest(repo, manifest, "Choose a part and name the project")

        # Then one sync takes away the files not chosen and adds the rules, and removing the bundle removes both.
        self.assertNotIn("note:", self.sync(str(repo), source=source).stdout)
        self.assertEqual(sorted(path.name for path in (repo / "art").iterdir()), ["catalog.json", "draw", "mop.svg"])
        self.assertEqual((repo / "ios/AGENTS.md").read_text(), APP_RULES)
        manifest = self.manifest(repo)
        self.assertIn("ios/AGENTS.md", manifest["blocks"])
        self.assertNotIn("ios/AGENTS.md", manifest["managed"])
        self.commit(repo, "Sync")
        self.check_documents(repo)
        self.assertNotIn("match", self.status(self.base, source)["adopter"])
        self.sync("--remove-bundle", "art", str(repo), source=source)
        self.assertFalse((repo / "art").exists())
        self.assertEqual((repo / "ios/AGENTS.md").read_text(), "# App rules\n\n## This app\n")

    def test_bundles_gitignore_lines_join_the_managed_block_until_each_bundle_is_removed(self):
        source = self.source()
        self.add_bundle(source, "service", SERVICE, {**SERVICE_DETAILS, "gitignore": ["/ops/*.local"]})
        self.add_bundle(source, "swift", {}, {"description": "Swift output", "gitignore": [".build/", "xcuserdata/"]},
                        tag="v2.1.0")
        template = (source / "starter/.gitignore").read_text()
        plain, repo = self.target("plain"), self.target()

        # An adopter that enables no bundle keeps the foundation's block.
        self.sync("--init", str(plain), source=source)
        self.assertEqual((plain / ".gitignore").read_text(), template)
        foundation_block = self.manifest(plain)["blocks"][".gitignore"]

        own = "# The project's own lines\n/.build/\n*.log\n"
        (repo / ".gitignore").write_text(own)
        self.commit(repo, "Ignore the project's own output")
        self.sync("--init", str(repo), source=source)
        self.assertEqual((repo / ".gitignore").read_text(), own + template)
        self.commit(repo, "Adopt")

        # Each enabled bundle's lines join the end of the block, in name order under a comment naming the bundle,
        # and sync names the lines it adds, since the project's own lines may already cover them.
        enabled = self.sync("--bundle", "swift", "--bundle", "service", str(repo), source=source).stdout
        self.assertIn("  updated: .gitignore\n", enabled)
        self.assertIn("note: the service bundle adds /ops/*.local to the .gitignore block; remove the project's own"
                      " lines that these cover\n", enabled)
        self.assertIn("note: the swift bundle adds .build/, xcuserdata/ to the .gitignore block;", enabled)
        bundled = template.replace("# project-starter:end\n", "\n# service bundle\n/ops/*.local\n"
                                   "\n# swift bundle\n.build/\nxcuserdata/\n# project-starter:end\n")
        self.assertEqual((repo / ".gitignore").read_text(), own + bundled)
        block = self.manifest(repo)["blocks"][".gitignore"]
        self.assertNotEqual(block, foundation_block)
        self.commit(repo, "Enable the bundles")
        self.check_documents(repo)
        self.assertNotIn("bundle adds", self.sync(str(repo), source=source).stdout)

        # The block's hash covers the bundles' lines.
        gitignore = repo / ".gitignore"
        gitignore.write_text(gitignore.read_text().replace("\nxcuserdata/\n", "\n"))
        self.assertIn(".gitignore: managed block differs", self.check_documents(repo, check=False).stderr)
        gitignore.write_text(own + bundled)

        # A release that adds a line to an enabled bundle names only that line.
        details = source / "bundles/swift/bundle.json"
        details.write_text(json.dumps({"description": "Swift output",
                                       "gitignore": [".build/", "xcuserdata/", ".swiftpm/"]}))
        self.commit(source, "Ignore .swiftpm")
        self.run_command("git", "tag", "v2.1.1", cwd=source)
        updated = self.sync(str(repo), source=source).stdout
        self.assertIn("note: the swift bundle adds .swiftpm/ to the .gitignore block;", updated)
        self.assertNotIn("service bundle adds", updated)
        bundled = bundled.replace("xcuserdata/\n", "xcuserdata/\n.swiftpm/\n")
        self.assertEqual(gitignore.read_text(), own + bundled)
        self.commit(repo, "Sync")

        # Removing a bundle removes its lines and comment, and removing the last restores the foundation's block.
        self.sync("--remove-bundle", "swift", str(repo), source=source)
        self.assertEqual(gitignore.read_text(), own + template.replace(
            "# project-starter:end\n", "\n# service bundle\n/ops/*.local\n# project-starter:end\n"))
        self.check_documents(repo)
        self.commit(repo, "Remove the swift bundle")
        removed = self.sync("--remove-bundle", "service", str(repo), source=source).stdout
        self.assertIn("removed: bin/service-address, ops/service.conf", removed)
        self.assertEqual(gitignore.read_text(), own + template)
        self.assertEqual(self.manifest(repo)["blocks"][".gitignore"], foundation_block)
        self.check_documents(repo)

    def test_a_bundles_rules_join_the_managed_block_beside_the_path_its_setting_names(self):
        source = self.source()
        details = {"description": "App rules", "settings": {"project": "The project's path"}, "rules": "project"}
        self.add_bundle(source, "app", {}, details, tag="v2.1.0", rules=APP_RULES)
        foundation = (source / "starter/AGENTS.md").read_text()
        joined = foundation.replace(END, "\nThe app bundle's rules.\n\n- Build from the command line.\n" + END)
        repo = self.target()

        def configure(project, message):
            manifest = self.manifest(repo)
            manifest["bundles"]["app"] = {"project": project}
            self.write_manifest(repo, manifest, message)
            return self.sync(str(repo), source=source).stdout

        # Until the setting is there, no file gets the rules, and sync says how they arrive.
        adopted = self.sync("--init", "--bundle", "app", str(repo), source=source).stdout
        self.assertIn("note: the app bundle's rules go in the AGENTS.md beside its setting project; record it, and sync"
                      " again\n", adopted)
        self.assertEqual((repo / "AGENTS.md").read_text(), foundation)
        self.assertEqual(set(self.manifest(repo)["blocks"]), {"AGENTS.md", ".gitignore"})
        self.commit(repo, "Adopt")

        # A project in a folder of its own gets the rules in that folder, in a new file, below an existing one's title, or
        # above the text of one without a title, and the hash covers them.
        own = "No tabs.\n\n```sh\n# Build it.\nmake\n```\n"
        (repo / "phone").mkdir()
        (repo / "phone/AGENTS.md").write_text(own)
        self.assertIn("  added: ios/AGENTS.md\n", configure("ios/App.xcodeproj", "Name the project"))
        self.assertEqual((repo / "ios/AGENTS.md").read_text(), APP_RULES)
        self.commit(repo, "Sync")
        self.check_documents(repo)
        nested = repo / "ios/AGENTS.md"
        nested.write_text(APP_RULES.replace("command line", "IDE"))
        self.assertIn("ios/AGENTS.md: managed block differs", self.check_documents(repo, check=False).stderr)
        nested.write_text(APP_RULES)

        # When the project moves, so do the rules, and the project's own text stays in both files.
        moved = configure("phone/App.xcodeproj", "Move the project")
        self.assertIn("  updated: ios/AGENTS.md, phone/AGENTS.md\n", moved)
        self.assertIn("note: ios/AGENTS.md no longer has a managed block; move or delete what is left in it\n", moved)
        self.assertEqual(nested.read_text(), "# App rules\n\n## This app\n")
        block = APP_RULES[APP_RULES.index("<!--"):APP_RULES.index(END) + len(END)]
        self.assertEqual((repo / "phone/AGENTS.md").read_text(), block + "\n" + own)
        self.commit(repo, "Sync")

        # A project at the root gets them at the end of the foundation's block.
        configure("App.xcodeproj", "Move the project to the root")
        self.assertEqual((repo / "AGENTS.md").read_text(), joined)
        self.assertEqual((repo / "phone/AGENTS.md").read_text(), own)
        self.assertEqual(set(self.manifest(repo)["blocks"]), {"AGENTS.md", ".gitignore"})
        self.commit(repo, "Sync")
        self.check_documents(repo)
        self.assertNotIn("match", self.status(self.base, source)["adopter"])

        # Removing the bundle takes its rules out, unless the block that holds them has local changes. A paragraph that
        # the project put right above the block stays apart from the text below it.
        configure("ios/App.xcodeproj", "Move the project back")
        self.assertEqual((repo / "AGENTS.md").read_text(), foundation)
        self.assertEqual(nested.read_text(), APP_RULES)
        nested.write_text(nested.read_text().replace("command line", "IDE").replace("rules\n\n", "rules\n\nNo tabs.\n", 1))
        self.commit(repo, "Edit the rules")
        refused = self.sync("--remove-bundle", "app", str(repo), source=source, check=False)
        self.assertIn("conflict: ios/AGENTS.md: managed block has local changes\n", refused.stderr)
        self.sync("--remove-bundle", "app", "--force", str(repo), source=source)
        self.assertEqual(nested.read_text(), "# App rules\n\nNo tabs.\n\n## This app\n")
        self.check_documents(repo)

    def test_sync_refuses_unknown_bundle_choices_and_bundles_that_could_not_sync(self):
        source = self.source()
        self.assertEqual(self.sync("--list-bundles", source=source).stdout, "")
        self.add_bundle(source, "service", SERVICE, SERVICE_DETAILS, tag="v2.1.0")
        self.assertEqual(self.sync("--list-bundles", source=source).stdout, "service  A sample service\n")
        repo = self.target()
        self.sync("--init", str(repo), source=source)
        self.commit(repo, "Adopt")

        before = snapshot(repo)
        for args, message in ((("--bundle", "missing"), "v2.1.0 has no bundle missing; it has service"),
                              (("--remove-bundle", "service"), "service is not an enabled bundle"),
                              (("--bundle", "service", "--remove-bundle", "service"), "both enable and remove")):
            with self.subTest(args=args):
                result = self.sync(*args, str(repo), source=source, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertEqual(snapshot(repo), before)
        manifest = self.manifest(repo)
        manifest["bundles"] = ["service"]
        self.write_manifest(repo, manifest, "Malformed bundles")
        malformed = self.sync(str(repo), source=source, check=False)
        self.assertIn(".project-starter.json: bundles must map", malformed.stderr)
        del manifest["bundles"]
        self.write_manifest(repo, manifest, "Restore the manifest")

        # A later sync enables a bundle, which stays enabled.
        self.assertIn("added: bin/service-address, ops/service.conf",
                      self.sync("--bundle", "service", str(repo), source=source).stdout)
        self.commit(repo, "Enable the service bundle")
        self.assertNotIn("added", self.sync(str(repo), source=source).stdout)
        self.assertEqual(self.manifest(repo)["bundles"], {"service": {}})

        # A bundle that could not sync safely fails every sync and listing of its release.
        cases = [
            ("the foundation already syncs bin/doctor", {"bin/doctor": "# doctor\n"}, {"description": "Broken"}),
            ("the foundation already syncs README.md", {"README.md": "# Readme\n"}, {"description": "Broken"}),
            ("bundles/broken and bundles/service both sync bin/service-address",
             {"bin/service-address": "# again\n"}, {"description": "Broken"}),
            ("holds only description, settings, rules, production, checked, and gitignore",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "productoin": ["bin/*"]}),
            ("production pattern deploy/* matches none of its files",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "production": ["deploy/*"]}),
            ("checked pattern .lintrc matches none of its files",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "checked": [".lintrc"]}),
            ("checked must list patterns of its files",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "checked": ".lintrc"}),
            ("needs a one-line description", {"bin/broken": "# broken\n"}, {"settings": {}}),
            ("settings must map each setting to its description",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "settings": {"port": 8080}}),
            ("settings must map each setting to its description",
             {"bin/broken": "# broken\n"}, {"description": "Broken", "settings": {"port": {"unsetWhile": {"name": ""}}}}),
            ("settings must map each setting to its description",
             {"bin/broken": "# broken\n"},
             {"description": "Broken", "settings": {"port": {"description": "Its port", "optional": False}}}),
            ("syncs no files, rules, or .gitignore lines", {}, {"description": "Broken", "gitignore": []}),
            ("parts's choices must map lowercase words joined by hyphens to their descriptions",
             {"bin/broken": "# broken\n"},
             {"description": "Broken", "settings": {"parts": {"description": "Its parts", "choices": {"Red": "Red"}}}}),
            ("parts's choice red has no files", {"bin/broken": "# broken\n"},
             {"description": "Broken", "settings": {"parts": {"description": "Its parts", "choices": {"red": "Red"}}}}),
        ]
        cases += [("gitignore must list one-line patterns, with no comments or Project Starter markers",
                   {}, {"description": "Broken", "gitignore": lines})
                  for lines in (".build/", [""], [" .build/"], [".build/\nxcuserdata/"], ["# Swift"],
                                ["# project-starter:end"], ["project-starter:begin/"], [1])]
        # A condition that always holds would hide a setting the adopter needs, and one that never can would ask for a
        # setting it was told to leave unset.
        cases += [("port's unsetWhile must map other settings the bundle lists to the values that leave port unset",
                   {"bin/broken": "# broken\n"},
                   {"description": "Broken", "settings": {"name": "The service's name", "port": {
                       "description": "Its port", "unsetWhile": condition}}})
                  for condition in ({}, "name", {"nmae": ""}, {"port": 0}, {"name": None})]
        cases = [(*case, None) for case in cases]
        # Rules need a setting that says where they go, and a block whose text reads the same at any depth.
        ruled = {"description": "Broken", "settings": {"project": "The project's path"}, "rules": "project"}
        linked = APP_RULES.replace("the command line", "[a script](bin/build)")
        cases += [("rules must name one of its settings that has no choices, and need bundles/broken/AGENTS.md", {}, details,
                   rules)
                  for details, rules in ((ruled, None), ({**ruled, "rules": "path"}, APP_RULES),
                                         ({"description": "Broken", "gitignore": [".build/"]}, APP_RULES))]
        cases += [("bundles/broken/AGENTS.md: needs a title, then a managed block with no relative links", {}, ruled, rules)
                  for rules in ("# App rules\n", APP_RULES.partition("\n\n")[2], linked)]
        for message, files, details, rules in cases:
            with self.subTest(message=message, details=details, rules=rules):
                self.add_bundle(source, "broken", files, details, rules=rules)
                listed = self.sync("--list-bundles", "--ref", "HEAD", source=source, check=False)
                self.assertNotEqual(listed.returncode, 0)
                self.assertIn("bundles/broken", listed.stderr)
                self.assertIn(message, listed.stderr)
                synced = self.sync("--dry-run", "--ref", "HEAD", str(repo), source=source, check=False)
                self.assertNotEqual(synced.returncode, 0)
                self.assertIn(message, synced.stderr)
                shutil.rmtree(source / "bundles/broken")
                self.commit(source, "Drop the broken bundle")
        self.add_bundle(source, "my_service", {"bin/mine": "# mine\n"}, {"description": "Misnamed"})
        misnamed = self.sync("--list-bundles", "--ref", "HEAD", source=source, check=False)
        self.assertIn("bundles/my_service: a bundle's name is lowercase words joined by hyphens", misnamed.stderr)
        shutil.rmtree(source / "bundles/my_service")

        # A release that drops an enabled bundle refuses to sync until the adopter removes it, and removing it still
        # counts its production files.
        shutil.rmtree(source / "bundles/service")
        self.commit(source, "Drop the service bundle")
        self.run_command("git", "tag", "v2.2.0", cwd=source)
        before = snapshot(repo)
        dropped = self.sync(str(repo), source=source, check=False)
        self.assertNotEqual(dropped.returncode, 0)
        self.assertIn("v2.2.0 has no bundle service; it has none. Remove one it dropped with --remove-bundle",
                      dropped.stderr)
        self.assertEqual(snapshot(repo), before)
        removed = self.sync("--remove-bundle", "service", str(repo), source=source).stdout
        self.assertIn("  removed: bin/service-address, ops/service.conf\n  production: ops/service.conf\n", removed)
        self.assertNotIn("bundles", self.manifest(repo))

    def test_a_sync_that_changes_a_bundles_checked_files_gives_the_checks_advice_and_keeps_the_trailers(self):
        # A checked file, such as a linter's rules, runs nowhere in production, but a change to it can fail the
        # adopter's checks, so a sync that changes one takes them rather than the sync-only path.
        source = self.source()
        lint = {"bin/lint": "#!/bin/sh\nexit 0\n", ".lintrc": "rules\n", "config/legacy.lintrc": "old rules\n"}
        self.add_bundle(source, "lint", lint, {"description": "A linter", "checked": [".lintrc", "config/*"]},
                        tag="v2.1.0")
        repo = self.target()
        adopted = self.sync("--init", "--bundle", "lint", str(repo), source=source).stdout
        self.assertIn("  checked: .lintrc, config/legacy.lintrc\n", adopted)
        self.assertEqual(self.references(adopted), {"GUIDE.md#adopt-a-repository"})
        manifest = self.manifest(repo)
        self.assertEqual(manifest["checked"], [".lintrc", "config/legacy.lintrc"])
        manifest["syncCommitTrailers"] = {"Deploy": "skip"}
        self.write_manifest(repo, manifest, "Adopt with the lint bundle")

        self.edit_bundle(source, "lint", "bin/lint", "# upstream change\n", "v2.1.1")
        plain = self.sync(str(repo), source=source).stdout
        self.assertNotIn("checked", plain)
        self.assertEqual(self.references(plain), {"docs/releases.md#sync-only-releases",
                                                  "docs/releases.md#sync-commit-trailers"})
        self.commit(repo, "Sync")
        self.edit_bundle(source, "lint", ".lintrc", "stricter rules\n", "v2.1.2")
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                checked = self.sync(*args, str(repo), source=source).stdout
                self.assertIn("  updated: .lintrc\n  checked: .lintrc\n", checked)
                self.assertEqual(self.references(checked), {"docs/releases.md#checked-files-in-bundles",
                                                            "docs/releases.md#sync-commit-trailers"})
                self.assertIn("bin/check --full", checked)
                self.assertTrue(checked.endswith("\nDeploy: skip\n"))
        self.commit(repo, "Sync a checked change")

        # A release that drops a checked file still counts it, as does removing the bundle, by the manifest's list.
        (source / "bundles/lint/files/config/legacy.lintrc").unlink()
        (source / "bundles/lint/bundle.json").write_text(json.dumps({"description": "A linter",
                                                                    "checked": [".lintrc"]}))
        self.commit(source, "v2.2.0")
        self.run_command("git", "tag", "v2.2.0", cwd=source)
        dropped = self.sync(str(repo), source=source).stdout
        self.assertIn("  removed: config/legacy.lintrc\n  checked: config/legacy.lintrc\n", dropped)
        self.assertEqual(self.manifest(repo)["checked"], [".lintrc"])
        self.commit(repo, "Sync")
        removed = self.sync("--remove-bundle", "lint", str(repo), source=source).stdout
        self.assertIn("  removed: .lintrc, bin/lint\n  checked: .lintrc\n", removed)
        self.assertNotIn("checked", self.manifest(repo))

    def test_a_sync_that_changes_ios_apps_swift_format_gives_the_checks_advice(self):
        # bin/check-ios applies .swift-format's rules, and bin/pre-push-ios refuses a push that changes them without
        # a new pass, which a sync-only commit never records.
        repo = self.target()
        self.sync("--init", "--bundle", "ios-app", "--ref", "WORKTREE", str(repo))
        # The adopter stands in for one on an earlier release, whose rules differed.
        rules = repo / ".swift-format"
        rules.write_text(rules.read_text() + "\n")
        manifest = self.manifest(repo)
        manifest["managed"][".swift-format"] = digest(rules)
        manifest["syncCommitTrailers"] = {"Deploy": "skip"}
        self.write_manifest(repo, manifest, "Adopt with the ios-app bundle")
        synced = self.sync("--ref", "WORKTREE", str(repo)).stdout
        self.assertIn("  updated: .swift-format\n  checked: .swift-format\n", synced)
        self.assertEqual(self.references(synced), {"docs/releases.md#checked-files-in-bundles",
                                                   "docs/releases.md#sync-commit-trailers"})
        self.assertIn("bin/check --full", synced)
        self.assertTrue(synced.endswith("\nDeploy: skip\n"))
        self.assertEqual(self.manifest(repo)["checked"], [".swift-format", "bin/_ios_app.py", "bin/_ios_simulators.py",
                                                          "bin/_ios_tests.py", "bin/_ios_ui_tests.py", "bin/check-ios",
                                                          "bin/check-swift-results", "bin/format-swift"])

    def test_a_sync_asks_for_no_other_sentry_setting_while_sentry_projects_is_empty(self):
        repo = self.target()
        self.sync("--init", "--bundle", "ios-app", "--ref", "WORKTREE", str(repo))
        manifest = self.manifest(repo)
        others = {"sentryOrg", "sentryLabels", "sentryIntakePriority"}
        for settings, named in (({}, others | {"sentryProjects"}),
                                ({"sentryProjects": None}, others | {"sentryProjects"}),
                                ({"sentryProjects": ["app-ios"]}, others),
                                ({"sentryProjects": ["app-ios"], "sentryOrg": "example-org"}, others - {"sentryOrg"}),
                                ({"sentryProjects": []}, set())):
            with self.subTest(settings=settings):
                manifest["bundles"]["ios-app"] = settings
                self.write_manifest(repo, manifest, "Configure the ios-app bundle")
                synced = self.sync("--dry-run", "--ref", "WORKTREE", str(repo)).stdout
                self.assertEqual(set(re.findall(r"\b(sentry\w+) \(", synced)), named)
                self.assertIn(" scheme (The app's shared Xcode scheme", synced)
                # An optional one, which this adopter lacks too.
                self.assertNotIn("moreTestPlans", synced)

    def test_the_ios_app_bundle_syncs_its_telemetry_package_as_production_code(self):
        package = ROOT / "bundles/ios-app/files/Packages/AppTelemetry"
        # The package's files as sync reads this checkout: tracked, or untracked and not ignored.
        files = self.run_command("git", "ls-files", "--cached", "--others", "--exclude-standard",
                                 cwd=package).stdout.splitlines()
        self.assertIn("Package.swift", files)
        self.assertRegex((package / "Package.swift").read_text(),
                         r'\.package\(url: "https://github\.com/getsentry/sentry-cocoa\.git", exact: "\d+\.\d+\.\d+"\)')
        repo = self.target()

        adopted = self.sync("--init", "--bundle", "ios-app", "--ref", "WORKTREE", str(repo)).stdout
        manifest = self.manifest(repo)
        self.assertIn("ios-app", manifest["bundles"])
        for relative in files:
            synced = repo / "Packages/AppTelemetry" / relative
            self.assertEqual(synced.read_bytes(), (package / relative).read_bytes(), relative)
            self.assertEqual(manifest["managed"]["Packages/AppTelemetry/" + relative], digest(synced), relative)
        # What builds into the app is production code; the package's README is not.
        built = {"Packages/AppTelemetry/" + relative for relative in files
                 if relative == "Package.swift" or relative.startswith("Sources/")}
        self.assertEqual({path for path in manifest["production"] if path.startswith("Packages/AppTelemetry/")}, built)
        self.assertIn("production: Packages/AppTelemetry/Package.swift", adopted)
        # An adopter links the bundle's page, as its documents check requires.
        index = repo / "docs/README.md"
        index.write_text(index.read_text() + "- [iOS app tooling](ios-app/README.md): the bundle's steps.\n")
        self.check_documents(repo)
        self.commit(repo, "Adopt with the ios-app bundle")

        removed = self.sync("--remove-bundle", "ios-app", "--ref", "WORKTREE", str(repo)).stdout
        self.assertIn("production: Packages/AppTelemetry/Package.swift", removed)
        self.assertFalse((repo / "Packages").exists())
        self.assertNotIn("bundles", self.manifest(repo))

    def test_the_adopters_check_names_a_bundles_docs_page_until_the_index_links_it(self):
        page = "vps-service/README.md"
        link = "- [Shared VPS deployment](" + page + "): this app's deployment.\n"

        # Adopting with the bundle, or enabling it later, leaves the check failing until docs/README.md links its page.
        fresh, later = self.target("fresh"), self.target("later")
        self.sync("--init", "--bundle", "vps-service", "--ref", "WORKTREE", str(fresh))
        self.sync("--init", "--ref", "WORKTREE", str(later))
        self.commit(later, "Adopt")
        self.sync("--bundle", "vps-service", "--ref", "WORKTREE", str(later))
        for repo in (fresh, later):
            with self.subTest(repo=repo.name):
                self.assertIn("docs/" + page + ": active page missing from docs/README.md",
                              self.check_documents(repo, check=False).stderr)
                index = repo / "docs/README.md"
                index.write_text(index.read_text() + link)
                self.check_documents(repo)
        self.commit(fresh, "Adopt with the vps-service bundle")

        # Removing the bundle leaves its link dangling, which the check names until the index drops it.
        self.sync("--remove-bundle", "vps-service", "--ref", "WORKTREE", str(fresh))
        self.assertIn("docs/README.md: missing link destination " + page,
                      self.check_documents(fresh, check=False).stderr)
        index = fresh / "docs/README.md"
        index.write_text(index.read_text().replace(link, ""))
        self.check_documents(fresh)

    def test_sync_warns_when_a_public_github_adopter_lacks_secret_scanning(self):
        def repository(visibility, scanning, protection):
            return {"visibility": visibility, "security_and_analysis": {
                "secret_scanning": {"status": scanning}, "secret_scanning_push_protection": {"status": protection}}}
        self.repositories.write_text(json.dumps({
            "repos/example-owner/exposed": repository("public", "disabled", "disabled"),
            "repos/example-owner/partial": repository("public", "enabled", "disabled"),
            "repos/example-owner/protected": repository("public", "enabled", "enabled"),
            "repos/example-owner/private": repository("private", "disabled", "disabled"),
            # GitHub omits the settings for a viewer without admin access.
            "repos/example-owner/unreadable": {"visibility": "public"},
        }))
        remotes = {
            "exposed": "git@github.com:example-owner/exposed.git",
            "partial": "https://github.com/example-owner/partial",
            "protected": "ssh://git@github.com/example-owner/protected.git",
            "private": "git@github.com:example-owner/private.git",
            "unreadable": "git@github.com:example-owner/unreadable.git",
            "missing": "git@github.com:example-owner/missing.git",
            "elsewhere": "git@gitlab.com:example-owner/elsewhere.git",
            "local": None,
        }
        outputs = {}
        for name, remote in remotes.items():
            repo = self.target(name)
            if remote:
                self.run_command("git", "remote", "add", "origin", remote, cwd=repo)
            outputs[name] = self.sync("--init", "--dry-run", "--ref", "WORKTREE", str(repo)).stdout
        enable = ("gh api -X PATCH repos/example-owner/exposed"
                  " -f 'security_and_analysis[secret_scanning][status]=enabled'"
                  " -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'")
        self.assertIn("warning: example-owner/exposed is a public GitHub repository with secret scanning and push"
                      " protection disabled; enable them with: " + enable + "\n", outputs["exposed"])
        self.assertIn("warning: example-owner/partial is a public GitHub repository with push protection disabled;",
                      outputs["partial"])
        self.assertIn("note: could not check secret scanning on example-owner/unreadable: ", outputs["unreadable"])
        self.assertIn("note: could not check secret scanning on example-owner/missing: gh: Not Found (HTTP 404)\n",
                      outputs["missing"])
        for name in ("protected", "private", "elsewhere", "local"):
            self.assertNotIn("secret scanning", outputs[name], name)
        calls = [json.loads(line) for line in self.gh_calls.read_text().splitlines()]
        self.assertEqual(sorted(calls), sorted(["api", "repos/example-owner/" + name] for name in
                                               ("exposed", "partial", "protected", "private", "unreadable", "missing")))
        # A sync that writes warns too, and the warning never fails it.
        result = self.sync("--init", "--ref", "WORKTREE", str(self.base / "exposed"))
        self.assertIn("enable them with: " + enable + "\n", result.stdout)
        self.assertTrue((self.base / "exposed/.project-starter.json").is_file())

    def test_status_reports_versions_overrides_and_drift(self):
        fleet = self.base / "projects"
        fleet.mkdir()
        for name in ("current", "drifted", "overridden"):
            repo = fleet / name
            repo.mkdir()
            self.run_command("git", "init", "-b", "main", cwd=repo)
            self.run_command("git", "commit", "--allow-empty", "-m", "Start", cwd=repo)
            self.sync("--init", "--ref", "WORKTREE", str(repo))
        doctor = fleet / "drifted/bin/doctor"
        doctor.write_text(doctor.read_text() + "# drift\n")
        manifest_path = fleet / "overridden/.project-starter.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["overrides"] = {"bin/doctor": "Local diagnostics"}
        manifest_path.write_text(json.dumps(manifest))
        (fleet / "unrelated").mkdir()
        status = self.sync("--status", "--root", str(fleet), "--ref", "WORKTREE")
        lines = {line.split()[0]: line for line in status.stdout.splitlines() if line.strip() and line[0] != " "}
        self.assertNotIn("unrelated", lines)
        self.assertIn("drift 1", lines["drifted"])
        self.assertIn("drift 0", lines["current"])
        self.assertIn("overrides 1", lines["overridden"])

    def fleet_of_two_releases(self):
        """Return a source whose v2.2.0 changes, adds, and drops a file of its service bundle, and a fleet's folder."""
        source = self.source()
        files = {**SERVICE, "ops/retired.conf": "Restart=no\n"}
        self.set_version(source, "2.1.0")
        self.add_bundle(source, "service", files, SERVICE_DETAILS, tag="v2.1.0")
        self.set_version(source, "2.2.0")
        (source / "bundles/service/files/ops/retired.conf").unlink()
        self.add_bundle(source, "service", {"bin/service-stop": "#!/bin/sh\n"}, SERVICE_DETAILS)
        self.edit_bundle(source, "service", "bin/service-address", "# upstream change\n", "v2.2.0")
        fleet = self.base / "projects"
        fleet.mkdir()
        return source, fleet

    def test_status_reports_files_a_merge_left_from_another_release(self):
        source, fleet = self.fleet_of_two_releases()
        repo = self.target("projects/merged")
        self.sync("--init", "--ref", "v2.1.0", str(repo), source=source)
        self.commit(repo, "Adopt")
        # A branch enables the bundle while main takes the next release, which changes nothing else but the version.
        self.run_command("git", "switch", "-c", "bundle", cwd=repo)
        self.sync("--ref", "v2.1.0", "--bundle", "service", str(repo), source=source)
        self.commit(repo, "Enable the service bundle")
        self.run_command("git", "switch", "main", cwd=repo)
        self.sync(str(repo), source=source)
        self.assertEqual(self.run_command("git", "diff", "--name-only", cwd=repo).stdout, ".project-starter.json\n")
        self.commit(repo, "Sync")
        self.run_command("git", "merge", "--no-edit", "bundle", cwd=repo)
        self.assertEqual(self.manifest(repo)["ref"], "v2.2.0")
        self.check_documents(repo)

        # One file the release changed, one it added, and one it dropped differ, though none has local changes.
        clean = "merged  2.2.0 (v2.2.0)  drift 0  overrides 0  bundles service"
        self.assertEqual(self.status(fleet, source), {
            "merged": clean + "  3 files don't match v2.2.0; run bin/sync to update them"})
        self.sync(str(repo), source=source)
        self.assertEqual(self.status(fleet, source), {"merged": clean})
        self.assertTrue((repo / "bin/service-stop").is_file())
        self.assertFalse((repo / "ops/retired.conf").exists())

    def test_status_counts_a_single_changed_or_added_file(self):
        source, fleet = self.fleet_of_two_releases()
        for name, relative in {"changed": "bin/service-address", "added": "bin/service-stop"}.items():
            repo = self.target("projects/" + name)
            self.sync("--init", "--bundle", "service", str(repo), source=source)
            # An earlier release's manifest records that release's file, or none where the later release adds it.
            manifest = self.manifest(repo)
            path = repo / relative
            if name == "changed":
                path.write_text("# An earlier release's file\n")
                manifest["managed"][relative] = digest(path)
            else:
                path.unlink()
                del manifest["managed"][relative]
            self.write_manifest(repo, manifest, "Adopt")
        self.assertEqual(self.status(fleet, source), {
            name: name + "  2.2.0 (v2.2.0)  drift 0  overrides 0  bundles service"
                         "  1 file doesn't match v2.2.0; run bin/sync to update it" for name in ("changed", "added")})

    def test_status_adds_nothing_for_an_adopter_that_matches_its_release(self):
        source, fleet = self.fleet_of_two_releases()
        for name, args in {"latest": (), "older": ("--ref", "v2.1.0"), "overridden": (),
                           "bundled": ("--bundle", "service")}.items():
            repo = self.target("projects/" + name)
            self.sync("--init", *args, str(repo), source=source)
            self.commit(repo, "Adopt")
        overridden = fleet / "overridden"
        doctor = overridden / "bin/doctor"
        doctor.write_text(doctor.read_text() + "# local diagnostics\n")
        self.write_manifest(overridden, {**self.manifest(overridden), "overrides": {"bin/doctor": "Local diagnostics"}},
                            "Override doctor")
        self.assertEqual(self.status(fleet, source), {
            "latest": "latest  2.2.0 (v2.2.0)  drift 0  overrides 0",
            "older": "older  2.1.0 (v2.1.0)  drift 0  overrides 0  behind 2.2.0 (v2.2.0)",
            "overridden": "overridden  2.2.0 (v2.2.0)  drift 0  overrides 1",
            "bundled": "bundled  2.2.0 (v2.2.0)  drift 0  overrides 0  bundles service",
        })

    def test_status_says_when_it_cannot_compare_an_adopter_with_its_release(self):
        source, fleet = self.fleet_of_two_releases()
        self.run_command("git", "tag", "v2.1.1", "v2.1.0", cwd=source)
        for name, args in {"checkout": ("--ref", "WORKTREE"), "deleted": ("--ref", "v2.1.1"), "latest": (),
                           "unbundled": ()}.items():
            repo = self.target("projects/" + name)
            self.sync("--init", *args, str(repo), source=source)
            self.commit(repo, "Adopt")
        self.run_command("git", "tag", "-d", "v2.1.1", cwd=source)
        # The release the manifest names lacks a bundle it enables, which only --remove-bundle settles.
        unbundled = fleet / "unbundled"
        self.write_manifest(unbundled, {**self.manifest(unbundled), "bundles": {"retired": {}}}, "Enable a bundle")
        self.assertEqual(self.status(fleet, source), {
            "checkout": "checkout  2.2.0 (worktree)  drift 0  overrides 0"
                        "  files not compared: worktree names no release",
            "deleted": "deleted  2.1.0 (v2.1.1)  drift 0  overrides 0  behind 2.2.0 (v2.2.0)"
                       "  files not compared: v2.1.1 isn't in this repository",
            "latest": "latest  2.2.0 (v2.2.0)  drift 0  overrides 0",
            "unbundled": "unbundled  2.2.0 (v2.2.0)  drift 0  overrides 0  bundles retired"
                         "  files not compared: Project Starter v2.2.0 has no bundle retired; it has service. Remove"
                         " one it dropped with --remove-bundle retired",
        })

    def test_status_lists_the_managed_names_each_adopters_own_files_import(self):
        python = "#!/usr/bin/env python3\n"
        # The imports adopters' own files made on 2026-11-18, the cases issue #95 lists.
        fleet = {
            "health": {
                "bin/pre-push-application": python + "from _checks import application_checks, application_variables\n",
                # The test runs this script, so the import inside the string counts.
                "tests/test_pre_push.py": 'FULL_CHECK = """import sys\nsys.path.insert(0, "bin")\n'
                                          'from _checks import application_checks, application_variables\n"""\n',
            },
            "podhaven": {
                "bin/pre-push-application": python + "from _checks import pass_record\n",
                "bin/smoke-knowledge": python + "def main():\n    if True:\n"
                                       "        from _checks import link_targets, local_target\n",
                "bin/_worktrees.py": "from _knowledge import atomic_json, git, git_environment, primary_checkout,"
                                     " read_json, stamp\n",
                "bin/prune-worktree-caches": "#!/usr/bin/python3 -B\nfrom _knowledge import atomic_json, stamp\n",
            },
            "other": {
                # A module import names what the file reads from it, or every name when it hands the module on.
                "tools/report.py": "import _checks\nimport _knowledge as knowledge\n"
                                   "_checks.validate(root)\nprint(knowledge.stamp())\n",
                "tools/inspect.py": "import _knowledge\nhelp(_knowledge)\n",
                "tools/everything.py": "from _checks import *\n",
                "tools/template.py": "PREFIX = 'from _knowledge import ('\n",
                # A Python file that imports none, and files that aren't Python, list nothing.
                "tools/unrelated.py": "import balance_checks\nfrom json import loads\n",
                "bin/setup-application": "#!/bin/sh\n# from _checks import digest\n",
                "notes.md": "from _knowledge import git\n",
            },
        }
        root = self.base / "projects"
        root.mkdir()
        for name, files in fleet.items():
            repo = root / name
            repo.mkdir()
            self.run_command("git", "init", "-b", "main", cwd=repo)
            self.sync("--init", "--ref", "WORKTREE", str(repo))
            for relative, text in files.items():
                (repo / relative).parent.mkdir(parents=True, exist_ok=True)
                (repo / relative).write_text(text)
            self.commit(repo, "Adopt")
        broken = root / "other/bin/broken"
        broken.write_text(python + "from _checks import (\n")
        self.commit(root / "other", "Break a script")
        (root / "other/untracked.py").write_text("from _checks import digest\n")

        status = self.sync("--status", "--root", str(root), "--ref", "WORKTREE").stdout
        imports, unparsed, adopter = {}, {}, None
        for line in status.splitlines():
            if not line.startswith(" "):
                adopter = line.split()[0]
                self.assertIn("drift 0", line)
                continue
            if " has unknown imports: " in line:
                unparsed.setdefault(adopter, []).append(line.strip())
            else:
                path, names = line.strip().split(" imports ")
                imports.setdefault(adopter, {})[path] = names.split(", ")
        self.assertEqual(imports, {
            "health": {
                "bin/pre-push-application": ["_checks.application_checks", "_checks.application_variables"],
                "tests/test_pre_push.py": ["_checks.application_checks", "_checks.application_variables"],
            },
            "podhaven": {
                "bin/_worktrees.py": ["_knowledge.atomic_json", "_knowledge.git", "_knowledge.git_environment",
                                      "_knowledge.primary_checkout", "_knowledge.read_json", "_knowledge.stamp"],
                "bin/pre-push-application": ["_checks.pass_record"],
                "bin/prune-worktree-caches": ["_knowledge.atomic_json", "_knowledge.stamp"],
                "bin/smoke-knowledge": ["_checks.link_targets", "_checks.local_target"],
            },
            "other": {
                "tools/everything.py": ["_checks.*"],
                "tools/inspect.py": ["_knowledge.*"],
                "tools/report.py": ["_checks.validate", "_knowledge.stamp"],
            },
        })
        # A file that doesn't parse is reported, not skipped.
        self.assertEqual(set(unparsed), {"other"})
        self.assertEqual(len(unparsed["other"]), 2, unparsed)
        self.assertRegex(unparsed["other"][0], r"^bin/broken has unknown imports: it doesn't parse: .+ on line 2$")
        self.assertRegex(unparsed["other"][1], r"^tools/template.py has unknown imports: the string on line 1 imports a"
                                               r" managed module, but it doesn't parse: .+ on line 1$")

    def test_status_lists_own_files_that_name_managed_modules(self):
        # Tests that copy a managed module into a fixture to run managed scripts there, as adopters' did on 2026-11-19,
        # the cases issue #100 lists.
        fleet = {
            "health": {
                # The test also runs a script that imports from a module, so both reports list it.
                "tests/test_pre_push.py": '"""The fixture carries the real bin/_checks.py and bin/_knowledge.py."""\n'
                                          'FULL_CHECK = "from _checks import application_checks\\n"\n'
                                          'for name in ("bin/pre-push-application", "bin/_checks.py",'
                                          ' "bin/_knowledge.py"):\n    print(name)\n',
                # A file name that only ends in a module's name, and a run of bin/check, name no managed module.
                "bin/check-application": "#!/bin/sh\nfind tests -name 'test_*.py' ! -name test_knowledge.py\n"
                                         "bin/check --full\n",
                ".github/workflows/ci.yml": "steps:\n  - run: bin/check --full\n",
            },
            "podhaven": {
                "bin/tests/test_pre_push_application.py": 'for name in ("hooks/pre-push", "knowledge-hook",'
                                                          ' "_knowledge.py", "check", "_checks.py"):\n'
                                                          '    shutil.copy2(BIN / name, fixture / "bin" / name)\n',
                "bin/tests/test_setup_application.py": 'for name in ("setup-application", "_worktrees.py",'
                                                       ' "_knowledge.py"):\n    print(name)\n',
            },
            "other": {
                # Any language counts, and only a whole file name does.
                "test/deployment.test.js": "const kept = ['bin/_knowledge.py', 'bin/test_checks.py',"
                                           " 'my_checks.py'];\n",
                # Markdown pages and files that aren't text list nothing.
                "docs/testing.md": "Tests copy `bin/_checks.py` into a fixture.\n",
                "assets/archive.bin": b"\0bin/_checks.py\n",
            },
        }
        root = self.base / "projects"
        root.mkdir()
        for name, files in fleet.items():
            repo = root / name
            repo.mkdir()
            self.run_command("git", "init", "-b", "main", cwd=repo)
            self.sync("--init", "--ref", "WORKTREE", str(repo))
            for relative, content in files.items():
                (repo / relative).parent.mkdir(parents=True, exist_ok=True)
                (repo / relative).write_bytes(content if isinstance(content, bytes) else content.encode())
            self.commit(repo, "Adopt")
        # Every manifest names the managed modules, and neither it nor a managed or untracked file is listed.
        self.assertIn('"bin/_checks.py"', (root / "other/.project-starter.json").read_text())
        doctor = root / "other/bin/doctor"
        doctor.write_text(doctor.read_text() + "# Loads bin/_checks.py\n")
        self.commit(root / "other", "Drift a managed file")
        (root / "other/untracked.py").write_text("COPIED = 'bin/_checks.py'\n")

        status = self.sync("--status", "--root", str(root), "--ref", "WORKTREE").stdout
        named, imports, adopter = {}, {}, None
        for line in status.splitlines():
            if not line.startswith(" "):
                adopter = line.split()[0]
            elif " names " in line:
                path, names = line.strip().split(" names ")
                named.setdefault(adopter, {})[path] = names.split(", ")
            else:
                imports.setdefault(adopter, []).append(line.strip())
        self.assertEqual(named, {
            "health": {"tests/test_pre_push.py": ["bin/_checks.py", "bin/_knowledge.py"]},
            "podhaven": {
                "bin/tests/test_pre_push_application.py": ["_checks.py", "_knowledge.py"],
                "bin/tests/test_setup_application.py": ["_knowledge.py"],
            },
            "other": {"test/deployment.test.js": ["bin/_knowledge.py"]},
        })
        self.assertEqual(imports, {"health": ["tests/test_pre_push.py imports _checks.application_checks"]})

    def test_status_lists_own_files_that_name_managed_scripts(self):
        # Files that run a managed script in place, as Screenr's did on 2026-12-23, the case issue #215 describes.
        files = {
            # The adopter's own script starts the managed one beside it, and its test names only the adopter's.
            ".agents/scripts/sentry-cli/summarize_log_tails.py":
                'subprocess.run([sys.executable, str(Path(__file__).with_name("search_related_errors.py"))])\n',
            "tests/test_sentry_cli_helpers.py": 'run_helper("summarize_log_tails.py")\n',
            # A path counts whole or in quoted parts, in any language.
            "tests/test_metrickit.py": 'SUMMARIZE = ".agents/scripts/sentry-cli/summarize_metrickit_diagnostic.py"\n',
            "tests/test_release.py": 'run([str(ROOT / "bin" / "testflight"), "bin/testflight"])\n',
            "test/hooks.test.js": 'spawn(path.join(root, "bin", "hooks", "pre-push"));\nspawn(`${root}/bin/doctor`);\n',
            # A script without an extension counts only by its path, since its name alone is an ordinary word.
            "tests/test_words.py": 'WORDS = ("check", "doctor", "testflight", "hooks/pre-push")\n',
            # Another file's name or path that only holds a managed script's names none.
            "tests/test_others.py": 'OTHERS = ("bin/setup-application", "bin/doctor.log", "bin/setup/notes",'
                                    ' "sbin/setup", "my_search_related_errors.py")\n',
            # Almost every adopter runs bin/check on its real checkout, so naming it lists nothing.
            "bin/check-application": "#!/bin/sh\n# bin/check --full runs this.\n",
            # Nor does a managed file that isn't a script, or a page.
            "tests/test_rules.py": 'RULES = (".swift-format", "sender_location_rule.json")\n',
            "docs/errors.md": "Run `search_related_errors.py`, then `bin/doctor`.\n",
        }
        root = self.base / "projects"
        repo = root / "screenr"
        repo.mkdir(parents=True)
        self.run_command("git", "init", "-b", "main", cwd=repo)
        self.sync("--init", "--bundle", "ios-app", "--ref", "WORKTREE", str(repo))
        for relative, text in files.items():
            (repo / relative).parent.mkdir(parents=True, exist_ok=True)
            (repo / relative).write_text(text)
        self.commit(repo, "Adopt")

        status = self.sync("--status", "--root", str(root), "--ref", "WORKTREE").stdout
        self.assertEqual(status.splitlines()[1:], [
            "  .agents/scripts/sentry-cli/summarize_log_tails.py names search_related_errors.py",
            "  test/hooks.test.js names bin/doctor, bin/hooks/pre-push",
            "  tests/test_metrickit.py names .agents/scripts/sentry-cli/summarize_metrickit_diagnostic.py",
            "  tests/test_release.py names bin/testflight",
        ])


if __name__ == "__main__":
    unittest.main()
