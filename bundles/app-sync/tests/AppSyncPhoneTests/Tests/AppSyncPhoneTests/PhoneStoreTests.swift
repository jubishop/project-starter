import AppSync
import Foundation
import GRDB
import SampleApps
import SamplePhones
import Testing

@testable import AppSyncPhone

struct PhoneStoreTests {
  @Test func theFirstChoiceMakesThePhone() throws {
    try withStore(member: nil) { store, _ in
      #expect(try store.member() == nil)
      #expect(try store.syncState() == nil)
      #expect(throws: PhoneStore.Failure.noMember) { try store.added("Milk") }
      #expect(throws: PhoneStore.Failure.unknownMember) { try store.choose(UUID()) }
      try store.choose(Person.ben)
      let state = try #require(try store.syncState())
      #expect(state.member == Person.ben)
      #expect(!Person.ids.contains(state.phoneID))
      #expect(state.latest == LatestClock())
    }
  }

  // Everyone reads one feed here, so the phone holds what the next person may see.
  @Test func choosingAgainKeepsThePhoneAndItsRecords() throws {
    try withStore { store, _ in
      let phone = try #require(try store.syncState()).phoneID
      let milk = try store.added("Milk")
      try store.writer.write { db in try SyncProgress(cursor: "feed:5").save(db) }
      try store.choose(Person.ben)
      let state = try #require(try store.syncState())
      #expect(state.member == Person.ben)
      #expect(state.phoneID == phone)
      #expect(state.latest.time > 0)
      #expect(try store.progress()?.cursor == "feed:5")
      #expect(try store.record(.item, milk) != nil)
      #expect(try store.outbox().pendingEdits == 1)
    }
  }

  @Test func oneEditStampsItsWritesWithOneClock() throws {
    try withStore { store, time in
      let (eggs, shop) = (RecordID.item(name: "Eggs"), UUID())
      let clock = try store.edit { edit in
        #expect(edit.member == Person.ann)
        #expect(edit.now == store.time.milliseconds)
        edit.write(.item, eggs, [.name: .string("Eggs")], clock: edit.zero)
        edit.write(.item, eggs, [.note: .string("Six")])
        edit.write(.store, shop, [.name: .string("Market")])
        edit.write(.item, eggs, [.note: .string("A dozen")])
        #expect(edit.writes.map(\.type) == [.item, .store])
        let held = try edit.fetch(.item, eggs)
        #expect(held == nil)
        return edit.clock
      }
      let phone = try #require(try store.syncState()).phoneID
      #expect(clock == SyncClock(time: store.time.milliseconds, counter: 0, phone: phone))
      let item = try #require(try store.record(.item, eggs))
      #expect(item.fields[.name]?.clock == .zero(phone: phone))
      #expect(item.fields[.note] == SyncField(.string("A dozen"), clock: clock))
      #expect(try store.record(.store, shop)?.fields[.name]?.clock == clock)
      #expect(try store.outbox().pendingEdits == 1)
      // The phone's time stands still, or goes back, and a new edit still follows.
      time.advance(by: -60)
      let next = try store.edit { edit in edit.clock }
      #expect(next == SyncClock(time: clock.time, counter: 1, phone: phone))
    }
  }

  @Test func anEditFollowsEveryClockThePhoneHasSeen() throws {
    try withStore { store, _ in
      let fast = SyncClock(time: 9_000_000_000_000, counter: 3, phone: Person.ben)
      let milk = RecordID.item(name: "Milk")
      try store.receive(record(.item, milk, fast, [.note: .string("2%")]))
      try store.note(milk, "Whole")
      #expect(try store.record(.item, milk)?.string(.note) == "Whole")
      #expect(try store.syncState()?.latest == LatestClock(time: fast.time, counter: 4))
    }
  }

