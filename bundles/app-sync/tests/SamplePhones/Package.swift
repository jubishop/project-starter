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

// The sample apps' databases on a phone, which the tests of the phone's package and of the harness
// share.
let package = Package(
  name: "SamplePhones",
  platforms: [.iOS(.v26), .macOS(.v26)],
  products: [
    .library(name: "SamplePhones", targets: ["SamplePhones"])
  ],
  dependencies: [
    .package(path: "../../files/Packages/AppSync"),
    .package(path: "../../files/Packages/AppSyncPhone"),
    .package(path: "../SampleApps"),
    .package(url: "https://github.com/groue/GRDB.swift.git", from: "7.12.1"),
  ],
  targets: [
    .target(
      name: "SamplePhones",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncPhone", package: "AppSyncPhone"),
        .product(name: "SampleApps", package: "SampleApps"),
        .product(name: "GRDB", package: "GRDB.swift"),
      ],
      swiftSettings: swiftSettings
    )
  ],
  swiftLanguageModes: [.v6]
)
