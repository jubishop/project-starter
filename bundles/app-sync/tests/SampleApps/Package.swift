// swift-tools-version: 6.4

import PackageDescription

// The definitions of two made-up apps, which every test package here runs its tests on.
let package = Package(
  name: "SampleApps",
  platforms: [.iOS(.v26), .macOS(.v26)],
  products: [
    .library(name: "SampleApps", targets: ["SampleApps"])
  ],
  dependencies: [
    .package(path: "../../files/Packages/AppSync")
  ],
  targets: [
    .target(
      name: "SampleApps",
      dependencies: [.product(name: "AppSync", package: "AppSync")],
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
