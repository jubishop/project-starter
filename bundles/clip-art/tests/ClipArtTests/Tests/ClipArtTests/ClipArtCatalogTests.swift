import Foundation
import Testing

@testable import ClipArt

struct ClipArtCatalogTests {
  @Test func readsTheCatalogGroceriesAndPantryDatesShip() throws {
    let catalog = try clipArt()
    #expect(catalog.fallback.key == "grocery-bag")
    #expect(catalog.categories.first?.name == "Produce")
    #expect(catalog.categories.allSatisfy { !$0.drawings.isEmpty })
    for drawing in catalog.categories.flatMap(\.drawings) {
      #expect(catalog.drawing(drawing.key) == drawing)
    }
  }

  // A category that several sets have, such as Other, has the drawings of each.
  @Test func setsShareACategory() throws {
    let other = try #require(try clipArt().categories.last)
    #expect(other.name == "Other")
    #expect(other.drawings.map(\.key) == ["flowers", "greeting-cards", "grocery-bag"])
  }

  @Test func anAppHasOnlyItsSets() throws {
    let catalog = try clipArt(["household"], fallback: "sponges")
    #expect(catalog.categories.first?.name == "Household")
    #expect(catalog.named("paper towels")?.key == "paper-towels")
    #expect(catalog.named("apples") == nil)
    #expect(catalog.search("apples").isEmpty)
    #expect(catalog.drawing("apples").key == "sponges")
  }