  @Test func anEditThatThrowsChangesNothing() throws {
    try withStore { store, _ in
      let before = try store.syncState()
      #expect(throws: CancellationError.self) {
        try store.edit { edit in
          edit.write(.store, UUID(), [.name: .string("Market")])
          throw CancellationError()
        }
      }
      #expect(try store.syncState() == before)
      #expect(try store.outbox().isEmpty)
    }
  }

  // As a notification's button marks a task done before the phone has pulled it.
  @Test func anEditCanWriteFieldsOfARecordThePhoneLacks() throws {
    try withStore(chores) { store, _ in
      let id = UUID()
      try store.edit { edit in edit.write(.task, id, [.deleted: .bool(true)]) }
      let task = try #require(try store.record(.task, id))
      #expect(task.fields.keys.map(\.rawValue) == ["deleted"])
      let batch = try store.read { db in
        try Outbox.nextBatch(db, in: chores, through: .max, cursor: nil)
      }
      #expect(batch?.push.request.records == [WireRecord(task)])
    }
  }

  // Each app migrates its own tables, so opening on what a migration left out says so at once.
  @Test func refusesTablesThatLackAField() throws {
    try withTemporaryDirectory { directory in
      let writer = try DatabaseQueue()
      func mismatch() -> SyncTablesMismatch? {
        do {
          _ = try PhoneStore(chores, writer: writer)
          return nil
        } catch {
          return error as? SyncTablesMismatch
        }
      }
      #expect(mismatch() == SyncTablesMismatch(table: "syncState", column: "phoneID"))
      try writer.write { db in try SyncTables.create(in: db) }
      #expect(mismatch() == SyncTablesMismatch(table: "task", column: "id"))
      try writer.write { db in
        try SyncTables.createRecords(
          of: "task",
          ["title": .text, "list": .text, "private": .integer, "photo": .text, "deleted": .text],
          in: db
        )
      }
      #expect(mismatch() == SyncTablesMismatch(table: "task", column: "dueClock"))
      try writer.write { db in
        try SyncTables.addFields(["due": .dateOrTime], to: "task", in: db)
      }
      #expect(mismatch() == SyncTablesMismatch(table: "task", column: "deleted"))
    }
  }

  // A field added later has the phone pull what earlier builds skipped, and push what it holds.
  @Test func aMigrationHasThePhoneReconcile() throws {
    try withStore { store, _ in
      try store.writer.write { db in
        try SyncProgress(cursor: "feed:5").save(db)
        try SyncTables.reconcile(in: db)
      }
      #expect(try store.progress() == SyncProgress(cursor: nil, reconciling: true))
    }
  }

  // What an app's shipped migration makes never changes, whatever a later release's helpers do.
  @Test func theTablesAreMadeTheSameForGood() throws {
    try withStore(chores) { store, _ in
      let columns = try store.read { db in
        try ["syncState", "outbox", "photo", "task"]
          .map { table in
            try db.columns(in: table).map { "\($0.name) \($0.type)" }.joined(separator: ", ")
          }
      }
      #expect(
        columns == [
          "id INTEGER, phoneID TEXT, memberID TEXT, latestTime INTEGER, latestCounter INTEGER, "
            + "cursor TEXT, reconciling INTEGER",
          "seq INTEGER, edit INTEGER, record TEXT, photo TEXT",
          "address TEXT, jpeg BLOB, uploaded INTEGER",
          "id TEXT, title TEXT, titleClock TEXT, list TEXT, listClock TEXT, private INTEGER, "
            + "privateClock TEXT, due , dueClock TEXT, photo TEXT, photoClock TEXT, "
            + "deleted INTEGER, deletedClock TEXT",
        ]
      )
    }
  }

  @Test @MainActor func observingSendsEachChange() async throws {
    try await withAsyncTemporaryDirectory { directory in
      let store = try SamplePhone(market, in: directory, time: .system).store
      try store.choose(Person.ann)
      let (values, value) = AsyncStream.makeStream(of: Int.self)
      let observation = store.observe(
        { db in try RecordColumns.fetchAll(.item, in: db).count },
        onError: { error in Issue.record(error) },
        onChange: { value.yield($0) }
      )
      var iterator = values.makeAsyncIterator()
      #expect(await iterator.next() == 0)
      try store.added("Milk")
      #expect(await iterator.next() == 1)
      observation.cancel()
    }
  }
}
