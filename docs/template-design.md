---
status: current
---

# Template design

## Purpose

Provide a reusable foundation for new repositories: project memory,
documentation, QMD search, Git hooks, and worktree setup. Keep application
stack choices separate from this foundation.

## Accepted decisions

### Delivery format — 2026-09-04

Ship an agent-neutral guide with copyable starter files. The user will point
an agent at the guide when setting up a new repository.

Do not provide a skill wrapper or register the guide for automatic loading.
The user wants to avoid adding persistent agent context.
[Fleet sync skill](#fleet-sync-skill--2026-10-24) later added an
explicit-only maintainer skill that does not wrap the guide.

### Standalone repository — 2026-09-04

Maintain the guide and starter files together in the `project-starter`
repository. It must stand on its own, without references to another project
as its origin or a requirement for using it.

[Fleet-first audience](#fleet-first-audience--2026-10-09) refines this
decision: the starter serves the user's projects and may hold personal
conventions, but not secrets or private data.
[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes it.

### Public distribution — 2026-09-04

Publish the template as a public GitHub repository. Users can point an agent
at its URL without arranging access to a private repository. This choice
applies to the template itself; projects created from it choose their own
visibility.

### Supported platforms — 2026-09-04

Support macOS and Linux. Native Windows support is outside the initial scope.
Use shell scripts and Python helpers that work on both supported platforms.
This keeps the setup small without requiring separate Windows entry points
or file-locking behavior.

[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes this
decision.

### Optional local tools — 2026-09-04

Include QMD and direnv integration in every starter, but do not require these
programs on every machine. Setup can succeed when either is missing and must
clearly report which features were skipped. The Markdown files and Git
workflow remain usable without these tools.

[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes this
decision.

### Minimal agent instructions — 2026-09-04

Include a short `AGENTS.md` in each generated project. It explains where
knowledge belongs, when to search it, and how to run checks. Detailed
policies live in `memory/README.md` and `docs/README.md` and are read when
relevant. This keeps routinely loaded agent context small.

### Tailor instructions to home guidance — 2026-09-28

The starter primarily serves the user's projects, where `~/AGENTS.md` supplies
shared instructions. During adoption, read that file and other applicable
instructions, then remove or shorten redundant rules in the target's
`AGENTS.md`. Compare meaning and scope; home-repository-only rules do not
cover nested projects. Keep project-specific details, stronger requirements,
and intentional exceptions.

This refines the requirements below to include policies in adopted projects:
applicable inherited instructions can supply that coverage. The copied file
is a baseline, not a requirement to repeat every policy locally. The tradeoff
is that a shortened project file can rely on home guidance remaining available.
Keep the adaptation in the setup guide; do not add a recurring cleanup task
to automatically loaded instructions or change the home file during adoption.

From 2.0.0, the [managed AGENTS.md block](#managed-vendoring-and-sync--2026-10-09)
is not pruned against home guidance. This pruning applies only to
project-owned content outside the block.
[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes this
paragraph: the block is pruned against home guidance too.

Keep engineering requirements concise in the guide and agent instructions.
Maintain their details in the [engineering policy](../starter/docs/foundation/engineering-policy.md)
and link to the relevant policy. The user wants to reduce repeated context
and prevent separate copies of the same rule from drifting.

### Optional GitHub integration — 2026-09-04

Generated projects do not have to use GitHub. Every project has local checks
and uses its chosen issue tracker for tasks. Projects hosted on GitHub also
receive a GitHub Actions workflow that runs the same checks. The foundation
must also work with other Git hosts and local repositories.

### Primary remote only — 2026-10-16

New hosted projects publish to one primary Git host, normally GitHub, as
`origin`, with no second push destination. Honor explicit hosting choices.

Make publication an explicit step in the guide. Applying the foundation to an
existing repository does not itself authorize adding a host. Routine local
setup, hooks, and CI must not create repositories or publish commits. Record
the actual URL in the copied [remote guide](../starter/docs/git-remotes.md).

### Local task tracking — 2026-09-28

Superseded by [task tracking retired](#task-tracking-retired--2026-10-25).

The user selected td for local task progress and handoffs, and requested its
adoption in the starter and existing projects that follow the starter patterns.
Use td alongside the existing shared issue tracker. Shared scope and acceptance
criteria stay in that tracker; local tasks link to relevant issues. Memory and
docs retain durable guidance and decisions rather than temporary progress.

Keep the new-context instruction short and place setup and workflow details in
the task guide. Install td explicitly and
initialize each primary checkout. Keep `.todos/` out of Git; linked worktrees
share its state. CI and application startup do not require td. The tradeoff is
that Git pushes do not preserve local task state, so exports or deliberately
configured td sync are needed for transfer to another machine.

### Selective task tracking — 2026-09-30

Superseded by [task tracking retired](#task-tracking-retired--2026-10-25).

Keep td available, and require task records for work with multiple stages,
interruptions, blockers, or agent handoffs. Tasks are optional for
straightforward work completed in one session. Read-only questions, small
edits, and filing a single issue need no artificial task lifecycle.

Agents inspect and reuse relevant tasks, record meaningful checkpoints, and
keep the current handoff accurate as work changes. Existing repository checks
and actual review supply completion evidence; moving a task through review and
approval does not add an independent quality gate. Preserve stricter project
review requirements.

The user requested this refinement after an adopter review found useful
recovery and verification handoffs alongside unnecessary small-task records
and handoff summaries that lagged behind their logs. The intended benefit is
less repeated investigation and fewer lost obligations, with less bookkeeping.

### Adaptation to existing files — 2026-09-04

Support new repositories that already contain files, including framework
scaffolding. The guide directs the agent to add missing files, merge setup
instructions, and integrate with existing hooks while preserving their
behavior. Do not provide a separate installer for this adaptation.

[Managed vendoring and sync](#managed-vendoring-and-sync--2026-10-09)
supersedes the no-installer choice. Agents still merge existing instructions,
hooks, and setup commands where judgment is required.

### Enforced documentation checks — 2026-09-04

Require `bin/check` to validate memory metadata, document status fields,
and local Markdown file links. Missing metadata or broken file links fail
local checks and CI. README indexes and PR review records retain their
separate formats.

## Implementation defaults

Use the following defaults to implement the requested foundation:

- Keep durable guidance and non-derivable context in `memory/`, design and
  research in `docs/`, and tracked tasks in the project's issue tracker.
- Index active memory and docs with QMD. Exclude archived memory and PR
  review records. Include home memory only through local opt-in configuration.
- Refresh QMD in the background after checkout, commit, merge, and rewrite.
  Serialize refreshes within each checkout and expose a foreground recovery
  command that reports failures.
- Give each worktree its own search database inside its checkout. Share model
  files across repositories at `~/.cache/qmd/models`; migrate verified local
  duplicates and preserve conflicting files for inspection. Integrate with
  existing environment setup.
- Treat copied starter files as project-owned files that can evolve with the
  project. Keep the guide and starter usable without an installed skill.
  From 2.0.0, [managed files](#managed-vendoring-and-sync--2026-10-09) are
  synced from releases instead; other copied files remain project-owned.

[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) drops the home-memory
opt-in and the migration of local model caches.

## Search reliability decision — 2026-09-13

Require current indexed inputs before returning knowledge lookup results.
Automatically refresh stale state with a bounded wait; discard results on
failure or when inputs change during retrieval. Report configured QMD failures
to the user immediately, attempt repair, and pause knowledge-dependent work
after unsuccessful repair until the user approves a fallback.

The user reported that warning-only behavior lets agents silently substitute
direct reads and leave search broken indefinitely. The tradeoff is a freshness
check on each lookup and a possible wait for pending indexing. Keep ordinary
known-file reads and deliberate operation without optional QMD available.
The detailed contract is in the [search failure policy](../starter/docs/foundation/knowledge-search.md#search-failures).

[Search failures follow home guidance](#search-failures-follow-home-guidance--2026-11-15)
supersedes the pause for approval, and
[adopters on one Mac](#adopters-on-one-mac--2026-11-15) makes QMD required,
which ends deliberate operation without it.

## Improvements accepted — 2026-09-04

All [design principles](design-principles.md) are accepted, including collection
descriptions and starter revision tracking. Documents use `draft`, `current`,
`superseded`, and `archived`; the task tracker owns implementation progress.

## Validation scope — 2026-09-04

The initial delivery required the copied-bundle tests and a real-QMD smoke
test locally on macOS. Linux remained a supported design target, but no
executed Linux test was claimed or required for that delivery.

### GitHub integration follow-up — 2026-09-05

Improve the guide and template's GitHub workflow integration. The user
approved this after adopting the starter exposed missing workflow files in
disposable test copies. Include the optional `.github/` directory in those
copies and test an adopted bundle whose docs link to its workflow.

The starter now uses macOS and Linux CI for the base and GitHub integration
checks. This extends the initial validation scope above. QMD remains simulated
in CI; real-QMD validation is a separate local command. Maintainer checks
require actionlint, while copied projects keep their existing dependencies.

## Adoption feedback — 2026-09-05

Superseded by
[starter improvements under the home rule](#starter-improvements-under-the-home-rule--2026-11-15).

Agents applying the guide should propose improvements to Project Starter
when the setup reveals reusable gaps. The user requested this feedback step
so lessons from adoption can improve the guide and template.

Present concrete proposals to the person who requested the setup and ask
for approval to open a PR or update an existing local starter checkout.
Complete the target setup independently. Reuse approval already given for
the same proposal and route. Local edit permission does not imply publishing
permission, and PR permission does not imply merge permission.

Keep the step in the guide read on request. It adds no automatically loaded
instructions or runtime dependency to projects that copy the starter.

## Check frequency and cost — 2026-09-05

The user reported repeated checks during conversation, with one run taking
about 30 seconds. Use a fast default `bin/check` for static validation and
retain `--documents-only` for Markdown edits. Require explicit `--full` for
the disposable-repository behavior tests and all application checks.
Setup and copied CI instructions use `--full`; the maintainer command in
this source repository continues to run the complete suite.

Agent instructions choose validation by changed files and delivery stage.
Discussion and read-only work need no checks. Batch edits and reuse passing
results until relevant inputs change. Follow the current
[validation schedule](../starter/docs/foundation/engineering-policy.md#checks),
which distinguishes focused local checks from the full validation gate.
Existing projects must update their application wrappers and CI commands with
the mode change.

The first correction still allowed application typechecking and lint in the
default path. Those commands and package-manager startup kept a small adopted
project above two seconds. The default now permits foundation static checks
only. Application checks run explicitly for code edits or through `--full`.
Adoption must verify which commands each mode starts and measure routine
latency; use behavioral assertions in CI instead of a timing threshold.

## Tests for behavior changes — 2026-09-06

Every regression fix and functional change requires automated tests for the
changed behavior. Make this explicit in the guide, maintainer instructions,
and copied project instructions. Use red-green test-driven development (TDD)
whenever practical: prove a focused test fails for the expected reason before
implementation, then passes after the change. Refactor with tests passing.

If testing first is not practical, explain why and report the verification
performed and its limits; retain automated coverage for the changed behavior.
Documentation-only changes need the applicable document checks, not new
behavior tests. Focused red and green runs complement the check schedule above.
The user requested this as a basic setup rule so behavior changes have direct
test evidence, beyond running an existing suite.

Tests must exercise externally observable behavior through user-visible
outcomes, public interfaces, and interactions with external systems. Place
fakes at external-system boundaries so the project's real logic runs. Do not
test private helpers or internal structure, expose private functionality, or
add production APIs only for tests. The user requested this boundary so tests
protect actual behavior while allowing internal refactoring.

## Third-party dependencies — 2026-09-06

Make a preference for fewer third-party dependencies part of the guide,
maintainer instructions, and copied project instructions. Prefer standard
libraries, platform APIs, and focused implementations the project can own
when they meet its needs with a reasonable maintenance burden. Dependencies
remain appropriate when their concrete benefits justify their costs.

The user expects increasingly capable coding models to make it more practical
to build and maintain focused implementations. Avoiding initial development
work alone is not enough reason to add a package or framework. Compare the
smallest complete owned implementation with the dependency, including
validation, edge cases, security, maintenance, upgrades, and additional
packages. A library can still reduce the total work or risk.

Use ordinary technical judgment without a separate package approval step.
Preserve existing stack choices during adoption. Keep the detailed
[dependency policy](../starter/docs/foundation/engineering-policy.md#third-party-dependencies)
in the copied workflow so each project can apply it to its own requirements.

## Portable engineering guidance — 2026-09-08

Include concise, stack-neutral guidance for file organization, test cost and
coverage, checkout isolation, runtime compatibility, and local versus CI
validation. Keep the guide, maintainer instructions, and copied project
instructions consistent, with details in the
[copied workflow](../starter/docs/foundation/engineering-policy.md).

Files should have cohesive responsibilities. Approximately 1,000 lines is a
review threshold, not a hard cap. Test optimizations must preserve behavioral
evidence and independence. Project-source discovery and mutable validation
state must respect checkout boundaries. Supported runtime and toolchain
versions must be explicit and compatible across environments; the foundation
does not prescribe an application language, version, or platform.

Use focused local checks for ordinary code changes and require successful full
validation before merge or release. An enforced full CI gate can supply that
result. Without it, require full local validation before delivery. Setup,
test/build infrastructure changes, and material uncertainty still require full
local validation. This refines the earlier requirement to run the full suite
locally before every code PR or release. The source repository's maintainer
command continues to run its complete checks once per completed batch.

The purpose is to reduce unnecessary work while preserving reliable delivery.
The tradeoff is that failures outside focused local coverage may first appear
in CI; the full gate must pass before delivery is complete. Preserve stronger
existing project requirements during adoption. Keep these policies standalone,
without references to another project or assumptions about its stack.
[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes the ban on
references to another project; the policies stay stack-neutral.

### Task tracking retired — 2026-10-25

The user retired td in 3.0.0, finding it organizational overhead with little
benefit: the projects already track the work they need in GitHub issues, and
a session normally stays with an issue until it is finished, so cross-session
handoffs rarely arise. When one is wanted, the user says how to hand off.
The starter no longer ships a task guide, a td rule in the managed
`AGENTS.md` block, or a `.todos/` ignore, and setup never installs td.

### Nonfunctional delivery — 2026-09-28

Documentation, agent instructions, comments, and other nonfunctional changes
do not require deployment or a package release. Keep required checks and
assess all changes since the last successful release, or only the change at
hand where the deployment itself reads every commit since then
([issue #186](https://github.com/jubishop/project-starter/issues/186)).
Projects with automatic deployment must document a supported way to skip it.
Follow explicit deployment requests.


## Project Starter 2.0 — 2026-10-09

The user accepted these decisions after a review of the starter and its 21
adopters. They take effect with the 2.0.0 release; td tracks implementation.

### Fleet-first audience — 2026-10-09

Project Starter primarily serves the user's own projects. The repository
stays public and the README states that it is opinionated; it makes no
promise of generic use. The home-guidance defaults, and td until 3.0.0, stay in the core
rather than optional extras. Maintainer guidance excludes secrets
and private data instead of all personal conventions.

The user is the only consumer. Staying public avoids Actions minutes that
private macOS runs would consume.

### Managed vendoring and sync — 2026-10-09

Adopters keep vendored copies of managed files: helpers, hooks, `bin/check`,
license notice, and the [managed docs](#managed-docs-and-guide--2026-10-09).
`bin/sync` in this repository copies a tagged release into adopters, creates
new adoptions with `--init`, and reports fleet versions, overrides, and drift
with `--status`. It never commits or pushes. Project-owned pages (README,
development workflow, Git remotes, memory and docs indexes, CI workflow) are
copied only by `--init`. `AGENTS.md` and `.gitignore` carry managed blocks
between markers; content outside the markers belongs to the project.

Clones and CI stay self-contained. The accepted rationale was drift and
manual effort: 17 adopters had byte-identical `_knowledge.py` and 16 had
identical `_checks.py`, while updates were merged by hand across eight source
revisions and ad hoc manifest fields. The tradeoff is that projects no longer
edit managed files freely.
[Adopters on one Mac](#adopters-on-one-mac--2026-11-15) supersedes the
self-contained clones; only CI stays self-contained.

### Extension points — 2026-10-09

`_checks.py` runs a project-owned executable `bin/check-application` under
`--full`, after foundation checks pass. Routine modes never run it. Foundation
behavior tests use bundled fixture documents instead of copying adopter docs.

Every substantive adopter customization was application checks added to
`_checks.py` or a test fixture patched to satisfy that project's links. The
fixture coupling also caused three earlier starter fixes.

### Adopter verification and overrides — 2026-10-09

The foundation behavior suite runs only in starter CI. Every adopter
`bin/check` mode verifies managed files against hashes recorded in
`.project-starter.json`, which records only the version, source, managed
hashes, and overrides. A file that needs local changes is a declared override
with a reason; sync reports it for manual merge. A need becomes an extension
point when a second repository has it.

Rerunning identical code in each adopter added no evidence once managed files
are verified. The tradeoff is that adopters no longer exercise the suite on
their own runners.

### Managed docs and guide — 2026-10-09

Shared policy moves to managed `docs/foundation/` pages for engineering
policy, knowledge search operations, and task tracking, in a separate QMD
collection. Each rule has one authoritative page; project pages link to it and
add only stronger or project-specific rules. The managed `AGENTS.md` block
stays near 20 lines. `GUIDE.md` becomes a checklist of judgment steps around
`bin/sync --init`; maintenance, runtime, and deployment sections move to docs.
Foundation docs receive a concision pass, with rationale kept in this document.

Rules were repeated in up to six files, and most starter commits were policy
changes merged into adopters by hand.

### Releases and migration — 2026-10-09

Cut semver tags after CI passes on `main`; sync targets the latest tag.
`CHANGELOG.md` separates synced changes from manual follow-up. Major versions
change extension points or required actions;
[release versions](#release-versions--2026-11-13) supersedes this rule.
2.0.0 may span several pull requests but ships as one tag, so adopters
migrate once.

Pilot the migration in health, screenr, and podhaven, then migrate the other
adopters. Every adopter uses the same managed set; printing adopts the full
set rather than a knowledge-only subset.

### Release versions — 2026-11-13

A release's version follows what it does to the parts of the starter that
adopters build on, not whether it needs manual follow-up: a major release
retires or replaces such a part, as [cut a release](releases.md#cut-a-release)
states ([issue #55](https://github.com/jubishop/project-starter/issues/55)).
This writes down the rule the changelog shows, decided from that evidence on
2026-11-13. Taken literally, the 2.0 rule would have made nearly every release
with follow-up a major, yet only 2.0.0, which replaced `bin/check` wrappers
and edits to `bin/_checks.py` with `bin/check-application` for application
checks, and 3.0.0, which retired td task tracking, shipped as majors. Minors
added extension points, as 2.1.0 and 3.8.0 did, and carried required
follow-up: in 3.9.0, an adopter's CI failed unless its checkout fetched full
history, and in 3.8.0, sync refused to write until health and screenr moved
their own `pre-push` hooks. Patches carried it too, as 3.7.1 and 3.9.1 did.
Making releases with required follow-up major was rejected, since it would
contradict that history, and the changelog's manual follow-up and the [release
paths](releases.md#sync-only-releases) already handle follow-up at any
version. The user may tighten the rule.

### Tool versions — 2026-10-09

Record verified QMD versions once per starter release, not
in each adopter. The QMD constant in `_knowledge.py` is the runtime source;
maintainer checks assert that it matches `tools/qmd/package.json`, and
`bin/doctor` compares parsed versions exactly.

[Latest stable toolchains](#latest-stable-toolchains--2026-10-09) supersedes the
tested-version constant and its checks.

### Latest stable toolchains — 2026-10-09

Use the latest stable release of runtimes and tools instead of pinning
versions that someone must remember to bump; for Node, the latest LTS line.
Projects declare minimum versions, CI installs the latest stable release on
every run, and developer machines and servers update weekly with
verification and rollback. QMD and its backend follow the latest releases;
the tested-version constant, its `bin/doctor` notice, the validation
lockfile, and Dependabot updates are removed. A pin is allowed only for a
known incompatibility, with its removal condition recorded beside it.

The user asked for this so versions do not go stale when nobody is watching.
The tradeoff is that a breaking release can reach a machine or server before
anyone reviews it; scheduled CI, the strict QMD smoke check, health checks,
and automatic rollback limit that risk. This supersedes the 2026-09-08 rule
against unbounded version selectors and the per-release tested versions above.

Dependabot returned for one narrow exception, pins that bundles sync, since an
adopter can't update a managed file itself: on 2026-12-21, the actions that
bundles pin to a commit, as
[floating action tags](#floating-action-tags--2026-10-15) describes, and on
2026-12-22, also by the user's decision, the exact `sentry-cocoa` version in
the `ios-app` bundle's AppTelemetry package. Each month,
[`.github/dependabot.yml`](../.github/dependabot.yml) checks that version and
opens a pull request here for a minor or patch release at least seven days old.
Hosted CI skips the Swift tests, so `bundles/ios-app/tests/test-swift` must
pass on a Mac before it merges, and a [release](releases.md) then carries it to
adopters. A major version needs AppTelemetry migrated, so an issue plans it.

A minor release can send a crash's text in a new field, as 9.21.0 did when it
added an exception's user info, and the package's own tests build their crashes
by hand, so they would still pass. What checks an update for that is
`test-swift`'s crash test, `bundles/ios-app/tests/crash_text.py`, which crashes
a real program and searches all it sends
([issue #201](https://github.com/jubishop/project-starter/issues/201)). It
can't make MetricKit's own report of a crash, which iOS writes and Sentry sends
only from an app that turns it on. So whoever lands an update that changes the
SDK's `SentryMXCrashDiagnosticProcessor.swift` reads that change for new text.

The manifests of the tests and of the crash test's program take any version 9,
and their `Package.resolved` files aren't tracked, so the package's exact pin
alone decides the version. Dependabot updates one folder at a time, so it can't
move an exact pin in each: another folder's finds nothing newer while the
package's stays, and no longer resolves once the package's moves.

A weekly check was rejected for its cost: sentry-cocoa shipped 10 releases in
the two months before, and each one taken costs a release here and full iOS
checks in every adopter. A fix can wait up to about a month unless someone asks
for it sooner. A version range in the package was rejected because apps could
then ship versions the tests here never ran, and moving the pin by hand because
someone would have to notice each release.

### Floating action tags — 2026-10-15

Workflows reference GitHub Actions by major tag, such as
`actions/checkout@v7`, instead of commit SHAs, and install CI tools such as
actionlint at their latest version. The user prefers references that stay on
the latest release. With Dependabot removed, nothing would update SHA pins.
Major tags are each action's latest stable release; a default branch such as
`@main` carries unreleased code. The tradeoff is that a moved or compromised
tag runs in CI without review. These workflows hold no secrets and have only
read access to the repository, which limits that risk.

A job that holds deployment credentials is the exception for third-party
actions. A hijacked tag there could steal those credentials or deploy its own
code, as the tj-actions/changed-files compromise of March 2025 stole CI
secrets. Such jobs pin each third-party action to a commit SHA and say why
beside it. GitHub's own `actions/*` keep their major tags, because those jobs
already trust GitHub's runners. The user considered floating
`tailscale/github-action` the same day and kept the pin.

On 2026-12-21, the user decided that Dependabot keeps the bundles' action pins
current, now only `tailscale/github-action` in the `vps-service` bundle's
`vps-ssh` action. An adopter can't update that pin, because the file is
managed and a change there stops its next sync, so without an updater a
security fix would reach no adopter until someone noticed it. Each week,
[`.github/dependabot.yml`](../.github/dependabot.yml) checks the bundles'
composite actions and opens a pull request here for a release at least seven
days old, since a compromised one is likely pulled sooner. A
[release](releases.md) then carries the merged pin to adopters. A scheduled
check that files an issue was rejected: it is more code to maintain and leaves
the update itself to someone.

### Direct starter syncs — 2026-10-15

A Project Starter sync may go directly to an adopter's default branch without
a pull request or review, even where the project otherwise requires one. It
covers the files `bin/sync` writes, the manifest, and manual follow-up that
touches only workflows or documentation. The user asked for this after
trading's branch rule sent the 2.3.0 sync through a pull request because the
manifest isn't Markdown. The release itself is reviewed and checked here, and
the sync is mechanical. Checks still run, and enforced branch protection still
applies. [Unchecked sync-only releases](#unchecked-sync-only-releases--2026-10-15)
later dropped those checks for releases with no manual follow-up.

### Unchecked sync-only releases — 2026-10-15

A release with no manual follow-up ships without checks, CI waits,
deployments, or validation records, in the starter and in adopters. Each
adopter's sync commit carries `[skip ci]`, so GitHub Actions starts neither CI
nor a deployment for it. The user asked for this because small starter
changes are frequent, and running every gate across 21 adopters made each one
slow. The tradeoff is that a defect in a managed script reaches every adopter
before any check sees it; the starter's own CI still runs on the pushed
release, after the fact. [Override-only follow-up](#override-only-follow-up--2026-10-24)
later extended this to releases whose follow-up applies only to adopters with
an override. `[skip ci]` alone did not keep every sync from deploying, so
[sync commit trailers](#sync-commit-trailers--2026-11-13) later added each
adopter's deploy-skip trailers.

### Secrets in private repositories — 2026-10-16

Only public repositories must keep secrets out of Git. A private adopter may
commit them, as the user does across private repositories; trading first
committed its `.env` this way. The managed `.gitignore` block still ignores
`.env` and `.env.*`, because sync cannot tell a repository's visibility and
public adopters keep local `.env` files, so a private project that commits
`.env` adds `!.env` after the block. This public repository still holds no
secrets or private data.

### Root README in search — 2026-10-24

Knowledge search indexes the root `README.md` through a `readme` collection
whose pattern names that one file. Adoption tailors the README to state the
project's purpose and entry points, yet search could not find it, so the
adoption search check had to target a docs page instead. The user chose
indexing over documenting the gap
([issue #2](https://github.com/jubishop/project-starter/issues/2)). A
collection rooted at `.` with `**/*.md` would also index `docs/`, `memory/`,
nested worktrees, and vendored files, so a collection may instead name one
Markdown file, which QMD matches only in that directory and the freshness
fingerprint hashes alone. A missing file indexes nothing rather than failing,
because 2.11.0's error broke podhaven's memory audit, which searches a sparse
copy of the checkout without the README. The root `AGENTS.md` stays
unindexed, because agents already load it.

### Orphaned vector cleanup — 2026-10-24

QMD's `update` and `embed` keep the vectors of replaced pages, and the
knowledge docs steer agents away from running QMD's indexing commands, so
nothing ran `qmd cleanup`. Orphans made up 68 to 96 percent of the vectors in
five adopters ([issue #3](https://github.com/jubishop/project-starter/issues/3)).
The worker now runs `cleanup` after `embed` on every refresh whose inputs
changed. It took 1.4 seconds for trading's 7,595 orphans and 0.15 seconds with
none, so a threshold or schedule would save little and need QMD's output
format or schema. Cleanup changes nothing the freshness fingerprint reads, and
it runs under the worker lock, so lookups wait or refuse as during `update`.
QMD already clears its response cache on every `update`, and a failed cleanup
fails the refresh like any other QMD command.

The worker doesn't compact vectors itself, because QMD's own cleanup has
repacked partly empty vector storage since 2.9.0
([issue #4](https://github.com/jubishop/project-starter/issues/4)). On QMD
2.8.3, sqlite-vec freed a block of 1024 vectors only once all of them were
deleted, so trading's 32.5 MB index shrank only to 23.7 MB with cleanup, while
a fresh build of its 301 chunks took 4.8 MB. On 2026-11-21, after a refresh
on 2.9.0, 18 adopters' indexes sat within 12 KB of a fresh build. 2.9.0 also
gives each collection its own vector storage of at least one chunk, about
3.15 MB at 768 dimensions, so a four-collection index now takes about 13 MB,
well above the 2026-10-24 rebuilds; compare later sizes with the 2.9.0
baselines in [validation](validation.md#qmd-290-vector-storage--2026-11-21).

### Removed collections — 2026-11-21

QMD keeps a collection's pages and vectors after its configuration drops it,
until `qmd collection remove` deletes them. The engine renders QMD's
configuration from `.config/knowledge.json`, so a removed collection never
reaches that command: podhaven's index kept `sentry-history`'s pages, its 14
vectors, and a 3.15 MB chunk of their own after the collection left
([issue #102](https://github.com/jubishop/project-starter/issues/102)).

When a refresh finds that the index may hold a collection the configuration
no longer lists, renamed ones included, it deletes `index.sqlite` with any
`-wal` and `-shm` files beside it, since SQLite could replay a write-ahead
log a crashed QMD left into the new index, and rebuilds. `state.json`
records in `indexed` the collections the index may hold, including any a
failed refresh added, and state from earlier releases falls back to the last
success's counts. A rebuild took 1.2 to 7.5 seconds per adopter, and removals
are rare. The check reads neither QMD's schema nor its output.

Running `qmd collection remove <name>` instead was rejected: QMD 2.9.0
accepts a name its configuration no longer lists only through a recovery
path, and fails with `Collection not found` whenever the index holds nothing
under the name, such as after its file was deleted. QMD needs no fix, since
it keeps a dropped collection's index state by design.

### CPU embedding without Metal — 2026-12-07

agy 1.5.25 runs an agent's commands in a macOS `sandbox-exec` sandbox, in its
default `auto` mode too, and that sandbox denies GPU access. There
`qmd embed` failed with `ggml_metal_init: error: failed to create command
queue` and `Failed to create any embedding context`, so `bin/setup` and every
lookup that refreshed first failed (jubishop/zshrc#636,
[issue #107](https://github.com/jubishop/project-starter/issues/107)).
node-llama-cpp ships only its Metal prebuilt for Apple silicon, so
`QMD_FORCE_CPU=1`, which only stops QMD offloading layers to the GPU, still
starts the Metal backend and fails the same way. `GGML_METAL_DEVICES=0`
leaves that backend no device, so llama.cpp runs on the CPU.

When `embed` exits nonzero and its output holds a `ggml_metal…: error` or
`ggml_backend_metal…: error` that node-llama-cpp logs, as the next section
describes, the refresh logs the failure and retries once with both
variables, unless the caller set either, which leaves the choice to the
caller. Matching any Metal error, not only the command queue's, covers other
ways Metal can fail, at the cost of a retry that may fail too.
Only `embed` loads a model during a refresh. The engine reads QMD's output to
find the error and still copies it to the index log as it arrives. Forcing
the CPU on every refresh was rejected, since the GPU embeds faster wherever
it is available.

QMD doesn't document `GGML_METAL_DEVICES`, so a backend release could rename
or drop it. `bin/smoke-qmd` therefore ends by rebuilding its index, then
running a keyword and a vector lookup, under `sandbox-exec` with a profile
that denies opening `AGXDeviceUserClient`, and the Mac's weekly updater
installs no runtime that fails it
([issue #109](https://github.com/jubishop/project-starter/issues/109)).
Strict diagnostics there accept each failed Metal attempt whole, from its
first Metal error through the engine's retry line, rather than line by line,
since a lookup's attempt prints QMD stack traces that change between
releases; they judge everything else as usual, apart from QMD's notice that
its CPU-only prebuilt is unavailable.

### CPU lookups without Metal — 2026-12-07

In the same sandbox, QMD 2.9.0's `vsearch` and `query` load their models on
Metal, fail, and still exit 0: `vsearch` prints `No results found.`, and
`query` returns lexical results only, so an agent reads a failed lookup as an
empty or complete one
([issue #108](https://github.com/jubishop/project-starter/issues/108)). QMD
prints those Metal errors on stderr. A lookup now copies QMD's stderr to its own as
it arrives, keeping progress visible, and holds QMD's results until the run
ends. When that stderr holds a Metal error, the lookup discards the results
and reruns once on the CPU, as the refresh retries `embed`, unless the caller
set either variable. When the final run's stderr still holds one, the lookup
fails and returns nothing, whatever QMD's exit status. Only stderr is read,
since results can quote a Metal error, as this repository's pages do. The M5
probe error that [Keep QMD current](qmd-maintenance.md) describes would match
too and make lookups run on the CPU, but the Mac's updater rejects a runtime
that logs it. In the sandbox, the failed Metal attempt added about one to
three seconds to a lookup; remembering the failure across lookups was
rejected, since it would have to notice when the sandbox no longer applies.
Whether QMD should exit nonzero when it cannot load its models is an upstream
question.

Within stderr, only node-llama-cpp's lines count. It starts each with
`[node-llama-cpp] `, at times after a progress line QMD left unfinished,
such as `Expanding query...`, or after QMD's cursor escape in `embed`'s
output. QMD also echoes a `vsearch` or `query`'s query and its expansions
there, on lines it starts with `├─` or `└─`, which never count. Matching a
Metal error anywhere in stderr made any lookup that quoted one, as an agent
investigating this failure would, retry and then fail on a working GPU
([issue #110](https://github.com/jubishop/project-starter/issues/110)).
Matching only at a line's start was rejected, since it misses the backend's
first line after a progress line or escape. QMD echoes the later lines of a
multi-line `vsearch` query without a tree character, so pasting the
backend's own line there still makes a lookup fail. `bin/smoke-qmd` checks
with real QMD that a `vsearch` quoting that line runs once. When
`FORCE_COLOR` asks for color, node-llama-cpp colors each line even off a
terminal, which hid the error from 4.7.0's check too: with it set, a
sandboxed `vsearch` returned `[]` and exited 0 without a retry. The engine
therefore removes terminal escapes before it reads QMD's output.

### Override-only follow-up — 2026-10-24

A release whose manual follow-up applies only to adopters that override a
managed file ships as a [sync-only release](releases.md#sync-only-releases).
The starter and every other adopter skip checks, CI waits, and deployments,
and those adopters' sync commits carry `[skip ci]`. Each adopter with an
override that the follow-up applies to still merges the change, runs the
checks it needs, and confirms CI. Any other follow-up, including an optional
step for every adopter, keeps the full process. The user chose this
([issue #5](https://github.com/jubishop/project-starter/issues/5)) after
2.12.0, whose required follow-up applied only to podhaven's
`bin/_knowledge.py` override, ran `bin/check` in all 22 adopters, waited on
hosted CI in public adopters, and ran workflow commands locally in private
ones whose Actions jobs the spending limit blocked. Five of the 20 releases
after 2.0.0 changed that file. The tradeoff is that of
[unchecked sync-only releases](#unchecked-sync-only-releases--2026-10-15),
now for releases that change an overridden file; the merged override is still
checked. [Per-adopter follow-up](#per-adopter-follow-up--2026-11-16) later
widened this to follow-up that applies to any adopters, not only those with an
override.

### Per-adopter follow-up — 2026-11-16

Each adopter takes the release path its own manual follow-up gives it: the
[sync-only](releases.md#sync-only-releases) path when no follow-up applies to
it, and the fleet sync steps when one does, whether through an override, a
feature, or the adopter's own files. A step for every adopter, even an
optional one, still gives every adopter and the starter the full process.
In [issue #5](https://github.com/jubishop/project-starter/issues/5) the user
chose to "treat each adopter by what applies to it", but the docs recorded the
choice only for overrides, the case that issue was about, and
[feature-only follow-up](#shared-memory-audit--2026-10-25) later added
features the same way. That narrower rule disagreed with the
[sync closing advice](#sync-closing-advice--2026-11-16) the user chose on
2026-11-11 and with two releases: 3.9.1's follow-up named only trading's
workflow, and 3.10.0's named five adopters' own pages, and both sent every
other adopter down the sync-only path. This was decided from that evidence on
2026-11-16
([issue #83](https://github.com/jubishop/project-starter/issues/83)).
Narrowing `bin/sync`'s advice and the changelog to the narrower rule was
rejected: it would run checks and CI in adopters that receive only what
`bin/sync` writes, the cost issue #5 removed. Since
[optional features retired](#optional-features-retired--2026-11-16),
follow-up applies to an adopter through an override or its own files.

### Adopters' imports — 2026-11-18

`bin/sync --status` lists the managed names that each adopter's own files
import from `bin/_checks.py` and `bin/_knowledge.py`, and the
[release steps](releases.md#imports-of-managed-modules) compare them with the
release's diff of those modules, so a release that changes a listed
function's name, parameters, or behavior gives the adopters that import it a
manual follow-up and the fleet sync steps with checks
([issue #95](https://github.com/jubishop/project-starter/issues/95)). A
[sync-only](releases.md#sync-only-releases) adopter runs no checks, so such a
change would otherwise break it unnoticed until its next push or CI run, as
health's `bin/pre-push-application`, which imports two `_checks` functions
when it loads, would refuse every push after a rename. Releases had checked
these imports by hand, as 3.14.0 did for podhaven's `bin/_worktrees.py`.

- **A scan, not a list:** a hand-kept table, first drafted in that issue,
  missed three of the six files the scan found on 2026-11-18. Decided from
  that evidence on 2026-11-18.
- **Names, not judgments:** the scan lists names and the release reads the
  diff, since a function's behavior can change through a helper it calls.
- **Not an extension point:** only health limits check reuse to its
  application checks, and an extension point waits for a second repository
  that needs the same override.

### Adopters' script tests — 2026-11-19

`bin/sync --status` lists each adopter's own files that name `_checks.py` or
`_knowledge.py`, and a release that changes anything under `starter/bin/`
runs their tests in a disposable clone of each listed adopter, synced to the
release, before writing its manual follow-up; an adopter whose test fails
gets a follow-up and the fleet sync steps with checks
([issue #100](https://github.com/jubishop/project-starter/issues/100); see
[tests that run managed scripts](releases.md#tests-that-run-managed-scripts)).
In the 4.3.0 sync, podhaven's `bin/tests/test_pre_push_application.py`
pushed a fixture skill without frontmatter through the managed hook, which
the new skill check refused. The pre-merge sweep had run that check only on
adopters' tracked skills, and podhaven's follow-up caught the failure only
because it ran `bin/check --full`; a sync-only adopter would have met it at
an unrelated later push. These choices were decided from evidence by
decide-issues on 2026-11-19:

- **A scan, not fleet checks:** running `bin/check --full` in every adopter
  before such a release was rejected, since it would bring back the cost that
  [unchecked sync-only releases](#unchecked-sync-only-releases--2026-10-15)
  removed. The scan settles this as the imports scan settled imports.
- **Module file names as the signal:** both managed modules find the
  repository from their own path, so a test can run a managed script against
  a fixture only by copying one into it. On 2026-11-19 the scan found the
  five such tests in health, podhaven, and trading, and two harmless extras.
  Naming `bin/check` was rejected: 65 own files across the 19 adopters name
  it, mostly CI workflows and `bin/check-application` scripts that run it on
  the real checkout.
- **Script file names too, since 2026-12-23:** 4.35.1 failed a Screenr test
  that runs Screenr's own script, which starts a managed one in place, so
  neither names a module. The scan now also lists own files that name any
  managed script but `bin/check`, by a `.py` file name or by an extensionless
  script's path, such as `bin/testflight`. That raised the listed files from
  15 to 76 that day, 69 of them in the five `ios-app` adopters
  ([issue #215](https://github.com/jubishop/project-starter/issues/215)).
- **Any change under `starter/bin/`:** a test that runs a managed script can
  depend on any of its behavior, so the release doesn't judge which changes
  matter, and `git diff --quiet` decides. The cost was then a handful of test
  files in three adopters. [Bundles](#opt-in-bundles--2026-12-16) add
  modules in `bin/`, which the scan already names, and scripts outside it:
  4.17.0 and 4.18.0 changed an `ios-app` Sentry helper the trigger missed.
  So the trigger also covers anything but a Markdown page under a bundle's
  `files/`, and the run covers only the adopters a change reaches
  ([issue #141](https://github.com/jubishop/project-starter/issues/141)).

### Fleet sync skill — 2026-10-24

The `sync-fleet` skill in `.agents/skills/` runs
[fleet sync](releases.md#sync-the-fleet) for every adopter, so the user can
start it with one command. The user asked for it to live in this repository
rather than in home configuration. It defers to the release docs and the
guide instead of restating them, and it is not in the bundle, so adopters
never receive it. Agents load it only when invoked, keeping the
[delivery format](#delivery-format--2026-09-04) goal of no persistent agent
context; the guide itself is still not a skill.

### Shared memory audit — 2026-10-25

Screenr and podhaven each ran a project-owned copy of the weekly Claude memory
audit, so every fix had to be ported by hand
([issue #6](https://github.com/jubishop/project-starter/issues/6)). The user
settled three choices:

- **Active-note index:** keep the hand-maintained active index in
  `memory/README.md`. When the audit archives a note, the runner deletes that
  note's list entry itself; the model may not edit the README. Adopters need
  no generated list and no override of the managed `bin/_checks.py`. Rejected:
  podhaven's generated list, whose verification overrode `bin/_checks.py`.
- **Shared implementation:** the audit becomes one opt-in Project Starter
  feature that adopters share. Rejected: separate copies in each repository.
- **Setup asks:** the user's `init-project` asks during setup whether to
  enable the audit, with No as the default.
- **Same default time; runs take turns through a machine-wide lock:** every
  enabled project defaults to Saturday 06:00 rather than a staggered time.
  Each run waits, up to `lockWaitMinutes` (180 by default), for a per-user
  lock that every project's runner computes the same way, and the wait does
  not count against the 90-minute model limit. A run that waits too long
  fails and reports like any other failure. The existing projects keep their
  times: screenr sets Saturday 08:00, and podhaven keeps 06:00. For the
  fleet, superseded by
  [spread schedules](#memory-audit-in-every-adopter--2026-11-13).
- **Feature-only follow-up:** a release whose manual follow-up applies only to
  adopters that enable a feature, such as the projects moving to the shared
  audit, ships to the others as a
  [sync-only release](releases.md#sync-only-releases), like
  [override-only follow-up](#override-only-follow-up--2026-10-24).

Optional features live in `features/<name>/`, laid out at adopter paths.
`.project-starter.json` lists the features an adopter enables, and sync
manages their files like the bundle's only there, so other adopters receive
nothing. Sync adds each enabled feature's page to the foundation index,
because index coverage would otherwise reject a managed page that only some
adopters have. Per-project differences, such as the LaunchAgent label,
schedule, failure-issue labels, and commit trailers, live in an optional
`memoryAudit` object in the project-owned `.config/knowledge.json`, so the
managed files stay identical everywhere.

[Memory audit retired](#memory-audit-retired--2026-11-15) supersedes the
audit's choices above, and
[optional features retired](#optional-features-retired--2026-11-16) the
optional-feature layout and feature-only follow-up.

### Setup extension point — 2026-10-09

`bin/setup` runs an executable, project-owned `bin/setup-application` after
the foundation setup succeeds, so application dependencies install with the
same single command. The user noted that a project needing a dependency
install is not special; several Node adopters need one.

### Check reuse and worktree setup — 2026-10-25

The engineering policy already said to reuse a passing result until its inputs
change, but nothing recorded a pass, so no later agent could rely on one. A
review of the owner's October 24 and 25 merge workflow logs found the same
commit validated three times: issue fixing, review, merge preparation, and
the local CI fallback each ran `bin/check --full` again. `bin/check --full` now
records a passing application run in the common Git directory, keyed by the
clean tree and an environment fingerprint, and reuses it for 12 hours, a limit
short enough that date-dependent tests still run again daily. Reuse covers only
the application checks; the foundation checks are cheap and always run.

The same review found agents in fresh worktrees rebuilding a missing `.venv`
by hand. The setup extension point already installs dependencies after
cloning, so a new worktree now runs it too, from the post-checkout hook that
already prepares new worktrees. A failure there must not leave Git without a
usable worktree, so the hook reports it and continues.

### Document checks for text — 2026-11-05

Text goes directly to the default branch with no tests, pull request, or
hosted CI run, but only once `bin/check --documents-only` passes. Version
2.6.0 had dropped that check along with the rest, and hosted CI already
skipped Markdown-only changes, so nothing checked them. The document checks
read every tracked Markdown file, so a page with a broken link or a missing
index entry reached the default branch and failed the next unrelated change's
`bin/check`. Screenr hit this twice and then gave up its Markdown skip. The
check finishes in under a second in adopters and starts no application tools.
The user chose this over running hosted CI, and with it the application
checks, for every Markdown change. That would spend Actions minutes in
private repositories, which hit the account's spending limit in October.
Leaving the gap open was also rejected.

### Pre-push document checks — 2026-11-06

A rule that depends on someone remembering it fails the first time they
don't, so a managed `pre-push` hook now runs the document checks for text.
Every adopter already uses the bundled `bin/hooks`, so the hook arrives by
sync with no setup once the two adopters with their own `pre-push` move it.
Its choices:

- **Event.** `pre-push`, not `pre-commit`. It sees every commit that reaches
  the remote, including merges, rebases, and cherry-picks that `pre-commit`
  never sees, and it matches the rule's "before it is pushed". Work-in-progress
  commits stay free.
- **Revision.** The hook checks each pushed revision in a disposable shared
  clone, never the working tree. The document checks read files on disk, so
  checking the working tree would pass an index that links a page left out of
  the commit, and would refuse a clean push because of an uncommitted draft.
  On 2026-11-06 the clone and checkout took 0.04 to 0.27 seconds across the
  22 adopters, and the checks themselves 0.06 to 0.65 seconds.
- **Scope.** Only pushes that change a Markdown file, with renames counted as
  removals, or the root `.project-starter.json`. A new branch counts when one
  of its commits that no remote-tracking branch holds changes one. Other
  kinds of change already run `bin/check`, which includes the document
  checks. Amended 2026-11-26 to add the manifest, which the document checks
  compare with the managed files: a sync with no manual follow-up commits
  with `[skip ci]`, so a sync push that changes no Markdown ran no check, and
  neither did a hand-recorded override in an adopter without hosted CI. Every
  sync changes the manifest's `version`, so every sync push now runs the
  document checks, which take under a second.
- **Failures.** The hook refuses the push when the checks fail or cannot run,
  so a broken hook cannot silently reopen the gap. `--no-verify` stays Git's
  bypass, for a broken hook only.
- **Automated pushes.** Sync commits pass through the hook like any other
  push. The memory audit keeps hooks off in its clone because it already runs
  the same checks on its proposed tree.
- **Other hook managers.** The hook forwards to `bin/knowledge-hook` like the
  four refresh events, so setup, `bin/doctor`, and the existing-hooks
  integration cover it without a second mechanism.
- **Project hooks.** Health and screenr already kept their own
  `bin/hooks/pre-push`, which runs Xcode checks before a push, and two
  adopters needing the same override is when the guide adds an extension
  point. The managed hook runs an executable `bin/pre-push-application` once
  the document checks pass, with Git's arguments, standard input, and
  environment, as `bin/check-application` and `bin/setup-application` extend
  their commands. The document checks go first because they take under a
  second and the Xcode checks take minutes.

### Skill frontmatter checks — 2026-11-19

Every `bin/check` mode holds each `.agents/skills/<name>/SKILL.md` to the
frontmatter rules Agent Skills runtimes read, which the home
`test-skill-portability` applies only to home's own skills
([issue #98](https://github.com/jubishop/project-starter/issues/98)).
Adopters' skills drifted whenever an agent edited one without the home
`create-skill` guidance: on 2026-11-19 news, podhaven, steam-starter, and
this repository's `sync-fleet` each had a field no runtime reads, an
explicit-only skill that Codex still starts on its own, or no invocation
flag. An audit fixes each only after the fact; a check fails the commit that
introduces one. The choices, decided by an unattended decide-issues pass on
2026-11-19 from that evidence:

- **Modes.** The check runs with the document checks, so the pre-push hook's
  `--documents-only` meets an edit to `SKILL.md` alone, which hosted CI
  skips.
- **Skills.** Only tracked `SKILL.md` files directly under a skill folder. A
  folder Git tracks as a symlink, as kidsbank's and trading's links into
  vps-infra are, is skipped: its target is missing in CI, and the repository
  it points into checks it. `.claude/skills` links to `.agents/skills` in
  every adopter, so it needs no check of its own.
- **Spellings.** Only `argument` and the underscored spellings of the
  hyphenated fields runtimes read fail. An allowlist of every field runtimes
  read was rejected: it would fail a field a runtime adds until a release
  listed it.
- **Reading.** A reader for the checked fields' plain, quoted, folded, and
  literal values, since descriptions are usually folded `>-` blocks that the
  document checks' one-line reader rejects; it measures a description as
  YAML folds it, and ignores other fields' values. It uses only the
  standard library, so the document checks gain no dependency.
- **Codex.** `disable-model-invocation` is required, and `true` exactly where
  `agents/openai.yaml` sets `policy.allow_implicit_invocation: false`, since
  Codex ignores the frontmatter field.

### Memory audit pull requests — 2026-11-13

The memory audit pushed its validated note changes straight to `main`. On
2026-11-13 the user decided that every scheduled reviewer files an unassigned
issue with a pull request instead, which the user merges or an agent that
works unassigned issues reviews
([issue #53](https://github.com/jubishop/project-starter/issues/53)). The
audit was the only reviewer that already landed changes, and it was about to
roll out to 20 more repositories.

- **Publishing:** an audit with changes pushes them to its own
  `memory-audit/<run folder>` branch and opens an issue listing each change
  with the model's evidence, then a pull request that closes it. The issue
  stays unassigned, since an assignee marks work in progress, and the audit
  never merges, assigns, or closes its own work.
- **One open pull request:** while a pull request from a `memory-audit/`
  branch is open, a run skips before it gathers evidence, even with
  `--force`, so no model time goes to a proposal it could not publish. The
  next audit after the pull request closes covers whatever changed
  meanwhile. The user may override this routine detail. With none open,
  earlier audits' branches are stale, merged or rejected, so a run that
  publishes deletes them instead of letting them pile up.
- **Rejections stick:** a pull request closed without merging rejects its
  changes, and the prompt tells later audits to propose such a change again
  only on evidence newer than the rejection. Otherwise it would return as a
  new unassigned issue each week, which an agent might merge over the
  rejection. For the same reason, the issue says that a pull request closed
  without merging is a rejection, so an agent that finds the issue still open
  closes it as not planned instead of applying its changes.
- **Unchanged:** the read-only model, the session and document checks before
  publishing, the tool boundary, key isolation, failure issue, and schedule.

[Memory audit retired](#memory-audit-retired--2026-11-15) supersedes this
decision.

### Memory audit in every adopter — 2026-11-13

On 2026-11-13 the user decided to run the memory audit in all 22 adopters,
not only podhaven and screenr, and to bill every audit to one shared API key
on Sonnet at high effort
([issue #52](https://github.com/jubishop/project-starter/issues/52)). A
repository that doesn't change costs nothing, since unchanged inputs and
projects without notes skip the model.

- **Shared key:** the user stored it in `~/.env`, which holds keys that more
  than one project uses, as `ANTHROPIC_MEMORY_AUDIT_API_KEY`. The runner
  reads that line from the checkout's `.env` and then from `~/.env`, so a
  project can still bill its own key or, with an empty value, the
  subscription. The name matches the home `ANTHROPIC_<PROGRAM>_API_KEY`
  names, and the old `MEMORY_AUDIT_ANTHROPIC_API_KEY` gets no fallback, since
  only podhaven and screenr set it and both moved to the shared key. The user
  may override this routine detail.
- **Default branch:** jubishop.github.io's default branch is `master`, so the
  audit reads and proposes changes to the branch `origin`'s `HEAD` names
  instead of requiring `main`.
- **Spread schedules:** with 22 projects on one Mac, each adopter gets its own
  `schedule`, spread across the week at night, so that no run waits past
  `lockWaitMinutes` and the wider review in
  [issue #51](https://github.com/jubishop/project-starter/issues/51) has room
  in the same runs. This replaces the
  [shared start time](#shared-memory-audit--2026-10-25) for the fleet; the
  default stays Saturday 06:00, and the lock still makes overlapping runs
  take turns.

[Memory audit retired](#memory-audit-retired--2026-11-15) supersedes this
decision.

### Memory audit retired — 2026-11-15

On 2026-11-15 the user retired the `memory-audit` feature in favor of home's
nightly audits, `~/bin/nightly-audit`, which audit each adopter's memory
notes, `AGENTS.md`, and first-party skills in that adopter's own repository,
by its rules
([issue #72](https://github.com/jubishop/project-starter/issues/72),
[jubishop/zshrc#343](https://github.com/jubishop/zshrc/issues/343)).
Issues [#65](https://github.com/jubishop/project-starter/issues/65) and
[#51](https://github.com/jubishop/project-starter/issues/51) had planned to
port into the feature what the home runner already did, from full-access
audits in a worktree to the spend-refusal fallback. That would have kept the
same machinery in two places and made every home fix a release synced to 22
adopters: the hand porting
[issue #6](https://github.com/jubishop/project-starter/issues/6) created the
feature to end. Every adopter lives on the Mac where the home runner runs, so
one runner replaces 22 LaunchAgents, schedules set by hand, the machine-wide
turn lock, and per-adopter copies of the runner, and it sees every adopter's
skills by construction.

- **Retired in 4.0.0:** `features/memory-audit/`, with its runner, prompt,
  and page; the module-level `config()` in `bin/_knowledge.py`, which only
  the audit called; and each adopter's `memoryAudit` settings. Each adopter's
  LaunchAgent goes before its sync disables the feature, which removes the
  runner the job starts.
- **The key passes to the nightly audits:** they bill memory-note audits to
  `ANTHROPIC_MEMORY_AUDIT_API_KEY`, read from the adopter's `.env` before
  `~/.env`, so a project's own line still overrides the shared key, and an
  empty one still keeps it on the subscription. Screenr's deploy-skip
  trailers moved into the audits' own adopter settings, and the engineering
  policy's [deployment decisions](../starter/docs/foundation/engineering-policy.md#deployment-decisions)
  now point there.
- **Open audit pull requests stay ordinary work,** as issue #65 decided for
  audit pull requests that don't land; the retirement closes none of the
  seven open on 2026-11-15. The user may override this routine detail.
- **Rejected:** porting the home design as #65 and #51 described, and keeping
  per-adopter runners started from one home job.

`bin/sync`'s optional features remained, with none shipping, until
[optional features retired](#optional-features-retired--2026-11-16).

### Optional features retired — 2026-11-16

On 2026-11-16 the user retired `bin/sync`'s optional-feature mechanism
([issue #90](https://github.com/jubishop/project-starter/issues/90)):
`--enable` and `--disable`, the `features/<name>/` layout and its
`feature.json`, the foundation index's "Enabled features" section, the
manifest's `features` list and its `--status` column, and the tests and docs
that described them. [Memory audit retired](#memory-audit-retired--2026-11-15)
had removed the only feature, and after 4.0.0's sync `bin/sync --status`
showed all 22 adopters with none, so the mechanism was kept only for a
possible later feature. Since
[adopters on one Mac](#adopters-on-one-mac--2026-11-15), machine-level work
moves into home instead of per-adopter copies, which makes another feature
less likely.

- **Git history keeps the mechanism:** restore it from 4.0.0 if a feature is
  ever needed, and add an extension point once a second repository needs one.
- **A leftover feature needs no migration:** a manifest that still lists one
  loses the list at its next sync, which removes the feature's unchanged
  files as no longer part of the starter and refuses changed ones, as for
  any dropped managed file.
- **Rejected:** keeping the mechanism, with its fixture tests, for a possible
  later feature.

### Sync commit trailers — 2026-11-13

A sync-only commit also carries the deploy-skip trailers of an adopter that
decides deployment from every commit since its last deployment, which the
adopter records as `syncCommitTrailers` in `.project-starter.json`
([issue #58](https://github.com/jubishop/project-starter/issues/58)).
`[skip ci]` keeps GitHub Actions from starting the push's workflows, but an
adopter that deploys on push decides at its next push. Screenr skips only when
every commit since its last production deployment carries its
`Screenr-Deploy` trailers, so the push of its 3.11.0 follow-up commit deployed
despite that commit's skip trailers: the 3.10.0 sync commit before it had
none. Five sync-only
commits had gone out that way unnoticed, since a fleet run doesn't reread
each adopter's deployment rules. This was decided from that evidence on
2026-11-13, and the user may overrule it.

- **A project-owned setting:** `bin/sync` keeps it across syncs, refuses to
  sync while it is invalid, as the memory audit validates its
  `commitTrailers`, and prints the trailers after each sync and dry run, so
  the operator copies them rather than finding each adopter's rule. The
  setting holds a static reason, which screenr's deployment decision
  accepts.
- **Rejected:** telling the operator to read every adopter's deployment rules
  on each sync, which had already failed, and reading the memory audit's
  `commitTrailers`, which only adopters with that feature have. `bin/sync`
  still makes no commit, since
  [issue #47](https://github.com/jubishop/project-starter/issues/47) left
  whether follow-up applies to the operator.
- **Adopter-facing trigger:** the engineering policy's deployment decisions,
  which every adopter receives, tell a project that starts deciding
  deployment from every commit since its last deployment to record its
  trailers as `syncCommitTrailers` and, with the memory audit enabled, as
  `memoryAudit.commitTrailers`
  ([issue #62](https://github.com/jubishop/project-starter/issues/62)).
  The guide and the releases page reach only this repository's operator,
  while an adopter's development workflow page sends its agent to that policy
  when the project first deploys. The policy names the audit's setting
  without linking its page, which exists only where the feature is enabled.

Since [memory audit retired](#memory-audit-retired--2026-11-15), only
`bin/sync` validates commit trailers, and the policy's trigger names the
home nightly audits' settings in place of `memoryAudit.commitTrailers`.
[Issue #63](https://github.com/jubishop/project-starter/issues/63), which would have shared one validator between `bin/sync`
and the audit, closed as not planned on 2026-11-16 in favor of that
retirement.

### Search failures follow home guidance — 2026-11-15

On 2026-11-15 the user dropped the pause in the
[search reliability decision](#search-reliability-decision--2026-09-13):
after a failed repair, knowledge-dependent work no longer waits for the user
to approve a fallback
([issue #68](https://github.com/jubishop/project-starter/issues/68)). The
home `~/AGENTS.md` had dropped its own pause on 2026-10-15, but it yields to a
repository's own instructions wherever they differ, and the managed block is
part of each adopter's `AGENTS.md`, so the starter's pause won in every
adopter. An unattended agent that trusted it stopped for approval no one could
give. The decision rests on every adopter living under `~/projects`, where its
agents load `~/AGENTS.md`.

- **Defer to the home rule:** the managed block, the
  [search failure policy](../starter/docs/foundation/knowledge-search.md#search-failures),
  and the message a failed lookup prints point to `~/AGENTS.md` for a failed
  knowledge search rather than restate it. Silent fallback stays forbidden
  there, the 2026-09-13 decision's reason, so only the stop for approval goes.
  The starter keeps only its own repair steps: `bin/doctor`,
  `.cache/qmd/index.log`, and repeating the failed lookup to confirm recovery.
- **No precedence line:** neither the managed block nor the engineering
  policy says that `~/AGENTS.md` takes precedence over them, since guidance is
  no longer duplicated between the two.
- **Rejected:** restating the home rule to match it, and a sentence in the
  block and policy putting `~/AGENTS.md` ahead of them.

### Starter improvements under the home rule — 2026-11-15

An agent that finds a reusable gap in the starter while adopting or syncing a
repository acts on it as `~/AGENTS.md`'s Improvement rule says, with no
ask-first step
([issue #69](https://github.com/jubishop/project-starter/issues/69)). The
guide had told it to describe a proposal and ask before editing this
repository or opening a pull request, as
[adoption feedback](#adoption-feedback--2026-09-05) decided. Newer home rules
contradict that: Improvement, which makes a change or files an issue and asks
only when unsure; Ownership; and Git commits and pushes. Project Starter's own
instructions override the home file in a session here, and the sync-fleet
skill sent every gap it found to that section, so a fleet sync stopped to ask
instead of filing, while agents already filed starter issues without asking.
The user decided this on 2026-11-15.

- **Pointers, not copies:** the guide's
  [improve the starter](../GUIDE.md#improve-the-starter) section points to the
  home rule, and the sync-fleet skill points to that section, following the
  same day's decision against duplicating guidance between home and Project
  Starter ([issue #66](https://github.com/jubishop/project-starter/issues/66)).
- **The starter's own steps stay:** finish the target work first, and turn a
  repeated override into an extension point once a second repository needs
  it. The section stays in the guide, read on request.
- **No proposal checklist:** the section drops its list of what a proposal
  describes, since filing the issue through the create-issue skill covers
  that. The user may override this detail.
- **Rejected:** keeping the 2026-09-05 ask-first step.

### Adopters on one Mac — 2026-11-15

Every adopter lives at `~/projects/<repo>` on the user's Mac, under the home
repository. Its agents run there and load the home `~/AGENTS.md` and skills,
and home's setup installs and updates its tools. Only adopters' GitHub CI runs
elsewhere, and it runs just `bin/check` and what that imports, which stay
self-contained. The user set this premise on 2026-11-15
([issue #66](https://github.com/jubishop/project-starter/issues/66)). Each item
below is a decision that follows from it, naming any earlier record it
supersedes.

- **Platforms**, decided by the user on 2026-11-15
  ([issue #70](https://github.com/jubishop/project-starter/issues/70)): Linux
  support covers only `bin/check`, `_checks.py`, and the Git helpers it
  imports from `_knowledge.py`, which adopters' workflows run on Linux
  runners. Everything else targets the Mac: the knowledge tools, hooks,
  `bin/setup`, `bin/prep-worktree`, the memory audit, `bin/sync`, and
  `bin/smoke-qmd`. Native Windows stays out of scope, and the starter checks
  keep their Linux leg for `bin/check`. This supersedes
  [supported platforms](#supported-platforms--2026-09-04).
- **Real QMD only on the Mac**, decided by the user on 2026-11-15 (issue #70):
  the hosted QMD compatibility workflow is retired, with its validation
  manifest, its 2.2 GB model cache, and `bin/smoke-qmd --cpu-only`, which only
  it used. It ran the strict smoke check with npm's QMD on a Linux CPU runner,
  while the Mac runs Bun's QMD with home's pins and backend override on Metal,
  and keeping it working took at least seven commits since September. This
  repository's `bin/check` now runs `bin/smoke-qmd --strict-diagnostics`
  against the Mac's QMD when it runs outside GitHub Actions and the change
  touches the knowledge tools, and home's `~/bin/auto-update` keeps gating
  each new QMD release on the same check; see
  [Keep QMD current](qmd-maintenance.md). Rejected: keeping only the weekly
  hosted run as an early warning of upstream breakage, and keeping the
  workflow as it was.
- **No duplicated guidance**, decided by the user on 2026-11-15 (issue #66):
  the bundle carries only the starter's own guidance and points to home rules
  and skills rather than restating them. The managed block, the engineering
  policy, the knowledge search page, and the memory index template no longer
  restate `~/AGENTS.md`'s Kinds of change, flaky-test, worktree, or memory
  rules, or the `fix-ci` skill's fallback for unavailable hosted CI, and the
  guide's tailoring step points to the `edit-agents-md` skill. They keep the
  starter's own part: `bin/check --documents-only` for text, the sync
  commit's route, a project's own delivery rule, `bin/check --full` on the
  exact revision as CI's local equivalent, and what the hooks and
  `bin/prep-worktree` do for a new worktree. This supersedes
  [standalone repository](#standalone-repository--2026-09-04), the
  self-contained clones in
  [managed vendoring and sync](#managed-vendoring-and-sync--2026-10-09), the
  ban on references to another project in
  [portable engineering guidance](#portable-engineering-guidance--2026-09-08),
  and the 2.0.0 paragraph of
  [tailor instructions to home guidance](#tailor-instructions-to-home-guidance--2026-09-28),
  which kept the block from being pruned against home guidance. On 2026-11-16
  the user decided that this repository's `AGENTS.md` carries no copy of the
  home rule against duplicating guidance between the two, since that copy
  would itself duplicate it.
- **Required tools**, decided by the user on 2026-11-15
  ([issue #71](https://github.com/jubishop/project-starter/issues/71)): QMD
  is required, and direnv wherever a checkout has an `.envrc`. Home's
  `Brewfile` installs direnv and ShellCheck, and `~/bin/auto-update` installs
  and smoke-tests QMD behind `~/.local/bin/qmd`, so a missing tool means
  home's setup broke. Without QMD, `bin/setup`, every refresh and lookup, and
  `bin/doctor` fail; without direnv, `bin/setup`, `bin/prep-worktree`, and
  `bin/doctor` fail in a checkout with an `.envrc`; and `bin/doctor` fails
  without ShellCheck, which had been a notice. Setup and `bin/doctor` had
  passed without search, so a broken home install surfaced only when an
  agent's lookup failed. This supersedes
  [optional local tools](#optional-local-tools--2026-09-04) and the
  deliberate operation without QMD that the
  [search reliability decision](#search-reliability-decision--2026-09-13)
  kept. Rejected: keeping the tools optional and removing only the paths
  below.
- **Paths no adopter reaches**, removed in the same issue: the
  `knowledge.homeMemoryPath` opt-in, which no adopter set and which would
  embed `~/memory` again in each index, since `~/bin/home-knowledge` already
  indexes it; moving a checkout's own model folder into
  `~/.cache/qmd/models`, which every checkout and worktree of the 22 adopters
  had done, so setup only creates and repairs the link and stops at a folder
  in its place; `bin/sync`'s planning from 1.x manifests without `managed`
  hashes, since all 22 adopters had managed 3.13.1 manifests; and the Python
  3.9 guard, since the tools run under the Mac's default Python. Each was
  checked on 2026-11-15. This supersedes the home-memory opt-in and model
  migration in [implementation defaults](#implementation-defaults).

### No check reuse in CI — 2026-11-16

[Check reuse](#check-reuse-and-worktree-setup--2026-10-25) assumed CI starts
from a fresh checkout, as GitHub's hosted runners do. Adopters are moving
private CI to self-hosted runners, where `actions/checkout` reuses the
runner's repository and its `git clean -ffdx` leaves `.git`, with its pass
records, in place
([issue #49](https://github.com/jubishop/project-starter/issues/49)). A push
run on `main` after a squash merge of an up-to-date pull request, or a rerun
of a passing job, could then reuse an earlier run's pass and run no tests,
and any job, a pull request's code included, could write a record that a
later run trusts. The user decided on 2026-11-16:

- **Never reuse in CI:** when `GITHUB_ACTIONS` is `true`, `bin/check --full`
  runs `bin/check-application` despite a matching pass, since a CI result
  should come from running the checks on its revision. Adopters' workflows
  keep `bin/check --full` unchanged.
- **Never record in CI:** `bin/check` writes no pass record there, so a
  runner's `.git` collects none.
- **Rejected:** `bin/check --full --no-reuse` in the starter workflow, which
  each adopter's own workflow would have to copy, and keeping reuse in CI as
  an accepted saving.

### Variables in check reuse — 2026-11-16

[Check reuse](#check-reuse-and-worktree-setup--2026-10-25) fingerprinted the
platform, tool versions, and installed packages, but no environment
variables. Home-infra's `bin/check-application` runs the NVR's and the
Raspberry Pi's tests only when `NVR_PYTHON` and `PI_PYTHON` name an
interpreter, so on 2026-11-16 a pass recorded without them stood for a run
that set them, and neither set of tests ran
([issue #81](https://github.com/jubishop/project-starter/issues/81)).

- **Listed variables:** a project lists the variables its application checks
  read in `checks.applicationEnvironment` in its own `.config/knowledge.json`,
  beside `checks.exclude`, and the fingerprint includes each one's value,
  with unset distinct from empty. A project that lists none keeps its
  fingerprint, so its earlier passes stay reusable.
- **Exact match:** a pass stands only for the same values, even where a run
  that sets more variables runs a superset of the tests, since which values
  cover which is each project's own rule.
- **Rejected:** hashing the whole environment, which holds secrets and values
  that change on every run; a setting in `.project-starter.json`, which
  records what Project Starter manages and which `bin/sync` rewrites; and a
  separate file for one list.

### Knowledge engine for home — 2026-11-15

Home's `home-knowledge` kept a fork of the knowledge engine, taken from
`57c0f58` on 2026-09-13, that missed later fixes here, such as 2.12.0's
orphaned-vector cleanup. The user decided on 2026-11-15, in
[jubishop/zshrc#342](https://github.com/jubishop/zshrc/issues/342), that it
imports the engine from this repository's checkout instead, as home's
`~/bin/auto-update` already runs `bin/smoke-qmd` from it.

- **Paths as arguments:** `_knowledge.py`'s `Knowledge` class takes the root,
  cache and configuration folders, and index-worker command it runs with,
  defaulting to the checkout that holds it, so adopters' commands and
  behavior stay the same
  ([issue #73](https://github.com/jubishop/project-starter/issues/73)). A
  subclass may read its settings elsewhere and name its own commands,
  settings, and pages in the messages its engine paths print
  ([issue #85](https://github.com/jubishop/project-starter/issues/85)), and
  `diagnose_index()` checks the index alone, without a checkout's hooks and
  tools.
- **An interface home depends on:** home imports whatever the checkout holds,
  not a release, and no check here runs home's tests, so a change to any of
  these needs a matching change in home: the class's constructor and the
  methods and attributes home calls, reads, or overrides; the `status`,
  `message`, and `finished_at` fields home's watcher reads from the cache's
  `state.json`; `_knowledge.py`'s `git`, `git_environment`, `lock_file`, and
  `read_json`; and `_checks.py`'s `validate(root, options=...)`,
  `link_targets`, and `local_target`. Home's document checks replace
  `_checks.tracked_files` with their own list of documents before calling
  `validate`, so `validate` must keep listing files through the module's
  `tracked_files`.
- **Rejected,** in that issue: vendoring the engine into home through
  `bin/sync`, and keeping the fork and porting fixes by hand.

### Sync closing advice — 2026-11-16

After writing an update, `bin/sync` names the
[sync-only](releases.md#sync-only-releases) path, which commits only the
synced files with `[skip ci]` and runs no checks when no manual follow-up
applies, and otherwise gives `bin/check --full`, or only
`bin/check --documents-only` when the follow-up changes only text. It had
told every update to run `bin/check --full`, so an operator who followed it
rather than the docs would check all 22 adopters on a sync-only release
([issue #47](https://github.com/jubishop/project-starter/issues/47)). The
user chose static wording on 2026-11-11, leaving whether follow-up applies to
the operator. Reading each installed release's manual follow-up from the
changelog was rejected: it would tie the tool to the changelog's prose, and
follow-up for only some overrides or features would still need judgment.
After `--init`, the advice keeps the guide's adoption checks.

### Opt-in bundles — 2026-12-16

Adopters of one kind share tooling through opt-in bundles of managed files,
which each enables in `.project-starter.json`, so an improvement made once
reaches each of them through `bin/sync`. The user chose bundles on
2026-12-16 for PodHaven, Screenr, and Groceries, whose release, Sentry,
test-lane, and deployment tooling had drifted apart in separate copies,
rejecting a separate kit repository and continued manual parity
([issue #114](https://github.com/jubishop/project-starter/issues/114)).
[Releases](releases.md#bundles) gives the mechanism
([issue #115](https://github.com/jubishop/project-starter/issues/115)); these
choices shaped it:

- A bundle's files join the manifest's `managed` hashes, so overrides,
  drift, `bin/check`, and the scans of managed modules apply unchanged, and
  an adopter that enables no bundle gets a manifest with no new fields.
- Settings sit in the manifest under the bundle's name, not in a file it
  points to, so one file records a bundle and its configuration. One reader,
  `bundle_settings` in the managed `_checks.py`, serves every bundle's
  scripts with the same message for a missing setting, where a reader in
  each bundle would repeat it. Sync names missing settings but doesn't
  refuse them, since `--init` runs before anyone has filled them in. Since
  2026-12-25, `bundle.json` can say which values of other settings leave one
  unneeded, and sync then leaves it out: naming the Sentry settings of an app
  with no Sentry project at every sync hid the ones it still lacked
  ([issue #248](https://github.com/jubishop/project-starter/issues/248)).
- `bundle.json` marks production files by pattern, and the adopter's
  manifest records them, so removing a bundle, or a release dropping one,
  still counts what it removes. A sync that touches one gives the production
  advice and withholds the sync commit trailers, but it still writes:
  whether a checkout suits the adopter's pull request is that adopter's rule.
- Bundles hold only managed files, with no project-owned pages or
  managed-block text, which no bundle needs yet.
  [Bundle .gitignore lines](#bundle-gitignore-lines--2026-12-16) later let a
  bundle add to the `.gitignore` block.

### Bundle .gitignore lines — 2026-12-16

A bundle may add lines to the managed `.gitignore` block, so its adopters stop
finding the same lines by hand. Groceries and Screenr each added `/.build/`
only after SourceKit-LSP's index build left untracked files at the root, and
they and PodHaven keep their own lines for Swift and Xcode output
([issue #122](https://github.com/jubishop/project-starter/issues/122)).

- `bundle.json` lists the lines, and sync writes each enabled bundle's at the
  end of the one block, in name order under a comment naming it. The block's
  hash then covers them and `--remove-bundle` removes them with no new
  markers or manifest fields, and an adopter that enables no bundle keeps its
  block.
- The lines are patterns only, without comments or marker text, which would
  break the block; sync writes the comments.
- A sync that adds lines names them, since an adopter's own lines may already
  cover them, as the three iOS apps' lines do.
- `ios-app` writes Xcode's output under `.build/xcode/`, which its `.build/`
  line covers, rather than adding an unanchored `build/`, which would also
  hide source folders named `build`. The ship-issues coordinator chose the
  path from this evidence on 2026-12-16, and the bundle's
  [README](../bundles/ios-app/README.md) records it for the commands that
  write there.

### ios-app Sentry intake and triage — 2026-12-16

Beside its `.gitignore` lines, the `ios-app` bundle carries PodHaven's and
Screenr's Sentry intake and triage, which had drifted apart in bash, fish,
and Python
([issue #117](https://github.com/jubishop/project-starter/issues/117)). Its
[README](../bundles/ios-app/files/.agents/scripts/sentry-cli/README.md)
gives the setup; these choices shaped it:

- Everything is Python 3 with only its standard library, as the user chose
  for bundle tooling on 2026-12-16, so the fish pickers and bash helpers
  became Python sharing one module, `bin/_sentry.py`, and one tracking
  matcher serves the intake, the pickers, and the skills.
- The intake reads Sentry over HTTP with `SENTRY_AUTH_TOKEN`, as Screenr's
  did, so CI installs nothing; the pickers and helpers use the installed
  `sentry` CLI, which the home `track-sentry-findings` skill requires and
  which holds the user's authentication.
- The intake runs on GitHub's hosted runner unless the `CI_TIER` repository
  variable names one of the owner's, `nvr` or `local`
  ([issue #242](https://github.com/jubishop/project-starter/issues/242)).
  jubishop/home-infra's CI router sets it in each private repository, where
  GitHub refuses hosted jobs once the account's included minutes run out, as
  they did on 2026-10-19, and new errors and feedback would then go untracked.
  A public repository has neither the variable nor a runner of its own, so
  unset means hosted, unlike in the private repositories' own checks, and the
  workflow needs no visibility check. It installs no Python: the intake's tests
  passed on 2026-12-25 on Ubuntu 24.04's Python 3.12.3, which both of the
  owner's runners have, with `gh`. The `sentry` environment's secret then
  reaches those runners, which their owner trusts with it.
- Settings are named for the whole bundle, so the release commands and the
  MetricKit summarizer share `sentryOrg` and `sentryProjects`, which lists
  the app's project first; AppTelemetry reads none, since the app passes its
  DSN at run time. Labels go per project, since Screenr's iOS and server
  issues take different areas. The intake looks up project IDs at run time
  rather than taking them as settings, and an empty project list leaves it
  nothing to do and needs no other Sentry setting, for an app without Sentry
  yet.
- A service's Sentry issue closes plainly, never in a commit or the next
  release, and `close_sentry_issue.py` refuses those two outside the app's
  project
  ([issue #183](https://github.com/jubishop/project-starter/issues/183)).
  Sentry keeps an issue resolved in a commit resolved through every later
  event until a release lists the commit, which only the app's releases do,
  and one resolved in the next release through events from the newest release
  it knows, which can be the one still running. Refusing in the script also
  covers a closeout already written in a tracking issue. Every mode but
  `--archive` reopens the issue first, since Sentry otherwise keeps an earlier
  resolution, or a link to a commit that named the issue (its `update_groups`
  and `has_pending_commit_resolution`, read 2026-12-22). `--next` leaves an
  issue already resolved in a release alone, since a rerun would move that
  release forward and hide a failure from the ones between.
- An issue in the app's project that a service's fix ends closes plainly too
  ([issue #262](https://github.com/jubishop/project-starter/issues/262)). No app
  build contains that commit, but the app's next release lists every commit since
  the last, so `--commit` would keep the failure hidden on the older builds that
  most people still run. The script can't tell where a commit's fix ships, so its
  help says it.
- A stale-build recurrence closes with `--release`, in the first release that
  contains the earlier fix, and `--next` is only for a closeout with no fix
  ([issue #246](https://github.com/jubishop/project-starter/issues/246)). After
  `--next`, Sentry ignores events from the newest release it knows, which
  usually has the fix, so an incomplete fix would stay hidden until a later
  release. After `--release`, only older releases stay quiet (its
  `GroupResolution.has_resolution` at `d32c7ba`, read 2026-12-25). `--commit`
  with the earlier fix was rejected, since it holds back every later event while
  no release lists the commit.
- A hang whose only frames in the app are its entry point is never archived
  ([issue #263](https://github.com/jubishop/project-starter/issues/263)). Sentry
  groups by the app's frames, so such hangs of one type share an issue whatever
  caused each, and the archive of one from a device inside Apple hid three from a
  tester's phone. The digest says so rather than the script refusing, since
  closing reads no event, and only for `AppHang`: a MetricKit hang with the same
  two frames was grouped by its system frames. The digest says that too, since
  its silence left a worker and a reviewer to fetch Sentry's grouping of the next
  such hang, whose title is the same
  ([issue #278](https://github.com/jubishop/project-starter/issues/278)). It
  reads only the main thread's stack, since Sentry marks the SDK's own frames on
  other threads as the app's.
  Whatever the verdict, `--release` with the App Store's release closes it, so a
  customer's next hang reopens it, for a short triage
  ([issue #265](https://github.com/jubishop/project-starter/issues/265)).
  `--next` would hide that hang. So would `--commit`, or for a stale build the
  first release with the fix, while the App Store's build lacks the fix, as it
  does when closeout follows the merge. Once it has the fix, its release keeps
  older builds' reports closed too, so the rule needs no exception.
- Only `close_sentry_issue.py`'s help says when each closeout mode fits
  ([issue #275](https://github.com/jubishop/project-starter/issues/275)). The
  skills' templates restated it, so five rule changes had to edit three copies,
  and every triage carried them. A tracking issue now gives the call and names
  the help, which the agent that closes it reads once it knows what ended the
  error. The issue also records that a hang's digest called it shared, since only
  the triage sees the digest.
- Each difference took the better side. From PodHaven: leaving out
  `diagnostic-run` probe events, restoring a resolution that only probes
  regressed, the closeout's commit, release, and next-release modes, and
  field-only counts and distributions. From Screenr: reading every Sentry
  page before acting, trusting only the intake bot and the owner as
  trackers, a feedback issue's date and build, a summary that leaves out who
  sent feedback, and the secret in a `sentry` environment that only the
  default branch can use.
- Bundles hold no project-owned pages, so the skills read a project's own
  triage knowledge, such as how a release maps to a commit or how to read its
  log attachments, from `docs/sentry-triage.md` when it exists. Helpers tied
  to one app's logging stack or server, which
  [issue #114](https://github.com/jubishop/project-starter/issues/114) keeps
  out of the bundles, stay in that app.
- Sentry's AI feedback spam detection must be off in every listed project,
  and the intake fails while one has it on
  ([issue #151](https://github.com/jubishop/project-starter/issues/151),
  the user's decision, 2026-12-21). It archives feedback it judges spam on
  arrival, so a misjudged report would go untracked, and with a handful of
  testers each report matters more than the rare spam that triage closes.
  Reporting archived feedback instead was rejected, since archived feedback
  seems to leave Sentry's issue search after about 30 days.
- The fetch helpers digest each event's stack and breadcrumbs, since agents
  spent three to five turns a triage writing Python to find them in events of
  67 KB to 1 MB
  ([issue #206](https://github.com/jubishop/project-starter/issues/206)).
  `bin/_sentry_events.py` caps every value and list, and leaves a MetricKit
  stack to its summarizer, since Sentry marks frames without a binary or name
  there as the app's. A failed request counts by its level too, because
  sentry-cocoa records one that got no response without a status. It drops what
  sentry-cocoa records of every screen's window, which filled the line and cut
  the screen's title off its end
  ([issue #260](https://github.com/jubishop/project-starter/issues/260)).
- The digest counts the frames and breadcrumbs it leaves out and gives the
  `show_event.py` call that prints them all from the saved event
  ([issue #279](https://github.com/jubishop/project-starter/issues/279)). It
  counted only the app's frames, so where those were all shown, nothing said
  that the frames between them were missing, and agents went on writing Python
  to find them. The caps stay, so only a triage that needs the rest pays for it.
- A breadcrumb's time keeps its zone
  ([issue #280](https://github.com/jubishop/project-starter/issues/280)).
  PodHaven's log reader takes a time without one as Pacific, so one copied from
  the digest found nothing, which read as an empty log.
- The digest gives the tags the app set, and the event's user and trace IDs,
  since they tie the event to other evidence: PodHaven's `log-session-id` names
  the launch whose logs to read, and Screenr's searches take the IDs
  ([issue #243](https://github.com/jubishop/project-starter/issues/243)). It
  leaves out a short list of tags that Sentry derives, since one missing from
  the list only prints as an extra tag. The feedback summary gives the same three
  ([issue #259](https://github.com/jubishop/project-starter/issues/259)), so the
  list also has the tags that Sentry adds to feedback, one of which,
  `user.email`, holds the contact address the summary leaves out (its
  `create_feedback.py` at `23459eb`, read 2026-12-26). The IDs stay in the local
  output, as the skills keep them out of GitHub.
- The digest says when what it shows is weaker evidence than it looks. Apps can
  keep requests out of their breadcrumbs, so it then gives no count of failed
  ones ([issue #220](https://github.com/jubishop/project-starter/issues/220)).
  MetricKit reports a failure after the fact, sometimes from the next launch,
  whose state and breadcrumbs the event then carries: two real watchdog
  crashes, which PodHaven reports itself, held only those of a launch half an
  hour later. The digest calls those a later launch's only for a crash, with the
  mechanism `MXCrashDiagnostic`, which is never from the launch that reports it
  ([issue #222](https://github.com/jubishop/project-starter/issues/222),
  [issue #228](https://github.com/jubishop/project-starter/issues/228)). For any
  other failure, it compares the event's time with `app_start_time`, which
  sentry-cocoa sets as Sentry starts, not as the app launches, and again when
  AppTelemetry's `setReportChoice(_:)` restarts it. When Sentry started before
  the event, the launch that sent it is the one that failed. When it started
  after, nothing tells, since an app can fail before it starts Sentry, as in a
  slow launch, so the digest says only that the state is from after the event,
  perhaps a later launch
  ([issue #240](https://github.com/jubishop/project-starter/issues/240)). An
  event without that time gets no label on its state: since 9.35.0, sentry-cocoa
  gives one from an earlier run only the Low Power Mode that MetricKit recorded
  with the failure. Nor does an `mx_*` event from sentry-cocoa 9.31.0 or later
  get a later launch's, since it has that time and breadcrumbs only when the
  launch that sent it is the one that failed. When Sentry started after such an
  event, the digest says so, and shows the first breadcrumbs as well as the
  last: the failure came before them all or, if the report covers a longer
  period, perhaps among them. The digest gives no foreground state for an
  `AppHang` event, since sentry-cocoa 9 marks each as active in the foreground
  without looking, and two real hangs of an app launched in the background read
  as if it had been open. Nor does it call one without an `app.lifecycle`
  breadcrumb a background launch, since a hang before the app becomes active, or
  after the app restarts Sentry, has none either. It dates the free memory of a
  crash or a fatal hang to Sentry's start: sentry-cocoa measures it again only
  for events the running process captures, always with the thermal state, whose
  absence tells.
- The digest says when an event's device runs a development kernel, which only
  Apple's own devices do, since triage has to say who a failure affects, and four
  of PodHaven's had read that from the event's JSON
  ([issue #261](https://github.com/jubishop/project-starter/issues/261)).
- MetricKit's report is dated from the start of the period that it covers. The
  helpers call that usually the time of the failure, since all three real
  reports checked on 2026-12-24 were: two crashes' periods start and end in the
  same second, and a hang's date is a second before the tap that it followed.
  They also say that it can be up to a day earlier, since Apple's
  `MXDiagnosticPayload.h` has a payload cover a 24-hour period. None of the
  three has iOS 27's own form, `DiagnosticReport`, which sentry-cocoa dates from
  the start of its time range
  ([issue #238](https://github.com/jubishop/project-starter/issues/238)).
- A stack the app captured itself starts after the Sentry SDK's frames, which
  carry the app's binary, so the digest tells them by function name
  ([issue #229](https://github.com/jubishop/project-starter/issues/229)). A
  crash's or a hang's keeps them, since one inside the SDK is at its frames.
- A fetch of an item that outlived its events succeeds with what remains, so
  triage goes on
  ([issue #207](https://github.com/jubishop/project-starter/issues/207)). It
  calls events expired only once the item's last known event is over 30 days
  old, Sentry's shortest retention, and fails for a newer item that lists none,
  since something else is then wrong.
- A user ID never counts as a sign-in, since an app without accounts can send
  its device's identifier as one, as PodHaven does
  ([issue #209](https://github.com/jubishop/project-starter/issues/209)).
- The skills give each helper call whole and tell agents not to read a helper's
  help first, since agents read it even when given the call, and every later
  turn carries it. A test runs each call the skills give, so the two can't
  drift ([issue #230](https://github.com/jubishop/project-starter/issues/230),
  [issue #233](https://github.com/jubishop/project-starter/issues/233)).
- `resolve_sentry_reference.py` does the lookup that opens a triage, which had
  needed three fixes as commands in the skills' prose, where no test could
  reach it
  ([issue #231](https://github.com/jubishop/project-starter/issues/231)). An item
  that Sentry lacks is an answer, not a failure, since its tracking issue still
  holds its history.
- The skills search earlier issues with the home `create-issue` skill's
  `search-issues`, not `gh issue list --search`, which prints nothing and exits
  0 for a term GitHub misreads outside double quotes, such as `play()` or
  `don't`, so a known failure could pass for a new one
  ([issue #247](https://github.com/jubishop/project-starter/issues/247)).
- A user count of 0 for an issue with events means that none carries a user, as
  in an app that sets none, so the summary calls it unknown, and
  `bin/snissue` leaves it out
  ([issue #227](https://github.com/jubishop/project-starter/issues/227)).
- `search_related_errors.py --bundle` prints the call that finds MetricKit's
  reports instead of running a second search, since Sentry held no feedback for
  any app in the 90 days before 2026-12-24, and no triage was known to have
  missed one
  ([issue #221](https://github.com/jubishop/project-starter/issues/221)). The call
  starts two days before the feedback, since a report can be dated up to a day
  before its failure. It covers events with the person's own ID too, since
  PodHaven sets one on MetricKit's reports, and every environment, since
  sentry-cocoa gives an earlier run's report the one the app starts with: a real
  PodHaven crash has `deployed`, its name until the app learns where it was
  installed from.
- The attachment helper keeps the `sentry` CLI's reprint of a JSON attachment.
  It changes only the spacing and integers beyond 2^53, which nothing here
  needs exact, so a second way to download wasn't worth its code
  ([issue #232](https://github.com/jubishop/project-starter/issues/232)).
- A later attachment download may add to the directory an earlier one completed,
  since triage downloads an event's raw diagnostic and later its logs, with one
  call whose directory is named for the event. It replaces no file, and refuses
  a directory that a failed or running download left marked `.incomplete`.
  Having the skill ask for a fresh directory each time was rejected, since the
  skill gives its calls whole
  ([issue #244](https://github.com/jubishop/project-starter/issues/244)).
- The MetricKit summary shows a hang's call tree, not only its heaviest path
  ([issue #277](https://github.com/jubishop/project-starter/issues/277)). In two
  of two hang triages the cause lay in how the samples divided, and the workers
  and reviewers each wrote their own Python for it. A branch needs 10% of the
  samples to show, which gives the three branches that one of those diagnoses
  rests on, in 53 rows where the path took 87. The frames it skips between two of
  the same binary and samples leave each branch's entry into a library, whose
  name says what it does. A crash keeps the whole path, since each thread has one
  sample.

### vps-service bundle — 2026-12-16

The `vps-service` bundle deploys an app to the shared VPS the way Screenr
does, generalized to a static binary or the host's Node LTS, so Groceries
and later apps share one deployment instead of copying Screenr's
([issue #120](https://github.com/jubishop/project-starter/issues/120)).

- The list of hosted apps whose paths each app's units hide lives on the
  host, installed by jubishop/vps-infra from its inventory, not in each
  adopter, so adding an app protects every other app without a release of
  each one (decided from evidence, 2026-12-16). A systemd generator in each
  app's kit applies it at every reload, and the units refuse to start without
  its drop-in, so a missing list stops an app instead of running it
  unisolated.
- The kit renders units and journal settings from the bundle's settings on
  the host, so the kit's digest depends only on Git content and a settings
  change installs like any other kit change.
- Only the deploy kit, `ops/vps-service/`, is production code: it runs as
  root on the host. The CI tools and workflow that hand it a release are
  development code, as Screenr's are.
- The bundle's [README](../bundles/vps-service/README.md) records the rest
  for its maintainers.

### ios-app Swift checks and second-Mac lane — 2026-12-16

The `ios-app` bundle also carries the Swift format and build checks and the
second-Mac test lane that PodHaven's `bin/test-all` and Screenr's
`bin/check-ios` each built in their own way
([issue #118](https://github.com/jubishop/project-starter/issues/118)). Its
[README](../bundles/ios-app/README.md#swift-checks-and-the-second-mac-lane)
gives the commands, and its
[adopter page](../bundles/ios-app/files/docs/ios-app/README.md) the settings
and an adopter's wiring; these choices shaped them:

- Settings are named for the whole bundle, so the release commands share
  `project` and `scheme`. `testPlan` is required, so Screenr adds a test plan,
  and `destinations` takes only the ones the apps test on, `iPhone` and `iPad`.
  Beyond the issue's list, `checkedPaths` names the files a pass covers, which
  Screenr had hard-coded, and `testLane` names the lane, which each app's lane
  script had hard-coded.
- A pass is keyed by the files `checkedPaths` names at the commit,
  `.swift-format`, and the settings the check reads, for the selected Xcode.
  The key leaves out the bundle's own scripts, so a sync that changes only them
  passes the push gate. The pass itself records the check scripts' content, as
  Screenr's records did, so a stricter script runs each adopter's check again;
  it first left them out too, with the bundle's tests standing in for
  rechecking each app
  ([issue #143](https://github.com/jubishop/project-starter/issues/143)).
- The key, the push gate, and release notes add AppTelemetry's production
  files to `checkedPaths` themselves, since a sync that changes them is the
  adopter's production change, which its `bin/check --full` must check, and
  an app kept under `ios/` has no reason to name `Packages/`
  ([issue #138](https://github.com/jubishop/project-starter/issues/138)).
- Every phase of a check fails on any warning or skipped test, with no list
  of approved warnings, so PodHaven's approved Sentry deprecations end with
  its migration. Package tests must run at least one test.
- Validation slots are Mac-wide, shared by every `ios-app` adopter in
  `~/.cache/ios-app/`, since adopters share the Mac's cores. They keep
  PodHaven's fair ticket queue and default of two; the checkout lock and step
  supervisor are Screenr's.
- My Mac, which runs an iOS app on the Mac itself, was a third destination until
  2026-12-30. Its tests took a Mac-wide lock, and a pass held only for one macOS
  version. Only PodHaven used it, and the owner moved PodHaven's tests to a
  Simulator, as in the other apps, so the bundle dropped it
  ([issue #320](https://github.com/jubishop/project-starter/issues/320)).
- The lane keeps both apps' design: home-infra's lane lock helper on the
  second Mac, a probe for its desktop session and Xcode, a pushed mirror, a
  heartbeat, streamed output, and evidence copied back. A check waits for
  whichever of the lane and a slot here frees first, as both did. The mirror
  moves to `~/Library/Caches/ios-app-lanes/`.
- Each app first had one lane there, which home-infra's helper had to list.
  Since 2026-12-21 the second Mac has a fixed number of lanes that any app
  uses as needed, by the owner's decision, and an app's checks can hold
  several at once
  ([issue #156](https://github.com/jubishop/project-starter/issues/156)). A
  checkout for each lane keeps them apart, while one mirror keeps pushes
  small. Pushes share the mirror's lock, so one stuck on a lost connection
  delays only the deletion of old commits, never another check. For the same
  reason, two pushes of one new commit, which git can't store at once, don't
  take turns: the one it refuses tries again
  ([issue #359](https://github.com/jubishop/project-starter/issues/359)). The
  helper sets the number of lanes and each check's Simulator limit, so neither
  is written here, and a check in a lane takes no validation slot, which would
  be a second limit.
- Each app's phases that only it needs, such as PodHaven's timing phases,
  macro pin check, Sentry probe builds, argument coverage, and signing
  renewal, and Screenr's Simulator relay and shared package cache, stay in that
  app. Screenr's settled Simulator templates and its reruns of failures from
  outside the tests moved here on 2026-12-22, since each check's start loads
  the Mac that every app's checks share, and what stops a test there can stop
  any app's
  ([issue #177](https://github.com/jubishop/project-starter/issues/177),
  [issue #178](https://github.com/jubishop/project-starter/issues/178)). Its
  migration,
  [jubishop/podhaven#1264](https://github.com/jubishop/podhaven/issues/1264)
  or [jubishop/screenr#897](https://github.com/jubishop/screenr/issues/897),
  keeps them through its own `bin/check-application` or moves one here as a
  setting where it would help every app.

### ios-app landing checks — 2026-12-29

Landings run only the UI tests a change could affect, and releases run them
all ([issue #317](https://github.com/jubishop/project-starter/issues/317)). In
the week to 2026-12-29, UI tests were most of each check in Screenr, Honeydo,
Groceries, and Pantry Dates, and any app change ran all of them, so checks
queued for the Mac's build slots. The user chose this on 2026-12-29 over
running no UI tests before a landing, and over running all of them once. The
cost is that a UI bug outside a change's own screens can reach `main`, to be
found by the next full check.

- **The full check stays the default,** so a release gate or a script written
  before this can't take a landing check for a full one. A
  landing check's pass has its own record, which names the UI tests it ran.
- **Each adopter keeps a map** rather than having coverage choose, since Xcode
  reports a run's coverage as a whole, not each test's, and almost every UI
  test launches the same app code. The check compares the map with the test
  classes, so it can miss a file but not a test.
- **What the map doesn't know selects the smoke tests,** not every test, or a
  shared helper would bring back the full wait. A full check still follows
  before a release.
- **The selection counts from where the branch left the default branch,** as the
  push gate's does, so a later push of the branch still needs the UI tests of
  its earlier commits.
- **A TestFlight release runs every test,** rather than a nightly job, since the
  user retired the Mac mini's nightly runs the same day. So a release can be the
  first to see a failure, and `bin/testflight` files each one as an issue
  ([issue #318](https://github.com/jubishop/project-starter/issues/318)). It
  tracks a failure by its message without the paths, commits, and numbers, so a
  repeated one adds a comment, and it files under the login that runs it, since
  only that login's issues are searched for the marker: anyone can write one into
  a public repository. The user asked for any error, and what files nothing is
  only what an agent couldn't fix in the repository, such as uncommitted changes.

### vps-service backups — 2026-12-16

The `vps-service` bundle carries backups, restore checks, and failure alerts,
for SQLite with data files, as Groceries chose (owner, 2026-12-16), and for
PostgreSQL, as Screenr runs it, so neither keeps its own copy
([issue #121](https://github.com/jubishop/project-starter/issues/121)).

- Each job runs in a unit the kit generates beside the app's, with the same
  sandbox and isolation drop-in, so the hosted-apps list protects backups as
  it protects the app, and rollback and retirement treat the jobs alike.
- A SQLite backup runs as the app's user, which owns its data, and a
  PostgreSQL backup as the server's user, as Screenr's does. Each app's
  backup credential reaches only its own bucket.
- Alerts come with backups and read the same root-only `backup.env`, as
  Screenr's do, so one provisioning step and jubishop/vps-infra's alert
  settings sync serve both.
- The bundle's [README](../bundles/vps-service/README.md#backups) records the
  rest for its maintainers.

### vps-service optional settings and host files — 2026-12-21

The `vps-service` bundle covers what Screenr's own deploy kit did beyond it,
so Screenr moves onto the bundle instead of keeping a second copy
([jubishop/screenr#898](https://github.com/jubishop/screenr/issues/898), the
user's decision to extend the bundle first, 2026-12-21).

- What another app could use is an optional setting that changes nothing when
  absent. What only Screenr has, its PostgreSQL server, updater, and checks,
  stays in its repository, in `ops/host/`, which the kit installs from Git
  like its own files.
- The bundle's
  [README](../bundles/vps-service/README.md#optional-settings-and-host-files)
  records the rest for its maintainers.

### clip-art bundle — 2026-12-22

The `clip-art` bundle holds the clip art set that Groceries drew and the Swift
package that matches items to it, so Groceries and Pantry Dates draw from one
set (the user's decision, 2026-12-22;
[issue #192](https://github.com/jubishop/project-starter/issues/192)).

- It is a bundle although each of its 399 drawings is a managed file: enabling
  it changed neither a sync's nor `bin/check`'s time, and added 66 KB to the
  adopter's manifest. A package in its own repository would need its own
  checks, releases, and updater.
- Only what an app builds from syncs, all of it but the adopter page as
  production code. The style guide and the tools for adding a drawing stay
  here, since an adopter can't change a managed drawing.
- The catalog marks what expires, so an app can offer only those drawings.
- The drawings come in sets, and each app picks those that are right for it (the
  user's decision, 2026-12-29;
  [issue #326](https://github.com/jubishop/project-starter/issues/326)). A
  bundle setting can therefore offer
  [choices](releases.md#choices-in-bundle-settings), whose files sync copies and
  whose catalogs it joins into one, so an app's code never deals with sets.
- The bundle's [README](../bundles/clip-art/README.md) records the rest for its
  maintainers.

### app-sync bundle — 2026-12-26

The `app-sync` bundle holds the sync code that Groceries wrote and Honeydo needs
too, so both build on one copy
([issue #249](https://github.com/jubishop/project-starter/issues/249)).

- It syncs Swift packages split so that a server never builds what only an app
  needs, nor an app what only a server does. All but the harness, which only
  tests use, are production code.
- Its server runs on Linux, so a workflow of its own tests that part there, only
  when the bundle changes, rather than `bin/check`, whose every run would wait
  for the build.
- It also syncs the commands that build that server as a static Linux binary and
  smoke test it, so that no app copies them from Groceries
  ([issue #252](https://github.com/jubishop/project-starter/issues/252)). An
  app's settings give its names and one sample record. Another command
  checks the server on a Mac before a push. It alone needs a second bundle,
  `ios-app`, whose modules it runs on
  ([issue #344](https://github.com/jubishop/project-starter/issues/344)).
- The bundle's [README](../bundles/app-sync/README.md) records the rest for its
  maintainers.

### ios-app release commands — 2026-12-16

The `ios-app` bundle also carries the release commands PodHaven built on
fastlane and Screenr on its own TypeScript client, `bin/testflight` with its
`bin/shipit` alias, `bin/appstore`, and `bin/version`, on one Python App
Store Connect client
([issue #116](https://github.com/jubishop/project-starter/issues/116)). Its
[README](../bundles/ios-app/README.md#testflight-and-app-store-releases)
gives the commands, and its
[adopter page](../bundles/ios-app/files/docs/ios-app/README.md#releases)
their settings; these choices shaped them:

- They keep what the apps shared, per Screenr's release decision of
  2026-11-09: two-dot TestFlight and zero- or one-dot App Store versions,
  version commits pushed straight to `main` once the gate passes, notes
  drafted with `llm` that the person can use, edit, or decline, one lock,
  tags holding the notes, GitHub releases, Sentry DWARF checks and commit
  lists, and automatic release after approval without a phased release.
- Each difference that decision lists took the better side. From Screenr:
  the API key from the environment only, without PodHaven's `--force`,
  `--reuse`, and API-key flags; notes without emoji; a version commit
  recognized from the commit itself rather than a marker file, with the
  adopter's trailers; a recheck of `HEAD` and the clean tree after the
  archive; and `--distribute-only` pushing a missing tag and GitHub release.
  From PodHaven: `bin/version`, the upload and App Store receipts, the
  report of app commits testers lack, listed rather than summarized by
  `llm`, the App Store version's replacement of an older pending one, and
  debug files uploaded by the command with `sentry debug-files upload`. Screenr's build
  phase that uploads them with `sentry-cli` can stay, since Sentry keeps one
  file per debug ID, or go in its migration.
- Notes read the app commits, those that change `checkedPaths` or
  AppTelemetry's production files, so Screenr's notes no longer read its
  server API commits: a server change reaches testers when it deploys, not
  with a build.
- Settings beyond the issue's list: `appBinary`, which the archive check uses
  and the [MetricKit summarizer](#ios-app-metrickit-summarizer--2026-12-16)
  reuses; `tagPrefix`, since PodHaven
  tags `v` and Screenr `ios-v` and their build numbers keep counting; and
  `versionTrailers`, for Screenr's `Screenr-Deploy` trailers. Whether the
  TestFlight group is external or internal comes from App Store Connect
  rather than a setting, and the group must exist, since only a person
  should choose who tests.
- Build-time secrets reach the archive as an xcconfig under `.build/` that
  lives only for the archive, from a file that must sit outside the
  repository or be ignored and untracked. Values with `$`, whitespace, or a
  final backslash are refused rather than escaped, since Xcode trims outer
  spaces, splits compiler flags at inner ones, and joins the next line after
  the backslash, and the log would then show parts of a value that no longer
  match it. `$()` splits slashes and follows a final `;`, since Xcode would
  read `//` as a comment and drop the `;`.
- A release's logs replace each secret's value with its name. Dropping only
  the block of settings `xcodebuild` starts its output with was rejected: an
  archive with Xcode 27.3 on 2026-12-21 also logged the values in compiler
  commands, escaped for a shell, and in what a build script printed. The
  derived data held them too, so it goes when the archive ends rather than
  after the upload, which a failed release never reached. A stopped release
  interrupts `xcodebuild` rather than killing it, since the compilers of a
  killed one went on writing derived data after its deletion. A closed
  terminal's SIGHUP counts as a stop, and only the first stop counts, since a
  shell can send two at once and the second would cut the removal short
  ([issue #154](https://github.com/jubishop/project-starter/issues/154)).
- The app's first App Store version gets no What's New text, which Apple
  refuses for it, as fastlane's `deliver` skips it.
- Export options are generated, with the team the archive names, so no app
  keeps an `ExportOptions.plist`. Retries of App Store Connect reads ride
  out a moment's 429 or 5xx in long waits; changes are never repeated.
- `bin/appstore` releases an App Store version that `main` already has and no
  release tag has, with or without `--release`, so an app whose release must
  not commit can set the version in a pull request, and a caller that never
  passes `--release` doesn't skip it for the next minor version
  ([issue #197](https://github.com/jubishop/project-starter/issues/197)).
- `bin/appstore` refuses a TestFlight-only app, which the `appStore` setting
  names. Without it, the command would have submitted such an app's first
  App Store version for review, as the owner found on 2026-12-26 by running it
  in Groceries and Honeydo. The setting is required, so a new app chooses
  rather than getting App Store releases by default. What App Store Connect
  shows can't decide it, since an app about to make its first App Store release
  looks the same.
- A failed `bin/appstore` files an issue as `bin/testflight` does, since the user
  asked on 2026-12-29 whether App Store releases should too, and nothing tracked
  one once its terminal closed
  ([issue #338](https://github.com/jubishop/project-starter/issues/338)). The two
  commands share one issue for the same failure, such as a test that fails the
  release gate, so that it gets one fix, and each comment names its command. What
  Apple holds up, such as a rejected build, files nothing from `bin/appstore`,
  since only a person can answer it, while `bin/testflight` still files it, as the
  user asked for any error there. An App Store issue is done without another
  release, unlike a TestFlight one, since the user picks each App Store release.
- The commands refuse to release an app until production has the released
  commit's server changes, by the owner's decision of 2026-12-26: a build ahead
  of its server can lose what it sends, as when an older Groceries server rejects
  events and the phone drops them
  ([issue #269](https://github.com/jubishop/project-starter/issues/269)). An
  older upload passes once production runs its commit or a later one, whatever
  `main` has since. A repository's own `bin/undeployed-change` compares only
  `main`, as Health's already did, so there an older upload waits for `main`'s
  changes too. The commands stop rather than wait for a deployment on its way.
- The commands release only from `main`, the default branch every app
  uses, and the release gate runs once per commit in a run.
- A build's Sentry release lists the commits since the newest earlier tag
  whose release lists commits, judged by Sentry's `commitCount` rather than
  the release's existence, since Sentry creates a release on its first
  event. Sentry keeps an issue resolved in a commit from regressing until a
  release lists that commit, so a build whose listing failed, then
  distributed with `bin/testflight --distribute-only` or left for a fresh
  build, would otherwise leave its commits on no release.
  `--distribute-only` stays free of Sentry, so it still works when Sentry is
  what failed, and the skipped commits count from the next release rather
  than their own. The ship-issues coordinator decided this from that
  evidence on 2026-12-20
  ([issue #148](https://github.com/jubishop/project-starter/issues/148)).

### ios-app MetricKit summarizer — 2026-12-16

The `ios-app` bundle's Sentry helpers also carry Screenr's
`summarize_metrickit_diagnostic.py`, which the
[intake and triage](#ios-app-sentry-intake-and-triage--2026-12-16) left out
because it named Screenr's binary and Sentry project
([issue #124](https://github.com/jubishop/project-starter/issues/124)).
AppTelemetry has sentry-cocoa attach iOS's raw diagnostic to every MetricKit
event, except a crash's in an app that sets `crashText: .drop`, and Sentry keeps
only 250 frames of a hang's call tree, so the attachment holds evidence the
event lacks. These choices shaped it:

- It reads the app's binary from `appBinary`, which the release commands'
  archive check already uses, and the app's Sentry project from the first of
  `sentryProjects`, where those commands upload its debug files, so it adds
  no setting. Without a project, it shows offsets.
- It reads Sentry through `bin/_sentry.py`, as the other helpers do, in place
  of Screenr's `lib.sh` and `api_payload.py`, so a failed lookup names its
  request as theirs do, and an untrusted name loses its control characters as
  in their output.
- It keeps Screenr's privacy rules: it prints counts, binary names, offsets,
  and function names, never the diagnostic's device metadata or the UUID of a
  binary it can't name, such as the kernel's, which identifies the device's
  OS build.
- MetricKit roots a crash's and a memory exception's call stacks at the frame
  that was running, with each caller nested in the frame it called, and its
  other diagnostics' at the outermost caller
  ([issue #132](https://github.com/jubishop/project-starter/issues/132)).
  PodHaven's real crash diagnostics, a real crash in sentry-cocoa's fixtures,
  and Apple's `jsonRepresentation()` example show the crash form. bitdrift's
  SDK reads iOS 27 crashes and memory exceptions the same way, and PostHog's
  and KSCrash's read iOS 27 memory exceptions so, which no live iOS 27 report
  here has confirmed yet. The
  summarizer turns those kinds around, merging stacks where their outermost
  frames match, so every summary reads outermost first and a crashed thread's
  own sample falls on the frame that crashed. It goes by kind, since a hang's
  stacks are per thread too, and reads an unknown kind as rooted outermost.
- It names the thread to read first, since the rule is fixed and a triage
  otherwise carried it for every error
  ([issue #224](https://github.com/jubishop/project-starter/issues/224)): a
  hang's main thread, which `dyld` starts, or the one MetricKit attributes a
  crash or a memory exception to. Other kinds get none, since nothing here
  shows one.
- Given the event, it names system frames from Sentry's stacks, since they are
  the diagnosis when the app did none of the work
  ([issue #235](https://github.com/jubishop/project-starter/issues/235)). It joins
  them by address and names nothing unless each binary that both hold was
  loaded at the same place, which differs between launches for the app's own.
  In one real hang and two real crashes, that named 282 of 2,741 system frames,
  83 of 84, and 95 of 95, and one crash's event named none of the other's.
  iOS 27's form carries the same addresses, by its MetricKit interface and by
  sentry-cocoa 9.37.0, which builds both forms' events with the same code,
  though no live iOS 27 report here has confirmed it yet.
- sentry-cocoa's code flattens every kind root first into the event's stack
  trace, which Sentry lists caller first, so its own crash and memory
  exception events, which AppTelemetry's 9.37.0 doesn't send, would name the
  outermost frame as the one that crashed; the summary doesn't depend on that.
- The `analyze-sentry-issue` skill runs it for the hang, CPU exception, and
  disk write exception events that AppTelemetry's sentry-cocoa sends, and for
  crash and memory exception events, such as the crash diagnostics PodHaven
  forwards itself.
  Which of a project's builds attach the raw diagnostic, such as Screenr's
  since its own fix, stays in that project's `docs/sentry-triage.md`.

### Bundle pages in the docs index — 2026-12-16

An adopter's `bin/check` requires `docs/README.md` and `memory/README.md`
to reach every `README.md` page beneath them outside an archive, not only
the pages with frontmatter, so a page a bundle syncs, such as
`vps-service`'s `docs/vps-service/README.md`, can't pass the checks while
the index hides it
([issue #136](https://github.com/jubishop/project-starter/issues/136)).
jubishop/zshrc#845's two adoptions with `vps-service` both passed every
check, though only one linked the page.

- The check enforces the link rather than sync writing or naming it, since
  bundles hold no project-owned pages and `docs/README.md` is the project's
  own, and one check covers each way a page goes unlinked: an index that
  `--init` keeps, a bundle enabled later, a release that adds a page, and a
  hand-written README nothing links. Removing a bundle leaves its link
  dangling, which the local link check already names.
- The rule covers every README, not only a bundle's, since an unlinked one
  hides its page from readers whatever wrote it. On 2026-12-16 it flagged
  one adopter page, sourdough's `docs/sourdough/bakes/README.md`, which only
  a link to its folder reached.
- A link to a folder doesn't count as one to its README, since pages link
  files, as the docs index asks.

### ios-app adopter page — 2026-12-17

The `ios-app` bundle syncs
[`docs/ios-app/README.md`](../bundles/ios-app/files/docs/ios-app/README.md),
which gives an adopter its steps beyond recording settings, such as running
`bin/check-ios` and `bin/pre-push-ios` from its extension points, and the
settings, as `vps-service`'s page does. The steps had lived only in the
bundle's maintainer README, which doesn't sync, so jubishop/zshrc#845's setup
agent found them only by reading this repository
([issue #135](https://github.com/jubishop/project-starter/issues/135)).

- The steps got a page of their own rather than a section of a page the
  bundle already synced. The Sentry helpers' README and AppTelemetry's each
  cover one part of the bundle, outside the docs collection an adopter's
  knowledge search reads, while a page under `docs/` is searched and the
  docs index must link it.
- The page holds only what no other synced file tells an adopter: what the
  bundle syncs, the steps, and the settings. What each command does stays in
  its `--help`, the Sentry setup in the helpers' README, and AppTelemetry's
  use in its own, which the page links. The maintainer README keeps the
  bundle's choices and tests.
- The page's `bin/check-application` runs `bin/check-ios` only where
  `xcodebuild` exists, as `bin/pre-push-ios` gates pushes, so an adopter's
  Linux CI, which runs `bin/check --full`, passes, as Groceries' and Screenr's
  own scripts already did
  ([issue #140](https://github.com/jubishop/project-starter/issues/140)).
  `bin/check-ios` itself still fails without Xcode, and every Mac has
  `xcodebuild`, so a Mac that lost Xcode fails the check rather than passing
  it.

### Checked bundle files — 2026-12-17

A bundle lists under `checked` its files that run nowhere in production but
decide whether an adopter's checks pass, such as `ios-app`'s `.swift-format`,
and a sync that changes one takes the adopter's checks rather than the
[sync-only](releases.md#sync-only-releases) path
([issue #139](https://github.com/jubishop/project-starter/issues/139)).
`bin/pre-push-ios` refuses a push that changes `.swift-format` without a
recorded `bin/check-ios` pass, so `bin/sync`'s sync-only advice would have
stopped the fleet sync of such a release at every `ios-app` adopter's push,
and new rules can fail the adopter's Swift files. The ship-issues coordinator
decided from that evidence on 2026-12-17:

- A separate `checked` list, not a wider `production` one. A formatter's
  rules aren't production code, which runs when an application executes, and
  the home push guard sends a sync that touches production files to a pull
  request, so labeling them production would make each adopter take one, and
  a deploy-on-push app a needless deploy, for a change that needs only its
  checks.
- `bin/sync` gives the advice, so the release process doesn't depend on a
  maintainer noticing; a rule in [releases](releases.md) alone was rejected.
- The sync's commit keeps the sync commit trailers, since nothing it changes
  runs in production; a fix to production code that the checks call for,
  such as reformatted Swift files, takes the adopter's production path.
- The manifest records the list as it records `production`, so a release
  that drops a checked file, or removing its bundle, still counts it.
- The adopter page tells `checkedPaths` to name no other file the bundle
  manages, since a sync-only commit may change one, and a bundle test
  changes every file that is neither production nor checked and passes the
  push gate.
- Only a file whose change makes the checks run again belongs under
  `checked`; otherwise its sync's checks would reuse the earlier pass and
  test nothing new
  ([issue #143](https://github.com/jubishop/project-starter/issues/143)).
  The coordinator decided from evidence on 2026-12-17 that `ios-app` lists
  `bin/check-ios`, `bin/check-swift-results`, and `bin/format-swift`, whose
  rules decide a pass, and that a pass records their content as it records
  the Xcode version: a rule for maintainers to rerun the adopters' checks
  would depend on someone noticing, and narrowing the definition alone would
  leave the earlier pass approving release builds until an unrelated app
  change. `bin/_ios_app.py` joins them, since its warning patterns decide
  which build-log lines fail, and `bin/_ios_simulators.py`, `bin/_ios_tests.py`,
  and `bin/_ios_ui_tests.py`, which decide where and how the tests run and which
  of them a landing runs. The push gate still compares only the app's
  files, `.swift-format`, and the check's settings, so a sync that changes
  only the scripts passes it, and the adopter's `bin/check --full` runs the
  check again. Since 2027-01-01, a change to only `.swift-format` or
  `bin/format-swift` runs
  [just the format step](../bundles/ios-app/README.md#passes-for-a-new-formatter)
  again
  ([issue #354](https://github.com/jubishop/project-starter/issues/354)).

### Rules in bundles — 2026-12-29

The owner asked for one synced copy of the rules that the iOS apps share, so
that none falls behind
([issue #321](https://github.com/jubishop/project-starter/issues/321)). The
issue preferred a managed block to a linked page, which can go unread. The
agent chose, from the six apps' layouts, how
[rules in bundles](releases.md#rules-in-bundles) work:

- The block's place comes from a setting the adopter already has, `project`
  for `ios-app`, rather than a new one, since each app's iOS rules sat beside
  its Xcode project.
- In the root `AGENTS.md`, the rules join the foundation's block, as a bundle's
  `.gitignore` lines join theirs, so each file has at most one block, and
  adopters' checks verify it as they did before.

### Topic lookups — 2027-01-01

`search` finds only pages that hold every word, but agents gave it whole
topics, and an empty result reads as nothing being recorded. From 2026-12-22
to 2027-01-01, in the adopters and here, 107 of 481 searches for four or more
words found nothing, and none of 130 `query` calls did
([issue #358](https://github.com/jubishop/project-starter/issues/358)).

- **Guidance:** `query` for a topic, and `search` only for an exact name,
  which `query` can leave out of its first results.
- **In the engine:** a `search` for several words that finds nothing names the
  `query` to run, on stderr, so results stay as QMD gives them. It names the
  command as it was called, so home's needs no setting of its own.
- **Rejected:** running that `query` itself, since it loads models, which a
  lexical lookup must not wait for
  ([issue #292](https://github.com/jubishop/project-starter/issues/292)).

### Unchanged choices — 2026-10-09

Keep the [search reliability decision](#search-reliability-decision--2026-09-13)
and state it once in the managed docs; no adopter had a failed refresh state
on 2026-10-09. Keep this repository's maintainer `bin/check` rather than
adopting the managed set, because a broken managed file would also break the
tools needed to repair it. Sync receives its own fixture tests.

## License — 2026-09-04

Use the MIT license for the guide and starter files. Preserve its notice in
copied material without imposing a license on the rest of a new project.

Record accepted decisions in this document. Recommendations and unanswered
questions do not constitute accepted decisions.
