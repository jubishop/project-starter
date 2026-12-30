import AppSync
import Foundation
import HTTPTypes
import HummingbirdTesting
import SQLiteNIO
import SampleApps
import Synchronization
import Testing

@testable import AppSyncServer

// What a push may erase, and what the server answers.
@Suite(.timeLimit(.minutes(5)))
struct ErasureTests {
  private static let rake = RecordKey(
    type: .task,
    id: uuid("7A000000-0000-4000-8000-000000000001")
  )
  private static let sweep = RecordKey(
    type: .task,
    id: uuid("7A000000-0000-4000-8000-000000000002")
  )

  private struct Chores {
    let ann: Phone
    let ben: Phone
    let server: TestServer<ChoresServer>

    // What the server holds.
    func stored() async throws -> [String?] {
      try await server.query("SELECT id FROM records ORDER BY id")
        .map { $0.column("id")?.string }
    }
  }

  // Runs `body` with a server that lets go of whatever `letsGo` returns, and with two of Ann's tasks.
  private func withChores(
    letsGo: (@Sendable (ErasureRequest) -> [SyncRecord])? = { $0.records },
    isPrivate: Bool = false,
    _ body: @Sendable (Chores) async throws -> Void
  ) async throws {
    let server = try TestServer(ChoresServer(letsGo: letsGo))
    try await server.run { client in
      let people = Chores(
        ann: Phone(client: client, definition: chores),
        ben: Phone(client: client, definition: chores, member: Person.ben),
        server: server
      )
      _ = try await people.ann.push([
        Self.task(Self.rake, "Rake", people.ann.clock(1), isPrivate: isPrivate),
        Self.task(Self.sweep, "Sweep", people.ann.clock(1), isPrivate: isPrivate),
      ])
      try await body(people)
    }
  }

  private static func task(
    _ key: RecordKey,
    _ title: String,
    _ clock: SyncClock,
    isPrivate: Bool = false
  ) -> SyncRecord {
    record(
      key.type,
      key.id,
      clock,
      [.title: .string(title), .list: .id(Person.ann), .isPrivate: .bool(isPrivate)]
    )
  }

