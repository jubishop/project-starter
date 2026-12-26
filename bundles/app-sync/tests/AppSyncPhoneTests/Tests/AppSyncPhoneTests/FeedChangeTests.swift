import AppSync
import Foundation
import GRDB
import SampleApps
import Synchronization
import Testing

@testable import AppSyncPhone

// A phone of an app whose people read different feeds: what leaves its feed leaves the phone, and
// a change of person starts it over as theirs.
@Suite(.timeLimit(.minutes(1)))
struct FeedChangeTests {
  private static let id = uuid("7A000000-0000-4000-8000-000000000001")
  private static let clock = SyncClock(time: 5, counter: 0, phone: UUID())

  private static func task(
    _ title: String,
    _ id: UUID = id,
    photo: Photo? = nil,
    deleted: Bool = false
  ) -> SyncRecord {
    var values: [FieldName: FieldValue] = [
      .title: .string(title), .list: .id(Person.ann), .deleted: .bool(deleted),
    ]
    if let photo { values[.photo] = .string(photo.address) }
    return record(.task, id, clock, values)
  }

  // Answers each pull with the next of these pages, then with none, and everything else as usual.
  private static func answering(_ pages: PullResponse...) -> ScriptedTransport.Handler {
    let left = Mutex(pages)
    return { request in
      guard request.url?.path() == SyncAPI.Path.changes,
        let page = left.withLock({ $0.isEmpty ? nil : $0.removeFirst() })
      else { return try ScriptedTransport.accepting(request) }
      return (200, try SyncJSON.encode(page))
    }
  }

  private static func page(
    _ changes: [SyncRecord] = [],
    removed: [UUID] = [],
    _ cursor: String = "feed:9"
  ) -> PullResponse {
    PullResponse(
      changes: changes.map { WireRecord($0) },
      removed: removed.map { WireKey(type: "task", id: $0.uuidString) },
      cursor: cursor,
      more: false
    )
  }

  private static func members(_ requests: some Sequence<URLRequest>) -> [String?] {
    requests.map { $0.value(forHTTPHeaderField: chores.headers.member) }
  }

