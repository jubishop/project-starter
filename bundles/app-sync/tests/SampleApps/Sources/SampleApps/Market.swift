import AppSync
import Foundation

// An app whose people share everything, so one feed carries every record: a shopping list. Between
// them, its types hold every kind of field but items, a check of a derived ID, immutable fields, and
// a type kept apart.
public let market = SyncDefinition(
  name: "Market",
  members: Person.ids,
  types: [.item, .store, .purchase, .drag, .event]
)

extension RecordType {
  // Its ID derives from its name, so two phones that add one item offline add the same one.
  public static let item = RecordType(
    "item",
    [
      .name: .mutable(.name(1...100)),
      .stores: .mutable(.idSet),
      .note: .mutable(.text(1_000)),
      .photo: .mutable(.optional(.photo)),
      .renamedTo: .mutable(.idsByClock),
      .neededBy: .mutable(.optional(.dateOrTime)),
      .barcode: .mutable(.digits(14)),
      .deleted: .mutable(.bool),
    ],
    check: { record throws(RejectionReason) in
      guard record.merged.id == RecordID.item(name: record.merged.string(.name)),
        record.pushed.fields[.name] == nil
          || record.pushed.id == RecordID.item(name: record.pushed.string(.name))
      else { throw .idNotDerived }
    }
  )

  public static let store = RecordType(
    "store",
    [
      .name: .mutable(.name(1...60)),
      .address: .mutable(.text(300)),
      .latitude: .mutable(.optional(.number(-90...90))),
      .longitude: .mutable(.optional(.number(-180...180))),
      .open: .mutable(.bool, absent: .bool(true)),
      .deleted: .mutable(.bool),
    ]
  )

  // Set once and never changed.
  public static let purchase = RecordType(
    "purchase",
    [
      .itemID: .immutable(.id),
      .boughtBy: .immutable(.member(Person.ids)),
      .boughtAt: .immutable(.integer),
      .boughtIn: .immutable(.optional(.id)),
    ]
  )

  public static let drag = RecordType(
    "drag",
    [
      .order: .mutable(.idList),
      .seen: .mutable(.clocks),
      .stores: .mutable(.object),
    ]
  )

  // What happened in the app, which only the server keeps.
  public static let event = RecordType(
    "event",
    [
      .kind: .immutable(.text(60)),
      .happenedAt: .immutable(.integer),
      .payload: .immutable(.object),
    ],
    isApart: true
  ) { record throws(RejectionReason) in
    guard record.merged.fields[.kind] != nil else { throw .invalidValue }
  }
}

extension RecordID {
  public static func item(name: String) -> UUID {
    derived(key: "item:" + SyncText.trimmed(name).lowercased())
  }
}

extension FieldName {
  public static let name: FieldName = "name"
  public static let stores: FieldName = "stores"
  public static let note: FieldName = "note"
  public static let photo: FieldName = "photo"
  public static let renamedTo: FieldName = "renamedTo"
  public static let neededBy: FieldName = "neededBy"
  public static let barcode: FieldName = "barcode"
  public static let address: FieldName = "address"
  public static let latitude: FieldName = "latitude"
  public static let longitude: FieldName = "longitude"
  public static let open: FieldName = "open"
  public static let itemID: FieldName = "itemID"
  public static let boughtBy: FieldName = "boughtBy"
  public static let boughtAt: FieldName = "boughtAt"
  public static let boughtIn: FieldName = "boughtIn"
  public static let order: FieldName = "order"
  public static let seen: FieldName = "seen"
  public static let kind: FieldName = "kind"
  public static let happenedAt: FieldName = "happenedAt"
  public static let payload: FieldName = "payload"
}
