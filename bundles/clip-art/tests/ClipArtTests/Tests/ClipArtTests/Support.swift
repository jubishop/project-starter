import Foundation
import Synchronization
import Testing

@testable import ClipArt

// The catalog an app that takes these sets ships, joined from theirs as bin/sync does it. Groceries
// and Pantry Dates take the default two.
func clipArt(
  _ sets: [String] = ["groceries", "household"],
  fallback: String? = nil
) throws -> ClipArtCatalog {
  let bundle = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "../../../..")
    .standardized
  func part(_ path: String) throws -> [String: Any] {
    let file = bundle.appending(path: path).appending(path: "Packages/ClipArt/catalog.json")
    let json = try JSONSerialization.jsonObject(with: Data(contentsOf: file))
    return try #require(json as? [String: Any])
  }
  var catalog = try part("files")
  for set in sets {
    catalog.merge(try part("choices/sets/\(set)")) { held, new in
      guard let held = held as? [[String: Any]], let new = new as? [[String: Any]] else {
        return held
      }
      // A category that both have keeps its last place.
      let keys = Set(new.compactMap { $0["key"] as? String })
      return held.filter { !keys.contains($0["key"] as? String ?? "") } + new
    }
  }
  return try ClipArtCatalog(
    json: JSONSerialization.data(withJSONObject: catalog),
    fallback: fallback
  )
}

// A model that knows only the products and choices the test gives it, and records what it is asked.
final class FakeArtModel: ArtModel {
  let isAvailable = true
  private let products: [String: String]
  // The key of the drawing it chooses for each name.
  private let choices: [String: String]
  // The terms it says each name is a kind of. It trusts the ending of a name that isn't here.
  private let kinds: [String: Set<String>]
  private let questions = Mutex<[String]>([])

  init(
    products: [String: String] = [:],
    choices: [String: String] = [:],
    kinds: [String: Set<String>] = [:]
  ) {
    self.products = products
    self.choices = choices
    self.kinds = kinds
  }

  // The names it was asked about, a question each.
  var asked: [String] { questions.withLock { $0 } }

  func product(named name: String) async throws -> String? {
    questions.withLock { $0.append(name) }
    return products[name]
  }

  func isKind(_ name: String, of term: String, shownBy drawing: ClipArtCatalog.Drawing) -> Bool {
    questions.withLock { $0.append("\(name): \(term)?") }
    return kinds[name]?.contains(term) ?? ClipArtCatalog.ends(name, in: term)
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

// A model that takes every name for soda on a shopping list, and for trash bags elsewhere.
struct FittedArtModel: ArtModel {
  let isAvailable = true
  private var isShopping = false

  func fitting(_ catalog: ClipArtCatalog) -> Self {
    var fitted = self
    fitted.isShopping = catalog.isShopping
    return fitted
  }

  func product(named name: String) -> String? { isShopping ? "soda" : "trash bags" }

  func choice(
    for name: String,
    product: String?,
    among candidates: [ClipArtCatalog.Drawing]
  ) -> ClipArtCatalog.Drawing? { nil }
}
