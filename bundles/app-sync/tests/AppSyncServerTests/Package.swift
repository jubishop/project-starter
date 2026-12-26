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

// The tests of what runs on Linux too: the package both sides share, and the server's. Its programs
// are the sample apps' servers, which smoke-samples builds and runs as an adopter does its own.
let package = Package(
  name: "AppSyncServerTests",
  platforms: [.macOS(.v26)],
  dependencies: [
    .package(path: "../../files/Packages/AppSync"),
    .package(path: "../../files/Packages/AppSyncServer"),
    .package(path: "../SampleApps"),
    .package(url: "https://github.com/hummingbird-project/hummingbird.git", from: "2.29.0"),
    .package(url: "https://github.com/vapor/sqlite-nio.git", from: "1.13.3"),
    .package(url: "https://github.com/apple/swift-http-types.git", from: "1.9.0"),
    .package(url: "https://github.com/apple/swift-nio.git", from: "2.106.1"),
    .package(url: "https://github.com/swift-server/swift-service-lifecycle.git", from: "2.13.0"),
  ],
  targets: [
    .executableTarget(
      name: "chores-server",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncServer", package: "AppSyncServer"),
        .product(name: "SampleApps", package: "SampleApps"),
      ],
      swiftSettings: swiftSettings
    ),
    .executableTarget(
      name: "market-server",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncServer", package: "AppSyncServer"),
        .product(name: "SampleApps", package: "SampleApps"),
      ],
      swiftSettings: swiftSettings
    ),
    .testTarget(
      name: "AppSyncTests",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "SampleApps", package: "SampleApps"),
      ],
      swiftSettings: swiftSettings
    ),
    .testTarget(
      name: "AppSyncServerTests",
      dependencies: [
        .product(name: "AppSync", package: "AppSync"),
        .product(name: "AppSyncServer", package: "AppSyncServer"),
        .product(name: "SampleApps", package: "SampleApps"),
        .product(name: "Hummingbird", package: "hummingbird"),
        .product(name: "HummingbirdTesting", package: "hummingbird"),
        .product(name: "SQLiteNIO", package: "sqlite-nio"),
        .product(name: "HTTPTypes", package: "swift-http-types"),
        .product(name: "NIOCore", package: "swift-nio"),
        .product(name: "ServiceLifecycleTestKit", package: "swift-service-lifecycle"),
      ],
      swiftSettings: swiftSettings
    ),
  ],
  swiftLanguageModes: [.v6]
)
