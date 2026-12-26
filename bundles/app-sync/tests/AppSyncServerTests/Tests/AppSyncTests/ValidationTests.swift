import AppSync
import Foundation
import SampleApps
import Testing

struct ValidationTests {
  private static let store = uuid("30000000-0000-4000-8000-000000000001")
  private static let otherStore = uuid("30000000-0000-4000-8000-000000000002")
  private static let milk = RecordID.item(name: "Milk")
  private static let clockText = "5:0:1A000000-0000-4000-8000-000000000000"
  private static let otherClockText = "4:0:2B000000-0000-4000-8000-000000000000"
  private static let photo = PhotoAddress.of("jpeg".utf8)
  private static let purchase = record(
    .purchase,
    uuid("40000000-0000-4000-8000-000000000001"),
    .zero(phone: phoneA),
    [.itemID: .id(milk), .boughtBy: .id(Person.ann), .boughtAt: .integer(1_765)]
  )

  // Between them, every kind of field, with a value and with none.
  private static let everyKind: [SyncRecord] = [
    record(
      .item,
      milk,
      clock(5),
      [
        .name: .string("Milk"), .stores: .idSet([otherStore, store]), .note: .string("2%"),
        .photo: .string(photo), .renamedTo: .idsByClock([clock(4): store, clock(5): milk]),
        .neededBy: .string("2028-02-29"), .barcode: .string("0123456789"), .deleted: .bool(false),
      ]
    ),
    record(.item, milk, clock(5), [.photo: .null, .neededBy: .integer(1_765_931_234_567)]),
    record(.item, milk, clock(5), [.stores: .ids([]), .neededBy: .null]),
    record(
      .store,
      store,
      clock(5),
      [.name: .string("Costco"), .latitude: .number(37.5), .longitude: .null, .open: .bool(true)]
    ),
    purchase,
    record(
      .drag,
      store,
      clock(5),
      [
        .order: .ids([otherStore, milk, store]), .seen: .clocks([clock(4), clock(3, 1, phoneB)]),
        .stores: .object(["nested": .object(["counts": .array([.null, .number(1.5)])])]),
      ]
    ),
    record(.event, store, clock(5), [.kind: .string("tap"), .payload: .object([:])]),
  ]

  private static func wire(_ type: String, _ fields: [String: JSONValue]) -> WireRecord {
    WireRecord(
      type: type,
      id: milk.uuidString,
      fields: fields.mapValues { WireField(value: $0, clock: clockText) }
    )
  }

  private static func reason(_ wire: WireRecord) -> RejectionReason? {
    do {
      _ = try SyncRecord(pushed: wire, in: market)
      return nil
    } catch {
      return error
    }
  }

  private static func reason(_ incoming: SyncRecord, against current: SyncRecord?)
    -> RejectionReason?
  {
    do {
      try incoming.validate(against: current)
      return nil
    } catch {
      return error
    }
  }

  @Test(arguments: everyKind)
  func readsEveryKindOfField(_ record: SyncRecord) throws {
    #expect(try SyncRecord(pushed: WireRecord(record), in: market) == record)
    #expect(try SyncRecord(pulled: WireRecord(record), in: market) == record)
  }

  @Test func refusesAnUnknownTypeOrField() {
    #expect(Self.reason(Self.wire("coupon", [:])) == .unknownType)
    #expect(Self.reason(Self.wire("Item", [:])) == .unknownType)
    for field in ["colour", "Name", "order", ""] {
      #expect(Self.reason(Self.wire("item", [field: .string("x")])) == .unknownField, "\(field)")
    }
  }

  @Test(arguments: ["", "milk", "40808DA4-A3A0-8261-9481-2A6FDD954DB"])
  func refusesAMalformedID(_ id: String) {
    #expect(Self.reason(WireRecord(type: "item", id: id, fields: [:])) == .invalidID)
  }

