import AppSync
import Foundation

// An app in which some records stay hidden from someone: two people's chores, each in one's list,
// where the other sees every task but the private ones.
public let chores = SyncDefinition(
  name: "Chores",
  members: Person.ids,
  feeds: SyncFeeds(readBy: [Person.ann: "ann", Person.ben: "ben"]) { feed, task in
    guard let list = task.id(.list) else { return false }
    return list == (feed == "ann" ? Person.ann : Person.ben) || !task.bool(.isPrivate)
  },
  types: [.task]
)

// The two people who use both apps, whose IDs sort Ann, then Ben.
public enum Person {
  public static let ann = uuid("1A000000-0000-4000-8000-000000000000")
  public static let ben = uuid("2B000000-0000-4000-8000-000000000000")
  public static let ids = [ann, ben]
}

extension RecordType {
  public static let task = RecordType(
    "task",
    [
      .title: .mutable(.name(1...200)),
      .list: .mutable(.member(Person.ids)),
      .isPrivate: .mutable(.bool),
      .due: .mutable(.optional(.dateOrTime)),
      .photo: .mutable(.optional(.photo)),
      .deleted: .mutable(.bool),
    ]
  )
}

extension FieldName {
  public static let title: FieldName = "title"
  public static let list: FieldName = "list"
  public static let isPrivate: FieldName = "private"
  public static let due: FieldName = "due"
}

public func uuid(_ text: String) -> UUID {
  guard let id = UUID(uuidString: text) else { fatalError("\(text) is not a UUID") }
  return id
}

// A record, or a write, whose fields all have one clock.
public func record(
  _ type: RecordType,
  _ id: UUID,
  _ clock: SyncClock,
  _ values: [FieldName: FieldValue]
) -> SyncRecord {
  SyncRecord(type: type, id: id, fields: values.mapValues { SyncField($0, clock: clock) })
}
