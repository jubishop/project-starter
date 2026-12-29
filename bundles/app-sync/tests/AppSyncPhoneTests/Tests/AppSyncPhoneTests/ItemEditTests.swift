import AppSync
import Foundation
import GRDB
import SampleApps
import Synchronization
import Testing

@testable import AppSyncPhone

// A task's checklist on the phone: its column, the edits to its lines, and what sync says of them.
@Suite(.timeLimit(.minutes(5)))
struct ItemEditTests {
  private static let task = uuid("7A000000-0000-4000-8000-000000000001")
  private static let sand = uuid("8B000000-0000-4000-8000-000000000001")
  private static let paint = uuid("8B000000-0000-4000-8000-000000000002")
  private static let theirs = SyncClock(time: 1_000, counter: 0, phone: UUID())

  // Adds the task with a line to sand and one to paint, in one edit.
  private func addTask(to store: PhoneStore) throws {
    try store.edit { edit in
      edit.write(.task, Self.task, [.title: .string("Fix the shed"), .list: .id(edit.member)])
      for (line, text) in [(Self.sand, "Sand"), (Self.paint, "Paint")] {
        edit.write(.task, Self.task, .checklist, item: line, [.text: .string(text)])
      }
    }
  }

  private func batch(_ store: PhoneStore) throws -> SyncRecord? {
    let batch = try store.read { db in
      try Outbox.nextBatch(db, in: chores, through: .max, cursor: nil)
    }
    return batch?.push.record(RecordKey(type: .task, id: Self.task))
  }

  // Takes what waits as a push does.
  private func push(_ store: PhoneStore) throws {
    try store.writer.write { db in
      let batch = try Outbox.nextBatch(db, in: chores, through: .max, cursor: nil)
      try Outbox.remove(batch?.rows ?? [], in: db)
    }
  }

