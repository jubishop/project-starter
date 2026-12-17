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
