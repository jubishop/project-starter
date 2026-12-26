// swift-tools-version: 6.4

import PackageDescription

let swiftSettings: [SwiftSetting] = [
  .defaultIsolation(nil),
  .strictMemorySafety(),
  .treatAllWarnings(as: .error),
  .enableUpcomingFeature("ExistentialAny"),
  .enableUpcomingFeature("MemberImportVisibility"),
  .enableUpcomingFeature("NonisolatedNonsendingByDefault"),
  .enableUpcomingFeature("InferIsolatedConformances"),
]

// The tests of phones and a server running together, which cover the harness too. They run only on
// the Mac, as an app's own harness does.
let package = Package(
  name: "AppSyncHarnessTests",
  platforms: [.macOS(.v26)],
  dependencies: [
    .package(path: "../../files/Packages/AppSync"),
    .package(path: "../../files/Packages/AppSyncHarness"),
    .package(path: "../../files/Packages/AppSyncPhone"),
    .package(path: "../../files/Packages/AppSyncServer"),
    .package(path: "../SampleApps"),
    .package(path: "../SamplePhones"),
    .package(url: "https://github.com/groue/GRDB.swift.git", from: "7.12.1"),
    .package(url: "https://github.com/vapor/sqlite-nio.git", from: "1.13.3"),
  ],
  targets: [
    .testTarget(
      name: "AppSyncHarnessTests",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncHarness", package: "AppSyncHarness"),
        .product(name: "AppSyncPhone", package: "AppSyncPhone"),
        .product(name: "AppSyncServer", package: "AppSyncServer"),
        .product(name: "SampleApps", package: "SampleApps"),
        .product(name: "SamplePhones", package: "SamplePhones"),
        .product(name: "GRDB", package: "GRDB.swift"),
        .product(name: "SQLiteNIO", package: "sqlite-nio"),
      ],
      swiftSettings: swiftSettings
    )
  ],
  swiftLanguageModes: [.v6]
)
