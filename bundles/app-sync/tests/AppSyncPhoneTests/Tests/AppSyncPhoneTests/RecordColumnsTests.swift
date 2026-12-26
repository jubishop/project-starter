import AppSync
import Foundation
import GRDB
import SampleApps
import Testing

@testable import AppSyncPhone

struct RecordColumnsTests {
  private let clock = SyncClock(time: 1_765_931_234_567, counter: 2, phone: Person.ben)
  private let storeID = uuid("6C000000-0000-4000-8000-000000000001")
  private let storeIDs = [
    uuid("6C000000-0000-4000-8000-000000000002"), uuid("6C000000-0000-4000-8000-000000000003"),
  ]

  @Test func keepEveryKindOfValueAndItsClock() throws {
    try withStore(member: nil) { store, _ in
      let photo = String(repeating: "a", count: 64)
      let later = SyncClock(time: clock.time + 1, counter: 0, phone: Person.ben)
      let item = RecordID.item(name: "Milk")
      // Each with a value and then without, or with another kind the field allows.
      let records = [
        record(
          .item,
          item,
          clock,
          [
            .name: .string("Milk"), .stores: .ids(storeIDs), .note: .string("2%"),
            .barcode: .string("0123"), .photo: .null, .neededBy: .string("2026-12-25"),
            .renamedTo: .idsByClock([clock: storeID]), .deleted: .bool(false),
          ]
        ),
        record(
          .item,
          item,
          later,
          [
            .stores: .ids([]), .photo: .string(photo), .neededBy: .integer(1_765_931_234_000),
            .renamedTo: .idsByClock([:]), .deleted: .bool(true),
          ]
        ),
        record(.item, UUID(), clock, [.neededBy: .null]),
        record(
          .store,
          storeID,
          clock,
          [
            .name: .string("Costco"), .address: .string(""), .latitude: .null,
            .longitude: .number(-122), .open: .bool(true), .deleted: .bool(false),
          ]
        ),
        record(.store, storeID, later, [.latitude: .number(37.774_929_5), .longitude: .null]),
        record(
          .purchase,
          UUID(),
          .zero(phone: Person.ben),
          [
            .itemID: .id(item), .boughtBy: .id(Person.ben), .boughtAt: .integer(1_765_931_234_500),
            .boughtIn: .id(storeID),
          ]
        ),
        record(
          .drag,
          UUID(),
          clock,
          [
            .order: .ids([storeID, item]), .seen: .clocks([clock]),
            .stores: .object(["near": .array([.number(1.5), .null, .string("a")])]),
          ]
        ),
      ]
      for whole in records {
        var held =
          try store.record(whole.type, whole.id) ?? SyncRecord(type: whole.type, id: whole.id)
        held.merge(whole.fields)
        try store.receive(whole)
        #expect(try store.record(whole.type, whole.id) == held)
      }
    }
  }

  @Test func findTheRecordsWhoseFieldHoldsAnID() throws {
    try withStore(member: nil) { store, _ in
      func bought(_ item: UUID) -> SyncRecord {
        record(.purchase, UUID(), .zero(phone: Person.ben), [.itemID: .id(item)])
      }
      let (first, second, other) = (bought(storeIDs[0]), bought(storeIDs[1]), bought(storeID))
      try store.receive(first, second, other)
      try store.read { db in
        #expect(
          try RecordColumns.fetchAll(.purchase, where: .itemID, is: storeID, in: db) == [other]
        )
        let several = try RecordColumns.fetchAll(
          .purchase,
          where: .itemID,
          isAmong: storeIDs,
          in: db
        )
        #expect(Set(several) == [first, second])
        let none = try RecordColumns.fetchAll(.purchase, where: .itemID, isAmong: [], in: db)
        #expect(none.isEmpty)
      }
    }
  }

  @Test func leaveFieldsNeverWrittenAbsent() throws {
    try withStore(member: nil) { store, _ in
      let shop = record(.store, storeID, clock, [.name: .string("Costco")])
      try store.receive(shop)
      let saved = try #require(try store.record(.store, storeID))
      #expect(saved == shop)
      #expect(saved.fields[.deleted] == nil)
      #expect(saved.value(.latitude) == .null)
    }
  }

  @Test func mergeWithTheSharedRule() throws {
    try withStore(member: nil) { store, _ in
      let later = SyncClock(time: clock.time + 1, counter: 0, phone: Person.ben)
      try store.receive(
        record(.store, storeID, later, [.name: .string("Later")]),
        record(.store, storeID, clock, [.name: .string("Earlier"), .deleted: .bool(false)])
      )
      let shop = try #require(try store.record(.store, storeID))
      #expect(shop.string(.name) == "Later")
      #expect(shop.fields[.deleted] == SyncField(.bool(false), clock: clock))
      let unchanged = try store.writer.write { db in
        try RecordColumns.merge(record(.store, storeID, clock, [.name: .string("Earlier")]), in: db)
      }
      #expect(unchanged == nil)
      let renamed = SyncClock(time: later.time + 1, counter: 0, phone: Person.ben)
      let name = [FieldName.name: SyncField(.string("Latest"), clock: renamed)]
      let changed = try store.writer.write { db in
        try RecordColumns.merge(
          SyncRecord(type: .store, id: storeID, fields: shop.fields.merging(name) { $1 }),
          in: db
        )
      }
      #expect(changed?.fields == name)
    }
  }

  @Test func refuseAValueOfTheWrongKind() throws {
    try withStore(member: nil) { store, _ in
      #expect(throws: RecordColumns.Failure.wrongValue(type: .store, field: .name)) {
        try store.receive(record(.store, storeID, clock, [.name: .bool(true)]))
      }
    }
  }
}