  @Test func theAppSeesTheUnitAsItIsOnceThePushIsMerged() async throws {
    let seen = Mutex<[ErasureRequest]>([])
    let letsGo: @Sendable (ErasureRequest) -> [SyncRecord] = { request in
      seen.withLock { $0.append(request) }
      return request.records
    }
    try await withChores(letsGo: letsGo) { chores in
      let lacked = RecordKey(type: .task, id: UUID())
      let rename = record(
        .task,
        Self.rake.id,
        chores.ann.clock(2),
        [.title: .string("Rake leaves")]
      )
      // The rake twice, and a task that the server doesn't have.
      let units = [[Self.rake, lacked, Self.rake], [Self.sweep, Self.rake]]
      let push = try await chores.ann.push([rename], erasing: units)
      let answer = try push.decode(PushResponse.self)
      #expect(answer.erasures == [ErasureAnswer(), ErasureAnswer()])

      let requests = seen.withLock { $0 }
      #expect(requests.map(\.asked) == [[Self.rake, lacked], [Self.sweep, Self.rake]])
      #expect(
        requests.map { $0.records.map { $0.string(.title) } } == [["Rake leaves"], ["Sweep"]]
      )
      #expect(requests.first?.arrival.member == Person.ann)
      #expect(try await chores.stored() == [])
      let rows = try await chores.server.query("SELECT title, client FROM erasures")
      #expect(rows.map { $0.column("title")?.string } == ["Rake leaves", "Sweep"])
      #expect(rows.map { $0.column("client")?.string } == ["ios/1.0.0/10", "ios/1.0.0/10"])
      let page = try await chores.ben.pull().decode(PullResponse.self)
      #expect(page.changes.isEmpty)
      #expect(page.removed == [WireKey(Self.rake), WireKey(Self.sweep)])
    }
  }

  @Test func anAppThatDoesNotSayLetsNothingGo() async throws {
    try await withChores(letsGo: nil) { chores in
      let before = try await chores.ann.pull()
      let answer = try await chores.ann.push(erasing: [[Self.rake, Self.sweep]])
        .decode(PushResponse.self)
      let changes = try before.decode(PullResponse.self).changes
      #expect(changes.count == 2)
      #expect(answer.erasures == [ErasureAnswer(kept: changes)])
      #expect(try await chores.ann.pull().body == before.body)
    }
  }

  // The app can't name a record that the phone didn't.
  @Test func nothingGoesThatThePhoneDidNotErase() async throws {
    let both: @Sendable (ErasureRequest) -> [SyncRecord] = { request in
      request.records + [Self.sweep].map { SyncRecord(type: $0.type, id: $0.id) }
    }
    try await withChores(letsGo: both) { chores in
      let answer = try await chores.ann.push(erasing: [[Self.rake]]).decode(PushResponse.self)
      #expect(answer.erasures == [ErasureAnswer()])
      #expect(try await chores.stored() == [Self.sweep.id.uuidString])
    }
  }

  // Ben's phone erases tasks it held until Ann hid them. It hears that they are gone, and learns
  // nothing of them.
  @Test func aPhoneErasesNothingItsFeedDoesNotCarry() async throws {
    try await withChores(isPrivate: true) { chores in
      let before = try await chores.ann.pull()
      let push = try await chores.ben.push(erasing: [[Self.rake, Self.sweep]])
      #expect(!push.text.contains("Rake"))
      #expect(try push.decode(PushResponse.self).erasures == [ErasureAnswer()])
      #expect(try await chores.ann.pull().body == before.body)
      let page = try await chores.ben.pull().decode(PullResponse.self)
      #expect(page.changes.isEmpty)
      #expect(page.removed == [WireKey(Self.rake), WireKey(Self.sweep)])
      #expect(try await chores.server.query("SELECT * FROM erasures").isEmpty)
    }
  }

  // The refused write could be the one that lets the app erase the task, so the phone sends the unit
  // again once it has settled that. Another unit doesn't wait for it.
  @Test func aUnitWaitsForItsRefusedWrites() async throws {
    try await withChores { chores in
      let long = String(repeating: "a", count: 201)
      let bad = record(.task, Self.rake.id, chores.ann.clock(2), [.title: .string(long)])
      let push = try await chores.ann.push([bad], erasing: [[Self.rake], [Self.sweep]])
      let answer = try push.decode(PushResponse.self)
      #expect(answer.rejections.map(\.reason) == [.outsideLimits])
      #expect(answer.erasures == [nil, ErasureAnswer()])
      #expect(try await chores.stored() == [Self.rake.id.uuidString])
    }
  }

  // As a newer build sends to a server whose deployment rolled back.
  @Test func aUnitOfATypeTheServerDoesNotKnowWaits() async throws {
    try await withChores { chores in
      let unit = WireErasure(records: [WireKey(Self.rake), WireKey(type: "tool", id: "\(UUID())")])
      let answer = try await chores.ann.push(erasing: [unit]).decode(PushResponse.self)
      #expect(answer.erasures == [nil])
      #expect(try await chores.stored().count == 2)
    }
  }

  @Test func aPushErasesOnlySoManyRecords() async throws {
    try await withChores { chores in
      let ids = (0..<SyncLimits.pushRecords).map { _ in RecordKey(type: .task, id: UUID()) }
      let tooMany = try await chores.ann.push(erasing: [ids, [Self.rake]])
      #expect(tooMany.errorCode == .tooLarge)
      #expect(try await chores.stored().count == 2)
      let most = try await chores.ann.push(erasing: [ids.dropLast() + [Self.rake]])
      #expect(try most.decode(PushResponse.self).erasures == [ErasureAnswer()])
      #expect(try await chores.stored() == [Self.sweep.id.uuidString])
    }
  }

  // The app's hook fails for the second task, whose push also adds a third.
  @Test func aFailedErasureRollsBackItsPush() async throws {
    try await withChores { chores in
      let before = try await chores.ann.pull()
      let push = try await chores.ann.push(
        [
          record(.task, Self.sweep.id, chores.ann.clock(2), [.title: .string("Keep me")]),
          Self.task(RecordKey(type: .task, id: UUID()), "Mow", chores.ann.clock(2)),
        ],
        erasing: [[Self.rake, Self.sweep]]
      )
      #expect(push.status == .internalServerError)
      #expect(try await chores.ann.pull().body == before.body)
      #expect(try await chores.server.query("SELECT * FROM erasures").isEmpty)
    }
  }

  // Only the phone that added it and erased it in one push could push it again.
  @Test func aTaskAddedAndErasedAtOnceShowsNobodyElseAnything() async throws {
    try await withChores { chores in
      let key = RecordKey(type: .task, id: UUID())
      let task = Self.task(key, "Mow", chores.ann.clock(2))
      _ = try await chores.ann.push([task], erasing: [[key]])
      let page = try await chores.ben.pull().decode(PullResponse.self)
      #expect(page.changes.count == 2)
      #expect(page.removed.isEmpty)
      #expect(try await chores.ann.pull().decode(PullResponse.self).removed == [WireKey(key)])
      // The same push again, as one that the phone gave up on can still arrive.
      _ = try await chores.ann.push([task], erasing: [[key]])
      #expect(try await chores.stored().count == 2)
      #expect(try await chores.server.query("SELECT * FROM erasures").count == 1)
    }
  }

  @Test(arguments: [false, true])
  func aHeldPullHearsOfAnErasureInItsOwnFeedAlone(byServer: Bool) async throws {
    try await withChores(isPrivate: true) { chores in
      await chores.server.clock.waitForSleepers(1)
      var pulls: [Task<TestResponse, any Error>] = []
      for phone in [chores.ann, chores.ben] {
        let cursor = try await phone.pull().decode(PullResponse.self).cursor
        pulls.append(
          Task { try await phone.pull(after: cursor, ifNoneMatch: "\"\(cursor)\"", wait: "25") }
        )
      }
      await chores.server.clock.waitForSleepers(3)
      if byServer {
        #expect(try await chores.ann.send(.delete, "/v1/tasks").status == .noContent)
      } else {
        _ = try await chores.ann.push(erasing: [[Self.rake]])
      }
      let page = try await pulls[0].value.decode(PullResponse.self)
      #expect(page.removed.count == (byServer ? 2 : 1))
      // It would have answered with a 200 had anything ended its wait.
      chores.server.clock.advance(by: .seconds(25))
      #expect(try await pulls[1].value.status == .notModified)
    }
  }

  // A later release gave the app a third feed, and its deployment rolled back. The release after
  // that finds the task gone from that feed too.
  @Test func anErasureReachesAFeedThatThisReleaseLacks() async throws {
    try await withChores { chores in
      let task = "'task', '\(Self.rake.id.uuidString)'"
      try await chores.server.query(
        "INSERT INTO feeds (name, id, head) VALUES ('cat', '\(UUID().uuidString)', 7)",
        "INSERT INTO entries (feed, type, id, seq, removed) VALUES ('cat', \(task), 7, 0)"
      )
      _ = try await chores.ann.push(erasing: [[Self.rake]])
      let rows = try await chores.server.query(
        """
        SELECT seq, removed, head FROM entries JOIN feeds ON name = feed WHERE feed = 'cat'
        """
      )
      #expect(rows.map { $0.column("seq")?.integer } == [8])
      #expect(rows.map { $0.column("removed")?.integer } == [1])
      #expect(rows.map { $0.column("head")?.integer } == [8])
    }
  }

  // With one feed, nothing could tell the other phones, so the server answers as one that knows
  // nothing of erasures does, and the app's own code hears that it can't.
  @Test func anAppWithOneFeedErasesNothing() async throws {
    try await withServer { client in
      let phone = Phone(client: client)
      let store = Records.store(name: "Costco", clock: phone.clock(1))
      let push = try await phone.push([store], erasing: [[store.key]])
      #expect(push.text == #"{"rejections":[]}"#)
      let page = try await phone.pull().decode(PullResponse.self)
      #expect(page.changes == [WireRecord(store)])
    }
    let server = try TestServer()
    defer { server.remove() }
    let store = try await Store.open(path: server.databasePath, for: server.app)
    await #expect(throws: StoreError.cannotErase) {
      try await store.write { try await $0.erase([RecordKey(type: .store, id: UUID())]) }
    }
    try await store.close()
  }
}
