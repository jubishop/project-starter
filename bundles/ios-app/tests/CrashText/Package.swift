// swift-tools-version: 6.4

import PackageDescription

// A program that crashes with text in it and sends the crash through AppTelemetry. crash_text.py,
// beside this folder, builds it for the Mac, runs it, and reads what it sent.
let package = Package(
  name: "CrashText",
  platforms: [.macOS(.v26)],
  dependencies: [
    .package(path: "../../files/Packages/AppTelemetry"),
    // Any version 9: AppTelemetry's exact pin decides which, so Dependabot can move that pin alone.
    .package(url: "https://github.com/getsentry/sentry-cocoa.git", from: "9.0.0"),
  ],
  targets: [
    .executableTarget(
      name: "CrashText",
      dependencies: [
        "Crashes",
        .product(name: "AppTelemetry", package: "AppTelemetry"),
        .product(name: "Sentry", package: "sentry-cocoa"),
      ],
      swiftSettings: [.treatAllWarnings(as: .error)]
    ),
    .target(name: "Crashes"),
  ],
  swiftLanguageModes: [.v6]
)
