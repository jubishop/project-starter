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

  // Otherwise it chooses among the few drawings that come closest.
  @Test func theModelChoosesAmongTheClosestDrawings() async throws {
    let model = FakeArtModel(
      products: ["Farm milk": "fresh milk"],
      choices: ["Farm milk": "milk"]
    )
    let picks = try await ArtPicker(catalog: try clipArt(), model: model).picks(for: "Farm milk")
    #expect(picks.match?.key == "milk")
    #expect(model.asked == ["Farm milk", "Farm milk"])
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
      choices: ["Acme Rolls": "paper-towels"]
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
