---
status: current
---

# Validation

Version 1.0.0 passed its initial local macOS validation on September 4, 2026
(PDT). That dated evidence is recorded below. The maintained commands are
`bin/check` and `bin/smoke-qmd`.

## Current automated checks

The [maintainer workflow](../.github/workflows/check.yml) runs `bin/check` on
the latest Ubuntu and macOS runner images for pull requests and pushes to `main`. It records
tool versions in each run. `bin/check` lists the tests of the maintainer suite
and of each bundle's suite, then runs them in eight processes at once, over
all the suites together. Each test gets a process of its own, except that a
class with `setUpClass` or `tearDownClass`, or a module with `setUpModule` or
`tearDownModule`, runs in one, so only tests that share such a fixture may
depend on each other or write the same files. Those with the most tests start
first. Once a suite's last test ends, `bin/check` prints the suite's output as
one unittest run would, with the errors after the tests. A test that never
ends fails its suite, even when its process exits with 0, and a failure in any
suite fails the check after all of them finish. The first Ctrl-C, SIGTERM, or
closed terminal ends the tests and the smoke check too, even when only
`bin/check` gets the signal. First, `bin/check` prints what each unfinished
suite has said, which ends with the tests it was running, and how many of its
tests had not started.

Until 2026-12-29 each suite ran its tests one after another. That night, on
the primary Mac's 18 cores, such a run took 84 minutes. One in eight processes,
all of it during that run at load averages of 57 to 563, took 23 and kept 1.7
cores busy on average. A later one, beside Simulator UI tests, took 32.
`bin/check-linux` went from about nine minutes to two
([issue #313](https://github.com/jubishop/project-starter/issues/313)).
Splitting `ios-app` by test class was rejected, since one class,
`RerunTests`, then took 21 minutes by itself, and so was a limit on each
suite's processes, which wouldn't bound their total.

The workflow cancels a job after 45 minutes. In December 2026, before the
tests ran in parallel, the macOS job took up to 26, so a few tests can each
wait out their 5-minute `HANG_GUARD` and still fail with their own names and
messages. Keep room for at least two such waits beside the slowest run when
either grows. GitHub signals only a
canceled step's own process and kills it 10 seconds later, so the workflow
starts `bin/check` with `exec`, and the canceled job still names the tests
that were running.
See the
[workflow runs](https://github.com/jubishop/project-starter/actions/workflows/check.yml)
for results tied to exact commits.

On a Mac outside GitHub Actions, `bin/check` runs its suites with Homebrew's
`/opt/homebrew/bin/python3` when it is installed, whatever `python3` comes
first on `PATH`, and has their commands find it first too. Elsewhere the
suites use the Python that runs `bin/check`, and its output names the one they
use. The macOS runner has Homebrew's Python, a framework build whose command
replaces itself with a second program, `Python.app`'s, so `ps` doesn't show
the name a test gives a link to it. On 2026-12-24 that failed five tests on
the runner alone, after `bin/check` had passed on the Mac with uv's Python
([issue #236](https://github.com/jubishop/project-starter/issues/236)).
Running the suites with both was rejected, since it would double a run of
about 12 minutes: `bin/check-linux` still runs them with a Python that isn't a
framework build, and adopters' own checks run the synced commands with uv's.

`bin/check-linux` runs `bin/check` for a commit, `HEAD` by default, in a
Docker container set up as the workflow's Ubuntu leg is, and exits with its
status. Commits that land on `main` without a pull request get their first
hosted Ubuntu run only after landing, so run it on them first. When it finds
no Docker daemon reachable, as for the seconds Colima takes to restart its
virtual machine, it waits up to two minutes for one before giving up. The
container runs Docker's `ubuntu:latest`, the newest Ubuntu LTS, with Ubuntu's
Python and ShellCheck, Git from the git-core PPA as GitHub's runner image
installs it, the newest actionlint, a non-root `runner` user, and
`GITHUB_ACTIONS=true`, which skips the Mac-only QMD and Simulator checks. It
receives the commit, origin's branches, and the tags as a Git bundle on its
standard input, so uncommitted files and macOS file metadata never reach it,
and Docker needs no shared folder. Its image, `project-starter-check-linux`,
is rebuilt, in about a minute, only when a run's pull of `ubuntu:latest`
brings a new one or its setup changes, and replaces the old image, so its Git
and actionlint are those of its build. It runs on the Docker host's
architecture, arm64 on Apple silicon, where hosted runners are x86-64, and
for some months after each LTS release GitHub's `ubuntu-latest` keeps the
previous one. On 2026-12-16 both ran Ubuntu 26.04 with Python 3.14.4 and Git
2.56.1, and `bin/check-linux` passed all three suites here with no manual
setup.

`.agents/test-suites.json` declares `bin/check` as this repository's only
test suite, and `.agents/test-coverage` maps every file to it, Markdown
included, since the document checks read every page. So automated merge
preparation, which runs the declared suites that cover a change, runs
`bin/check` itself for any change. Without the declaration, it handed every
code change to an agent, which then ran `bin/check` anyway
([issue #131](https://github.com/jubishop/project-starter/issues/131)).
Per-folder unittest suites were rejected: they would skip the document,
ShellCheck, and actionlint checks that every batch of changes needs.
`bin/check` ends its suites' output with their total in unittest's format,
since merge preparation records a suite's test count from its last unittest
summary, which had been one suite's alone.

Merge preparation stops a suite that seems hung, 45 minutes after it starts or
last gave a sign of progress, and in any case after three times that. The sign
is a change to the file that `RUN_SUITES_PROGRESS` names, which `bin/check`
touches as each of its suites' tests ends. So a check whose suites are only
slow, as on a busy Mac, goes on, while one with a hung test stops. Without that
variable, as in CI or by hand, nothing is touched. On 2026-12-28, before the
sign, a busy Mac's check was stopped with its tests still passing
([jubishop/zshrc#1183](https://github.com/jubishop/zshrc/issues/1183)).
The Swift package tests, which run after the suites, give the sign as each
package's tests end. On the maintainer's Mac, a build that waits in line for its
[build slot](../bundles/ios-app/README.md#validation-and-build-slots-together) gives it
too, so a check in a long line doesn't seem hung, though the wait counts toward
three times the limit
([jubishop/zshrc#1189](https://github.com/jubishop/zshrc/issues/1189)).

Since 2.0.0, the behavior suite runs only here, against copies of the starter
itself, so adopter documents never become test fixtures. It covers:

- Knowledge tooling: setup, search routing, freshness, refresh coordination,
  hooks, worktrees, model caches, diagnostics, and refresh-log timestamps.
  Without QMD, `bin/setup`, `bin/qmd-index`, and `bin/doctor` fail and name
  it. Without direnv, `bin/setup` and `bin/doctor` pass in a checkout without
  an `.envrc`, and they and `bin/prep-worktree` fail in one with it. Without
  ShellCheck, `bin/doctor` fails.
  When `qmd embed` fails with a Metal error, the refresh logs it and retries
  once with `QMD_FORCE_CPU=1` and `GGML_METAL_DEVICES=0`, while a caller's
  own setting of either, or an embed failure without a Metal error, gets no
  retry. A `vsearch` or `query` whose QMD reports a Metal error on stderr
  returns only its CPU retry's results, and returns nothing when the caller
  set either variable or the retry reports one too. The stand-in QMD reports a
  Metal error as node-llama-cpp does, for `query` after an unfinished progress
  line and for `embed` after a cursor escape, colored when `FORCE_COLOR` asks,
  and echoes a lookup's query and expansions, or a structured query's lines,
  on stderr as QMD does. A `search`, `vsearch`, or `query`, structured too,
  whose text quotes a Metal error, even with the backend's `[node-llama-cpp] `
  prefix, runs once. A `search` for several words that finds nothing, in any
  format, names the `query` to run instead on stderr, and that command works.
  When `core.hooksPath` names one checkout's `bin/hooks` by absolute path,
  `bin/doctor` passes and `bin/setup` leaves the path unchanged in that
  checkout and a linked worktree. A hook there that differs from the
  worktree's own fails both, naming the event, and a copy of the bundled
  hooks outside the clone still counts as existing hooks.
- Check modes: `bin/check-application` runs only under `--full`, only after
  the foundation checks pass, and its failures propagate, while syntax, lint,
  and whitespace errors still fail the routine modes. Ctrl-C or a closed
  terminal on `--full`, or a SIGTERM or SIGHUP to `bin/check` alone, waits for
  it to clean up, whatever later stops come, and records no pass; a stop that
  comes while it starts ends it at once. The same holds for a push gate that
  runs `bin/check --full`. Whitespace errors fail the routine modes once
  committed, too: every commit before anything is published, and a branch's
  commits since it left `origin`'s default branch in a clone, while content
  already on that branch passes. A fix in the working tree passes before it is
  committed, and a clone without `origin/HEAD` checks only uncommitted
  changes. An untracked file ending in a blank line fails, outside
  a sparse checkout's patterns too, and leaves the index's bytes unchanged.
  An ignored file, an embedded repository, a tracked file moved to an
  untracked name with whitespace it already had, and any untracked file
  under `GITHUB_ACTIONS=true` pass. In an emulated GitHub Actions checkout, a
  pull request's merge fails on whitespace its branch adds and passes on the
  base branch's own, a push fails on whitespace since the commit it replaced, a
  shallow checkout fails with the `fetch-depth: 0` fix, and a push that
  created its branch or rewrote history checks only uncommitted changes. A
  local HTTP server that answers only with a token stands in for a private
  repository, cloned as a sparse, `blob:none` checkout without `.env`. There,
  even after an earlier step rewrites a changed file with the same text, the
  check fetches nothing and fails with the `bin/check --fetch-base` fix, as
  that command does without the token. After it fetches with the token, pull
  request and push runs are checked as above, and `.env`'s blobs stay on the
  server even when the run changes `.env`. A deleted file's base stays there
  too when the run adds no file, and a file that a run moves and edits passes
  on whitespace it already had. When an earlier step writes a `.env` with
  whitespace errors, the check and `--fetch-base` leave it out and fetch none
  of its blobs, while the run's own errors still fail. That holds in pull
  requests that empty `.env`, so that its content matches a checked-out
  file's, that leave it alone, including one where `git status` then saves
  the index, and that delete it, and in a push that created its branch,
  which reports its uncommitted errors without a Git error. Outside such a
  checkout, `bin/check --fetch-base` fetches nothing.
- Skill frontmatter: every `bin/check` mode fails on a skill in
  `.agents/skills` that breaks a rule, naming its `SKILL.md` and the rule: a
  `name` other than its folder's, an empty or missing description, one over
  1,024 characters once its `>-` lines fold, a missing or non-boolean
  `disable-model-invocation`, each of the five spellings no runtime reads, an
  explicit-only skill without the Codex policy or with it set to allow, the
  latter within a 31-line policy block that fails as quickly as a short one,
  the policy without the flag, no frontmatter, a duplicate field, and an
  unquoted `: ` in a plain value. Plain values with comments and URLs,
  quoted, literal, and folded ones, including a description of exactly 1,024
  characters across indented lines, other fields' lists and maps, a guide
  beside `SKILL.md`, and a skill folder tracked as a symlink to a missing
  path all pass. The maintainer `bin/check` fails the same way for a skill in
  this repository's `.agents/skills`. On 2026-11-19 the reader matched
  js-yaml 4.3.1 on 20 folded, literal, chomped, quoted, and plain values, and
  on the invalid plain values it rejects.
- Pre-push hook: real pushes to a bare remote are refused with the document
  check's error when the pushed revision fails, even if the working tree
  passes, and go through despite an uncommitted broken draft. Renaming a page
  away counts as a Markdown change, and a push that changes or deletes
  the root `.project-starter.json` is checked too, refused when an override
  lacks a reason or a managed hash differs. Pushes that change neither skip
  the check, and new branches are checked by their unpushed commits. A local
  refspec with spaces, such as `:/<commit message>`, is checked like a
  branch name, and input the hook cannot read refuses the push. External
  forwarding passes `pre-push` its stdin and its refusal. A project's
  `bin/pre-push-application` runs only after the document checks pass, gets
  Git's arguments and stdin, refuses the push when it fails, and must be
  executable.
- `bin/sync`: initial adoption, hash and block enforcement with overrides,
  updates between tagged releases with conflict refusal and `--force`, and
  fleet `--status`. A fixture fleet with the imports adopters made on
  2026-11-18, including one inside a function and one in a string a test
  runs, shows `--status` listing each adopter's own Python files, by `.py`
  name or shebang, with the managed names they import. Module imports count
  the attributes read; managed, untracked, and non-Python files list nothing;
  and a file or string that doesn't parse is reported. A second fixture
  fleet with the script tests adopters had on 2026-11-19 shows `--status`
  listing each own text file, in any language, that names `_checks.py` or
  `_knowledge.py` as a whole file name, with or without `bin/`, and the names
  it uses, beside that file's imports. Markdown pages, `.project-starter.json`,
  managed, untracked, and binary files, files that name only `bin/check`, and
  names such as `test_checks.py` list nothing. In a third fleet, a real merge
  of a branch that enables a bundle into a default branch that took a later
  release leaves one file the release changed, one it added, and one it
  dropped, and `--status` counts all three beside a drift of 0 until a sync
  settles them. Adopters that match the release they name, on the latest
  release or an older one, with overrides or a bundle, report nothing more,
  and one whose release can't be read says why. The adoption test also
  confirms that the copied CI workflow runs `bin/check --full`. An overridden
  file keeps its local change and names the upstream diff when a release
  changes it. A release that adds
  a starter file refuses to replace a project file at its path until the
  project removes it, and a release that drops one refuses to remove a
  changed copy and removes an unchanged one. An adopter's
  `syncCommitTrailers` survive a sync, and each sync and dry run ends by
  printing them as lines `git interpret-trailers --parse` reads; an
  invalid setting stops either before it writes. Once sync writes, its closing
  advice points an adoption to the guide's adoption checks and an update to
  the sync-only path, with `bin/check --full` or `--documents-only` only
  when follow-up applies, and each page anchor it names resolves. A fake
  `gh` keeps the suite off the network and checks that sync warns about a
  public GitHub adopter without secret scanning or push protection, skips
  private repositories and other hosts, and notes settings it cannot read.
- Setup: `bin/setup-application` runs only after a successful foundation
  setup, must be executable, and its failure fails setup. A new worktree and
  `bin/prep-worktree` run it too; its failure fails `bin/prep-worktree` but
  never `git worktree add`.
- Check reuse: `bin/check --full` skips `bin/check-application` only for a
  clean checkout whose tree and environment passed it within 12 hours,
  including in a linked worktree; uncommitted changes, a new tree, changed
  `.venv` packages, a listed variable set, changed, or unset since the pass,
  an older pass, a failed run, and `--no-reuse` run it. The record keeps no
  variable's value, and a malformed list fails before the application checks.
  In GitHub Actions it runs despite a matching pass and records none.

Adopters run the same check modes, verify managed-file hashes against the
release that passed this suite, and add their own `bin/check-application`.
actionlint validates both maintained and copyable workflows; it is a
maintainer dependency. QMD and direnv are simulated in automated tests, which
do not establish real-QMD compatibility on a CI runner.

## Swift package tests

The bundles' Swift packages keep their tests in `bundles/<name>/tests`, which
never syncs. `bundles/ios-app/tests/test-swift` runs them for iOS in the
Simulator, or only those of the bundles it is given. It runs a test package
whose manifest names macOS and not iOS, such as a server's, on the Mac itself. A
run with any for iOS clones a Simulator of its own, named for its checkout and
process ID, and deletes it afterward, so concurrent checkouts never share one,
and first deletes those of ended runs, such as killed ones. That adds at most a
few seconds to a run of about 25 on a warm build, where a Mac-wide lock on one
shared Simulator would make a concurrent run wait out the other. Its Simulator is
[muted](../bundles/ios-app/README.md#muted-simulators), since it clones the
[template](../bundles/ios-app/README.md#simulator-templates) that `bin/check-ios`
clones ([issue #306](https://github.com/jubishop/project-starter/issues/306)). It
makes a missing one under a build slot, which takes about two minutes. A run also
deletes the Simulator earlier versions shared, named exactly "Project Starter
Swift tests", once it is shut down. A run stopped by Ctrl-C, a SIGTERM, or a
closed terminal still deletes its own, and `bin/check`, stopped so, waits for
that. `test_test_swift.py` beside the command checks all of this against fake
Simulator tools. The command keeps its build and last results in `.cache/swift`
and removes the resolved packages after each run, since sentry-cocoa's binary
artifacts take over 3 GB. Outside GitHub Actions, `bin/check` runs it for each
bundle whose Swift files, privacy manifest, crash test, or the JSON its package
reads a change touches, and for all of them when that command changes; hosted
runners skip it, since their Xcode and iOS runtime can lag the Mac's.

The `app-sync` bundle's server also runs on Linux, so the
[app-sync workflow](../.github/workflows/app-sync.yml) runs the tests of its
shared and server packages there, in Swift's own container, when a change
touches the bundle. It also builds two sample apps' servers as static binaries
with the bundle's `bin/build-server` and checks them with its
`bin/smoke-server`; in one app, each person's feed differs.
`bundles/app-sync/tests/test-linux` does the same in a container on the Mac.

The AppTelemetry tests start the global Sentry SDK through the package and read
the envelopes it would send from a local `URLSession`. They cover a development
build that starts nothing, the release, dist, environment, and commit tag, an
event that names another build, MetricKit, the user and URL scrub, an app
without a user, whose reports hold no ID of the install or device, the ID in the
paths of the app's folders, the names in an iPhone app's paths on a Mac, a file
loaded by its URL, traces, which hold no stack from a file or Core Data,
sessions for an app that asks, one left in a report Sentry held back,
environment changes in events and logs, both hang policies, crashes that keep or
drop their text, registers, and raw diagnostics, stack addresses outside loaded
code, the hooks, feedback, the breadcrumb hook's changes in both events and
feedback, which an app's own breadcrumb callback can't skip, and an initial
scope and tracing set through the options hook.

They also cover an app's report choice
([issue #210](https://github.com/jubishop/project-starter/issues/210)). With
reports on, an event, a trace, a log, a metric, a session, a count of dropped
reports, and feedback all go, and with them off, only the feedback and its
attachment. The same holds for what an earlier run left: errors and logs from
while the device was offline, a report Sentry held back, a crash report, and
feedback. Turning reports off ends an upload under way, without waiting for its
end, and keeps only the feedback that waits, and turning them on again keeps the
user and environment the app last set and sends nothing dated before then, even
at a later launch when it couldn't be deleted at the time. With the main
protections taken out in turn, a test failed each time.

Those tests build a crash's event by hand, so `test-swift` also makes real ones
([issue #201](https://github.com/jubishop/project-starter/issues/201)).
`crash_text.py` builds `CrashText`, a small Release program on AppTelemetry, for
the Mac, and crashes it four ways, with text in an uncaught exception's reason
and user info, in a Swift runtime failure's message, in the registers and the
memory one points at, and as a bad address. Each crash's next launch sends it to
a server on the Mac, and everything sent is searched for the text and its bytes.
With `.drop` none may arrive, and with `.keep` all of it must. Each crash also
holds the hash of the device's ID and leaves an open session, as AppTelemetry
did before 4.34.0
([issue #203](https://github.com/jubishop/project-starter/issues/203)): the hash
may never arrive, and the session must arrive from an app that asks for sessions
and from no other. All eight runs took under 3 seconds on 2026-12-23, after a
build of about 25, or 5 on a warm one, and macOS wrote no crash report of its
own. The check attaches no debugger and limits each wait, so a hang fails it and
ends the program it started, and a crash whose request fails, as one can on a
busy Mac, is sent once more. With sentry-cocoa 9.37.0 and 9.38.0, nothing
arrived with `.drop`. When it left in, by turns, a crash's value, `user info`
context, mechanism data, registers, stack addresses, and bad address, the check
failed each time and named the text. With the hash left in, or the session on
disk, it failed and named that. `test_crash_text.py` tests the search, the
limits, and the second sending with a fake program, on hosted runners too. The
check can't make MetricKit's own report of a crash, which iOS writes, so only
the tests above cover that.

The program then crashes under each report choice, since the tests can't let
Sentry's crash handler run: with reports on, before a launch with them off,
which must delete the crash and send only feedback; after they are turned off,
which must leave no crash; and after they are turned on again, whose crash the
next launch must send with the user and environment set before, and nothing else
from then. Before a change cleared Sentry's scope, that crash carried a tag set
before reports were turned off, since the crash handler keeps its own copy. The
program that turns them off passed no choice at start, a mistake that stops a
debug build. When it stopped a release too, the next launch sent that crash.

In the sync suite, the real bundle syncs the package into a fixture adopter,
its manifest and sources as production code, and removing the bundle
removes it.

The ClipArt tests read the catalog that Groceries and Pantry Dates ship, joined
from their sets as sync does it, and use a fake model. They cover an app's sets
and fallback, search, names matched whatever their case, accents, spacing, and
plurals, what a name begins and ends in, each way `ArtPicker` picks a drawing,
and the drawings limited to what expires, whose categories, searches, and picks
hold nothing else.

## Current real-QMD commands

The [QMD maintenance guide](qmd-maintenance.md) records the current runtime,
the weekly updates on the Mac, and strict diagnostic checks.

Outside GitHub Actions, `bin/check` runs `bin/smoke-qmd` when a change
touches the knowledge tools. Run `bin/smoke-qmd` for the starter or
`bin/smoke-qmd --project /absolute/path/to/adopter` for a current adopter
snapshot. Both use `~/.cache/qmd/models`. Reports identify the source and
models under `.cache/validation/`. The adopter mode tests uncommitted source
without changing its checkout. Local Git settings and external hook managers
still need verification in the real checkout. Automated regression checks
verify adopter-specific setup failures propagate and leave source files intact.

Model-cache regressions exercise unrelated repositories, linked worktrees,
separate Git metadata, and repair of a broken link or one to another folder in
isolated home directories, and confirm that setup stops without deleting
anything when a folder holds the link's place.

## Release 2.0 and fleet migration — 2026-10-09

Version 2.0.0 and patch 2.0.1 passed `bin/check` (57 tests) and the starter
checks on Ubuntu 24.04 and macOS 15. Strict real-QMD smoke checks passed on
the 2.0 bundle with QMD 2.8.3 and node-llama-cpp 3.22.1 on an Apple M5 Pro
running macOS 27.0.1, using both the validation lockfile and the shared
runtime.

All 21 adopters moved from 1.x manifests to 2.0.0 with `bin/sync`, then to
2.0.1. Three pilots (health, screenr, podhaven) preceded the other 18. Each
adopter's `bin/check` passed with verified managed-file hashes, and its
`bin/check --full` passed locally except where noted below. GitHub Actions
passed for every pushed commit in the 20 repositories with workflows;
podhaven has no test CI and passed its `bin/test-all --ensure` gate instead.
`bin/sync --status` reported every adopter at 2.0.1 with no drift; podhaven
records two overrides.

The pilots found three starter defects, fixed with regression tests before
the sweep or in 2.0.1: 1.x migration treated `.envrc` as an obsolete managed
file, hook guidance named a moved section, and the managed `AGENTS.md` block
omitted the 1.x decisions-and-secrets rule. Fixture-coupled project tests in
podhaven needed `docs/foundation/` and `LICENSE.project-starter`.

Limits: screenr's two TMDB-dependent application tests failed locally for
lack of catalog configuration in the test environment, and passed in its CI
for the same commit. Removing duplicated `.gitignore` lines was verified per
adopter by comparing ignored untracked files before and after.

## Release 2.1 and latest-stable toolchains — 2026-10-09

Versions 2.1.0 and 2.1.1 passed `bin/check` (53 tests) and both workflows. The
QMD compatibility job now installs the newest QMD and backend on the newest
Node LTS with no lockfile; on October 9 that resolved to QMD 2.8.3 and
node-llama-cpp 3.22.1. All 21 adopters synced to 2.1.1 with `bin/check`
passing, and GitHub Actions passed for every repository's latest commit.

Sixteen adopters replaced exact runtime pins with minimums, `lts/*` or
`3.x` selectors, and `check-latest: true`, adding tests that newer major
versions are accepted. CI then installed Node 24.21.0 everywhere and Python
3.14.8; Python 3.15.0, released the same day, was not yet in GitHub's
version manifest. The VPS's shared Node runtime moved kidsbank from Node 20
and screenr from 24.20.0 to 24.21.0, with local and public health checks
returning 200, and the end-of-life NodeSource package was removed.

## Release 2.2 and Markdown-only CI — 2026-10-14

Version 2.2.0 passed `bin/check` (53 tests), the starter checks on Ubuntu and
macOS, and the QMD compatibility job. All 22 adopters synced to 2.2.0 with
`bin/check` passing, and `bin/sync --status` reported no drift; podhaven
still records two overrides. The 21 adopters with push or pull-request
workflows now skip runs for Markdown-only changes, and `actionlint` passed
on each changed workflow. trading re-includes the two strategy pages its
application serves and its tests render. Adopters ran `bin/check`, not
`bin/check --full`, because the release changed only a policy page, the
manifest, and workflow triggers.

GitHub Actions passed for the pushed commit in all nine public repositories
with workflows, and news and screenr deployed. In the twelve private
repositories, jobs did not start because the account's Actions spending
limit was reached, so CI was unavailable for those commits, not passed.
kidsbank's deployment rule found nothing to deploy.

## Release 2.3 and floating action tags — 2026-10-15

Version 2.3.0 passed `bin/check` (53 tests), the starter checks on Ubuntu and
macOS, and the QMD compatibility job, which runs the floating
`actions/checkout`, `actions/setup-node`, and `actions/upload-artifact` tags.
Twenty of the 21 adopters synced to 2.3.0 with no drift; podhaven still
records two overrides. trading's sync went to
[a pull request](https://github.com/jubishop/trading/pull/21), as its branch
rule requires for non-Markdown changes. Its workflow had already moved to
major tags.

Every commit-SHA or exact-version action reference moved to its major tag,
and podhaven's Sentry CLI moved to its latest release. The only remaining
pins are `tailscale/github-action` in the news and screenr deploy jobs, with
the reason beside each. `actionlint` passed on every changed workflow and
`bin/check` passed in each adopter; news, sourdough, and trading ran
`bin/check --full`, as their instructions require.

The Actions spending limit no longer blocked private repositories. Hosted
CI passed for every pushed commit with a push workflow, public and private,
and for trading's pull request. The news and screenr deploy jobs ran with the
new tags and deployed. podhaven's only workflow runs on a daily schedule, so
its first run on the new tags comes later.

## Release 2.4 and direct starter syncs — 2026-10-15

Version 2.4.0 lets a sync go directly to an adopter's default branch. Untagged
2.3.1 commits that floated `tailscale/*` in deployment jobs were superseded
before release; the user kept that pin. 2.4.0 passed `bin/check` (53 tests).
Its last non-Markdown commit, `dbc2094`, passed the starter checks on Ubuntu
and macOS and the QMD compatibility job. The release commit changed only
Markdown, so the local check was its gate.

All 21 adopters synced to 2.4.0 directly on their default branches, with no
drift. That includes trading, after its branch rule adopted the carve-out.
Each passed `bin/check`; news, sourdough, and trading ran `bin/check --full`.
Hosted CI passed for the pushed commit in all 20 repositories with a push
workflow, including the news and screenr deploy jobs. A manual run of
podhaven's scheduled Sentry Feedback workflow passed on the new action tags
and the latest Sentry CLI.

## Release 2.4.1 and the session-rotation rule — 2026-10-15

Version 2.4.1 removes the task workflow's warning against rotating td sessions
to bypass review checks. All 21 adopters synced to 2.4.1 on their default
branches with no drift; podhaven still records two overrides. At the user's
direction, no checks ran. Its commits were pushed with 2.5.0, which made
unchecked sync-only releases the process.

## Release 2.11 and root README search — 2026-10-24

Versions 2.11.0 and 2.11.1 let a knowledge collection name one Markdown file
and add a `readme` collection for each project's root `README.md`. They passed
`bin/check` (55 and 56 tests), the starter checks on Ubuntu and macOS, and the
QMD compatibility job. The real-QMD smoke check now finds a marker in the
README and confirms that a root-level `NOTES.md`, a nested `notes/README.md`,
and `worktrees/feature/README.md` stay out of the `readme` collection. The
strict check passed locally with QMD 2.8.3 and node-llama-cpp 3.22.2 on an
Apple M5 Pro running macOS 27.0.1.

podhaven's `bin/check --full` found a 2.11.0 defect: its memory audit searches
a sparse copy of the checkout without the README, and the missing-file error
failed 26 of its tests. 2.11.1 indexes nothing for a missing file instead, and
no adopter committed 2.11.0.

All 22 adopters synced to 2.11.1 on their default branches and added the
`readme` collection to `.config/knowledge.json`. podhaven merged the change
into its `bin/_knowledge.py` override and its collection test. In each
adopter, `bin/check` and `bin/qmd-index` passed, `bin/doctor --json` reported
current freshness with one `readme` document, and a search for a distinctive
README term returned `qmd://readme/README.md`. news, stories, radio, and
podhaven also passed `bin/check --full`, as their instructions require.
will's root `plans` collection already ignored `README.md`. `bin/sync --status`
reported no drift; podhaven still records two overrides.

Hosted CI passed for the pushed commit in ten repositories: jeeves,
jubishop.github.io, news, pantrydates, printing, radio, scoreboard, sourdough,
steam-starter, and td-dashboard, and news deployed. In ten private
repositories (artisanalsoftware.com, health, home-infra, kidsbank, stories,
taxes, trading, vidservey, vps-infra, and will), jobs did not start because
the account's Actions spending limit was reached, so CI was unavailable, not
passed. Each passed its workflow's commands locally on the pushed revision,
and trading's Python floor job passed on Python 3.12.15 in a disposable clone.
screenr's CI failed on a test that expects the week of 2026-10-19 to be
finished, which is unrelated to the sync, so its deploy was skipped;
[screenr#316](https://github.com/jubishop/screenr/issues/316) tracks it.
podhaven has no push workflow.

## Release 2.12 and orphaned vector cleanup — 2026-10-24

Version 2.12.0 runs `qmd cleanup` after `qmd embed` on every refresh whose
inputs changed ([issue #3](https://github.com/jubishop/project-starter/issues/3)).
New tests failed first for the expected reasons: a replaced page left one
orphaned vector, no cleanup ran under the worker lock, and a lookup succeeded
with cleanup set to fail, because none ran. They passed after the change, and `bin/check` passed 58
tests. The real-QMD smoke check now asserts that a linked worktree's refresh
after an edit leaves no orphaned vectors; without the change it reported
`Orphaned: 1 embedding chunks (6%)`. The strict check passed locally with QMD
2.8.3 and node-llama-cpp 3.22.2 on an Apple M5 Pro running macOS 27.0.1, and
the starter checks passed on Ubuntu and macOS along with the QMD compatibility
job.

All 22 adopters synced to 2.12.0 on their default branches, and `bin/check`
passed in each. podhaven merged the change into its `bin/_knowledge.py`
override and its tests, which failed without it, and passed
`bin/check --full` with 319 tests. Every adopter's refresh after the sync left
no orphaned vectors. Each index was then deleted and rebuilt, as the changelog
allows, and `bin/doctor --json` reported current freshness with no issues.
`bin/sync --status` reported no drift; podhaven still records two overrides.

| Adopter | Before | Orphaned | After cleanup | Rebuilt |
| --- | --- | --- | --- | --- |
| trading | 32.5 MB | 7,595 of 7,896 | 23.7 MB | 4.8 MB |
| screenr | 13.3 MB | 2,041 of 2,354 | 11.4 MB | 5.0 MB |
| news | 12.7 MB | 2,317 of 2,500 | 7.5 MB | 4.4 MB |
| sourdough | 12.2 MB | 2,786 of 2,850 | 6.8 MB | 3.7 MB |
| stories | 9.0 MB | 1,529 of 1,706 | 7.4 MB | 4.3 MB |
| podhaven | 5.7 MB | 556 of 789 | 4.7 MB | 4.7 MB |

The other 16 indexes were 3.5 to 4.3 MB with 43 to 92 percent of their
vectors orphaned. Cleanup brought them to 3.4 to 3.8 MB, and rebuilding
changed each by at most 8 KB. The gap left after cleanup in larger indexes is
sqlite-vec's partly used vector blocks.

Hosted CI passed for the pushed commit in ten repositories: jeeves,
jubishop.github.io, news, pantrydates, printing, radio, scoreboard, sourdough,
steam-starter, and td-dashboard, and news deployed. In the ten private
repositories, jobs again did not start because of the Actions spending limit,
so CI was unavailable, not passed. Each passed its workflow's commands locally
on the pushed revision: trading's test job and its Python 3.12.15 floor job
ran in disposable clones, which must sit where Docker can see them for its
Linux-only tests, and the Node repositories ran `npm ci` in disposable clones.
screenr's CI failed only on the same date-dependent weekly test that
[screenr#316](https://github.com/jubishop/screenr/issues/316) tracks, so its
deploy was skipped.

## Release 3.0 and td's retirement — 2026-10-25

Version 3.0.0 retires td task tracking: sync removes
`docs/foundation/task-tracking.md`, the managed `AGENTS.md` block drops its td
rule, and the managed `.gitignore` block no longer ignores `.todos/`. The
first `bin/check` failed on a design-record link to the removed page; after
the fix, it passed 58 tests. The starter checks passed on Ubuntu and macOS,
and so did the QMD compatibility job's real-QMD run. QMD itself did not
change, so the local strict smoke check was not rerun. Version 3.0.1, a sync-only
release, removes a stray comma that 3.0.0 left in the starter's
project-owned `docs/README.md`.

All 22 adopters synced on their default branches: 21 to 3.0.0 and then
3.0.1, and screenr straight to 3.0.1 once its session had stopped using td.
Each adopter's manual follow-up removed td from its project-owned pages,
td task IDs cited as provenance (health, news, pantrydates, radio, and
vidservey), and the `.gitignore` headers left empty when 2.0 moved `.todos/`
into the managed block. In a few adopters it also changed:

- podhaven: its sidecar and `.td-root` ignores;
- will: its `.todos/**` knowledge exclusion;
- artisanalsoftware.com: its deployment test, which named the removed page and
  `.todos/` as example paths;
- home-infra: its Pi notes, after td-sync and the td dashboard were removed
  from the Pi.

`bin/check --documents-only` passed in every adopter, and
artisanalsoftware.com's deployment test passed its 5 cases. Each adopter's
`.todos/` was deleted after its unfinished tasks were closed as done or moved
into GitHub issues. `bin/sync --status` reported no drift; podhaven still
records two overrides.

For the 3.0.0 commit, hosted CI passed in ten public repositories: jeeves,
jubishop.github.io, news, offline-librarian, pantrydates, printing, radio,
scoreboard, sourdough, and steam-starter. news skipped deployment by its
recorded decision. screenr's 3.0.1 commit failed one application shard when
Docker Hub answered 502 to the caddy image pull, and it passed on a rerun of
that job. Its deploy was skipped by its recorded decision. podhaven has no
push workflow.

In the ten private repositories, jobs did not start because of the Actions
spending limit, so CI was unavailable, not passed. Each passed its workflow's
commands locally on the pushed revision:

- health, home-infra, taxes, vidservey, vps-infra, and will: `bin/check --full`
  in their primary checkouts;
- artisanalsoftware.com, kidsbank, and stories: `npm ci` and `bin/check --full`
  in disposable clones;
- trading: `bin/check --full` with Python 3.15.1, then its floor job's
  `bin/check-application` with Python 3.12.15, in a temporary worktree.

The 3.0.1 commits changed only `.project-starter.json`, so they carry
`[skip ci]`.

## Release 3.2 and the shared memory audit — 2026-10-25

Version 3.2.0 adds optional features and the memory audit
([issue #6](https://github.com/jubishop/project-starter/issues/6)). The new
`bin/sync` tests failed first because sync rejected `--enable`. Against
screenr's runner copied verbatim into the feature, 22 of the 44 audit tests
failed: those covering settings, the default label and repository, the
configurable heading, labels, trailers, every push URL, and the empty-memory
skip. The other 22, ported from screenr's suite, passed against both runners.
The turn tests then failed because a run neither waited for another
project's lock nor accepted `lockWaitMinutes`, and passed after the change.
Rebased onto 3.1.0, `bin/check` passed 111 tests in 111 seconds on macOS
27.0.1 with Python 3.15.1; the audit suite's 46 tests take 46 of them.

Throwaway adopters made by `bin/sync --init` enabled the feature at adoption
and later, kept it across a plain sync, disabled it, and refused it while a
project copy of `bin/_memory_audit.py` existed, then accepted it once the
copy was gone; each passed its `bin/check`. With podhaven's
`bin/_knowledge.py` override and `.config/knowledge.json`, a faked audit kept
its `includeByDefault: false` collection out of default search, indexed only
the clone, and removed the archived note from an `Active notes` list.

At version 3.2.0, `bin/check` passed the same 111 tests in 113 seconds, and
the starter checks passed on Ubuntu and macOS for `80b2a42` along with the QMD
compatibility job before the tag. The 20 adopters without the feature synced
on their default branches with `[skip ci]` commits that changed only
`.project-starter.json`.

podhaven enabled the feature, dropped its `bin/_checks.py` override, and
passed `bin/check --full` with 292 tests; it has no push workflow. Its
LaunchAgent reinstalled for Saturday 06:00 under its existing label. A real
`bin/memory-audit run --force` with Haiku took about four and a half minutes:
it read all 16 active notes, kept them, and published one note update as
`1da4275`.

screenr's follow-up is committed locally as `a4d413c` but not pushed: its
`bin/check --full` failed twice in the browser production build, where Next.js
16.4.0 stops with a `SecurityFatalError` about a known vulnerability. Its
application tests and every other check passed.
[Issue #7](https://github.com/jubishop/project-starter/issues/7) tracks the
rest of its sync, including its LaunchAgent and first shared audit.

## Release 3.3 and API-key audits — 2026-10-28

Version 3.3.0 moves the memory audit to `claude-sonnet-5-5` and lets each
adopter bill its own Anthropic API key, falling back to the subscription when
the API refuses the key
([pull request #9](https://github.com/jubishop/project-starter/pull/9)). The
new credential tests failed first: on the model name, the missing `credential`
field, and the old login check that refused any API key. After the change,
`bin/check` passed 117 tests in 104 seconds on macOS 27.0.1 with Python
3.15.1. A free run of Claude Code 2.1.312 on a bogus key confirmed the
recorded invalid-key events; no paid API call was made.

At version 3.3.0, the starter checks passed on Ubuntu and macOS for `069e7d0`
along with the QMD compatibility job before the tag. The 20 adopters without
the feature synced on their default branches with `[skip ci]` commits that
changed only `.project-starter.json`.

screenr synced through
[screenr#338](https://github.com/jubishop/screenr/pull/338), merged as
`5366671` after `bin/check --full` passed locally (286 Python, 604
application, and 140 browser tests) and in CI. The merge's deployment-skip
trailers kept production at `0c8a99d`, and its primary checkout now runs the
3.3.0 runner with its key. podhaven's sync waits for the owner's merge in
[podhaven#803](https://github.com/jubishop/podhaven/pull/803), after
`bin/check --full` passed 327 tests;
[issue #10](https://github.com/jubishop/project-starter/issues/10) tracks it.
No real audit ran for this release. The first ones on the API key are the
scheduled runs on Saturday, 2026-10-31: screenr at 08:00, and podhaven at
06:00 if its pull request has merged.

## Release 3.4 and bash ShellCheck lint — 2026-10-28

Version 3.4.0 has `bin/check` run ShellCheck on each `bin/` script whose
shebang names `sh`, `bash`, `dash`, or `ksh`, in that dialect
([pull request #14](https://github.com/jubishop/project-starter/pull/14),
[issue #8](https://github.com/jubishop/project-starter/issues/8)). Before the
change, the new shebang test failed 6 of its 7 cases, because only
`#!/bin/sh` scripts were linted. After it, `bin/check` passed 118 tests on
macOS 27.0.1 with Python 3.15.1. At `f6fdf8f`, the starter checks passed 119
tests on Ubuntu with Python 3.14.4, skipping 5 macOS-only tests, and on macOS
with Python 3.15.0, both with ShellCheck 0.11.0, along with the QMD
compatibility job before the tag.

All 22 adopters synced on their default branches. Their `bin/check` linted 15
newly covered scripts with ShellCheck 0.11.0: 4 in health, 9 in podhaven, and
1 each in steam-starter and trading. Two needed the release's follow-up before
their sync commits:

- health: seven SC2029 notes in `bin/deploy.sh` and
  `bin/rollback-health-server.sh`. Each flagged expansion passes a path or
  domain computed on the Mac to the server, so each gained a
  `# shellcheck disable=SC2029` directive with a comment; nothing was escaped.
- podhaven: SC1091 notes in `bin/check-sentry-feedback` and
  `bin/check-sentry-issues`, cleared by a root `.shellcheckrc` containing
  `external-sources=true`.

The sync commits carried no `[skip ci]`. Hosted CI passed in the 11 public
repositories with push workflows: jeeves, jubishop.github.io, news,
offline-librarian, pantrydates, printing, radio, scoreboard, screenr,
sourdough, and steam-starter. news and screenr skipped deployment through
their trailers, and screenr's production is still `0c8a99d`. Two later recipe
commits superseded sourdough's run; the run for `f73dbf8`, which contains the
sync, passed.

In the 10 private repositories, jobs did not start because of the Actions
spending limit, so CI was unavailable, not passed. Each passed its workflow's
commands locally on the pushed revision before the push:

- health, home-infra, taxes, trading, vidservey, vps-infra, and will:
  `bin/check --full` in their primary checkouts; taxes and will have no
  application checks.
- artisanalsoftware.com, kidsbank, and stories: `npm ci` and
  `bin/check --full` in disposable clones. stories reran on its rebased
  revision after another pull request merged first.
- trading: its floor job's `bin/check-application` with Python 3.12.15, also
  in a disposable clone.

podhaven has no push workflow; `bin/check --full` passed its 336 tooling tests
before the push. `bin/sync --status` reports all 22 adopters at 3.4.0 with
drift 0. trading still has the `bin/` half of the bash lint test from
[trading#378](https://github.com/jubishop/trading/pull/378), which the
changelog lets it drop.

## QMD 2.9.0 vector storage — 2026-11-21

[Issue #4](https://github.com/jubishop/project-starter/issues/4) measured
whether partly used vector blocks regrow after per-refresh cleanup enough to
need automatic compaction. Every adopter runs QMD 2.9.0 (`aa247d0`), still
the latest release, which carries upstream's cleanup repack
(tobi/qmd#1025) and per-collection vector storage (tobi/qmd#1024). Sizes here
are decimal megabytes from each file's bytes; `bin/knowledge status` reports
binary megabytes labeled MB.

Eight adopters had already refreshed on 2.9.0: health 13.1 MB, home-infra
13.9 MB, podhaven 17.5 MB, printing 13.1 MB, sourdough 13.8 MB, steam-starter
13.0 MB, stories 14.1 MB, and trading 14.8 MB. The other eleven still held
indexes QMD 2.8.3 last wrote on 2026-11-19 or 2026-11-20, four weeks after the
[2026-10-24 rebuilds](#release-212-and-orphaned-vector-cleanup--2026-10-24):
news 4.4 MB, screenr 5.8 MB, and the rest 3.4 to 3.9 MB, against 4.4, 5.0,
and 3.4 to 3.8 MB rebuilt. None had grown by a block, so on 2.8.3
per-refresh cleanup already sufficed for them. The first
`bin/knowledge status` on 2.9.0 converted each in place to per-collection
storage, at 13.0 to 15.4 MB.

In each primary checkout, `bin/qmd-index` then brought the index current on
2.9.0, and the measurement below was taken before deleting
`.cache/qmd/index.sqlite` and rebuilding it with `bin/qmd-index`, which took
1.2 to 7.5 seconds on an Apple M5 Pro. Every rebuild's cleanup reported
`Vector table is packed (4 chunks for 4 needed, 100% useful)`, and
`bin/doctor --json` then reported current freshness with no issues in each.
The rebuilt figures are the baselines for later comparisons, which should
never use the 2026-10-24 sizes:

| Adopter | Before rebuild | Rebuilt | Vectors |
| --- | --- | --- | --- |
| artisanalsoftware.com | 13.1 MB | 13.1 MB | 46 |
| health | 13.1 MB | 13.1 MB | 50 |
| home-infra | 13.9 MB | 14.0 MB | 198 |
| jeeves | 13.0 MB | 13.0 MB | 32 |
| jubishop.github.io | 13.0 MB | 13.0 MB | 20 |
| kidsbank | 13.1 MB | 13.1 MB | 41 |
| news | 14.0 MB | 14.0 MB | 194 |
| pantrydates | 13.0 MB | 13.0 MB | 23 |
| podhaven | 17.5 MB | 14.3 MB | 255 before, 241 rebuilt |
| printing | 13.1 MB | 13.1 MB | 33 |
| radio | 13.2 MB | 13.3 MB | 65 |
| screenr | 15.4 MB | 15.4 MB | 452 |
| sourdough | 13.8 MB | 13.8 MB | 163 |
| steam-starter | 13.0 MB | 13.0 MB | 22 |
| stories | 14.1 MB | 14.1 MB | 229 |
| taxes | 13.4 MB | 13.4 MB | 102 |
| trading | 14.8 MB | 14.8 MB | 381 |
| vidservey | 13.0 MB | 13.0 MB | 21 |
| vps-infra | 13.2 MB | 13.2 MB | 54 |

Eighteen indexes changed by at most 12 KB. podhaven's shrank by 3.25 MB,
about one chunk, though its cleanup had reported
`5 chunks for 5 needed, 100% useful`. That chunk wasn't fragmentation: the
`sentry-history` collection that podhaven's `576752c5` removed from
`.config/knowledge.json` still held its documents and 14 vectors, which the
conversion gave a chunk of their own. A disposable QMD 2.9.0 index confirmed
that a collection dropped from the configuration leaves search results but
keeps its documents through `qmd update` and `qmd cleanup`;
[issue #102](https://github.com/jubishop/project-starter/issues/102) asked
to remove them, which 4.4.2 does by rebuilding the index, as
[removed collections](template-design.md#removed-collections--2026-11-21)
records. The worker's cleanup therefore stays unchanged, as the
[template design](template-design.md#orphaned-vector-cleanup--2026-10-24)
records.

## Environment

| Component | Executed version |
| --- | --- |
| Platform | macOS 26.6.2, Apple silicon |
| Python | 3.12.7 |
| Git | 2.50.1, Apple Git-155 |
| QMD | 2.1.0, build `3eaa7db` |
| direnv | 2.37.1 |
| ShellCheck | 0.11.0 |

## Copied-bundle checks

`bin/check` passed all 20 tests. These copy the foundation into disposable
Git repositories and use simulated QMD and direnv programs. They cover:

- Setup and search from subdirectories, including `git knowledge`.
- Repeat setup, unchanged inputs, and code-only changes.
- Missing optional tools and an installed but failing QMD.
- Home-memory opt-in, edits, deletions, missing paths, and removal.
- Read-only diagnostics, stale input detection, and a missing database.
- Preservation of default and configured existing hooks.
- External forwarding, including arguments, post-rewrite stdin, and an
  existing hook's nonzero exit status.
- Worktrees with separate Git metadata, isolated databases, existing model
  preservation, model sharing, and conditional environment approval.
- Concurrent requests, changes during an active refresh, and failure recovery.
- Metadata, filename agreement, index coverage, archive rules, heading anchors,
  reference links, paths with spaces/parentheses, and deliberate exclusions.

The command also passed document checks for the guide and bundle, Python
syntax checks, ShellCheck, and Git whitespace checks. A separate syntax pass
accepted the Python tools with Python 3.9's grammar; runtime execution used
Python 3.12.7. Executable file modes and the matching MIT notices were checked.

## Real-QMD smoke check

`bin/smoke-qmd --models /absolute/path/to/existing/models` passed eight groups
of checks using real QMD and existing local model files:

1. Initial setup and document validation in a copied repository.
2. Keyword retrieval, collection descriptions, focused reads, and subdirectory routing.
3. Exclusion of archived memory, PR review records, and archived docs.
4. Real embedding generation and semantic retrieval.
5. Home-memory opt-in and removal from actual search results.
6. Read-only diagnostics and repeat setup that skips reindexing.
7. Separate worktree databases, shared models, and refresh after uncommitted edits.
8. Disposable worktree removal and verification.

The worktree test verified that a term added to one checkout did not appear
in the primary checkout's search results. Diagnostics left the inspected
files unchanged. Temporary repositories were removed. The smoke command
writes its local machine-readable report under `.cache/validation/`.

## Initial validation limits

Linux execution was deliberately omitted from the September 4 delivery.
The optional Ubuntu workflow was supplied as an integration example and was
not run then. Other QMD versions and project-specific hook managers need their own
integration checks. Runtime diagnostics verify recorded input freshness and
the index's presence; they do not perform a SQLite integrity scan.
