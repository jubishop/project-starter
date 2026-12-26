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

// The tests of what an app's phone runs.
let package = Package(
  name: "AppSyncPhoneTests",
  platforms: [.iOS(.v26), .macOS(.v26)],
  dependencies: [
    .package(path: "../../files/Packages/AppSync"),
    .package(path: "../../files/Packages/AppSyncPhone"),
    .package(path: "../SampleApps"),
    .package(path: "../SamplePhones"),
    .package(url: "https://github.com/groue/GRDB.swift.git", from: "7.12.1"),
  ],
  targets: [
    .testTarget(
      name: "AppSyncPhoneTests",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncPhone", package: "AppSyncPhone"),
        .product(name: "SampleApps", package: "SampleApps"),
        .product(name: "SamplePhones", package: "SamplePhones"),
        .product(name: "GRDB", package: "GRDB.swift"),
      ],
      swiftSettings: swiftSettings
    )
  ],
  swiftLanguageModes: [.v6]
)
