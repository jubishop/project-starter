# ios-app bundle

Shared tooling and Swift code for iOS apps built with Xcode and Swift
packages. An adopter enables it with `bin/sync --bundle ios-app`, as
[bundles](../../docs/releases.md#bundles) describes, and follows the synced
[adopter page](files/docs/ios-app/README.md), which gives the steps and
settings; [its test](tests/test_adopter_page.py) checks that the adopter's
`bin/check` requires its docs index to link the page. This page records the
bundle's choices for its maintainers; sync doesn't install it.

## Xcode output

Commands that run `xcodebuild`, such as the bundle's check and release
commands, write its output, such as derived data, archives, and result
bundles, under `.build/xcode/` at the repository root. The bundle's `.build/`
line already ignores that folder, so the bundle needs no line of its own for
Xcode's build folder, and never an unanchored `build/`, which would also hide
source folders named `build`.

## .gitignore lines

`bundle.json` adds these lines to the end of the adopter's managed
`.gitignore` block:

- `.build/`, at any depth: Swift package builds, SourceKit-LSP's index build
  at the root, and the Xcode output above.
- `.swiftpm/`, at any depth: SwiftPM's state, such as the package workspace
  Xcode creates. Git keeps tracking a file already committed there, but a new
  shared package scheme needs `git add -f`.
- `xcuserdata/`: Xcode's per-user state.
- `/Packages/AppTelemetry/Package.resolved`: the file SourceKit-LSP or SwiftPM
  writes when it resolves the [AppTelemetry](#apptelemetry) package on its
  own. The bundle syncs none there, since the package pins `sentry-cocoa`
  exactly and a managed copy could drift from what a newer SwiftPM writes.
  The line names only that path, so the app's own `Package.resolved` files
  stay tracked. This repository's `.gitignore` ignores the same file in
  `files/`, and the test package's, since the same exact pin decides both.

[Its test](tests/test_gitignore.py) syncs the bundle into a fixture adopter
and checks which output and source files Git then lists as untracked.

## Shared rules

[`AGENTS.md`](AGENTS.md) holds the rules for iOS code that every app shares, in
the block that sync puts beside the app's Xcode project, as
[rules in bundles](../../docs/releases.md#rules-in-bundles) describes
([issue #321](https://github.com/jubishop/project-starter/issues/321)). The
owner asked for one copy on 2026-12-29, since PodHaven still banned UI tests
long after the other apps had them. The rules began as the sections that the
four newer apps' `ios/AGENTS.md` files already shared. Choices about them:

- **Beside the project,** not in the root `AGENTS.md`, so that work on an app's
  server doesn't load them. PodHaven's project is at its root, so its rules are
  too.
- **Left to the engineering policy:** red-green tests, fakes at system
  boundaries, and which test level to use.
- **Left to each app:** VoiceOver, which Screenr and PodHaven don't support, how
  it passes dependencies, and which third-party packages it uses.
- **UI tests** are for an app with a real interface. Health Bridge has little and
  works in the background, so the owner decided on 2026-12-29 that it needs none.

## Sentry intake and triage

The bundle syncs the daily Sentry intake workflow, `bin/snissue`,
`bin/snfeedback`, the `analyze-sentry-issue` and `analyze-sentry-feedback`
skills, and their helpers, which its `sentry*` settings configure, with
`appBinary` for the MetricKit diagnostic summarizer. The
[helpers' README](files/.agents/scripts/sentry-cli/README.md) gives an
adopter's setup, and the design records for the
[intake and triage](../../docs/template-design.md#ios-app-sentry-intake-and-triage--2026-12-16)
and the
[summarizer](../../docs/template-design.md#ios-app-metrickit-summarizer--2026-12-16)
give their choices. [Its tests](tests/test_sentry.py) run an adopter's copies
against fake `sentry`, `gh`, and `claude` commands and a fake Sentry API, and
[the summarizer's](tests/test_metrickit.py) add a fake `atos` and synthetic
diagnostics in both formats sentry-cocoa attaches.
[The skills'](tests/test_sentry_skills.py) run each helper call that the two
analysis skills give.

## AppTelemetry

`files/Packages/AppTelemetry` syncs to `Packages/AppTelemetry`, and its
[README](files/Packages/AppTelemetry/README.md), which syncs with it, records
its choices. `bundle.json` marks its `Package.swift` and sources as production
files, and `bin/_ios_app.py` names the same files as the app's, so a check's
pass, the push gate, and release notes cover them whatever `checkedPaths`
holds; [a check test](tests/test_check_ios.py) changes each production file
the adopter's manifest lists. [`tests/test-swift`](tests/test-swift) runs
the package's tests, in `tests/AppTelemetryTests`, for iOS in the Simulator,
and then [`tests/crash_text.py`](tests/crash_text.py), which crashes the
program in `tests/CrashText` on the Mac and checks what a real crash sends, as
[validation](../../docs/validation.md#swift-package-tests) describes.
[`tests/test_privacy_manifest.py`](tests/test_privacy_manifest.py) holds
Apple's list of required-reason APIs and fails when the package's sources use a
category that its privacy manifest doesn't declare.
Dependabot proposes updates to the package's `sentry-cocoa` pin, as
[latest stable toolchains](../../docs/template-design.md#latest-stable-toolchains--2026-10-09)
describes.

## Swift checks and the second-Mac lane

The bundle syncs `.swift-format`, the identical rules PodHaven and Screenr
kept, and five commands into `bin/`, which the adopter page's
[settings](files/docs/ios-app/README.md#swift-checks) configure; each
command's docstring gives its options. The
[design record](../../docs/template-design.md#ios-app-swift-checks-and-second-mac-lane--2026-12-16)
gives the choices, such as what the bundle took from each app.
`bundle.json` lists `.swift-format` and the scripts whose rules decide a
pass, `bin/check-ios`, `bin/check-swift-results`, `bin/format-swift`,
`bin/_ios_app.py`, `bin/_ios_simulators.py`, `bin/_ios_tests.py`, and
`bin/_ios_ui_tests.py`, as
[checked files](../../docs/releases.md#checked-files-in-bundles), so a sync
that changes one runs the adopter's checks rather than taking the sync-only
path. [A check test](tests/test_check_ios.py) changes each checked file and
needs a new pass, for which a change to `bin/format-swift` or `.swift-format`
runs [only the format step](#passes-for-a-new-formatter), and
[a push gate test](tests/test_pre_push.py) changes every bundle file that is
neither production nor checked and keeps both the pass and the gate's approval.

- `bin/format-swift` formats the Swift files Git lists under `lintRoots`, and
  with `--check` reports each difference once and fails. The check covers
  tests, and fails on their force unwraps, forced casts, and `try!` too.
  swift-format skips those three in any file that imports Testing or XCTest,
  and in any `@Test` function whatever its file imports, and no setting stops
  that. So the check also lints copies of those files with those names
  altered, and reports only these rules from them. A
  `// swift-format-ignore: NeverForceUnwrap` line works as in app code.
- `bin/check-swift-results` fails a result bundle on any build error,
  warning, or analyzer warning; a warning line in its build log; a test run
  that didn't pass, passed no test, or skipped one; a runtime warning; or a
  runtime diagnostic, such as the Main Thread Checker's, in the tests'
  output. It fails a test run that exports no output too, as when an Xcode
  release renames those files, since then it scanned nothing. With
  `--outside`, it tells a run that failed only
  [from outside its tests](#reruns-of-failures-from-outside-the-tests) apart.
- `bin/_ios_ui_tests.py` chooses the UI tests of a
  [landing check](files/docs/ios-app/README.md#landing-checks) from the
  adopter's map, and fails when the map and the UI tests disagree, so a new
  class can't go unmapped unnoticed. Its pass is recorded beside a full
  check's, never as one. Because a check on the
  [second Mac](#second-mac) has no default branch to compare with, the Mac that
  sends it there chooses, and passes the classes on.
- `bin/check-ios` runs the format check, each package's tests, a Release
  build for the Simulator, and the test plan, then each
  [further one](#further-test-plans), on each destination: a Simulator of the
  newest iPhone or iPad on the newest iOS runtime, which it
  [clones from a template](#simulator-templates) and deletes. It fails on any
  warning, [every time](#warnings-in-incremental-builds), or skipped test,
  and stops a step past its time limit or silent for 15 minutes, which
  [keeps its result bundle](#result-bundles-of-stopped-steps). Every 10
  minutes in which a step's log grew, it prints that the step is still
  running, since an agent that waits on the check takes 30 minutes without
  output for a stall
  ([issue #274](https://github.com/jubishop/project-starter/issues/274)).
  However it is stopped, short of SIGKILL, it deletes its
  Simulators first: Ctrl-C, a SIGTERM, and a closed terminal all stop it, and
  only the first counts (`bin/_ios_stops.py`). It raises only during the work:
  a cleanup that itself began by holding stops back was skipped by one that
  came just before
  ([issue #341](https://github.com/jubishop/project-starter/issues/341)). So
  hold them back from the making of what needs a cleanup until the cleanup's
  end, and release them for the work. No other thread it starts can
  take one, since on Linux that left the check running
  ([issue #187](https://github.com/jubishop/project-starter/issues/187)). So the
  [second Mac](#second-mac) sends its check a SIGTERM when the connection
  drops, and waits up to 5 minutes before a SIGKILL. One Simulator took 3.5
  seconds to shut down and delete on 2026-12-21, and a check can have four,
  clones included. A stopped release sends its gate a SIGTERM too, and waits
  up to 6 minutes before a SIGKILL. A gate of `bin/check --full` passes the
  stop on and gives `bin/check-application` 5, so it ends that first, which a
  SIGKILL would leave running. After Ctrl-C, which reaches the gate itself,
  the release waits as long before it sends the SIGTERM.
- `bin/test-ios` runs [part of the tests](#focused-runs) and records no pass.
  `bin/_ios_tests.py` runs its tests and the check's by the same rules.
- `bin/pre-push-ios` refuses a push that changes the
  [covered files](#evidence) without a recorded pass for them, at once,
  without running the check.

### The declared whole check

`.agents/test-suites.json` declares `bin/check --full` as each app's
[whole check](files/docs/ios-app/README.md#the-whole-check-before-a-merge),
which the owner's merge preparation runs before it starts an agent
([jubishop/zshrc#1284](https://github.com/jubishop/zshrc/issues/1284)). Each
agent had run that check itself and carried its context through every wait. It
declares no suites, as this repository's own file does, since a pass of those
lets merge preparation decide without an agent that incoming commits don't
affect a branch, by whether its files name theirs, and Swift code doesn't name
the files it uses.

It is shared since six of the seven apps' rules call for that command before a
merge. Screenr overrides it with its iOS check alone, for its iOS files: hosted
CI runs the rest of its full check before a merge. The file isn't
[checked](../../docs/releases.md#checked-files-in-bundles), since it changes no
check's result. [A test](tests/test_adopter_page.py) runs the declared command in
an adopter.

### Result bundles of stopped steps

`xcodebuild` writes its result bundle when a SIGINT stops it, but not at
SIGTERM. So when `bin/check-ios` stops a step itself, at its time limit or after
15 minutes of silence, it sends any `xcodebuild` in the step a SIGINT first
([issue #216](https://github.com/jubishop/project-starter/issues/216)). On
2026-12-23, a small app's test runs on Xcode 27.3, each on two Simulators with a
hung test, left:

| Stop | Log | Result bundle |
| --- | --- | --- |
| SIGTERM | No test's name: `xcodebuild` still held those lines | None that can be read |
| SIGINT | The tests that finished, without why any failed, and at its end the hung one | Also names the hung test, with why others failed and their attachments |

- **It takes up to 35 seconds.** `xcodebuild` waits 30 for the hung test's log,
  and neither a second SIGINT nor killing the test's app shortened that. So
  `bin/_ios_step.py` gives it 60 before the SIGTERM. A SIGTERM after 5
  left no bundle.
- **Any other stop leaves no bundle.** Ctrl-C, a SIGTERM, a closed terminal, or
  the end of a killed check has the SIGTERM sent at once, even while a limit's
  stop waits for the bundle, since someone may be waiting at the keyboard. The
  user chose this on 2026-12-24 over holding the terminal for half a minute and
  over never keeping a bundle.
- **An adopter's own steps choose.** `Step.stop()` keeps the bundle only with
  `keep_bundle=True`.
- **Only `xcodebuild` gets the SIGINT,** since a program that runs it, such as
  one of PodHaven's Sentry smokes, may kill it soon after its own.
- **A stop on a Mac doesn't run `ps`.** On 2026-12-28, a Mac with a load average
  near 600 twice took about a minute to answer `ps -A`, past the 30 seconds that a
  stop gave it. The stop then found no `xcodebuild` to interrupt, and missed what
  the step had started in a group of its own
  ([jubishop/podhaven#1360](https://github.com/jubishop/podhaven/issues/1360),
  [issue #290](https://github.com/jubishop/project-starter/issues/290)). The
  kernel had kept it waiting on one process that was only just starting, a
  Simulator's service. So `bin/_ios_step.py` asks the kernel, through `libproc`,
  about only the step's own processes: the children of each and the members of
  each group. That took half a millisecond, not `ps`'s 90. Reading every process
  that way was rejected, since the same one held it up for 13 seconds. Linux,
  where only the bundle's tests run a stop, keeps `ps`.
- **Its log ends with about 70 KB of backtraces,** more than a pipe holds, so
  whatever reads its output must keep reading during the stop. A failure shows
  the log from before the stop.
- **It warns that the bundle lacks contents,** which
  `build_warning_lines()` in `bin/_ios_app.py` leaves out, or each such stop
  would cost the next check a [full build](#warnings-in-incremental-builds).

### Warnings in incremental builds

A check builds in `.build/xcode/`, on top of the checkout's last check. On
2026-12-21, Xcode 27.3 and its `swift test` printed a Swift compiler's, the
linker's, or an asset catalog's warning only in the build that ran that step,
so a second check of the same files passed and recorded it
([issue #165](https://github.com/jubishop/project-starter/issues/165)).

- **Swift warnings are errors:** a failed file compiles again in every build,
  which costs nothing. `bin/check-ios` passes
  `SWIFT_TREAT_WARNINGS_AS_ERRORS` itself, so an adopter sets nothing. Xcode
  builds remote packages with `SWIFT_SUPPRESS_WARNINGS`, and the Swift driver
  refuses the two together, so the value passed is a build setting that
  expands to `NO` where that one is `YES`. `swift test` leaves
  `-Xswiftc -warnings-as-errors` out of remote packages itself.
- **Any other warning starts the folder over:** as a build prints one, the
  check marks the folder it builds in, `DerivedData` or a package's own, and
  the next build there removes the folder first. So a warning costs a full
  build each time until it is fixed, even when its run was killed.
- **SwiftPM's full manifest cache is no warning:** it keeps one for all the Mac's
  builds, and says so as it empties it at 100 MB, in whichever build fills it
  ([issue #365](https://github.com/jubishop/project-starter/issues/365)).
  `NOT_A_WARNING` in `bin/_ios_app.py` matches that whole line, so any other
  about a manifest still counts.

### Package updates in incremental builds

A package update, such as sentry-cocoa's, replaces headers that the last
build's Clang modules were built against, and they then fail to load ("has
been modified since the module file"). So beside each folder it builds in, the
check records a hash of the files that set the package versions, and the next
build there removes the folder first when the hash differs or is missing
([issue #179](https://github.com/jubishop/project-starter/issues/179)). Those
files are each `packageTests` package's `Package.resolved` and the project's,
when Git tracks them, and AppTelemetry's `Package.swift`. Groceries and Screenr
track none for their projects, so AppTelemetry's exact pin alone says that a
sync brought another sentry-cocoa. The hash covers all of them for every
folder: a package's update rebuilds the others too, which is rare and costs
minutes. A second Mac's lane keeps the hashes with its build output.

`prepare_builds()` in `bin/_ios_app.py` does this. Any other script that builds
in one of these folders must call it first too, or the next check removes what
the script built, since no record covers it. For example:

- **The `app-sync` bundle's** `bin/check-server` builds an app's server in
  `packages/server` just before `bin/check-ios` tests it there.
- **PodHaven's** `bin/_swift_phases.py` builds its own phases in `DerivedData`,
  often with no build of the check's there yet, since the check ran on the
  second Mac.

### Simulator templates

A new Simulator sets itself up for minutes once it boots, and that load falls
on everything else the Mac runs. So `bin/check-ios` clones each check's
Simulator from a template that booted once and settled, and boots the clone
only when tests run on it
([issue #177](https://github.com/jubishop/project-starter/issues/177)).
`bin/_ios_simulators.py` holds the rules, most of them from Screenr's own
check:

- **What a template is:** a shut-down Simulator of the default device set,
  named for its device type, runtime, Xcode, and template version, such as
  `ios-app-template iPhone 18 Pro, iOS 27.0 (24A434), Xcode 27.3 Build version
  27C47, v3`. It carries the mark that its keyboard has shown its introduction
  to sliding across the letters, which would otherwise cover it once, and what
  [mutes it](#muted-simulators), and never a test or an app.
- **When a check makes one:** when none of that name is shut down, or
  `simctl` can't clone it. That adds about two minutes to the first check
  after an Xcode or runtime update, 90 seconds of them to settle, twice what
  Screenr measured. The check first deletes the templates of other runtimes
  and Xcodes and of older versions, but keeps newer versions', so checkouts
  on either side of a new version don't take turns making theirs
  ([Screenr #891](https://github.com/jubishop/screenr/issues/891)). Raise
  `TEMPLATE_VERSION` when a template is made differently. No check makes one
  again [for its age](#a-templates-age).
- **Checks at once:** `simulator-template.lock`, beside the
  [slots](#slots-and-locks) in `~/.cache/ios-app/`, is exclusive to make or
  delete a template and shared to clone one. A template has another name until
  it is whole, so no check clones a half-made one, and a check that is stopped
  or fails while making one deletes it. After a SIGKILL, the next check does.
  The lock isn't part of the slots, so `cpu-load` needs nothing for it.
- **When the clone boots:** `xcodebuild` clones the check's Simulator for the
  targets that the test plan runs in parallel, and shuts it down first if it is
  booted, so with only such targets the check leaves it shut down. It boots it
  when a target isn't marked `parallelizable`, when the
  [Simulator limit](#slots-and-locks) is 1, since `xcodebuild` then makes no
  clone, or when it can't read the scheme's test plan.

On 2026-12-22, on an M5 Pro busy with other sessions' work, a small app's
checks on two or three clones used 438 and 212 core-seconds in their
Simulators, against 973 and 630 with 4.27.1, whose own Simulator took 300 and
198 of those. The tests' phase took 97 and 87 seconds, against 132 for the one
that also built on earlier output. Making the template took two minutes and
493 core-seconds.

A Simulator kept booted between checks would cost less still, but would carry
one check's apps, Keychain, and permissions into the next.

#### A template's age

Clones of a template over a day old take somewhat longer to set themselves up
([issue #296](https://github.com/jubishop/project-starter/issues/296)). A
Simulator records when each background task last ran, in
`data/Library/Preferences/com.apple.xpc.activity2.plist`, and a clone keeps the
template's dates. By the interval or delay that iOS 27.3 declares for each, 19 of
its 119 repeating tasks are due within 16 hours and 95 within 24, since 76 are
daily. So `renew_tasks()` moves the dates in each new clone forward by the
template's age. One such clone, booted until it settled, still held 161 of its 210
dates, so iOS reads them. A record that is missing, damaged, or in another form
only costs a line of output.

On 2026-12-30, 18 pairs of clones booted side by side on the M5 Pro, at peak load
averages of 180 to 551. In each pair, one clone's dates were over a day old:

| What else differed in the pair | Pairs | Old dates later in | Median seconds from boot to VoiceOver's first move | Median gap |
| --- | --- | --- | --- | --- |
| Nothing: clones of one template, one with its dates moved | 13 | 10 | 117, not 100 | 20 |
| The template: a day old, beside one made that night | 5 | 5 | 167, not 114 | 53 |

- **The Mac's load matters far more.** Those times ran from 27 to 653 seconds. Pairs
  of one kind, booted at different times, differed up to sixfold, enough to reverse
  the order, so only clones booted side by side can be compared.
- **How sure this is:** over the 13 pairs, chance alone gives such a difference in
  about 1 of 200 tries, counted from the boot. Counted from when VoiceOver was
  turned on, the old dates were later in 11, by a median of 24 seconds, but one pair
  whose app launched late hides that in the average. The first count was chosen after
  three pairs, and pairs were added as the results came in, so chance is somewhat
  likelier than that. In the 11 of the 13 booted after that choice, the old dates were
  later in 9, again by a median of 20 seconds.
- **Moving the dates saves time, not work.** In the 13 pairs, clones with old dates used a
  median of 299 core-seconds and the others 303, but VoiceOver
  [waits behind](#simulators-that-have-just-booted) fewer tasks.
- **Double taps** don't tell them apart. In the 18 pairs, clones with old dates lost 72
  of 720 and the others 64, nearly all of them in four clones.
- **Why not make the template again each day:** that takes a build slot, two minutes,
  and 430 to 510 core-seconds for each Mac and device type, where moving the dates
  needs no boot. The new template did gain more, but it was one template beside one
  other, so the rest may be their own difference.
- **The M2 Pro decides nothing here.** The comparison there stopped after one pair, since
  Simulators that shut down held up that Mac's own services for about a second, which
  [jubishop/home-infra#362](https://github.com/jubishop/home-infra/issues/362) tracks.

### Simulators that have just booted

`simctl` calls a Simulator booted within seconds, but its daemons go on setting it
up for minutes, and services such as VoiceOver's answer only near the end
([issue #289](https://github.com/jubishop/project-starter/issues/289)). The Mac's
load alone doesn't set how long that takes:

- **Most of its daemons run in macOS's background band,** far behind everything
  else: about 160 of 230 processes, with Xcode 27.3 and iOS 27.3. On 2026-12-28, on
  an M5 Pro at a load average of 290, 5 ms of work took 5 ms outside that band, and
  in it a median of 310 ms and up to 1.7 seconds. Free cores don't settle it: with
  over 40% of that Mac idle, 40 to 50 processes in the band that were ready to run
  got a third of one core at most among them.
- **Most of the load is the boot's own.** Two Simulators that booted together took an
  idle M2 Pro to a load average of 325.
- **VoiceOver waits behind the scheduler of background tasks, `dasd`,** which takes
  about 320 tasks one at a time as a Simulator boots. For each, it looks up a
  service that no Simulator has, on a thread in that band. That took a median of
  0.3 to 0.4 seconds there while two booted, and under a millisecond at normal
  priority.

So before a check [reruns](#reruns-of-failures-from-outside-the-tests) tests on its own
Simulator, among them one that VoiceOver didn't answer, it waits until the Simulator
has settled: three looks in a row, 5 seconds apart, find at most two such daemons
waiting for a core. It waits for 15 minutes at most, since it holds a build slot
meanwhile. That day, on the M5 Pro at load averages of 50 to 206, VoiceOver answered
4.5 to 5 minutes after the first of Honeydo's VoiceOver tests began, in both of two
checks. That test tried for only 3 minutes. In the check that reran it, the Simulator
settled in under 5 minutes, and the test passed in 27 seconds. So the adopter's page
has tests try for 5 minutes, which costs less than a rerun.

These remedies were tried on the template, and none is in use:

| Template | Seconds until VoiceOver's voices were listed | Beside it, the one in use | Core-seconds |
| --- | --- | --- | --- |
| Settled until its daemons finished | 1.7, 1.2, 2.2, 6.9 | 37, 55, 68, 32 | 73 to 131, not 173 to 186 |
| Booted again, and settled for 5 minutes | 1.0, 4.1, 2.2 | 35, 26, 29 | 71 to 121, not 175 to 198 |
| Booted again, with VoiceOver on once | 1.3, 3.7 | 40, 22 | 72 to 132, not 173 to 219 |
| `dasd` and two daemons behind it at a higher priority | 58 | 76 | 252, not 242 |

Those are clones on the M2 Pro, booted in pairs. The first three seemed to help, but
each template had been made or booted that day, and the one in use the evening before.
A new one that settled for 90 seconds, as checks make them, did as well as one settled
until its daemons finished: VoiceOver first moved after a median of 6 and 7 seconds on
their clones, and 37 on those of the one in use. That one was about 15 hours old, too
young for [its age](#a-templates-age) to explain much of this, so the cause isn't known.
Settling until the daemons finish also took 16 minutes on the busy M5 Pro, where
VoiceOver still took about 4 to 5 minutes to answer on three of four clones of that
template. The last remedy helps little, since `dasd` itself puts the thread that waits
in the background band.

Waiting for each clone to settle before its tests was rejected: it costs every check
that time, and can't reach `xcodebuild`'s clones, which it boots itself.

### Muted Simulators

A Simulator plays its sound through the Mac, window or not, so a test that
turned on VoiceOver had the Mac read the app aloud
([issue #282](https://github.com/jubishop/project-starter/issues/282)). A
template is muted in two ways, which its clones, `xcodebuild`'s included, keep
through each boot, so the Mac's own volume and output device stay as they are:

- **Speech and an app's audio** play at the volume that
  `data/var/run/simulatoraudio/audiosettings.plist` sets, here 0. The
  Simulator's `CoreSimulatorBridge` replaces that file at each boot, with a
  volume of 60, and when the Mac's audio devices change, so its folder is
  read-only, though its files [can be deleted](#data-of-deleted-simulators). An
  app reads 0 as its output volume, and its audio plays on to its end as usual.
  A process takes that volume only when it activates its `AVAudioSession`, as
  VoiceOver does, so an app that plays audio without that is still heard
  ([issue #285](https://github.com/jubishop/project-starter/issues/285)).
- **System sounds**, such as VoiceOver's clicks and an app's
  `AudioServicesPlaySystemSound`, ignore that volume. So a launch daemon in the
  Simulator's `data/Library/LaunchDaemons` removes their server,
  `systemsoundserver-simd`, at each boot, and each sound then ends at once.

Naming an output device that the Mac lacks doesn't mute a Simulator, which then
plays to the Mac's default one, and the preferences that turn macOS's own alert
sounds off do nothing there. Both ways rest on how Xcode 27.3 and iOS 27.3 work
inside, so when a check is heard after an update, look there first.

#### Data of deleted Simulators

`simctl delete` only moves a Simulator's data to a `Deleting-<UUID>` folder in the
Mac's temporary folder and exits with 0. CoreSimulator then deletes it there, one
Simulator at a time, which took over two minutes for three on a busy Mac. But it gives
up for good, without a word, at the first folder whose files it can't delete. A muted
Simulator's read-only folder was one, so each left its data on the Mac
([issue #297](https://github.com/jubishop/project-starter/issues/297)).

Now that folder has an access rule too, `everyone allow delete_child`, which clones
keep. It lets the folder's files be deleted while new ones are still refused, so
nothing stays behind whoever deletes the Simulator: a check, `xcodebuild`, or an
agent. Clones of version 2 of the template lack the rule, so a check adds it before it
deletes one. The Mac's own `/bin/chmod` sets it, since GNU's, which Homebrew's
`coreutils` can put first on `PATH`, has no such rules.

The folder's mode has to stay 0555, even right before a deletion, which can fail and
leave a Simulator that later checks clone. The primary Mac's `build-slots` also takes a
Simulator whose folder is writable for an unmuted one, and refuses unattended tests on
it.

### Focused runs

A check ran in a lane of the second Mac, but a focused run of a few tests, or of
a new test on the code from before its fix, only on the primary one, where it
waited in line for a build slot. So workers each wrote a throwaway script to run
one in a lane ([issue #336](https://github.com/jubishop/project-starter/issues/336)).
`bin/test-ios` does it for them, with the check's own code for the
[lanes](#second-mac), slots, Simulators, and results:

- **What goes to the lane is a commit.** The lane checks out a commit, so the
  command makes one of the working tree, through a copy of the index, which
  leaves the checkout, its index, and its branches alone. No ref here holds it, so
  Git deletes it in time. Its author and date are fixed, so the same files make the
  same commit.
- **An older revision gets this checkout's tools,** those in `TOOLS`, since it may
  lack the command or hold an older form. `--with` adds other files, such as the
  new test. The revision keeps its own settings.
- **An older revision runs here in a checkout of its own,** under `.build/xcode/`,
  so the working tree stays as it is. Its build output goes with it, since
  a full copy for each such run could fill the disk. In a lane, which has a
  checkout already, it builds on the lane's. Another copy of the command runs
  there, which stops once a pipe from the first one closes, so a SIGKILL, which the
  first can't handle, leaves nothing running with this Mac's slots either. It does
  leave the checkout, which the next such run deletes.
- **It takes only `xcodebuild`'s options that choose or repeat tests.** Another
  destination, worker count, or build folder would break the lane's limits.
- **It waits for a lane or for this checkout,** which a check or another focused run
  may hold, since only a run here uses the checkout's build output. So it gives
  the checkout back once a lane takes it. A run that a lane then loses waits for the
  checkout again, without the slots, which the run that has the checkout may need.
- **Several can run in one checkout at once,** so a run's folder is named for its
  process too, and none deletes the evidence of one that still goes on.
- **It records nothing,** neither a pass nor a failed test, since it may run code
  that no commit on a branch holds.
- **The tests' variables go along as arguments,** since ssh passes none on.
- **It completes a Swift Testing function's name**
  ([issue #350](https://github.com/jubishop/project-starter/issues/350)). Given one
  without its parentheses, `xcodebuild` runs nothing and succeeds, and with
  `-skip-testing` it skips nothing. One run found that out only after 17 minutes,
  mostly in line for a slot. `bin/_ios_test_names.py` reads the full name from the
  sources of the commit that the run tests, before it waits. It matches braces
  rather than run a Swift parser, whose output changes between releases. On
  2026-12-31 it gave the names of all 5,077 Swift Testing functions that the latest
  checks of six adopters ran. It reads only the files below a folder with the
  target's name
  ([issue #352](https://github.com/jubishop/project-starter/issues/352)), since
  suites in several targets can share a name, as Honeydo's do. Every `@Test` of
  those six was below its target's folder that day. Where no folder has the
  target's name, every file counts. Where it finds no such function, the name
  stays as it is, and a run in which that test didn't run says what such a name
  needs.
  `bin/test-ios` says so, not `bin/check-swift-results`, since a change to that
  [checked file](../../docs/releases.md#checked-files-in-bundles) makes every
  adopter's check run again, and a check names its tests itself.

### Further test plans

PodHaven ran its timing suites, and its database suites on another kind of
database, in scripts of its own after each check, and so only on the primary Mac,
even when the check had run on the second
([issue #337](https://github.com/jubishop/project-starter/issues/337)). The
`moreTestPlans` setting has the check run such suites, wherever it runs:

- **A plan is one test run.** Suites that must not share a test host each get a
  plan, which an adopter writes with no code.
- **A plan that runs `alone`** gets `-parallel-testing-enabled NO`, which also has
  Swift Testing run one test at a time, on the check's own Simulator once that has
  [settled](#simulators-that-have-just-booted).
- **A landing check runs each whole,** since `uiTestMap` maps only the main plan's
  UI tests.
- **The pass covers them,** as one of the settings that a pass's key holds, so
  adding a plan makes the check run again.
- **Unset means none,** unlike the other settings that a check needs, since most
  apps have no further plan, and a check without one is what it was before the
  setting. A misspelled plan fails the check, but nothing catches a misspelled
  setting. The check's log names each plan it runs.
- **No plan is kept on one Mac,** since timing budgets hold on both. On
  2026-12-29, PodHaven's OPML and Siri suites, one test at a time, stayed within
  half of each budget on a Simulator of the second Mac, an M2 Pro, also beside a
  check in the other lane, at a load average of 30 to 40. The longest that the main
  thread stayed busy there, whose budget is 250 ms, was 88 ms. On the primary Mac,
  an M5 Pro, they were measured only outside a Simulator, where it was 123 ms.

### Simulators outside the check

An agent that made its own Simulator with `simctl create`, as adopters' pages told
it to, had VoiceOver read aloud from the Mac
([issue #287](https://github.com/jubishop/project-starter/issues/287)). So
`bin/new-simulator` clones the [check's template](#simulator-templates), or another
device type's, under the name its caller gives. Both follow the template's rules,
since both use `clone_template()` in `bin/_ios_simulators.py`, as this
repository's own [`tests/test-swift`](tests/test-swift) does:

- **Who deletes it:** its caller. A check deletes only Simulators named as its own
  or as a template, and the command refuses such a name. A stop before it has
  printed the UDID deletes the Simulator, which its caller would never learn of.
- **When it takes a build slot:** only to make a template, whose boot loads the Mac
  as a check's does, and before it takes the template lock. Checks wait for that
  lock with a build slot in hand, so a command that held it while it waited for a
  slot could stop them all. It takes no validation slot. A caller that holds a
  build slot, such as PodHaven's `bin/simulator-check`, passes it on.
- **Why a command:** a shell and a script call it alike, and an adopter's script
  imports nothing that a release might change.

### Reruns of failures from outside the tests

When every failure of a test run came from outside its tests, `bin/check-ios`
names them and runs only what failed so once more, on the build it has
([issue #178](https://github.com/jubishop/project-starter/issues/178)):

- **A stopped test** has "Test crashed with signal term." or "signal kill." as
  its only failure. Quitting Device Hub, Xcode's Simulator app, shuts down
  every booted Simulator, for one. These tests run one at a time on the check's
  own Simulator, once it has finished booting. The build error "Simulator
  device failed to launch" and an app's bundle ID may come with them, since
  `xcodebuild` restarts the runner where it was stopped, and its first launch
  there can fail.
- **A late answer** fails a UI test with "Timed out while evaluating UI query."
  when the app takes over XCTest's fixed 30 seconds to answer a query, as one on
  a starved Mac did
  ([issue #188](https://github.com/jubishop/project-starter/issues/188)). A
  deadlocked app can leave the same text, and a rerun could hide it, so the
  test runs again, as a stopped one does, only when the app's log
  [shows it at work](#late-answers-and-hangs) until it answered.
- **A slow audit** fails a UI test when an accessibility audit runs out of time,
  as one on a starved Mac can
  ([issue #273](https://github.com/jubishop/project-starter/issues/273)). The
  contrast check never finishes at some layouts, whatever the load, and a rerun
  could hide that, so the test runs again, as a stopped one does, only when the
  audit [can't have hung](#slow-audits-and-hangs).
- **A late word of a launch** fails a UI test with "Application '…' does not have
  a process ID", when the Simulator takes over XCTest's 60 seconds to say that an
  app Xcode launched is running, as one that had just booted on a starved Mac did
  ([issue #301](https://github.com/jubishop/project-starter/issues/301)). An app
  that never ran may leave the same text, so the test runs again, as a stopped
  one does, only when the UI test runner's session log
  [shows that it ran](#late-word-of-a-launch).
- **A late background assertion** fails a UI test with "Failed to get background
  assertion for target app with pid …: Timed out while acquiring background
  assertion.", when the Simulator takes over XCTest's 10 seconds to grant one for
  an app that has launched, as one on a starved Mac did
  ([issue #346](https://github.com/jubishop/project-starter/issues/346)). One
  that it never grants leaves the same text, so the test runs again, as a stopped
  one does, only when the UI test runner's session log
  [shows the grant](#late-background-assertions).
- **A late word of an app's end** fails a UI test with "Failed to terminate
  com.example.App:97401: Failed to terminate com.example.App:0", when a launch
  first ends the app that the last one left running, and the Simulator takes over
  XCTest's 60 seconds to say that it ended, as one on a starved Mac can
  ([issue #363](https://github.com/jubishop/project-starter/issues/363)). An app
  that keeps running leaves the same text, so the test runs again, as a stopped
  one does, only when the UI test runner's session log
  [shows that the app had exited](#late-word-of-an-apps-end).
- **An unready VoiceOver** fails a UI test with "Failed to send … command" and
  the code 3 of `AXVoiceOverAutomationErrorDomain`, as one did on a Simulator
  that was [still setting itself up](#simulators-that-have-just-booted). The
  test runs again, as a stopped one does, once the Simulator has settled. An app
  that keeps VoiceOver from moving leaves the same text, so its test runs once
  more too, and fails again.
- **A failed double tap for VoiceOver** fails a UI test in words of its own,
  which the adopter page's
  [VoiceOver tests](files/docs/ios-app/README.md#voiceover-tests) gives, since
  XCTest reports nothing. When VoiceOver answers a touch late, the app gets the
  double tap's first tap as a raw touch too, and a button then passes over
  VoiceOver's press, or both press. On December 28, 2026, on Simulators that
  lost none otherwise, 16 of 18 were lost while VoiceOver's process was paused
  for 100 to 400 ms at a time, and 5 of 7 while it only ran in macOS's
  background band. In a check, such a run outlasted a test's three minutes of
  trying ([jubishop/honeydo#96](https://github.com/jubishop/honeydo/issues/96)).
  The test runs again as an unready VoiceOver's does.
- **An unlaunched bundle** fails with "Failed to install or launch the test
  runner", as one did seconds after its clone had booted. It runs whole, or in
  a landing check only the classes selected from it, with any stopped tests of
  other bundles, on as many Simulators as before. If it fails to launch again,
  what failed so runs a last time, as stopped tests do.
- **Missing code coverage** is the one build warning that may come with a
  stopped test or an unlaunched bundle. A test plan collects coverage unless it
  says not to, and when no test runner ended by itself, as when none launched,
  `xcodebuild` warns that "No profile data files were written". On 2026-12-22, a
  small app's only test bundle failed to launch on a clone that had just booted,
  and left it.

Screenr's own check settled the stopped and unlaunched kinds, and where each
runs again
([#714](https://github.com/jubishop/screenr/issues/714),
[#769](https://github.com/jubishop/screenr/issues/769),
[#872](https://github.com/jubishop/screenr/issues/872)). On 2026-12-22, a small
app's tests on Xcode 27.3 gave the same two texts when a clone was shut down
during a UI test, and when a UI test runner lacked its executable. One shut down
in the seconds before its runner had connected gave "Lost pending connection to
the test runner after launch." instead, which still fails the check, since a
runner that ends by its own fault could leave it too.

Any other problem beside them fails the run as before, such as an assertion, a
warning, a skipped test, a runtime diagnostic, another build error, or a failure
the summary doesn't list, such as a test's second, which only the test tree
gives. So does any other failure of a rerun, or a rerun that doesn't run each
test it was given, so an app that can't install still fails. So does an
`xcodebuild` that something interrupted, which only its exit status tells: one
interrupted on 2026-12-22 exited with 73, not the 65 of failed tests, and its
result bundle said nothing of the tests that never ran. In a rerun, a test
counts as run when it passed or failed as expected, as Swift Testing's
`withKnownIssue` has one do
([issue #190](https://github.com/jubishop/project-starter/issues/190)).

`run.json` and the recorded pass list what ran again, and the check's last line
and `--reuse` name it.

#### Late answers and hangs

XCTest logs its work inside the app under test, and the result bundle's exported
diagnostics keep that log beside the UI test runner's own output, in
`StandardOutputAndStandardError-<bundle ID>.txt`. `bin/check-swift-results` finds
the failed test's time in the runner's output, then each query that the app
began to evaluate in that time and didn't answer within 30 seconds. The app was
only late when it answered each of them without an error, and XCTest's work on
it never went silent for over 15 seconds before that. Only XCTest's own lines
count, those of the category `Default`, from the thread that evaluated the query
or the main thread, which reads the app's elements: an app can log its own work
while that keeps its main thread from the query. Such a query must also have begun
in the step that failed, by the times in the runner's output. XCTest asks up to
three times for most queries, such as whether an element exists, or to find one
to tap, each in a step of its own, so an app can answer late once, do no harm,
and then hang without logging the query that fails. Nor may XCTest have been
silent there for over 15 seconds since it first asked, since an app that hangs
before it begins the query can recover, and then be late with it too. The app
answers one query at a time, so work on an earlier one isn't silence.

Anything else fails the check, which prints why and the last 20 lines of the
app's log in that test: an app that never answered, or answered with an error, a
longer silence, or a log that is missing or shows no such query in that step. So
does the text "Unable to perform work on main run loop, process main thread busy
for 30.0s", which a main thread that was already stuck when the query came leaves
more often, and an error of either kind that the test itself threw, as
`snapshot()` has it do.

On 2026-12-22, the failed run of
[jubishop/screenr#981](https://github.com/jubishop/screenr/issues/981) and a small
app on Xcode 27.3 settled these rules. Screenr's app answered 8,826 queries in
that run, all without an error, and only the one that failed its test took over
30 seconds, 31.5. Its longest silence in any of them was 12 seconds, so a 10-second
limit would have been too short. The small app's main thread, stuck forever before
or during a query, made XCTest's code there answer with an error after 30 or 60
seconds, which other threads' logging didn't hide. Another small app's main thread
spent 28 seconds on its own work, logging as it went, and then answered without
an error, too late, so only XCTest's own lines show a hang like that. A third,
late once, then used up its dispatch threads or stopped, and logged nothing of
the queries that failed its test. A fourth used them up just before XCTest asked,
logged nothing for 25 seconds, and was then late with the query.

Two cases look like the other kind. XCTest logs nothing while it takes one
snapshot of a whole screen, so an app that was only slow fails the check when a
snapshot takes over 15 seconds amid a late answer. And an app whose main thread
hangs again and again, for under 15 seconds each time, looks slow, so its test
runs once more.

#### Slow audits and hangs

An audit runs out of time in one of two ways, and neither text names the check:

- **"Audit failed to complete in time"** comes from the audit's own limit of 15
  seconds. The UI test runner's session log then has only that error, even when
  the audit finishes later.
- **"Timed out while running accessibility audit"** comes from XCTest's limit
  of 65 seconds. The session log still gets the audit's answer if it finishes
  after that.

So `bin/check-swift-results` runs the test again in two cases, and otherwise
fails the check, saying why:

- **The failure names the check**, as the app's
  [audit helper](files/docs/ios-app/README.md#accessibility-audits) has it do,
  and that is clipped text, Dynamic Type, or hit region. When it names two, as a
  helper that tries twice can, both must be. A failure that names contrast, or
  any other check, always fails.
- **The session log shows that the audit finished late**, without an error and
  before the test began another, when the failure names no check.

On 2026-12-27, Honeydo's failed run in the issue settled the second case:
XCTest gave up on its audit at 65 seconds, and the answer came at 79, while the
run's 141 other audits took under 6. The same day, a small app on Xcode 27.3
whose main thread took two seconds for each text size failed its Dynamic Type
and clipped-text checks at 15 seconds. It had gone through all 12 sizes by 27,
and the session log never said so. The contrast check's hang is from
[jubishop/screenr#630](https://github.com/jubishop/screenr/issues/630), where
it always gave the first text, on Xcode 27.2. A large image of random colors
didn't make it hang on 27.3.

An app whose main thread hangs for good in a named check looks slow too, so its
test runs once more.

#### Late word of a launch

`bin/check-swift-results` runs such a test again only when the session log has,
for the app the failure names:

1. **Xcode's launch, with a process ID,** in that test: "Launched app with
   identifier: … (pid = 97401)". A later launch of the app replaces it.
2. **XCTest giving up** on its wait for `isProcessIDValid`.
3. **The Simulator's word that this same process runs,** after that and before
   Xcode launches the app again: "(pid:97401) application state Not Running (1) ->
   Running Foreground (4)". The test may have ended by then.

A test that fails so twice needs all three for each. Otherwise the check fails,
and says that no log shows it.

On 2026-12-28, Honeydo's failed run in the issue settled these rules. Its clone
had booted 32 seconds before the test, and the Mac's 15-minute load average was
175 some minutes later. Xcode launched the app within 30 milliseconds, and the
Simulator said so 87 seconds later, while the screen recording showed the app's
first screen from the third second on.

#### Late background assertions

`bin/check-swift-results` runs such a test again only when the session log has,
for the process the failure names:

1. **XCTest's request,** in that test: "Acquiring background assertion for …
   (pid:5650)".
2. **XCTest giving up** on "acquiring background assertion", which names no
   process, so it counts for the last one requested.
3. **The Simulator's grant,** after that and before XCTest asks again for the
   process: "Got reply for background assertion for 5650, acquired: YES." The test
   may have ended by then.

A test that fails so twice needs all three for each. Otherwise the check fails,
and says that no log shows it.

On 2026-12-31, Screenr's failed run in the issue settled these rules. The grant
came 13 seconds after the request, and three minutes after the run, the second
Mac's load averages were 238, 343, and 370. The same day, a small app on Xcode
27.3 left the same text and log when the Simulator's `testmanagerd`, which grants
them, was paused for 13 seconds just after the launch. An app killed during such a
pause failed its test with "com.example.App crashed" instead, and the Simulator's
answer was "acquired: NO".

#### Late word of an app's end

`bin/check-swift-results` runs such a test again only when the session log has,
for the process the failure names and in that test:

1. **XCTest's request,** "Monitor: termination is being tracked for
   com.example.App (pid:97401)". The last one before the failure counts, since
   XCTest also logs that as a test ends, when it only watches the app.
2. **The app's exit,** after that: "Automation session connection to pid 97401
   interrupted".
3. **XCTest giving up,** after that: "Failed to terminate com.example.App:97401
   after 60.0s".

A test that fails so twice needs all three for each. Otherwise the check fails,
and says that no log shows it. The Simulator's word that the app isn't running
proves nothing, since it can come after the failure for an app that kept running
too.

On 2027-01-01, drivers of PodHaven's on Xcode 27.3 settled these rules
([jubishop/podhaven#1479](https://github.com/jubishop/podhaven/issues/1479)). In
all 91 ends measured under load, the connection broke within 6 milliseconds of
the request, while the Simulator took up to 58 seconds to report one. Pausing its
`runningboardd`, which reports them, for 80 seconds left the text above, with the
connection broken a millisecond after the request. Pausing its `launchd_sim`
instead kept the app running and left the same text, but the connection broke only
26 seconds after the failure.

In the first of those runs, the next test failed as well, without a process ID,
while the Simulator caught up. Its launch was by bundle ID, which logs no
"Launched app", and no log shows that the app ran, so that test fails the check by
the rules for a [launch](#late-word-of-a-launch).

### Evidence

Each run keeps its logs, result bundles, and `run.json` report in a folder
under `.build/xcode/check/`, and `bin/check-ios` keeps the newest three. The
covered files, those a pass covers, are the files `checkedPaths` names,
`.swift-format`, and [AppTelemetry](#apptelemetry)'s production files. A pass
on a checkout whose covered files and `.project-starter.json` match `HEAD` is
recorded in `ios-app-checks/` in the clone's Git directory, for 7 days. Any
other check still runs, since checking uncommitted work helps while editing,
but says before its first step that its pass won't be recorded. A pass's
key covers the commit's covered files and the settings the check reads, from
`project` to `checkedPaths` in the
[table](files/docs/ios-app/README.md#swift-checks). The pass also records the
selected Xcode and the content of the check scripts above, which are checked
files but not covered ones, so a sync that changes one makes the next check run
again, though the push gate, which compares only the key, lets that sync's
commit through. Each key and toolchain keeps its own record, so a worktree from
before such a sync and one after it don't replace each other's passes. A change
outside these, such as to docs, AppTelemetry's README, the Sentry settings, or
the bundle's other scripts, keeps the pass. A check during which a covered
file, a check script, or Xcode changed records nothing, since some of its steps
may have used the earlier one and some the later. A change to only
`bin/format-swift` [keeps most of it](#passes-for-a-new-formatter). `--reuse`
skips a recorded check, and `--verify` runs nothing and fails without one.

#### Passes for a new formatter

On 2026-12-31 a sync changed `bin/format-swift` during Honeydo's release check,
which ran every UI test and passed. The release had to start it over, for a step
of one second
([issue #354](https://github.com/jubishop/project-starter/issues/354)). So a pass
has a second record, whose key leaves out `.swift-format` and whose toolchain
leaves out `bin/format-swift`. When `--reuse` finds only that one, it runs the
format step and then writes the full record.

- **Only the full record counts** for `--verify`, the push gate, and releases, so
  none of them can accept a pass whose format step hasn't passed with the
  current formatter and rules.
- **It keeps the earlier pass's date and evidence,** so a pass lasts 7 days from its
  builds and tests, however often the formatter changes.
- **When only `bin/format-swift` changes during a check,** as when a sync lands, a
  pass gets just the second record, since its format step may have run either
  formatter, and a failed test its usual one. A change to `.swift-format`, a
  covered file, leaves neither.
- **Nothing but the format step depends on the two files.** The apps' build phases run
  `bin/format-swift --check` too, as that step does, so it fails whenever they
  would. `bin/_ios_app.py`, which the formatter imports, still reruns everything.
- **The `app-sync` bundle's `bin/check-server`** never checks the format, so its passes
  leave out both files.

#### Failed tests

A check that fails on tests leaves a record beside the passes, for as long and
under the key and toolchain of a pass's second record, so that a later pass can
[report them as flaky](files/docs/ios-app/README.md#warnings-and-builds)
([issue #324](https://github.com/jubishop/project-starter/issues/324)). The
failure and the pass are often in different sessions, such as a worker's check
and its review's, and the user wants a pass on a rerun met with suspicion.

- **A change to only `bin/format-swift` or `.swift-format` keeps the record,** since
  neither can change a test's result. Until 4.73.1 a sync of either between the
  failure and the pass hid the flaky test
  ([issue #357](https://github.com/jubishop/project-starter/issues/357)). A change
  to any other covered file, check script, or Xcode still leaves it unreported.
- **The record holds each test's failure text,** since the run's evidence folder
  may be gone by the pass.
- **Only a test's own failure counts.** `bin/check-swift-results` writes these to
  `failed-tests.json`, and `swift test`'s log names a package's, or after a crash
  only those that were running. A stopped check or step, a failed build, and a
  failure [from outside the tests](#reruns-of-failures-from-outside-the-tests)
  don't.
- **It only reports.** The pass counts, and the agent that reads the report judges
  the cause, and fixes it or files an issue.
- **Each failure is reported once,** by the first pass that ran its test. One that
  a landing check left out waits for the next that runs it.

### Slots and locks

- **Validation slots:** a check on this Mac holds one of
  `IOS_APP_VALIDATION_SLOTS`, 2 by default, except while it waits for a
  [build slot](#validation-and-build-slots-together). Every `ios-app` adopter
  on the Mac shares them in `~/.cache/ios-app/`, since they share its cores.
  Waiting runs take slots in the order they began waiting, but for those the
  user put first and a ship-issues run's, below. A command inside a slot's
  holder, such as a check that the adopter's `bin/check-application` starts
  while holding one, reuses its slot. A check in a [second Mac's](#second-mac)
  lane takes none, since the lanes limit the checks there.
  - **A run that the user put first goes ahead of every other that waits,** in
    the order they put them first, as it does for
    [a lane](#lanes-for-a-run-put-first)
    ([issue #353](https://github.com/jubishop/project-starter/issues/353)).
    They do so with the primary Mac's `build-slots first`, for a command, or
    for a checkout's runs, and only when they say so for that work: the user
    decided on 2026-12-31 that no script, skill, schedule, or agent does it by
    its own judgment
    ([jubishop/zshrc#1307](https://github.com/jubishop/zshrc/issues/1307)).
    - **One source:** `build-slots part` says when they did, so this line and
      the one for build slots agree. A waiting run asks again every 10 seconds,
      since they may put it first meanwhile, and then stays first until it
      ends. Putting a call first by its process ID counts only in the line for
      build slots, since that covers just the call that waits there.
    - **How it goes ahead:** its ticket records that time, and runs sort by it
      before their tickets' numbers. Taking a lower number instead would rename
      the tickets it passes, and a load test, below, deletes its ticket by the
      name it took, which could then be another run's.
    - **What it changes for others:** nothing that runs stops, no more runs work
      at once, and those it passes keep their order. A run from an older copy
      of the bundle doesn't give way.
  - **A ship-issues run's landing goes ahead of its own workers.** Such a run
    has several agents work on a repository's issues at once and lands what
    they finish. A landing that has to wait takes the place of the first of its
    run's workers in the queue, and each of them moves to the next one's, so
    they keep their order. Each worker has one place there at a time, so its
    later runs join once its earlier one has left. Every other run keeps its
    place, so none waits longer
    ([issue #288](https://github.com/jubishop/project-starter/issues/288)).
    A landing that only swapped places with the first worker would send the one
    that had waited longest to the back each time, as happened in the primary
    Mac's line for build slots
    ([jubishop/zshrc#1165](https://github.com/jubishop/zshrc/issues/1165)).
    A worker's run that joined the queue over 60 minutes ago, as its ticket
    records, keeps its place, so its wait ends however many landings join
    ([issue #319](https://github.com/jubishop/project-starter/issues/319)).
    [jubishop/zshrc#1190](https://github.com/jubishop/zshrc/issues/1190) sets
    the same limit for that line, whose landings once held a worker back for 7
    hours.
    A ticket from an older copy of the bundle doesn't say when its run joined,
    so a landing doesn't pass it. Nor does it pass one that the user put first
    when they didn't put the landing first.
    Only that line's wrapper can tell whose run a check is, so
    `bin/_ios_slots.py` asks it, with `build-slots part`. Without such a
    wrapper, or with one that doesn't know that command, runs go in the order
    they began waiting.
  - **CPU load tests use them too:** the primary Mac's `cpu-load`, in the
    private jubishop/zshrc repository, waits for these slots and its place in
    their queue, then holds every slot, so a load test and a check never
    overlap. A change to how `bin/_ios_slots.py` keeps them, such as its
    folder, file names, records, or variables, needs one in that repository's
    `bin/cpu-load` too.
- **Simulator limit:** a check runs at most `IOS_APP_SIMULATORS_ALONE`
  Simulators at once, 3 by default, or
  `IOS_APP_SIMULATORS_BESIDE_ANOTHER`, 2 by default, when another check holds
  a validation slot as its tests on a Simulator start. In a lane, the lane's
  limit replaces both. `bin/check-ios` passes the limit to `xcodebuild` as
  `-parallel-testing-worker-count`. A target that the test plan runs in
  parallel uses exactly that many clones of the check's own Simulator, or with
  a limit of 1, that Simulator itself, as any other target does. Without the
  limit, Xcode 27.3 made five clones for eight test classes on an M5 Pro.
  - **Why these numbers:** they are the second Mac's. On the primary Mac,
    Screenr's accessibility audits timed out with five or more whole checks at
    once and passed with three (2026-10-14), and its Simulator tests took 17
    minutes on three clones, against 26 on two (2026-12-03), as Screenr's
    [measurements](https://github.com/jubishop/screenr/blob/main/docs/development-workflow.md#parallel-simulator-tests)
    say. Two checks run at most four Simulators when each starts its tests
    beside the other, but five when the first started its tests alone, and
    three checks, which three build slots allow, as many as seven. No one has
    measured either. If tests time out then, set the first number to 2.
- **Build slot:** some Macs limit builds Mac-wide with wrappers: `xcodebuild`
  and `swift` on `PATH` link to a script named `build-slots`, and a call that
  builds or tests first takes a slot, which can mean hours of waiting. There,
  a check takes one slot through the wrapper after its format check and holds
  it to the end, so no step waits for one within its time limit. The wrapper
  reports its wait in the check's output, and the check fails when the wrapper
  gives up. `bin/_ios_build_slot.py` hands the slot over. On a Mac without
  such wrappers, the check takes none.
  - **Why the whole check holds it:** Screenr's own check does. Until 4.67.0's
    `bin/check-server`, Groceries' `bin/check-application` instead paused a
    step's limit while the wrapper said it waited. Pausing would let the check
    wait again before each step, such as with its Simulator cloned, and depends
    on the wrapper's wording
    ([issue #158](https://github.com/jubishop/project-starter/issues/158)).
- **Checkout lock:** one check at a time per checkout, since checks share its
  derived data. One that waited for it starts its command over, since a sync may
  have changed the scripts it had loaded, and a commit the settings and files it
  had read. Until 4.73.1 it read only the files again, so it could reuse a pass
  of the earlier scripts
  ([issue #356](https://github.com/jubishop/project-starter/issues/356)). It does
  so after every wait, a second's work, rather than judge what changed. The
  `app-sync` bundle's `bin/check-server` does the same.

#### Validation and build slots together

A check takes its validation slot, then the build slot. Once it has waited 30
seconds for the build slot, it gives its validation slot back, so a run that
builds nothing, such as an adopter's tooling tests, can work meanwhile
([issue #171](https://github.com/jubishop/project-starter/issues/171)). With
the build slot in hand, it takes a validation slot again without waiting: a
free one, or when none is free or another run waits for one, one more than the
count. An adopter's script that takes both does the same when it passes
`_ios_build_slot.held()` its `Place`, whose holder then names the script in the
build slot's record too
([issue #286](https://github.com/jubishop/project-starter/issues/286)).

A check that can use the [second Mac](#second-mac) still tries for a lane
there while it waits, and runs in the first it gets
([issue #173](https://github.com/jubishop/project-starter/issues/173)). It
then leaves the wrapper's line and gives back its validation slot, and a build
slot that the wrapper handed over just then. If the run there ends without a
result, the check joins the wrapper's line again, at its end. A build slot
handed over during a try stays unused until the try ends, usually in seconds.

- **Why it can't deadlock:** no check waits for a validation slot while it
  holds the build slot. So the holder of a build slot always finishes, even
  when every validation slot belongs to a run that waits for that build slot: a
  check from before 4.27.0, a script that doesn't pass its `Place`, or one that
  holds a slot for the check nested in it, which can't give back a slot it only
  reuses. A check nested in a run that passes it a build slot reuses that slot
  too. A script must keep the order as well: one that takes only a build slot
  and then runs a check has that check wait for a validation slot with the
  build slot in hand.
- **Rejected orders:** taking the build slot first, or taking it second and
  then waiting at the front of the line for a validation slot, each have a
  check wait for a validation slot with the build slot in hand. Two runs like
  those above, waiting for that build slot, would then stop every check until
  the wrapper gave up. Counting runs that build nothing apart would leave a
  waiting check its slot, and need each adopter's script to say which kind it
  is.
- **What a killed run leaves:** nothing of its own. The wrapper finds the script
  that waits for the build slot by a link in the checkout's
  `.build/xcode/build-slot/`, which every run there shares. Until 4.54.0 each
  run made that link in a temporary folder, `ios-app-build-slot-*`, which only
  a run that ended by itself deleted
  ([issue #293](https://github.com/jubishop/project-starter/issues/293)).
- **What it costs:** more runs can work at once than the count, by at most one
  for each build slot. The Mac already allowed as many, since Screenr's checks
  take build slots but no validation slot. An added slot never keeps a waiting
  run from a counted one, so steady builds can't starve the line. Each
  waiting check also stands in the wrapper's line from the start. There the
  primary Mac's wrapper gives up once no call ahead has taken a slot for 2
  hours, as when every holder hangs
  ([jubishop/zshrc#911](https://github.com/jubishop/zshrc/issues/911)), while
  the validation line has no limit.
- **Why 30 seconds:** the wrapper gives an interactive call a build slot at
  once, so only the validation slots limit interactive checks. The time keeps
  such a check from giving its slot away just because a loaded Mac starts the
  wrapper slowly.

### Second Mac

[Focused runs](#focused-runs) go there as checks do, by the same rules, through
`LaneRun` in `bin/_ios_lane.py`.

When the Git config key that `testHostConfig` names holds an SSH
destination, a check whose covered files and check scripts match `HEAD` runs
there when one of its lanes is free, or here once it has both a
[validation slot and a build slot](#validation-and-build-slots-together),
whichever comes first. It tries for a lane every 30 seconds through both
waits, until it starts to build here, unless
[lanes are kept](#lanes-for-a-run-put-first) for a run that the user put first.
It pushes the commit to a mirror in
`~/Library/Caches/ios-app-lanes/<testLane>/` on the host and runs that
commit's `bin/check-ios --here` in a checkout there, in the desktop session
under `nice`, inside home-infra's `mac_mini_lane_lock.py`. Output streams
back, the run's evidence folder comes back under `.build/xcode/check/`, and a
pass there that checked the same key with the same toolchain is recorded
here. The check runs here instead, saying why, when the host is unreachable,
has no one at its desktop, refuses commands there, runs another Xcode, lacks
the helper, or is [short of disk space](#the-second-macs-disk-space), and when
the connection fails during a try, or a run there ends without a result. After
that, it tries for no more lanes.

- **Lanes:** the helper sets how many there are and gives any app's check a
  free one, telling it the lane's number and
  [Simulator limit](#slots-and-locks). An app's checks can run in several at
  once, since each lane has a checkout of its own, `lane-<number>`, beside
  the mirror they share.
- **Mirror:** each check pushes to a ref of its own, which later checks delete
  after a week. Pushes and checkouts hold `mirror.lock` shared, and deleting
  refs and `git gc` need it alone, so they wait for a later check while
  another check uses the mirror. When several runs push one new commit at
  once, git can take only the first, so a push that the mirror refuses tries
  again, up to twice, a second apart.
- **Lost connection:** the evidence comes back on the connection that ran the
  check, once it ends. When that connection fails after a run there began, the
  check asks the host for the result over a new one, 10 times in about 5
  minutes. A run that had ended, passed or failed, left its evidence in its
  lane, so it counts and nothing runs again. One that hadn't is stopped by the
  host, and the check starts over, once, in the first lane or slots to free. A
  pass is recorded, and the output says so, only once its evidence is here. On
  2026-12-28 a check that had passed there after 25 minutes was about to run
  whole again here
  ([issue #299](https://github.com/jubishop/project-starter/issues/299)).
- **Open files:** a process there starts with a limit of 256, against
  1,048,576 in an agent's session on the primary Mac, so package tests that
  passed on one failed on the other with `unable to open database file`
  ([issue #272](https://github.com/jubishop/project-starter/issues/272)).
  `bin/check-ios` therefore gives its steps the second number, a soft limit,
  wherever it runs, whatever limit it started with. macOS stops a process
  sooner, at its `kern.maxfilesperproc`: on 2026-12-27, 245,760 files on the
  primary Mac and 122,880 on the second.

#### Lanes for a run put first

The lanes have no line: whichever run tries first once one frees gets it. So
while a run that the user [put first](#slots-and-locks) waits for a lane, no
other run on this Mac tries for one, and that run tries every 5 seconds instead
of every 30, since the lane stands idle until it does. Several put first go in
the order the user put them first
([issue #353](https://github.com/jubishop/project-starter/issues/353)). The
others still take validation and build slots here, and their output names the run
that lanes are kept for.

- **How the others know:** the run holds a ticket in `lane-queue` in
  `~/.cache/ios-app/`, as waiting runs do for validation slots, from when its
  first try finds every lane busy. The ticket names the second Mac, so runs that
  use another go on.
- **When they go on:** once the run's check starts in a lane, it has a build slot
  here, it can no longer use a lane, or it exits or is killed. It keeps its
  ticket through the format check between its two waits, which takes seconds, so
  that no other run takes a lane that frees just then.

#### The second Mac's disk space

A check goes to the second Mac only while its disk has 40 GB free, less the
build output the check's lane already holds, up to 20 GB of it. The output of
a check that runs here instead gives the space free and the limit. It looks
before it tries for a lane, going by the app's fullest one, and again in the
lane it gets, since a wait for one can last hours. A check that its lane
refuses keeps its place in the lines here. A host that reports no free space
gets the check.

- **Why 40 GB:** 20 GB for what a check builds from scratch, since on
  2026-12-28 the largest app's lane held 19 GB, and 20 GB that stay free for a
  check that builds from scratch in the other lane and for the host's own
  services. home-infra's monitor alerts below 40 GB too, and its pruner clears
  idle lanes below 60 GB, so checks stay away only when that wasn't enough.
- **Why at all:** that day the disk had 100 to 540 MB free of its 460 GB, and
  checks kept starting there until one ended with "No space left on device"
  ([issue #294](https://github.com/jubishop/project-starter/issues/294)).

### Tests

`tests/ios_fixture.py` syncs the bundle into a fixture adopter with fake
`xcodebuild`, `xcrun`, `swift`, and `sw_vers`, and
`tests/test_second_mac.py` adds a fake `ssh`, lane lock helper, `sudo`, and
`launchctl` that run the host's side on this Mac, and
`tests/test_build_slot.py` stand-in build wrappers. They cover each command,
the slots and locks, a warning only an earlier build printed, each way to
stop a check or a release's gate, the push gate, and the lanes: a pass and a
failure there, two checks at once, the Simulator limit, the shared mirror, each
refusal, a busy host, a wait for whichever frees first, a lane or a validation
or build slot, a run that the user put first, and a connection lost while the
check runs or as its evidence comes back. `tests/test_test_ios.py` covers
focused runs on both Macs, and `tests/test_more_plans.py` further test plans.

## TestFlight and App Store releases

The bundle syncs five release commands into `bin/`, on
`bin/_app_store_connect.py`, a client of the App Store Connect API that
signs its tokens with `openssl`, and `bin/_ios_release.py`, what they share.
Each command's `--help` gives its steps and options, the adopter page gives
what releasing needs and the
[settings](files/docs/ios-app/README.md#releases), and the
[design record](../../docs/template-design.md#ios-app-release-commands--2026-12-16)
gives what the bundle took from PodHaven and Screenr.

- `bin/testflight`, and its alias `bin/shipit`, releases the next build to
  the TestFlight group, submitting it for Beta App Review when the group is
  external, and with `--add-tester`, `--remove-tester`, or `--testers`
  changes or lists the group's testers instead. While the group has no
  build its testers can install, `--add-tester` adds a person without an
  invitation, since Apple refuses to send one. Each release then invites the
  testers App Store Connect lists as `NOT_INVITED`, but not those it lists as
  `REVOKED`, who left or were removed.
- `bin/appstore` releases the next minor version, or `--release`'s, to the
  App Store for automatic release after approval, replacing an older version
  still pending, and with `--status` only reads App Store Connect. When
  `main` already has an App Store version that no release tag has, it releases
  that one, without a commit, unless `--release` gives a newer one. Its
  receipt in the clone's Git directory lets a repeat resume the release, and
  deleting the receipt abandons it, such as after Apple rejects its build.
  It refuses to release an app whose `appStore` setting is `false`, before it
  reaches Apple or drafts notes.
- `bin/version` prints the version, or sets it in a pushed commit.
- `bin/refresh-testflight` releases a TestFlight-only app again before its newest
  build expires, by [running the others](#refreshing-testflight-builds).

They share these rules:

- A failed `bin/testflight` or `bin/appstore`
  [files an issue](files/docs/ios-app/README.md#a-failed-testflight-release)
  through `tracking` in `bin/_ios_release_issue.py`. Raise `Unready`, in
  `bin/_app_store_connect.py`, for a failure that only the person releasing can
  settle, which files nothing, and `Held` for one that Apple holds up until a
  person acts, which only `bin/testflight` files.
- TestFlight versions have two dots, such as `1.0.1`, and App Store
  versions zero or one, such as `1.1`. A version change is a commit of
  `versionFile` alone, with `versionTrailers`, that `releaseGate` passes
  before it is pushed straight to `main`. Releases start from a clean
  `origin/main`.
- A release runs whole, gate included, in
  [a temporary worktree](#the-release-worktree).
- A release of an app with a server first requires production to have the
  released commit's server changes, as the adopter page
  [describes](files/docs/ios-app/README.md#an-app-with-a-server). With
  `vps-service` enabled, `server_gap` in `bin/_ios_release.py` loads
  `undeployed_change` and `last_deployed_revision` from that bundle's
  `bin/deployment-decision`, since the command itself says only whether a push
  should deploy.
- `llm` drafts the notes from the app commits, those that change
  `checkedPaths` or AppTelemetry's production files other than version
  changes, since the build the testers or the App Store has. In a terminal
  the person releasing uses, edits, or declines them, and `--notes` replaces
  them.
- Builds are numbered after the newest `<tagPrefix><version>b<build>` tag.
  Each archive and its logs go in `.build/xcode/releases/<tag>/`, which keeps
  the newest three. Before the upload, `sentry debug-files upload` sends the
  archive's debug files, and the release stops unless Sentry lists a DWARF
  file for the app's binary and each extension's.
- The upload's export leaves nothing in the user's temporary folder, where
  Xcode ignores `TMPDIR` and by 2026-12-31 had left 4.7 GB
  ([issue #348](https://github.com/jubishop/project-starter/issues/348)).
  `IDEDistributionLogDirectory`, an undocumented Xcode setting, puts its
  `.xcdistributionlogs` in the release's folder. `clear_export` in
  `bin/_ios_release.py` then removes the `XcodeDistPipeline.*` folders the
  export worked in, or moves a failed one's into the release's folder.
  Another setting, `IDEDistributionShouldCleanUpAfterExport`, still left one
  after a success and both after a failure. The logs name only the folder the
  app was packaged in, so the other is known by its creation within a second
  of the logs' own folder. When two exports begin that close together, the
  folders that no log names stay.
- After an upload, the commit is tagged with the notes, the tag is pushed
  with a GitHub release, and the Sentry release `<bundleId>@<version>+<build>`,
  the name AppTelemetry reports, lists the commits since the newest earlier
  tag whose release lists commits, or since the previous tag when none does.
  So a build whose listing failed, then distributed with
  `bin/testflight --distribute-only` or left for a fresh build, has its
  commits on the next release. An upload receipt in the clone's Git
  directory lets a retry tag and finish an upload a failure left untagged,
  so no retry uploads again, and one lock there lets one release command run
  at a time.
- With `buildSecrets`, the archive gets the file's `NAME=value` lines as
  build settings through an xcconfig that lives under `.build/` only for the
  archive. The file must sit outside the repository or be ignored and
  untracked, and a value with `$`, whitespace, or a final backslash, which
  Xcode would alter, is refused. `xcodebuild` prints each setting an xcconfig
  holds and records it in its derived data, so the release's logs and errors
  show a secret's name, such as `<APP_KEY>`, wherever its value would appear,
  and the derived data goes as soon as the archive ends, even when it fails
  or when Ctrl-C, a SIGTERM, or a closed terminal stops the release. The
  archived app still holds each value its own settings use.

### The release worktree

`bin/testflight` and `bin/appstore` check that the checkout is clean, then run
themselves again from a temporary worktree of its commit, through `restart` in
`bin/_ios_release_worktree.py`. Until then, they archived in the checkout and
refused to upload once its `HEAD` had moved, so on 2026-12-30 another session's
documentation commit stopped a release whose archive had succeeded
([jubishop/screenr#1156](https://github.com/jubishop/screenr/issues/1156)).

- **The whole release moves, not only its archive,** since a change to the
  checkout during the gate could fail it, or have it pass other code than the
  release ships. The cost is a gate without an earlier build to start from, when no
  recorded pass covers the commit, as after a version change.
- **What the release leaves goes to the checkout it started from:** its archives and
  logs directly, and `bin/check-ios`'s evidence through a link in the worktree.
  A `buildSecrets` file with a relative path is read there too. The worktree gets
  nothing else that Git ignores: a release that needs such a file depends on
  something no commit records.
- **The checkout then moves on to a version change** that the release committed, as
  if the release had run there, unless its commit or branch changed meanwhile.
- **The upload still requires the archive's files to be the commit's,** which only
  the build itself can now break.
- **The lock and worktree are in `~/.cache/ios-app/release/`,** named for the bundle
  ID, so one release of an app runs at a time on a Mac and the next one removes
  what a killed one left. The command in the worktree holds the lock too, so nothing
  removes the worktree while a killed release's command goes on. It also takes the
  clone's release lock, which `bin/version` shares.
- **`bin/testflight --distribute-only`, `bin/appstore --status`, and the tester
  options** run in the checkout, since they build nothing.

### Refreshing TestFlight builds

`bin/refresh-testflight` is the app-neutral part of the job that Health Bridge
ran for itself
([issue #267](https://github.com/jubishop/project-starter/issues/267)), with
that job's choices: 15 days, a temporary worktree of `origin/main`, the next
patch version when that commit has a TestFlight tag, and a day for Apple to
process a newer build.

- **The caller keeps the rest:** the schedule, a time limit, launchd's `PATH`,
  the App Store Connect key, and alerts. A failure is status 1, and a build that
  nobody has installed is status 3, so it can tell them apart.
- **An app without any build is left alone,** since a person should decide on its
  first.
- **Its lock and worktree are its own,** in `~/.cache/ios-app/refresh-testflight/`,
  though made and removed as [a release's](#the-release-worktree) are, since it
  takes the lock before it knows whether a build is due, so that two refreshes
  never both release. `bin/version` and `bin/testflight` then run in that worktree.
- **Its notes are fixed,** since `llm` drafts them only from a build still in
  testing, and nobody would see them first.

### Release tests

`tests/release_fixture.py` syncs the bundle into a fixture adopter with a
bare origin, fake `xcodebuild`, `dwarfdump`, `sentry`, `gh`, and `llm`, and
`tests/asc_fake.py`, a fake App Store Connect that checks each token's
signature. `tests/test_testflight.py`, `tests/test_appstore.py`, and
`tests/test_refresh_testflight.py` run the commands, and each module fails
unless its tests reach the fake's routes for its commands.
`tests/test_server_deployed.py` runs them for an app with a server, in an adopter
that also enables `vps-service` and in one with its own `bin/undeployed-change`.