  @Test(arguments: ["", "5:0", "5:0:1A000000", "-5:0:1A000000-0000-4000-8000-000000000000"])
  func refusesAMalformedClock(_ clock: String) {
    let field = WireField(value: .string("2%"), clock: clock)
    let wire = WireRecord(type: "item", id: Self.milk.uuidString, fields: ["note": field])
    #expect(Self.reason(wire) == .invalidClock)
  }

  @Test(
    arguments: [
      ("item", "name", JSONValue.integer(1)), ("item", "name", .null),
      ("item", "name", .array([.string("Milk")])), ("item", "note", .bool(true)),
      ("item", "deleted", .integer(1)), ("item", "deleted", .string("true")),
      ("item", "stores", .string("")), ("item", "stores", .array([.integer(1)])),
      ("item", "stores", .array([.string("milk")])), ("item", "photo", .string("abc")),
      ("item", "photo", .bool(false)), ("item", "barcode", .string("")),
      ("item", "barcode", .string("12a")), ("item", "barcode", .string("\u{0661}")),
      ("item", "barcode", .integer(12)), ("item", "renamedTo", .null),
      ("item", "renamedTo", .array([.string(store.uuidString)])),
      ("item", "renamedTo", .object([clockText: .string("milk")])),
      ("item", "renamedTo", .object(["5:0": .string(store.uuidString)])),
      (
        "item", "renamedTo",
        .object([
          clockText: .string(store.uuidString), clockText.lowercased(): .string(store.uuidString),
        ])
      ),
      ("store", "latitude", .string("37.5")), ("store", "latitude", .bool(true)),
      ("purchase", "boughtAt", .number(1.5)), ("purchase", "boughtAt", .string("1")),
      ("purchase", "boughtAt", .null), ("purchase", "boughtBy", .string("Ann")),
      ("purchase", "boughtBy", .null), ("purchase", "itemID", .null),
      ("drag", "order", .array([.string(store.uuidString), .string(store.uuidString)])),
      ("drag", "seen", .array([.string("5:0")])),
      ("drag", "seen", .array([.string(clockText), .string(clockText)])),
      ("drag", "seen", .array([.string(otherClockText), .string(clockText)])),
      ("drag", "stores", .array([])), ("event", "payload", .null),
    ]
  )
  func refusesAValueOfAnotherKind(_ type: String, _ field: String, _ value: JSONValue) {
    #expect(Self.reason(Self.wire(type, [field: value])) == .invalidValue)
  }

  @Test(
    arguments: [
      "2026-02-29", "1900-02-29", "2026-13-01", "2026-00-10", "2026-04-31", "2026-1-01",
      "26-01-01", "2026-01-01T00:00", "2026-01", "+026-01-01", "",
    ]
  )
  func refusesADateTheCalendarLacks(_ date: String) {
    #expect(Self.reason(Self.wire("item", ["neededBy": .string(date)])) == .invalidValue)
  }

  @Test(arguments: ["2026-12-31", "2000-02-29", "2028-02-29"])
  func takesACalendarDate(_ date: String) {
    #expect(Self.reason(Self.wire("item", ["neededBy": .string(date)])) == nil)
  }

  @Test func refusesASetThatIsUnsortedOrRepeats() {
    let sorted = [Self.store, Self.otherStore].map { JSONValue.string($0.uuidString) }
    #expect(Self.reason(Self.wire("item", ["stores": .array(sorted)])) == nil)
    for ids in [sorted.reversed(), [sorted[0], sorted[0]]] {
      #expect(Self.reason(Self.wire("item", ["stores": .array(ids)])) == .invalidValue)
    }
  }

  // JSON writes a whole number of degrees without a fraction.
  @Test func readsAWholeNumberInANumberField() throws {
    let wire = Self.wire("store", ["longitude": .integer(-122)])
    #expect(try SyncRecord(pushed: wire, in: market).value(.longitude) == .number(-122))
  }

