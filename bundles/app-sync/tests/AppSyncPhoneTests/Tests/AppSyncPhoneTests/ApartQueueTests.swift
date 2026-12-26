import AppSync
import Foundation
import GRDB
import SampleApps
import Testing

@testable import AppSyncPhone

// Records that an app keeps in a queue of its own, which travel apart from the feeds.
@Suite(.timeLimit(.minutes(1)))
struct ApartQueueTests {
  // A log of what happens in the app, one row an event.
  private struct EventLog: ApartQueue {
    static let pushBytes = 4_096

    func add(_ kinds: [String], to store: PhoneStore) throws {
      try store.writer.write { db in
        try db.execute(
          sql: "CREATE TABLE IF NOT EXISTS event (seq INTEGER PRIMARY KEY, kind TEXT NOT NULL)"
        )
        for kind in kinds {
          try db.execute(sql: "INSERT INTO event (kind) VALUES (?)", arguments: [kind])
        }
      }
    }

    func waiting(in store: PhoneStore) throws -> [String] {
      try store.read { db in try String.fetchAll(db, sql: "SELECT kind FROM event ORDER BY seq") }
    }

    func next(from member: UUID, on phone: UUID, in db: Database) throws -> ApartBatch? {
      var batch = try PushBatch(bytes: Self.pushBytes)
      var rows: [Int64] = []
      for row in try Row.fetchAll(db, sql: "SELECT * FROM event ORDER BY seq") {
        let event = record(
          .event,
          UUID(),
          .zero(phone: phone),
          [
            .kind: .string(row["kind"]), .happenedAt: .integer(1),
            .payload: .object(["member": .string(member.uuidString)]),
          ]
        )
        guard try batch.add(event) else { return ApartBatch(push: batch, rows: rows, more: true) }
        rows.append(row["seq"])
      }
      return rows.isEmpty ? nil : ApartBatch(push: batch, rows: rows, more: false)
    }

    func remove(_ batch: ApartBatch, in db: Database) throws {
      for seq in batch.rows {
        try db.execute(sql: "DELETE FROM event WHERE seq = ?", arguments: [seq])
      }
    }
  }

  @Test func theyGoInPushesOfTheirOwnOldestFirst() async throws {
    let log = EventLog()
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, member: nil, apart: log) { store, engine, _ throws in
      let kinds = (1...40).map { "event \($0)" }
      try log.add(kinds, to: store)
      // Until someone chooses who uses the phone, they are nobody's.
      #expect(await engine.pushApart() == false)
      #expect(transport.requests.isEmpty)

      try store.choose(Person.ben)
      try store.added("Milk")
      #expect(await engine.sync() == .synced)
      #expect(try transport.pushed().map(\.type) == [.item])
      #expect(try log.waiting(in: store) == kinds)

      let cycle = transport.requests.count
      while await engine.pushApart() {}
      let pushes = Array(transport.requests.dropFirst(cycle))
      #expect(pushes.count > 1)
      #expect(pushes.allSatisfy { ($0.httpBody?.count ?? 0) <= EventLog.pushBytes })
      #expect(
        pushes.allSatisfy {
          $0.value(forHTTPHeaderField: market.headers.member) == Person.ben.uuidString
        }
      )
      let sent = try pushes.flatMap { try ScriptedTransport.pushed($0) }
      #expect(sent.map { $0.string(.kind) } == kinds)
      #expect(try log.waiting(in: store).isEmpty)
      #expect(await engine.pushApart() == false)
      #expect(transport.requests.count == cycle + pushes.count)
    }
  }

  // Nothing hangs on them, so a failure waits quietly for the push after a later cycle. A refusal
  // drops them, or they would hold up the rest for good.
  @Test func aFailedPushKeepsThemAndARefusedOneIsReported() async throws {
    let log = EventLog()
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, apart: log) { store, engine, reporter throws in
      try log.add(["opened"], to: store)
      for code in [URLError.Code.timedOut, .notConnectedToInternet] {
        transport.answer { _ in throw URLError(code) }
        #expect(await engine.pushApart() == false)
      }
      transport.answer { _ in (500, Data()) }
      #expect(await engine.pushApart() == false)
      #expect(try log.waiting(in: store) == ["opened"])
      #expect(reporter.reported.isEmpty)

      transport.answer { request in
        let rejections = try ScriptedTransport.pushed(request)
          .map { event in
            Rejection(
              type: event.type.rawValue,
              id: event.id.uuidString,
              reason: .invalidValue,
              current: nil
            )
          }
        return (200, try SyncJSON.encode(PushResponse(rejections: rejections)))
      }
      #expect(await engine.pushApart() == false)
      #expect(try log.waiting(in: store).isEmpty)
      #expect(reporter.reported == [.rejected(type: "event", reason: "INVALID_VALUE")])
    }
  }
}
