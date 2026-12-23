import Foundation
import Synchronization

@testable import ClipArt

// The catalog apps ship.
func clipArt() throws -> ClipArtCatalog {
  let bundle = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "../../../..")
  let catalog = bundle.standardized.appending(path: "files/Packages/ClipArt/catalog.json")
  return try ClipArtCatalog(contentsOf: catalog)
}

// A model that knows only the products and choices the test gives it, and records what it is asked.
final class FakeArtModel: ArtModel {
  let isAvailable = true
  private let products: [String: String]
  // The key of the drawing it chooses for each name.
  private let choices: [String: String]
  // The names it says are not what their last words name.
  private let misleading: Set<String>
  private let questions = Mutex<[String]>([])

  init(
    products: [String: String] = [:],
    choices: [String: String] = [:],
    misleading: Set<String> = []
  ) {
    self.products = products
    self.choices = choices
    self.misleading = misleading
  }

  // The names it was asked about, a question each.
  var asked: [String] { questions.withLock { $0 } }

  func product(named name: String) async throws -> String? {
    questions.withLock { $0.append(name) }
    return products[name]
  }

  func isKind(_ name: String, of term: String, shownBy drawing: ClipArtCatalog.Drawing) -> Bool {
    questions.withLock { $0.append("\(name): \(term)?") }
    return !misleading.contains(name)
  }

  func choice(
    for name: String,
    product: String?,
    among candidates: [ClipArtCatalog.Drawing]
  ) async throws -> ClipArtCatalog.Drawing? {
    questions.withLock { $0.append(name) }
    return candidates.first { $0.key == choices[name] }
  }
}

// The least an app's model must do.
struct PlainArtModel: ArtModel {
  let isAvailable = true

  func product(named name: String) -> String? { nil }

  func choice(
    for name: String,
    product: String?,
    among candidates: [ClipArtCatalog.Drawing]
  ) -> ClipArtCatalog.Drawing? { nil }
}
