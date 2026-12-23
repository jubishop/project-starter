import Testing

@testable import ClipArt

struct ArtPickerTests {
  @Test func aListedNameNeedsNoModel() async throws {
    let model = FakeArtModel()
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: "oat milk")
    #expect(picks.match?.key == "oat-milk")
    #expect(picks.closest.first?.key == "oat-milk")
    #expect(picks.closest.contains { $0.key == "milk" })
    #expect(picks.closest.count == ArtPicker.closestLimit)
    #expect(model.asked.isEmpty)
  }

  // The model says what a brand is, which the catalog lists.
  @Test func aProductTheCatalogListsIsAMatch() async throws {
    let model = FakeArtModel(products: ["Acme Fizz": "soda"])
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: "Acme Fizz")
    #expect(picks.match?.key == "soda")
    #expect(picks.closest.first?.key == "soda")
    #expect(model.asked == ["Acme Fizz"])
  }

  // Flavors and varieties come first in a name, and what the item is comes last.
  @Test(arguments: [
    ("Honey nut cereal", "cereal", "cereal"), ("Blueberry scones", "scones", "scones"),
    ("Chipotle mayo", "mayonnaise", "mayo"), ("Peach iced tea", "iced-tea", "iced tea"),
  ])
  func aNameEndingInAListedOneIsThatOnceTheModelAgrees(
    name: String,
    key: String,
    term: String
  ) async throws {
    let model = FakeArtModel(products: [name: name])
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: name)
    #expect(picks.match?.key == key)
    #expect(picks.closest.first?.key == key)
    #expect(model.asked == [name, "\(name): \(term)?"])
  }

  @Test func aNameWhoseEndingMisleadsIsNoMatch() async throws {
    let model = FakeArtModel(misleading: ["Measuring cups"])
    let picks = try await ArtPicker(catalog: try clipArt(), model: model)
      .picks(for: "Measuring cups")
    #expect(picks.match == nil)
    #expect(model.asked == ["Measuring cups", "Measuring cups: cups?", "Measuring cups"])
  }

  // An app's own model needn't judge endings.
  @Test func aModelTrustsEndingsUnlessItSaysOtherwise() async throws {
    let picks = try await ArtPicker(catalog: try clipArt(), model: PlainArtModel())
      .picks(for: "Garlic naan")
    #expect(picks.match?.key == "naan")
  }

  // Otherwise it chooses among the few drawings that come closest.
  @Test func theModelChoosesAmongTheClosestDrawings() async throws {
    let model = FakeArtModel(
      products: ["Milk from a farm": "fresh milk"],
      choices: ["Milk from a farm": "milk"]
    )
    let picks = try await ArtPicker(catalog: try clipArt(), model: model)
      .picks(for: "Milk from a farm")
    #expect(picks.match?.key == "milk")
    #expect(model.asked == ["Milk from a farm", "Milk from a farm"])
  }

  @Test func withoutAConfidentMatchItStillOffersTheClosest() async throws {
    let model = FakeArtModel(products: ["Milk frother": "milk frother"])
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: "Milk frother")
    #expect(picks.match == nil)
    #expect(picks.closest.contains { $0.key == "milk" })
  }

  // An app that tracks expiration dates never gets, or offers, a drawing of something else.
  @Test func theExpiringSetPicksOnlyWhatExpires() async throws {
    let expiring = try clipArt().expiring
    let model = FakeArtModel(
      products: ["Acme Rolls": "paper towels", "Acme Pops": "ice pops"],
      choices: ["Acme Rolls": "paper-towels"],
      misleading: ["Acme Rolls"]
    )
    let picker = ArtPicker(catalog: expiring, model: model)
    let rolls = try await picker.picks(for: "Acme Rolls")
    #expect(rolls.match == nil)
    #expect(rolls.closest.allSatisfy { $0.expires })
    #expect(try await picker.picks(for: "Acme Pops").match?.key == "ice-pops")
  }

  @Test func nothingCloseIsNoMatch() async throws {
    let model = FakeArtModel()
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: "Screwdriver")
    #expect(picks == ArtPicks(match: nil, closest: []))
    #expect(model.asked == ["Screwdriver"])
  }
}