  // An app can name its own fallback, and must when none of its sets does.
  @Test func theFallbackIsTheAppsOrElseItsSets() throws {
    #expect(try clipArt(["household", "groceries"]).fallback.key == "grocery-bag")
    #expect(try clipArt(["universal", "household"]).fallback.key == "checklist")
    let catalog = try clipArt(fallback: "flowers")
    #expect(catalog.fallback.key == "flowers")
    #expect(catalog.expiring.fallback.key == "flowers")
    #expect(throws: ClipArtCatalog.Failure.noFallback) { try clipArt(["household"]) }
    #expect(throws: ClipArtCatalog.Failure.missingFallback("grocery-bag")) {
      try clipArt(["household"], fallback: "grocery-bag")
    }
  }

  @Test func onlyTheGroceriesSetIsForShoppingLists() throws {
    #expect(try clipArt().isShopping)
    #expect(try clipArt().expiring.isShopping)
    #expect(try !clipArt(["household"], fallback: "sponges").isShopping)
  }

  // An item has no art until one is picked, and a newer build may name a drawing this one lacks.
  @Test(arguments: ["", "a-drawing-only-a-newer-build-has"])
  func unknownArtShowsTheGroceryBag(key: String) throws {
    let catalog = try clipArt()
    #expect(catalog.drawing(key) == catalog.fallback)
  }

  @Test(arguments: [
    ("apple", "apples"), ("Honeycrisp", "apples"), ("jalapeno", "jalapenos"),
    ("tomat cher", "cherry-tomatoes"), ("scallion", "green-onions"),
  ])
  func searchFindsDrawingsByNameAndSynonym(query: String, key: String) throws {
    let found = try clipArt().search(query).flatMap(\.drawings).map(\.key)
    #expect(found.contains(key))
    #expect(found.count < 40)
  }

  @Test func searchFindsAWholeCategory() throws {
    let catalog = try clipArt()
    let dairy = try #require(catalog.categories.first { $0.name == "Dairy and eggs" })
    #expect(catalog.search("dairy").first { $0.key == dairy.key } == dairy)
  }

  @Test func anEmptySearchShowsEverythingAndAnUnknownOneNothing() throws {
    let catalog = try clipArt()
    #expect(catalog.search("  ") == catalog.categories)
    #expect(catalog.search("screwdriver").isEmpty)
  }

  @Test(arguments: [
    ("milk", "milk"), (" MILK ", "milk"), ("Apple", "apples"), ("jalapeno", "jalapenos"),
    ("Lightbulb", "light-bulbs"), ("cherry tomato", "cherry-tomatoes"), ("gala", "apples"),
  ])
  func namesMatchWhateverTheirCaseAccentsSpacingAndPlurals(text: String, key: String) throws {
    #expect(try clipArt().named(text)?.key == key)
  }

  // Without their plurals, roses and mints are another drawing's names, a wine and an herb.
  @Test(arguments: [
    ("Roses", "flowers"), ("Rose", "white-wine"), ("Mints", "mints"), ("Mint", "mint"),
    ("ROSÉS", "flowers"), ("rosé", "white-wine"),
  ])
  func aNameListedWithItsPluralComesBeforeOneWithout(text: String, key: String) throws {
    #expect(try clipArt().named(text)?.key == key)
  }

  // Their last words alone name another drawing, such as orange juice, baby food, or dinner rolls.
  @Test(arguments: [
    ("Lemon juice", "lemons"), ("Pumpkin puree", "pumpkins"), ("Ginger beer", "soda"),
    ("Sunflower butter", "almond-butter"), ("Fruit cups", "canned-fruit"),
    ("Hamburger rolls", "hamburger-buns"), ("Swiss rolls", "cake"), ("Vitamin gummies", "vitamins"),
  ])
  func foodsWithAMisleadingLastWordAreListedWhole(text: String, key: String) throws {
    #expect(try clipArt().named(text)?.key == key)
  }

  // Asked to choose, the on-device model finds none of these, or another food, such as dried berries.
  @Test(arguments: [
    ("Caesar salad", "salad-mix"), ("Garden salad", "salad-mix"), ("Candy canes", "candy"),
    ("Cat treats", "cat-food"), ("Mixed berries", "frozen-berries"),
    ("Cheese spread", "cream-cheese"), ("Potato salad", "potatoes"), ("Shrimp cocktail", "shrimp"),
    ("Strawberry shortcake", "cake"),
  ])
  func everydayNamesTheModelMissesAreListedWhole(text: String, key: String) throws {
    #expect(try clipArt().named(text)?.key == key)
  }

  @Test(arguments: ["", "...", "screwdriver", "milk crate", "grocery bag"])
  func namesNoDrawingShowsMatchNothing(text: String) throws {
    #expect(try clipArt().named(text) == nil)
  }

  // The longest name or synonym that ends the text wins, whatever its case and plurals.
  @Test(arguments: [
    ("peanut butter dog treats", "dog-treats", "dog treats"),
    ("Lime Tortilla Chip", "tortilla-chips", "tortilla chip"),
    ("sour cream potato chips", "potato-chips", "potato chips"),
    ("Tomato Basil Soup", "canned-soup", "soup"), ("Red roses", "flowers", "roses"),
    ("Sparkling rose", "white-wine", "rose"),
  ])
  func endingFindsWhatANameEndsIn(text: String, key: String, term: String) throws {
    let ending = try #require(try clipArt().ending(text))
    #expect(ending.drawing.key == key)
    #expect(ending.term == term)
  }

  // So does the longest that begins it.
  @Test(arguments: [
    ("Popsicles cherry", "ice-pops", "popsicles"),
    ("Dog treats, bacon", "dog-treats", "dog treats"),
    ("Peanut butter powder jar", "peanut-butter-powder", "peanut butter powder"),
    ("Mints, wintergreen", "mints", "mints"), ("Mint leaves", "mint", "mint"),
  ])
  func beginningFindsWhatANameBeginsWith(text: String, key: String, term: String) throws {
    let beginning = try #require(try clipArt().beginning(text))
    #expect(beginning.drawing.key == key)
    #expect(beginning.term == term)
  }

  @Test(arguments: ["", "milk", "farm milk", "screwdriver"])
  func aNameThatBeginsWithNothingListedHasNoBeginning(text: String) throws {
    #expect(try clipArt().beginning(text) == nil)
  }

  // Corn kernels are the vegetable, not the roasted snack.
  @Test func cornKernelsAreNotTheSnack() throws {
    #expect(try clipArt().named("Corn kernels") == nil)
  }

  @Test(arguments: ["", "milk", "milk frother", "screwdriver"])
  func aNameThatEndsInNothingListedHasNoEnding(text: String) throws {
    #expect(try clipArt().ending(text) == nil)
  }

  @Test func closestRanksByTheWordsShared() throws {
    let closest = try clipArt().closest(to: ["organic oat milk"], limit: 3).map(\.key)
    #expect(closest.count == 3)
    #expect(closest.first == "oat-milk")
    #expect(try clipArt().closest(to: ["screwdriver"], limit: 3).isEmpty)
  }

  // Food, drink, and what else has an expiration date, such as medicine.
  @Test func theExpiringSetOffersOnlyWhatExpires() throws {
    let expiring = try clipArt().expiring
    let keys = Set(expiring.categories.flatMap(\.drawings).map(\.key))
    #expect(
      keys.isSuperset(of: [
        "apples", "milk", "frozen-pizza", "water", "vitamins", "allergy-medicine", "baby-formula",
        "dog-food",
      ])
    )
    #expect(
      keys.isDisjoint(with: ["paper-towels", "light-bulbs", "diapers", "cat-litter", "grocery-bag"])
    )
    // A category left with no drawings goes too.
    #expect(expiring.categories.allSatisfy { !$0.drawings.isEmpty })
    #expect(!expiring.categories.contains { $0.key == "other" })
  }

  @Test func theExpiringSetSearchesAndMatchesOnlyWhatExpires() throws {
    let catalog = try clipArt()
    let expiring = catalog.expiring
    for text in ["paper towels", "diapers"] {
      #expect(catalog.named(text) != nil)
      #expect(!catalog.search(text).isEmpty)
      #expect(expiring.named(text) == nil)
      #expect(expiring.search(text).isEmpty)
    }
    #expect(expiring.named("oat milk")?.key == "oat-milk")
    #expect(catalog.closest(to: ["dish soap", "cat toys"], limit: 20).contains { !$0.expires })
    #expect(expiring.closest(to: ["dish soap", "cat toys"], limit: 20).allSatisfy { $0.expires })
  }

  // An item keeps a drawing it already has, even one the set no longer offers.
  @Test func theExpiringSetStillFindsEveryDrawingByKey() throws {
    let catalog = try clipArt()
    #expect(catalog.expiring.drawing("diapers") == catalog.drawing("diapers"))
    #expect(catalog.expiring.drawing("diapers").key == "diapers")
    #expect(catalog.expiring.drawing("a-drawing-only-a-newer-build-has") == catalog.fallback)
    #expect(catalog.expiring.fallback == catalog.fallback)
  }

  @Test func theRevisionIsTheSets() throws {
    let json = #"""
      {
        "revision": 7, "fallback": "bag", "categories": [{"key": "other", "name": "Other"}],
        "items": [
          {"key": "bag", "name": "Bag", "category": "other", "expires": false, "synonyms": []}
        ]
      }
      """#
    let catalog = try ClipArtCatalog(json: Data(json.utf8))
    #expect(catalog.revision == 7)
    #expect(catalog.expiring.revision == 7)
  }

  @Test func refusesACatalogWithoutItsFallback() {
    let json = #"{"revision": 1, "fallback": "bag", "categories": [], "items": []}"#
    #expect(throws: ClipArtCatalog.Failure.missingFallback("bag")) {
      try ClipArtCatalog(json: Data(json.utf8))
    }
  }
}
