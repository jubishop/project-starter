// swift-tools-version: 6.4

import PackageDescription

// The AppTelemetry package's tests, which stay in Project Starter while the package syncs into apps.
let package = Package(
  name: "AppTelemetryTests",
  platforms: [.iOS(.v26), .macOS(.v26)],
  dependencies: [
    .package(path: "../../files/Packages/AppTelemetry"),
    // Any version 9: AppTelemetry's exact pin decides which, so Dependabot can move that pin alone.
    .package(url: "https://github.com/getsentry/sentry-cocoa.git", from: "9.0.0"),
  ],
  targets: [
    .testTarget(
      name: "AppTelemetryTests",
      dependencies: [
        .product(name: "AppTelemetry", package: "AppTelemetry"),
        .product(name: "Sentry", package: "sentry-cocoa"),
      ],
      swiftSettings: [
        .defaultIsolation(nil),
        .strictMemorySafety(),
        .treatAllWarnings(as: .error),
        .enableUpcomingFeature("ExistentialAny"),
        .enableUpcomingFeature("MemberImportVisibility"),
        .enableUpcomingFeature("NonisolatedNonsendingByDefault"),
        .enableUpcomingFeature("InferIsolatedConformances"),
      ]
    )
  ],
  swiftLanguageModes: [.v6]
)