  @Test func anEditWritesOnlyTheItemsAndFieldsItChanges() throws {
    try withStore(chores) { store, time in
      try addTask(to: store)
      let added = try #require(try store.record(.task, Self.task))
      #expect(
        added.items(.checklist).mapValues { $0.string(.text) }
          == [Self.sand: "Sand", Self.paint: "Paint"]
      )
      #expect(try batch(store) == added)
      try push(store)

      time.advance(by: 1)
      let check = try store.edit { edit in
        edit.write(.task, Self.task, .checklist, item: Self.sand, [.done: .bool(true)])
        return line(Self.sand, of: Self.task, edit.clock, [.done: .bool(true)])
      }
      #expect(try batch(store) == check)
      // Another edit joins it in one push.
      time.advance(by: 1)
      let removal = try store.edit { edit in
        edit.remove(.task, Self.task, .checklist, item: Self.paint)
        return line(Self.paint, of: Self.task, edit.clock, nil)
      }
      var both = check
      both.merge(removal.fields)
      #expect(try batch(store) == both)

      let held = try #require(try store.record(.task, Self.task))
      var expected = added
      expected.merge(both.fields)
      #expect(held == expected)
      #expect(held.items(.checklist).keys.map(\.self) == [Self.sand])
      #expect(held.items(.checklist)[Self.sand]?.string(.text) == "Sand")
      #expect(held.items(.checklist)[Self.sand]?.bool(.done) == true)
    }
  }

  @Test func oneEditsWritesToAnItemJoin() throws {
    try withStore(chores) { store, _ in
      let zero = try store.edit { edit in
        let values: [FieldName: FieldValue] = [.text: .string("Sand"), .done: .bool(false)]
        edit.write(.task, Self.task, .checklist, item: Self.sand, values, clock: edit.zero)
        edit.write(.task, Self.task, .checklist, item: Self.sand, [.done: .bool(true)])
        edit.write(.task, Self.task, .checklist, item: Self.sand, [.done: .bool(false)])
        edit.remove(.task, Self.task, .checklist, item: Self.paint)
        // Nothing brings it back.
        edit.write(.task, Self.task, .checklist, item: Self.paint, [.text: .string("Paint")])
        #expect(edit.writes.count == 1)
        return edit.zero
      }
      let task = try #require(try store.record(.task, Self.task))
      let clock = try #require(task.fields[.checklist]?.clock)
      #expect(clock != zero)
      #expect(
        task.value(.checklist)
          == .items([
            Self.sand: .held([
              .text: SyncField(.string("Sand"), clock: zero),
              .done: SyncField(.bool(false), clock: clock),
            ]),
            Self.paint: .removed(clock),
          ])
      )
    }
  }

  // One the column took would be gone, or fail every read of the task.
  @Test func refusesAValueThatAnItemCannotHold() throws {
    try withStore(chores) { store, _ throws in
      for values in [
        [.done: .string("yes")], [.title: .string("Sand")], [.text: .null],
      ] as [[FieldName: FieldValue]] {
        #expect(throws: RecordColumns.Failure.wrongValue(type: .task, field: .checklist)) {
          try store.edit { edit in
            edit.write(.task, Self.task, .checklist, item: Self.sand, values)
          }
        }
      }
      #expect(try store.record(.task, Self.task) == nil)
      #expect(try store.outbox().isEmpty)
    }
  }

  // An edit still follows every clock the phone has seen, those inside a checklist included.
  @Test func anEditFollowsAnItemsClock() throws {
    try withStore(chores) { store, _ in
      let fast = SyncClock(time: 9_000_000_000_000, counter: 3, phone: Person.ben)
      try store.receive(line(Self.sand, of: Self.task, fast, [.text: .string("Sand")]))
      try store.edit { edit in
        edit.write(.task, Self.task, .checklist, item: Self.sand, [.text: .string("Sand it")])
      }
      let held = try store.record(.task, Self.task)
      #expect(held?.items(.checklist)[Self.sand]?.string(.text) == "Sand it")
    }
  }

  // The line another phone checked is news, though this phone wrote to the checklist later, and
  // nothing else in the list is.
  @Test func aCycleTellsOnlyOfTheItemsOthersChanged() async throws {
    let observer = Observer()
    let transport = ScriptedTransport()
    try await withEngine(chores, transport: transport, observer: observer) {
      store,
      engine,
      reporter throws in
      try addTask(to: store)
      #expect(await engine.sync() == .synced)
      let check = line(Self.sand, of: Self.task, Self.theirs, [.done: .bool(true)])
      let removal = line(UUID(), of: Self.task, Self.theirs, nil)
      var task = try #require(try store.record(.task, Self.task))
      let mine = try #require(task.fields[.checklist]?.clock)
      #expect(mine > Self.theirs)
      for write in [check, removal] { task.merge(write.fields) }
      try answer(with: task, transport)
      #expect(await engine.sync(for: .change) == .synced)
      #expect(try store.record(.task, Self.task) == task)
      var news = check
      news.merge(removal.fields)
      #expect(observer.cycles.last?.news.map(\.record) == [news])
      #expect(reporter.reported.isEmpty)
    }
  }

  // The other phone filled the checklist, so the server refuses a push that adds a line. Only that
  // line goes, with what the person did to it while the push was on its way.
  @Test func aRefusedLineCostsNoOtherEdit() async throws {
    let transport = ScriptedTransport()
    let server = LimitingServer()
    let photo = Photo()
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      transport.answer { try server.handle($0) }
      try addTask(to: store)
      #expect(await engine.sync() == .synced)
      for _ in 0..<3 {
        server.merge(line(UUID(), of: Self.task, Self.theirs, [.text: .string("Theirs")]))
      }
      let full = try #require(server.task)

      let added = UUID()
      try store.edit { edit in
        try HeldPhotos.keep(photo.jpeg, address: photo.address, in: edit.db)
        edit.write(
          .task,
          Self.task,
          [.title: .string("Mend the shed"), .photo: .string(photo.address)]
        )
        edit.write(.task, Self.task, .checklist, item: Self.sand, [.done: .bool(true)])
        edit.write(.task, Self.task, .checklist, item: added, [.text: .string("Lock up")])
      }
      let isFirst = Mutex(true)
      transport.answer { request in
        if request.httpMethod == "POST",
          isFirst.withLock({ first in
            defer { first = false }
            return first
          })
        {
          try store.edit { edit in
            edit.write(.task, Self.task, .checklist, item: added, [.done: .bool(true)])
            edit.write(.task, Self.task, .checklist, item: Self.paint, [.done: .bool(true)])
          }
        }
        return try server.handle(request)
      }
      #expect(await engine.sync() == .synced)
      // The first sync's push, the refused one, and what is left of it.
      #expect(transport.calls.filter { $0 == "POST /v1/records" }.count == 3)
      let task = try #require(server.task)
      #expect(task.string(.title) == "Mend the shed")
      #expect(Set(task.items(.checklist).keys) == Set(full.items(.checklist).keys))
      for line in [Self.sand, Self.paint] {
        #expect(task.items(.checklist)[line]?.bool(.done) == true)
      }
      #expect(reporter.reported == [.rejected(type: "task", reason: "OUTSIDE_LIMITS")])

      // The photo still waits to upload, and then goes too.
      let held = try #require(try store.record(.task, Self.task))
      #expect(held.photos == [photo.address])
      #expect(held.value(.checklist) == task.value(.checklist))
      #expect(try store.outbox().waitingPhotos == 1)
      #expect(await engine.syncWithPhotos() == .synced)
      #expect(server.task == held)
      #expect(try store.record(.task, Self.task) == held)
      #expect(try store.outbox().isEmpty)
    }
  }

  // The server has no copy of a task that is new.
  @Test func aNewTaskWithTooManyLinesKeepsTheRest() async throws {
    let transport = ScriptedTransport()
    let server = LimitingServer()
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      transport.answer { try server.handle($0) }
      try store.edit { edit in
        edit.write(.task, Self.task, [.title: .string("Fix the shed"), .list: .id(edit.member)])
        for _ in 0..<6 {
          edit.write(.task, Self.task, .checklist, item: UUID(), [.text: .string("Line")])
        }
      }
      #expect(await engine.sync() == .synced)
      let task = try #require(try store.record(.task, Self.task))
      #expect(task.string(.title) == "Fix the shed")
      #expect(task.fields[.checklist] == nil)
      #expect(server.task == task)
      #expect(try store.outbox().isEmpty)
      #expect(reporter.reported == [.rejected(type: "task", reason: "OUTSIDE_LIMITS")])
    }
  }

  // As when the server takes shorter lines than this build, with none that the push adds.
  @Test func aRejectionsCopyReplacesTheChecklist() async throws {
    let transport = ScriptedTransport()
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      try addTask(to: store)
      var current = record(.task, Self.task, Self.theirs, [.title: .string("Fix the shed")])
      current.merge(line(Self.sand, of: Self.task, Self.theirs, [.done: .bool(true)]).fields)
      current.merge(line(Self.paint, of: Self.task, Self.theirs, nil).fields)
      let rejection = Rejection(
        type: "task",
        id: Self.task.uuidString,
        reason: .outsideLimits,
        current: WireRecord(current)
      )
      transport.answer { request in
        guard request.httpMethod == "POST" else { return try ScriptedTransport.accepting(request) }
        return (200, try SyncJSON.encode(PushResponse(rejections: [rejection])))
      }
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.task) == current)
      #expect(reporter.reported == [.rejected(type: "task", reason: "OUTSIDE_LIMITS")])
    }
  }

  // Takes pushes to the one task as the server does, limits included.
  private final class LimitingServer: Sendable {
    private let held = Mutex<SyncRecord?>(nil)

    var task: SyncRecord? { held.withLock { $0 } }

    func merge(_ write: SyncRecord) {
      held.withLock { task in
        var merged = task ?? SyncRecord(type: write.type, id: write.id)
        merged.merge(write.fields)
        task = merged
      }
    }

    func handle(_ request: URLRequest) throws -> (status: Int, body: Data) {
      guard request.httpMethod == "POST" else { return try ScriptedTransport.accepting(request) }
      var rejections: [Rejection] = []
      for write in try ScriptedTransport.pushed(request, in: chores) {
        let current = task
        do {
          try write.validate(against: current)
          merge(write)
        } catch {
          rejections.append(
            Rejection(
              type: write.type.rawValue,
              id: write.id.uuidString,
              reason: error,
              current: current.map { WireRecord($0) }
            )
          )
        }
      }
      return (200, try SyncJSON.encode(PushResponse(rejections: rejections)))
    }
  }

  private final class Observer: SyncObserver {
    private let reports = Mutex<[CycleReport]>([])

    var cycles: [CycleReport] { reports.withLock { $0 } }

    func cycleEnded(_ report: CycleReport) { reports.withLock { $0.append(report) } }
    func photoMoved(_ report: PhotoReport) {}
  }

  // Has the next pull bring this record.
  private func answer(with record: SyncRecord, _ transport: ScriptedTransport) throws {
    let page = try SyncJSON.encode(
      PullResponse(
        changes: [WireRecord(record)],
        cursor: FeedCursor(feedID: ScriptedTransport.feed, seq: 2).description,
        more: false
      )
    )
    transport.answer { request in
      request.httpMethod == "GET" ? (200, page) : try ScriptedTransport.accepting(request)
    }
  }
}
