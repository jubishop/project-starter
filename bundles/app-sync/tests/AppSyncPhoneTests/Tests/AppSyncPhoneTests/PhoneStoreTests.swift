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

  // iPhone backups and phone-to-phone transfers copy the database, ID and all, and two phones that
  // shared one could make the same clock.
  @Test func aCopyOnAnotherPhoneGetsAnIDOfItsOwn() throws {
    try withTemporaryDirectory { directory in
      let (here, there) = (directory.appending(path: "phone"), directory.appending(path: "copy"))
      let (device, other) = (UUID(), UUID())
      let time = FakeTime()
      let phone = try SamplePhone(market, in: here, device: device, time: time.source)
      try phone.store.choose(Person.ann)
      try phone.store.setPhoto(Photo(), of: try phone.store.added("Milk"))
      try phone.store.writer.write { db in
        try SyncProgress(cursor: "feed:5", reconciling: true).save(db)
      }
      let before = try #require(try phone.store.syncState())
      let held = try phone.store.contents()
      try phone.copyDatabase(to: there)

      let copy = try SamplePhone(market, in: there, device: other, time: time.source).store
      let state = try #require(try copy.syncState())
      #expect(state.phoneID != before.phoneID)
      #expect(state.member == Person.ann)
      #expect(state.latest == before.latest)
      #expect(try copy.contents() == held)
      #expect(try copy.edit { edit in edit.phone } == state.phoneID)

      // Each phone keeps its ID from then on.
      let copyAgain = try SamplePhone(market, in: there, device: other, time: time.source).store
      #expect(try copyAgain.syncState()?.phoneID == state.phoneID)
      let phoneAgain = try SamplePhone(market, in: here, device: device, time: time.source).store
      #expect(try phoneAgain.syncState() == before)
    }
  }

  // A phone already in use may share its ID with a copy from before the release that tells them
  // apart, and nothing recorded whose it is. Groceries' first phones used their member's ID.
  @Test func aPhoneInUseGetsANewIDOnce() throws {
    let writer = try DatabaseQueue()
    let old = Person.ben
    try writer.write { db in
      try SyncTables.create(in: db)
      try SyncTables.createRecords(
        of: "task",
        [
          "title": .text, "list": .text, "private": .integer, "due": .dateOrTime, "photo": .text,
          "deleted": .integer, "checklist": .text,
        ],
        in: db
      )
      try db.execute(
        sql: "INSERT INTO syncState VALUES (1, ?, ?, 9, 2, 'feed:5', 0)",
        arguments: [old.uuidString, Person.ben.uuidString]
      )
      try SyncTables.addDevice(in: db)
    }
    let device = UUID()
    let waiting = try PhoneStore(chores, writer: writer, device: nil)
    #expect(try waiting.syncState()?.phoneID == old)
    let state = try #require(try PhoneStore(chores, writer: writer, device: device).syncState())
    #expect(state.phoneID != old)
    #expect(state.member == Person.ben)
    #expect(state.latest == LatestClock(time: 9, counter: 2))
    let again = try PhoneStore(chores, writer: writer, device: device)
    #expect(try again.syncState() == state)
    #expect(try again.progress() == SyncProgress(cursor: "feed:5"))
  }

  // iOS has no identifier to give until the phone is first unlocked after a restart. A new ID at
  // each such launch would add up, since records such as an app's drags name every phone there was.
  @Test(arguments: [false, true])
  func aPhoneKeepsItsIDUntilIOSIdentifiesIt(isChosenBefore: Bool) throws {
    try withTemporaryDirectory { directory in
      let time = FakeTime()
      let (device, other) = (UUID(), UUID())
      func open(on device: UUID?) throws -> PhoneStore {
        try SamplePhone(market, in: directory, device: device, time: time.source).store
      }
      func phoneID(on device: UUID?) throws -> UUID {
        try #require(try open(on: device).syncState()).phoneID
      }
      try open(on: isChosenBefore ? nil : device).choose(Person.ann)
      let first = try phoneID(on: nil)
      #expect(try phoneID(on: nil) == first)
      // One chosen without an identifier may have been copied since, so it gets another ID, once.
      let own = try phoneID(on: device)
      #expect((own != first) == isChosenBefore)
      for device in [nil, device, nil, device] { #expect(try phoneID(on: device) == own) }

      // A copy is told apart at its first launch with an identifier.
      #expect(try phoneID(on: nil) == own)
      let copy = try phoneID(on: other)
      #expect(copy != own)
      for device in [nil, other] { #expect(try phoneID(on: device) == copy) }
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
          _ = try PhoneStore(chores, writer: writer, device: UUID())
          return nil
        } catch {
          return error as? SyncTablesMismatch
        }
      }
      #expect(mismatch() == SyncTablesMismatch(table: "syncState", column: "phoneID"))
      try writer.write { db in try SyncTables.create(in: db) }
      #expect(mismatch() == SyncTablesMismatch(table: "syncState", column: "deviceID"))
      try writer.write { db in try SyncTables.addDevice(in: db) }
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
            + "cursor TEXT, reconciling INTEGER, deviceID TEXT",
          "seq INTEGER, edit INTEGER, record TEXT, photo TEXT",
          "address TEXT, jpeg BLOB, uploaded INTEGER",
          "id TEXT, title TEXT, titleClock TEXT, list TEXT, listClock TEXT, private INTEGER, "
            + "privateClock TEXT, due , dueClock TEXT, photo TEXT, photoClock TEXT, "
            + "deleted INTEGER, deletedClock TEXT, checklist TEXT, checklistClock TEXT",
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
