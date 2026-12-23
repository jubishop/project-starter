// swift-tools-version: 6.4

import PackageDescription

// The ClipArt package's tests, which stay in Project Starter while the package syncs into apps.
let package = Package(
  name: "ClipArtTests",
  platforms: [.iOS(.v27), .macOS(.v27)],
  dependencies: [
    .package(path: "../../files/Packages/ClipArt")
  ],
  targets: [
    .testTarget(
      name: "ClipArtTests",
      dependencies: [
        .product(name: "ClipArt", package: "ClipArt")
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
