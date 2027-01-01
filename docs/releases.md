---
status: current
---

# Releases and fleet sync

Project Starter ships as semver tags. `bin/sync` installs a tagged release
into adopters, and the [changelog](../CHANGELOG.md) tells them what changed
and what needs manual follow-up. The decisions behind this process are in the
[template design](template-design.md#project-starter-20--2026-10-09).

The commit that sets a release's version and changelog entry is part of the
work it ships: review and land them together, so only the tag and the fleet
sync, which commit nothing here, follow the landing.

## What sync manages

| Category | Files | Sync behavior |
| --- | --- | --- |
| Managed | The foundation, everything in `starter/` not listed below, and for each [bundle](#bundles) the adopter enables, `bundles/<name>/files/` and the [choices](#choices-in-bundle-settings) its settings list | Replaced each release; hashes recorded in `.project-starter.json` and verified by every `bin/check` mode. |
| Managed blocks | The marked sections of `AGENTS.md`, `.gitignore`, whose block ends with the `.gitignore` lines of each [bundle](#bundles) the adopter enables, and each other `AGENTS.md` that holds a [bundle's rules](#rules-in-bundles) | Only the text between the `project-starter:begin` and `project-starter:end` markers is replaced and hashed. |
| Project-owned | `README.md`, `docs/README.md`, `memory/README.md`, `docs/development-workflow.md`, `docs/git-remotes.md`, `.config/knowledge.json`, `.github/workflows/check.yml` | Copied by `--init` when missing, then never changed. |

A managed file that differs from its recorded hash is a conflict, and sync
writes nothing until it is resolved. Move the change into an extension point
(`bin/check-application`, `bin/setup-application`, or
`bin/pre-push-application`),
record an override with its reason in `.project-starter.json`, or discard it
with `--force`. Sync skips overridden files and reports upstream changes to
them. Add a new extension point once a second repository needs the same
override. A new managed file whose path holds a file sync does not manage is
a conflict too; move or delete that file first.

`bin/sync` names each file it adds, updates, or removes, except that it gives a
folder with more than 10 of them as a count, such as
`Packages/ClipArt/Drawings/ (429 files)`. `.project-starter.json` records every
path.

## Bundles

A bundle is an opt-in set of managed files and `.gitignore` lines that
adopters of one kind share, such as iOS apps. `bundles/<name>/bundle.json`
describes it, and `bundles/<name>/files/` holds what sync installs, at its
paths in the adopter, beside any files it installs
[by choice](#choices-in-bundle-settings). The rest of the bundle's folder
stays here: its tests, in `tests/`, which `bin/check` runs and which should
sync the bundle into a fixture adopter and run its files there, and a
`README.md` that records its choices for maintainers, such as where its
commands write output.
`bundle.json` holds:

- `description`: one line, which `bin/sync --list-bundles` prints.
- `settings`: each [setting](#bundle-settings) the bundle needs, mapped to a
  one-line description, or to an object of its `description` and one of
  `unsetWhile`, the values of other settings that together leave it unneeded,
  such as `{"sentryProjects": []}`; `optional`, which is `true` for one that an
  adopter may leave unset, for which the bundle's scripts have a default; or
  its [`choices`](#choices-in-bundle-settings).
- `rules`: the setting, one without choices, that says where the bundle's
  [rules](#rules-in-bundles) go.
- `production`: patterns, such as `Packages/Telemetry/*`, where `*` also
  matches `/`, for its [production files](#production-files-in-bundles).
- `checked`: patterns, as for `production`, for its
  [checked files](#checked-files-in-bundles).
- `gitignore`: patterns, such as `.build/`, that sync adds to the end of the
  managed `.gitignore` block under a comment naming the bundle.

`bin/sync --bundle <name>` enables a bundle, with `--init` or in a later sync,
and later syncs keep it. `--remove-bundle <name>` removes its unchanged files,
its `.gitignore` lines, its rules, and its settings. A sync that adds a bundle's
`.gitignore` lines names them; remove the adopter's own lines that they
cover. A bundle's files are managed files: hashes, conflicts,
overrides, drift, and the scans for
[imports of managed modules](#imports-of-managed-modules) and
[tests that run managed scripts](#tests-that-run-managed-scripts) treat them
as they treat the foundation's, and `bin/sync --status` names each adopter's
bundles. An adopter's `bin/check` requires its `docs/README.md` to reach each
page a bundle syncs under `docs/`, as the
[engineering policy](../starter/docs/foundation/engineering-policy.md#project-starter-bundles)
tells it, so a release that adds, moves, or removes one gives each adopter
that enables the bundle a manual follow-up to update its links.
Sync refuses a release in which a bundle takes a path the foundation
or another bundle syncs, or breaks these rules, and `bin/check` here runs the
same check. A release that drops a bundle refuses to sync an adopter that
enables it until `--remove-bundle` removes it. An adopter that enables no
bundle syncs as before.

Beside each bundle's Python tests, `bundles/ios-app/tests/test-swift` runs the
tests of the bundles' Swift packages, for iOS in the Simulator or on the Mac.
Hosted runners skip them, so `bin/check` runs it on the Mac for each bundle
whose packages a change touches, as
[validation](validation.md#swift-package-tests) describes.

### Bundle settings

An adopter's `.project-starter.json` maps each bundle it enables to that
bundle's settings, such as an app's names:

```json
"bundles": {
  "ios-app": {"scheme": "Groceries", "sentryProjects": ["groceries-ios", "groceries-server"]}
}
```

Settings are tracked, so they never hold secrets; a setting may name an
untracked file that does. Sync keeps them, and each sync and dry run,
`--init` included, names each setting the bundle's `bundle.json` lists that
the adopter lacks, except an optional one, or one whose `unsetWhile` the
adopter's other settings match. A bundle's scripts read them through the
managed `bin/_checks.py`: `bundle_settings("ios-app", "scheme")` returns the
bundle's settings, or exits with a message naming each listed setting that is
missing or null.

#### Choices in bundle settings

A setting can choose which of a bundle's optional files an adopter gets, as
`clip-art`'s `sets` does. `bundle.json` maps each choice it offers to a one-line
description, and `bundles/<name>/choices/<setting>/<choice>/` holds the choice's
files, as `files/` holds those every adopter gets. The adopter's setting lists
the choices it takes:

```json
"bundles": {
  "clip-art": {"sets": ["groceries", "household"]}
}
```

A sync after a change to the setting adds and removes files to match. Until the
adopter sets it, sync copies the files of every choice and names the choices, so
an update never takes away files that an adopter uses. Sync refuses a setting
that lists none, or one the release doesn't offer.

When several choices, or a choice and `files/`, hold the same `.json` file, such
as each set's part of a catalog, sync joins them into one, first `files/`'s, then
the choices' in the setting's order. Each must be an object. Their lists join, an
entry that several of them hold keeping only its last place, and any other value
comes from the first that has it. No other file may be in two.

### Rules in bundles

A bundle can share rules for agents, as `ios-app` does for iOS code.
`bundles/<name>/AGENTS.md` holds them in a managed block, as
`starter/AGENTS.md` holds the foundation's, and `rules` in `bundle.json` names
the setting whose path says where they go: the `AGENTS.md` in that path's
folder. With `"rules": "project"`, an adopter whose `project` is
`ios/App.xcodeproj` gets them in `ios/AGENTS.md`, which sync creates, or adds
the block to, below its title. One whose project is at the root gets them at
the end of the foundation's block in the root `AGENTS.md`. When the setting
changes, the rules move, and removing the bundle takes them out; the project's
own text stays. Until the adopter records the setting, sync says that the rules
wait for it, so record it, commit, and sync again.

The block may hold no relative links, since adopters hold it at different
depths. Every session under it reads it, so keep it to rules that every adopter
of the bundle needs, and leave out what the foundation's block, the engineering
policy, or `~/AGENTS.md` says. An adopter adds its own rules after the block,
with each exception to a shared rule and its reason. A release that adds or
changes a rule gives each adopter whose own text now repeats or contradicts it
a manual follow-up. An adopter that needs a new exception commits it with the
sync, so that no session reads the rule without it.

### Production files in bundles

Some bundle files run in production or ship inside an application, such as a
deploy kit or a Swift package. In an adopter they are production code, so a
sync that adds, changes, or removes one reaches the adopter as its production
code does: through its pull request, or whatever path its rules give
production code, with `bin/check --full`, its other checks, and its
deployment rules, never as a sync-only `[skip ci]` commit. Sync it in a
worktree on its own branch for a pull request. The adopter's manifest lists
these files under `production`, which keeps counting one after its bundle is
removed or dropped. A sync that touches one lists it under `production`,
closes with this rule instead of the sync-only advice, and withholds the
[sync commit trailers](#sync-commit-trailers).

A release that changes a bundle's production file uses the
[full process](#cut-a-release), and its manual follow-up names the adopters
that enable the bundle, which `bin/sync --status` lists. Each of them takes
the [fleet sync](#sync-the-fleet) steps on the path above.

### Checked files in bundles

Some bundle files run nowhere in production but decide whether an adopter's
checks pass, and a change to one makes those checks run again rather than
reuse an earlier pass. In the `ios-app` bundle, `bin/check-ios` applies
`.swift-format`'s rules, which can fail the adopter's Swift files, and a pass
covers that file as it covers the app's, so `bin/pre-push-ios` refuses to
push a change to it without a new pass. The bundle's check scripts,
`bin/check-ios`, `bin/check-swift-results`, `bin/format-swift`,
`bin/_ios_app.py`, `bin/_ios_simulators.py`, `bin/_ios_tests.py`, and
`bin/_ios_ui_tests.py`, decide which warnings, skipped tests, and diagnostics
fail an unchanged app, which tests run, and where, and a pass records their
content as it records the Xcode version, so `bin/check-ios --reuse` runs the
check again after one changes, while the push gate, which compares only the
app's files, `.swift-format`, and the check's settings, lets the change
through. After a change to only `.swift-format` or `bin/format-swift`, which
no build or test reads, it runs
[only the format step](../bundles/ios-app/README.md#passes-for-a-new-formatter).
A file whose change would keep an earlier pass doesn't belong under
`checked`, since the checks its sync takes would test nothing new.
`bundle.json` lists them under `checked`, and the adopter's manifest records
them, so removing or dropping the bundle still counts them. A sync that adds,
changes, or removes one lists it under `checked` and is never sync-only:
commit the synced files without `[skip ci]`, run `bin/check --full`, which
records `ios-app`'s pass only for committed files, commit any fix it needs,
push, and confirm CI. A fix to production code, such as reformatted Swift
files, takes the adopter's path for production code, with the sync's commit,
since that commit fails the checks without the fix. That commit keeps
the [sync commit trailers](#sync-commit-trailers), since nothing it changes
runs in production. A production file needs no `checked` entry, since its own
path runs the checks.

A release that changes a checked file gives each adopter that enables its
bundle, which `bin/sync --status` lists, a manual follow-up: take these
steps, and fix what the checks find, such as with `bin/format-swift` for new
Swift rules.

## Imports of managed modules

Some adopters' own code imports functions from the managed `bin/_checks.py`
and `bin/_knowledge.py`, or from a module a bundle installs in `bin/`, such
as a `bin/pre-push-application` or its tests.
A sync replaces those modules without checking that code, so
`bin/sync --status` lists, under each adopter, each of its own files that
imports from them and the names it imports. An adopter's own files are its
tracked Python files, by a `.py` name or a Python shebang, that its
`.project-starter.json` doesn't list as managed. The scan finds imports at
any depth, and in a string that imports a managed module, such as a script a
test runs. It reports a file, or such a string, that doesn't parse instead of
skipping it. A name such as `_checks.*` means the file may use any name in
the module.

Before writing a release's manual follow-up, read its diff of those modules
from the previous release,
`git diff <previous tag> -- starter/bin/_checks.py starter/bin/_knowledge.py ':(glob)bundles/*/files/bin/*.py'`,
against the listed names. The list doesn't judge which names changed, since
a function's behavior can change through a helper it calls. A release that
renames or removes a listed name, or changes its parameters or behavior,
gives each adopter that imports it a manual follow-up to update and check
that code. Those adopters then take the [fleet sync](#sync-the-fleet) steps
with checks, not a sync-only commit.

## Tests that run managed scripts

Some adopters' own tests run managed scripts, such as `bin/check`, the
pre-push hook, or a bundle's Sentry helpers, so a release that changes those
scripts can fail them. A sync-only adopter runs no checks, so such a failure
would otherwise surface only when an unrelated later push runs the tests. A
test runs one in either of two ways:

- **Against a fixture repository.** Wherever it sits, every managed script
  relies on a managed module in `bin/`, such as `_checks.py`, `_knowledge.py`,
  or a bundle's `_sentry.py`, and those modules find the repository from their
  own path, so the test copies one into its fixture. A bundle's
  [production files](#production-files-in-bundles) are the exception: the
  deploy kit's scripts in `ops/vps-service/` rely on a module beside them, but
  their syncs run the adopter's full checks anyway.
- **In place.** The test, or the adopter's own code that it runs, names the
  script. Screenr's test of its `summarize_log_tails.py` reaches the managed
  `search_related_errors.py` that way.

`bin/sync --status` therefore lists, under each adopter, each of its own
tracked text files that names a managed script or module, and the names it
uses. A `.py` file counts by its file name, with or without its folder, such
as `_checks.py` or `bin/_sentry.py`. Only a whole file name counts, so
`test_checks.py` doesn't name `_checks.py`. A script without an extension
counts only by its path, whole or in quoted parts, such as `bin/testflight` or
`"bin" / "testflight"`, and `bin/check` doesn't count, since almost every
adopter's workflow and `bin/check-application` name it. Here an adopter's own
files are its tracked files in any language, other than
`.project-starter.json`, Markdown pages, and the files its manifest lists as
managed. A listed file that runs no managed script, such as one that names a
module in a list of paths, costs only a test run.

When a release's diff from the previous tag changes anything under
`starter/bin/`, or anything but a Markdown page under a bundle's `files/` or
`choices/`, as
`git diff --quiet <previous tag> -- starter/bin ':(glob)bundles/*/files/**' ':(glob)bundles/*/choices/**' ':(exclude,glob)bundles/*/**/*.md'`
reports by exiting 1, run the listed files' tests before writing its manual
follow-up: a listed test itself, and for any other listed file, the tests that
run it, directly or through more of the adopter's own code. A bundle keeps
scripts outside `bin/` too, such as the `ios-app` Sentry helpers in
`.agents/scripts/sentry-cli/`, and its scripts read its other files, such as
`.swift-format`, so the release doesn't judge which of them a test depends on.
The change reaches every adopter when it touches `starter/bin/`, and otherwise
each adopter that enables a changed bundle. For each adopter it reaches that
has a listed file, clone its current checkout into a disposable directory,
sync the commit that holds the release's changes into the clone with
`bin/sync --ref <commit>`, run the listed files' tests the way the adopter
runs them, and delete the clone. An adopter whose test fails gets a manual
follow-up that names the test and its fix, and takes the
[fleet sync](#sync-the-fleet) steps with checks.

## Files from another release

`bin/sync --status` also compares the managed files and hashes each adopter's
manifest records with those a sync of the release it names would record.
`3 files don't match v4.27.0` means that the adopter holds another release's
files, so it may lack fixes of the release it claims. Drift doesn't show this,
since it counts only local changes to the recorded files. A Git merge makes
this state without a conflict, as when a branch enables a bundle while the
default branch syncs a release that changes only the version there: the merge
keeps the branch's older files and takes the later version.

Run `bin/sync` on the adopter. It updates the files even when the manifest
already names the latest release. Until then, treat the adopter as behind: it
takes the manual follow-up of each release after the one its files came from,
which the manifest's history shows.

`files not compared` says why an adopter's release can't be read here, such as
a deleted tag, or `worktree`, which a sync of `--ref WORKTREE` records. A sync
of a tagged release settles that too, after any step the message names.

## Secret scanning

Every public GitHub adopter keeps GitHub secret scanning and push protection
enabled. Push protection blocks supported provider keys, such as Anthropic
API keys, before they reach the repository, and secret scanning alerts on any
already in its history; both are free for public repositories. Each
`bin/sync` run, including `--init` and `--dry-run`, reads the settings of an
adopter whose `origin` is a public GitHub repository. When either is off, it
prints a warning with the `gh api` command that enables both. Run that
command, which needs admin access, and rerun `bin/sync --dry-run` to confirm
the warning is gone. The warning never fails a sync. Sync skips private
repositories, where these settings need a paid GitHub Secret Protection
license, and other hosts, and it prints a note when it cannot read the
settings.

## Sync commit trailers

`[skip ci]` keeps GitHub Actions from starting a push's workflows, but it
decides nothing about deployment. An adopter that deploys on push may decide
at its next push from every commit since its last deployment, so a sync-only
commit without the adopter's deploy-skip trailers can still be deployed. Such
an adopter records its deploy-skip trailers in `.project-starter.json`,
mapping each trailer name to a one-line value:

```json
"syncCommitTrailers": {
  "Screenr-Deploy": "skip",
  "Screenr-Deploy-Reason": "Project Starter sync; nothing it changes runs in production."
}
```

`bin/sync` keeps the setting across syncs, refuses to sync while it is
invalid, and prints the trailers at the end of each sync and dry run of that
adopter. Git reads trailers only from a message's final paragraph, and any
other line there can stop it, so make every line of that paragraph a
`Key: value` trailer, such as `Co-Authored-By:`, and keep `[skip ci]` and
references such as `Refs #12` in earlier lines;
`git interpret-trailers --parse` shows what Git reads. A sync with manual
follow-up decides deployment by the adopter's own rules instead, but a
sync of [checked files](#checked-files-in-bundles) keeps the trailers on its
commit. Adding the
setting, or changing it, changes nothing that runs, so it may go in a
sync-only commit. Add it whenever an adopter starts deciding deployment from
every commit since its last deployment, at adoption or later, as the
[engineering policy](../starter/docs/foundation/engineering-policy.md#deployment-decisions)
tells the adopter.

## Sync-only releases

Each adopter takes the path its own manual follow-up gives it. An adopter that
no follow-up applies to, because the release has none or its follow-up applies
only to other adopters, receives only what `bin/sync` writes. An adopter that
a follow-up applies to, through an override, its own files, or a bundle's
[production](#production-files-in-bundles) or
[checked](#checked-files-in-bundles) files, takes the
[fleet sync](#sync-the-fleet) steps. A follow-up step for every
adopter, even an optional one, applies to every adopter, so that release, the
starter included, uses the [full process](#cut-a-release). Ship any other
release without checks, CI waits, deployments, or validation records, except
in the adopters a follow-up applies to:

1. Set the version, add the changelog entry with any follow-up that
   [imports of managed modules](#imports-of-managed-modules) and
   [tests that run managed scripts](#tests-that-run-managed-scripts) call
   for and any Verified section as [cut a release](#cut-a-release)
   describes, commit, tag `vX.Y.Z`, and run `git push origin main vX.Y.Z`.
2. Fetch every adopter listed by `bin/sync --status`, then sync each one,
   enabling [secret scanning](#secret-scanning) where sync warns about it.
   Where no follow-up applies, commit only the synced files and push. Put
   `[skip ci]` in the message, such as at the end of its subject, so GitHub
   Actions starts no push workflows. End the message with any
   [sync commit trailers](#sync-commit-trailers) the adopter records, which
   `bin/sync` prints after the sync, in its final trailer paragraph.
3. Give each adopter that a follow-up applies to the
   [fleet sync](#sync-the-fleet) steps: apply the follow-up, run the checks it
   needs, push without `[skip ci]`, and confirm CI. The changelog's manual
   follow-up says which adopters it applies to, and `bin/sync --status` lists
   each adopter's overrides.

Sync only an adopter whose checkout is clean, on its default branch, and even
with its remote. A clean checkout that is only behind its remote, such as one
whose pull request merged on GitHub, fast-forwards first. Skip and report any
other, and never force, stash, or push someone else's commits. Report a
rejected push, such as from enforced branch protection, instead of bypassing
it. Track each adopter left behind this way
in a GitHub issue in this repository, reusing an open one, so a later agent
finishes its sync without anyone having to remember it; the sync that brings
the adopter current closes the issue.

## Cut a release

1. Choose the version. A major release retires or replaces a part of the
   starter that adopters build on, such as an extension point, a managed
   tool, or a managed page, as 2.0.0 replaced `bin/check` wrappers with
   `bin/check-application` for application checks and 3.0.0 retired td task
   tracking. A minor release adds features, extension points, or policy, or
   changes how existing ones work or are configured. A patch fixes defects,
   in code or policy. Manual follow-up, required or optional, doesn't raise
   the version by itself, even when an adopter's sync or checks fail without
   it: the changelog records it, and
   [sync-only releases](#sync-only-releases) says which path it takes.
2. Set `version` in `starter/.project-starter.json`, and add a changelog entry
   with the synced changes, the manual follow-up, including any that
   [imports of managed modules](#imports-of-managed-modules) and
   [tests that run managed scripts](#tests-that-run-managed-scripts) call
   for, and a Verified section. It names each suite and platform that
   passed, with the tool versions they ran, such as QMD's, Python's, and
   Git's, but no test counts, which go stale whenever `main` gains tests
   before the release lands.
3. Run `bin/check` and, since a commit pushed to `main` gets its first
   hosted run only after it lands,
   [`bin/check-linux`](validation.md#current-automated-checks), which runs it
   on Linux as the Ubuntu leg does. Push `main`, and wait for the
   [starter checks](../.github/workflows/check.yml) to pass on Ubuntu and
   macOS.
4. Tag the commit `vX.Y.Z` and run `git push origin vX.Y.Z`.

## Sync the fleet

Invoke the [sync-fleet skill](../.agents/skills/sync-fleet/SKILL.md) from
this repository to sync every adopter by this section or
[sync-only releases](#sync-only-releases).

Run `bin/sync --status` to list adopters under `~/projects`. For each one,
starting from a clean, current checkout:

```sh
bin/sync --dry-run /path/to/project
bin/sync /path/to/project
```

Enable [secret scanning](#secret-scanning) where sync warns about it. Apply
the changelog's manual follow-up, run `bin/check --full` there (only
`bin/check --documents-only` when it changes only text), commit
on its default branch, push, and confirm CI for the pushed
commit. A sync that changes a bundle's
[production](#production-files-in-bundles) or
[checked](#checked-files-in-bundles) files takes that section's path
instead. When GitHub refuses to start CI or an adopter's self-hosted runners
stay down, follow
[hosted CI](../starter/docs/foundation/engineering-policy.md#hosted-ci). Rerun `bin/sync --status` to confirm that no
adopter reports drift or [files from another release](#files-from-another-release).