  @Test func aRecordItsFeedDropsLeavesThePhoneAndComesBackWhole() async throws {
    let shared = Self.task("Wrap the gift")
    let later = SyncClock(time: 6, counter: 0, phone: UUID())
    let shown = record(.task, Self.id, later, [.isPrivate: .bool(false)])
    let again = SyncRecord(
      type: .task,
      id: Self.id,
      fields: shared.fields.merging(shown.fields) { $1 }
    )
    let transport = ScriptedTransport(
      Self.answering(
        Self.page([shared]),
        // One the phone never had, and one of a type this build doesn't know, say nothing to it.
        PullResponse(
          changes: [],
          removed: [
            WireKey(type: "task", id: Self.id.uuidString),
            WireKey(type: "task", id: UUID().uuidString), WireKey(type: "habit", id: "x"),
          ],
          cursor: "feed:10",
          more: false
        ),
        Self.page([again], "feed:11")
      )
    )
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.id) == shared)
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.id) == nil)
      #expect(try store.progress()?.cursor == "feed:10")
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.id) == again)
      #expect(reporter.reported.isEmpty)
    }
  }

  @Test func aDroppedRecordsPhotoGoesUnlessAnotherLiveOneNamesIt() async throws {
    let (alone, shared) = (Photo(1), Photo(2))
    let ids = (0..<4).map { _ in UUID() }
    let transport = ScriptedTransport(
      Self.answering(
        Self.page([
          Self.task("Alone", ids[0], photo: alone), Self.task("Shared", ids[1], photo: shared),
          Self.task("Also shared", ids[2], photo: shared),
          Self.task("Deleted", ids[3], photo: alone, deleted: true),
        ]),
        Self.page(removed: [ids[0], ids[1]], "feed:10")
      )
    )
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      try store.writer.write { db in
        for photo in [alone, shared] {
          try HeldPhotos.save(downloaded: photo.jpeg, address: photo.address, db, in: chores)
        }
      }
      #expect(try store.held() == [alone.address, shared.address])
      #expect(await engine.sync() == .synced)
      #expect(try store.held() == [shared.address])
    }
  }

  // The write went on its way before the phone heard that the task is hidden, and still counts.
  @Test func writesToADroppedRecordStillGo() async throws {
    let photo = Photo()
    let transport = ScriptedTransport(
      Self.answering(Self.page([Self.task("Wrap the gift")]), Self.page(removed: [Self.id]))
    )
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      try store.edit { edit in
        try HeldPhotos.keep(photo.jpeg, address: photo.address, in: edit.db)
        edit.write(.task, Self.id, [.photo: .string(photo.address), .title: .string("Wrap it")])
      }
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.id) == nil)
      #expect(try store.held() == [photo.address])
      #expect(await engine.syncWithPhotos() == .synced)
      let pushed = try transport.pushed(in: chores)
      #expect(pushed.map { $0.string(.title) } == ["Wrap it", ""])
      #expect(pushed.last?.photos == [photo.address])
      #expect(try store.outbox().isEmpty)
      #expect(try store.held().isEmpty)
    }
  }

  // As when the task is hidden while its photo is on its way to the phone.
  @Test func aPhotoThatArrivesForADroppedRecordIsNotKept() async throws {
    let photo = Photo()
    let transport = ScriptedTransport(Self.answering(Self.page([Self.task("Gift", photo: photo)])))
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      let gate = Gate()
      let path = SyncAPI.Path.photo(photo.address)
      transport.hold("GET \(path)", at: gate)
      transport.answer { request in
        if request.url?.path() == path { return (200, photo.jpeg) }
        return (200, try SyncJSON.encode(Self.page(removed: [Self.id])))
      }
      async let fetch = engine.movePhoto(.download)
      await gate.arrival()
      #expect(await engine.sync() == .synced)
      gate.open()
      _ = await fetch
      #expect(try store.held().isEmpty)
    }
  }

  @Test func changingToSomeoneElsesFeedStartsOver() async throws {
    let photo = Photo()
    let transport = ScriptedTransport(
      Self.answering(Self.page([Self.task("Wrap the gift", photo: photo)], "feed:9"))
    )
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      try store.writer.write { db in
        try HeldPhotos.save(downloaded: photo.jpeg, address: photo.address, db, in: chores)
      }
      let before = try #require(try store.syncState())
      // The app's own step runs once a sync has got through, still as the person before.
      try await engine.change(to: Person.ben) { () throws in
        #expect(transport.calls.last == "GET /v1/changes")
        #expect(try store.syncState() == before)
        #expect(try store.record(.task, Self.id) != nil)
      }
      let after = try #require(try store.syncState())
      #expect(after.member == Person.ben)
      #expect(after.phoneID == before.phoneID)
      #expect(after.latest == before.latest)
      #expect(try store.record(.task, Self.id) == nil)
      #expect(try store.held().isEmpty)
      #expect(try store.progress() == SyncProgress(cursor: nil, reconciling: false))

      #expect(await engine.sync() == .synced)
      let pull = try #require(transport.requests.last)
      #expect(pull.url?.query() == nil)
      #expect(pull.value(forHTTPHeaderField: "If-None-Match") == nil)
      #expect(Self.members([pull]) == [Person.ben.uuidString])
    }
  }

  // The phone can't know on its own that the server has all it holds.
  @Test func onlyASyncChangesFeeds() async throws {
    let transport = ScriptedTransport()
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      #expect(throws: PhoneStore.Failure.unsynced) { try store.choose(Person.ben) }
      transport.answer { _ in throw URLError(.notConnectedToInternet) }
      await #expect(throws: PhoneStore.Failure.unsynced) {
        try await engine.change(to: Person.ben) { Issue.record("It didn't sync.") }
      }
      #expect(try store.member() == Person.ann)
      transport.answer(ScriptedTransport.accepting)
      await #expect(throws: PhoneStore.Failure.unknownMember) {
        try await engine.change(to: UUID())
      }
      #expect(try store.member() == Person.ann)
    }
  }

  // The change sends a waiting edit itself, but not a photo, which a write waits for.
  @Test func changingFeedsWaitsForEveryWrite() async throws {
    let photo = Photo()
    let transport = ScriptedTransport()
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      try store.edit { edit in
        try HeldPhotos.keep(photo.jpeg, address: photo.address, in: edit.db)
        edit.write(.task, Self.id, [.photo: .string(photo.address)])
      }
      await #expect(throws: PhoneStore.Failure.unsynced) {
        try await engine.change(to: Person.ben) { Issue.record("A photo waits.") }
      }
      #expect(await engine.movePhoto(.upload) == .moved)
      // One made during the app's own step isn't lost either.
      await #expect(throws: PhoneStore.Failure.unsynced) {
        try await engine.change(to: Person.ben) {
          try store.edit { edit in edit.write(.task, Self.id, [.title: .string("Rake")]) }
        }
      }
      #expect(try store.member() == Person.ann)
      #expect(try store.record(.task, Self.id) != nil)
      try await engine.change(to: Person.ben)
      #expect(try transport.pushed(in: chores).last?.string(.title) == "Rake")
      #expect(try store.record(.task, Self.id) == nil)
    }
  }

  @Test func aStepThatFailsChangesNothing() async throws {
    try await withEngine(chores) { store, engine, _ throws in
      await #expect(throws: URLError.self) {
        try await engine.change(to: Person.ben) { throw URLError(.timedOut) }
      }
      #expect(try store.member() == Person.ann)
    }
  }

  // After a restore, the server may lack what the phone holds until the reconcile is through, and
  // nothing in the outbox says so.
  @Test func changingFeedsWaitsForAReconcile() async throws {
    let transport = ScriptedTransport(Self.answering(Self.page([Self.task("Rake")])))
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      transport.answer { request in
        if request.httpMethod == "POST" { throw URLError(.networkConnectionLost) }
        return (410, try SyncJSON.encode(ErrorResponse(error: "Reset.", code: .feedReset)))
      }
      #expect(await engine.sync() == .failed)
      #expect(try store.outbox().isEmpty)
      #expect(throws: PhoneStore.Failure.unsynced) {
        try store.writer.write { db in
          try store.choose(Person.ben, synced: Person.ann, in: db)
        }
      }
      await #expect(throws: PhoneStore.Failure.unsynced) {
        try await engine.change(to: Person.ben)
      }
      #expect(try store.record(.task, Self.id) != nil)

      transport.answer(ScriptedTransport.accepting)
      try await engine.change(to: Person.ben)
      #expect(try transport.pushed(in: chores).map(\.id).contains(Self.id))
      #expect(try store.member() == Person.ben)
    }
  }

  // An answer meant for the person before says nothing of what this one may see.
  @Test func anAnswerToThePersonBeforeIsDropped() async throws {
    let transport = ScriptedTransport(
      Self.answering(Self.page(), Self.page([Self.task("Ann's own")], "feed:10"))
    )
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      let gate = Gate()
      let late = Mutex<Task<SyncOutcome, Never>?>(nil)
      try await engine.change(to: Person.ben) {
        transport.hold("GET /v1/changes", at: gate)
        late.withLock { $0 = Task { await engine.sync() } }
        await gate.arrival()
      }
      gate.open()
      let cycle = try #require(late.withLock { $0 })
      #expect(await cycle.value == .synced)
      #expect(try store.record(.task, Self.id) == nil)
      #expect(
        Self.members(transport.requests)
          == [Person.ann, Person.ann, Person.ben].map(\.uuidString)
      )
      #expect(transport.requests.last?.url?.query() == nil)
      #expect(reporter.reported.isEmpty)
    }
  }

  // The person changes, and the new one makes an edit, between two of the cycle's reads.
  @Test(arguments: [chores.name, market.name])
  func anEditGoesAsWhoeverMadeIt(app: String) async throws {
    let definition = app == chores.name ? chores : market
    let interruption = Interruption(at: "SELECT cursor, reconciling FROM syncState")
    let transport = ScriptedTransport()
    try await withEngine(
      definition,
      transport: transport,
      configuration: interruption.configuration
    ) { store, engine, _ throws in
      interruption.run {
        try store.writer.write { db in
          try store.choose(Person.ben, synced: Person.ann, in: db)
        }
        try store.edit { edit in
          if app == chores.name {
            edit.write(.task, Self.id, [.title: .string("Rake")])
          } else {
            edit.write(.store, Self.id, [.name: .string("Market")])
          }
        }
      }
      #expect(await engine.sync() == .synced)
      #expect(try transport.pushed(in: definition).map(\.id) == [Self.id])
      let pushes = transport.requests.filter { $0.httpMethod == "POST" }
      #expect(
        pushes.map { $0.value(forHTTPHeaderField: definition.headers.member) }
          == [Person.ben.uuidString]
      )
      #expect(try store.outbox().isEmpty)
    }
  }
}

// Runs work of the test's just before the phone's database next runs a statement, as another thread
// may.
private final class Interruption: Sendable {
  private let statement: String
  private let work = Mutex<(@Sendable () throws -> Void)?>(nil)

  init(at statement: String) {
    self.statement = statement
  }

  var configuration: Configuration {
    var configuration = Configuration()
    configuration.prepareDatabase { [self] db in
      guard db.configuration.readonly else { return }
      db.trace { [self] event in
        guard event.description.hasPrefix(statement),
          let work = work.withLock({ $0.take() })
        else { return }
        let done = DispatchSemaphore(value: 0)
        DispatchQueue.global(qos: .userInitiated)
          .async {
            do {
              try work()
            } catch {
              Issue.record(error)
            }
            done.signal()
          }
        done.wait()
      }
    }
    return configuration
  }

  func run(_ work: @escaping @Sendable () throws -> Void) {
    self.work.withLock { $0 = work }
  }
}