  @Test(
    arguments: [
      ("item", "name", JSONValue.string("  " + String(repeating: "a", count: 100) + "\n"), true),
      ("item", "name", .string(String(repeating: "\u{1F96C}", count: 100)), true),
      ("item", "name", .string(String(repeating: "a", count: 101)), false),
      ("item", "name", .string(""), false), ("item", "name", .string(" \n\t"), false),
      ("item", "note", .string(""), true),
      ("item", "note", .string(String(repeating: "a", count: 1_000)), true),
      ("item", "note", .string(String(repeating: "a", count: 1_001)), false),
      ("item", "barcode", .string(String(repeating: "1", count: 14)), true),
      ("item", "barcode", .string(String(repeating: "1", count: 15)), false),
      ("store", "latitude", .number(90), true), ("store", "latitude", .number(-90), true),
      ("store", "latitude", .number(90.5), false), ("store", "longitude", .number(-200), false),
      ("store", "latitude", .null, true),
      ("purchase", "boughtBy", .string(Person.ben.uuidString), true),
      ("purchase", "boughtBy", .string(store.uuidString), false),
    ]
  )
  func checksEachKindsLimits(
    _ type: String,
    _ field: String,
    _ value: JSONValue,
    _ allowed: Bool
  ) {
    #expect(Self.reason(Self.wire(type, [field: value])) == (allowed ? nil : .outsideLimits))
  }

  @Test func refusesAChangedImmutableField() {
    let id = Self.purchase.id
    let moved = record(.purchase, id, clock(9), [.boughtBy: .id(Person.ben)])
    #expect(Self.reason(moved, against: Self.purchase) == .immutableChanged)
    // Another phone's copy of the same thing isn't a change, nor is a field the copy lacked.
    let again = record(
      .purchase,
      id,
      .zero(phone: phoneB),
      Self.purchase.fields.mapValues(\.value)
    )
    #expect(Self.reason(again, against: Self.purchase) == nil)
    let added = record(.purchase, id, .zero(phone: phoneB), [.boughtIn: .id(Self.store)])
    #expect(Self.reason(added, against: Self.purchase) == nil)
  }

  // The type's check sees what the server would hold, and what the phone sent, which differ when
  // the phone's write is older.
  @Test func runsTheTypesOwnCheck() {
    let current = record(.item, Self.milk, clock(5), [.name: .string("Milk")])
    let note = record(.item, Self.milk, clock(9), [.note: .string("2%")])
    #expect(Self.reason(note, against: nil) == .idNotDerived)
    #expect(Self.reason(note, against: current) == nil)
    let rename = record(.item, Self.milk, clock(9), [.name: .string("Oat milk")])
    #expect(Self.reason(rename, against: current) == .idNotDerived)
    let stale = record(.item, Self.milk, clock(1), [.name: .string("Oat milk")])
    #expect(Self.reason(stale, against: current) == .idNotDerived)
  }

  // A newer server may add types and fields, and raise limits.
  @Test func pulledLeavesOutWhatThisBuildDoesNotKnowAndSkipsLimits() throws {
    #expect(try SyncRecord(pulled: Self.wire("coupon", ["code": .string("x")]), in: market) == nil)
    let long = String(repeating: "a", count: 200)
    let wire = Self.wire("store", ["name": .string(long), "colour": .string("green")])
    #expect(
      try SyncRecord(pulled: wire, in: market)
        == record(.store, Self.milk, clock(5), [.name: .string(long)])
    )
  }

  @Test func pulledRefusesAMalformedKnownField() {
    #expect(throws: RejectionReason.invalidValue) {
      try SyncRecord(pulled: Self.wire("item", ["deleted": .string("yes")]), in: market)
    }
    #expect(throws: RejectionReason.invalidID) {
      try SyncRecord(pulled: WireRecord(type: "item", id: "milk", fields: [:]), in: market)
    }
  }
}
