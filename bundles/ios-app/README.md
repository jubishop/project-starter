# ios-app bundle

Shared tooling and Swift code for iOS apps built with Xcode and Swift
packages. An adopter enables it with `bin/sync --bundle ios-app`, as
[bundles](../../docs/releases.md#bundles) describes. This page records the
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
  `files/`, but not the test package's, which is committed.

[Its test](tests/test_gitignore.py) syncs the bundle into a fixture adopter
and checks which output and source files Git then lists as untracked.

## Sentry intake and triage

The bundle syncs the daily Sentry intake workflow, `bin/snissue`,
`bin/snfeedback`, the `analyze-sentry-issue` and `analyze-sentry-feedback`
skills, and their helpers, which its `sentry*` settings configure. The
[helpers' README](files/.agents/scripts/sentry-cli/README.md) gives an
adopter's setup, and the
[design record](../../docs/template-design.md#ios-app-sentry-intake-and-triage--2026-12-16)
gives its choices. [Its tests](tests/test_sentry.py) run an adopter's copies
against fake `sentry`, `gh`, and `claude` commands and a fake Sentry API.

## AppTelemetry

`files/Packages/AppTelemetry` syncs to `Packages/AppTelemetry`, and its
[README](files/Packages/AppTelemetry/README.md), which syncs with it, records
its choices. `bundle.json` marks its `Package.swift` and sources as production
files. [`tests/test-swift`](tests/test-swift) runs its tests, in
`tests/AppTelemetryTests`, for iOS in the Simulator, as
[validation](../../docs/validation.md#swift-package-tests) describes.

## Swift checks and the second-Mac lane

The bundle syncs `.swift-format`, the identical rules PodHaven and Screenr
kept, and four commands into `bin/`, which its other settings configure;
each command's docstring gives its options. The
[design record](../../docs/template-design.md#ios-app-swift-checks-and-second-mac-lane--2026-12-16)
gives the choices, such as what the bundle took from each app.

- `bin/format-swift` formats the Swift files Git lists under `lintRoots`, and
  with `--check` reports each difference once and fails.
- `bin/check-swift-results` fails a result bundle on any build error,
  warning, or analyzer warning; a warning line in its build log; a test run
  that didn't pass, passed no test, or skipped one; a runtime warning; or a
  runtime diagnostic, such as the Main Thread Checker's, in the tests'
  output.
- `bin/check-ios` runs the format check, each package's tests, a Release
  build for the Simulator, and the test plan on each destination: a
  Simulator of the newest iPhone or iPad that it creates on the newest iOS
  runtime and deletes, or My Mac with the display awake. It fails on any warning or skipped test, and stops a
  step past its time limit or silent for 15 minutes.
- `bin/pre-push-ios` refuses a push whose checked files no recorded pass
  covers, at once, without running the check.

### Settings

An adopter records these in `.project-starter.json` under `bundles.ios-app`,
as [bundle settings](../../docs/releases.md#bundle-settings) describes.
`_ios_app.py` checks their form and names each wrong one, and the release
commands share `project` and `scheme`.

| Setting | What it holds |
| --- | --- |
| `project` | The Xcode project's path, such as `ios/App.xcodeproj` |
| `scheme` | The app's shared scheme |
| `testPlan` | The scheme's test plan that `bin/check-ios` runs |
| `destinations` | Where the test plan runs: `iPhone`, `iPad`, or `My Mac`, each at most once |
| `packageTests` | Swift package folders whose tests run with `swift test` on the Mac; may be `[]` |
| `lintRoots` | Folders whose Swift files `bin/format-swift` formats and checks |
| `checkedPaths` | Git pathspecs, magic included, of the files a pass covers |
| `testHostConfig` | The Git config key that holds the second Mac's SSH destination, such as `app.testHost` |
| `testLane` | The adopter's lane in home-infra's lane lock helper on the second Mac |

### Evidence

Each run keeps its logs, result bundles, and `run.json` report in a folder
under `.build/xcode/check/`, and `bin/check-ios` keeps the newest three. A
pass on a checkout whose checked files and `.project-starter.json` match
`HEAD` is recorded in `ios-app-checks/` in the clone's Git directory, for 7
days. Its key covers the commit's checked files, `.swift-format`, and the
settings the check reads, from `project` to `checkedPaths` in the table, for
the selected Xcode, and the macOS version too when a destination is My Mac.
So a change outside the checked files, such as to docs, the Sentry
settings, or the bundle's own scripts, keeps the pass. `--reuse` skips a
recorded check, and `--verify` with `--revision` lets a release command
require a pass for the exact commit it ships.

### Slots and locks

- **Validation slots:** a check on this Mac holds one of
  `IOS_APP_VALIDATION_SLOTS`, 2 by default, for its whole run. Every
  `ios-app` adopter on the Mac shares them in `~/.cache/ios-app/`, since
  they share its cores. Waiting runs take slots in the order they began
  waiting, and a command inside a slot's holder, such as a check that the
  adopter's `bin/check-application` starts while holding one, reuses its
  slot.
- **My Mac test lock:** one My Mac test run at a time on the Mac, with
  `caffeinate` keeping the display awake, since UIKit on the Mac backgrounds
  every scene while the displays sleep.
- **Checkout lock:** one check at a time per checkout, since checks share its
  derived data.

### Second Mac

When the Git config key that `testHostConfig` names holds an SSH
destination, a check whose checked files and check scripts match `HEAD` runs
there when its lane is free, or here once a slot frees, whichever comes
first. It pushes the commit to a mirror in
`~/Library/Caches/ios-app-lanes/<testLane>/` on the host and runs that
commit's `bin/check-ios --here` in a checkout there, in the desktop session
under `nice`, inside home-infra's `mac_mini_lane_lock.py`, which must list
`testLane`. Output streams back, the run's evidence folder comes back under
`.build/xcode/check/`, and a pass there that checked the same key with the
same toolchain is recorded here. The check runs here instead, saying why,
when the host is unreachable, has no one at its desktop, refuses commands
there, runs another Xcode, or another macOS for My Mac, or lacks the helper
or the lane, and when the connection fails mid-run.

### Adopting

Besides recording the settings, an adopter:

- Runs `bin/pre-push-ios "$@"` from its `bin/pre-push-application`, passing
  Git's standard input on, so its pushes need a pass.
- Runs `bin/check-ios --reuse` from its `bin/check-application`, or
  otherwise runs `bin/check-ios` before it pushes.
- Sets the Git config value `testHostConfig` names to use a second Mac, once
  home-infra's helper lists its `testLane`.

### Tests

`tests/ios_fixture.py` syncs the bundle into a fixture adopter with fake
`xcodebuild`, `xcrun`, `swift`, `sw_vers`, and `caffeinate`, and
`tests/test_second_mac.py` adds a fake `ssh`, lane lock helper, `sudo`, and
`launchctl` that run the host's side on this Mac. They cover each command,
the slots and locks, the push gate, and the lane: a pass and a failure
there, each refusal, a busy lane, a wait for whichever frees first, and a
lost connection.
