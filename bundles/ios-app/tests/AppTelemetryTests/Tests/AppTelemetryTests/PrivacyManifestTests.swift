import Foundation
import Testing

struct PrivacyManifestTests {
  private final class BuiltHere {}

  // Xcode makes an app's privacy report from the manifests its build holds.
  @Test func aBuildThatUsesThePackageHoldsItsPrivacyManifest() throws {
    let resources = try #require(
      Bundle(for: BuiltHere.self)
        .url(
          forResource: "AppTelemetry_AppTelemetry",
          withExtension: "bundle"
        )
    )
    let manifest = try #require(
      Bundle(url: resources)?.url(forResource: "PrivacyInfo", withExtension: "xcprivacy")
    )
    let contents = try NSDictionary(contentsOf: manifest, error: ())
    let types = contents["NSPrivacyAccessedAPITypes"] as? [[String: Any]]
    #expect(
      types?.map { $0["NSPrivacyAccessedAPIType"] as? String } == [
        "NSPrivacyAccessedAPICategoryFileTimestamp"
      ]
    )
  }
}
