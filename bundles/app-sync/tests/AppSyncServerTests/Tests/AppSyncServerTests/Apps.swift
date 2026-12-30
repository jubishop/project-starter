import AppSync
import AppSyncServer
import Foundation
import SQLiteNIO
import SampleApps

// The market's server, which keeps the events phones send and drops a type older builds still push.
struct MarketServer: ServerApp {
  let definition = market
  let retiredTypes: Set<String> = ["coupon"]
  let migrations: [Migration] = [
    .syncTables,
    Migration(
      """
      CREATE TABLE events (
        id TEXT PRIMARY KEY NOT NULL,
        member TEXT NOT NULL,
        client TEXT NOT NULL,
        received INTEGER NOT NULL,
        payload TEXT NOT NULL
      ) WITHOUT ROWID
      """
    ),
  ]

  func keep(
    _ record: SyncRecord,
    from arrival: Arrival,
    in transaction: Transaction
  ) async throws {
    guard case .object(let payload) = record.value(.payload) else { return }
    try await transaction.execute(
      "INSERT OR IGNORE INTO events (id, member, client, received, payload) VALUES (?, ?, ?, ?, ?)",
      [
        .text(record.id.uuidString), .text(arrival.member.uuidString),
        .text(arrival.client.description), .integer(arrival.time),
        .text(String(decoding: try JSONEncoder().encode(payload), as: UTF8.self)),
      ]
    )
  }
}

// The chores' server, with something of its own in every place an app can add to it.
struct ChoresServer: ServerApp {
  struct Refused: Error {}

  // What a phone sends the route that names it.
  struct Device: Codable, Equatable {
    var token: String
  }

  var definition = chores
  // Migrations after those of its first release.
  var laterMigrations: [Migration] = []
  // How long its reminder waits for a commit.
  var reminderWait: Duration?
  // What it lets go of a unit that a phone erased, or nil to leave that to what every app does.
  var letsGo: (@Sendable (ErasureRequest) -> [SyncRecord])?

  var migrations: [Migration] {
    [
      .syncTables,
      Migration(
        "CREATE TABLE changes (task TEXT, before TEXT, after TEXT, pushed INTEGER, client TEXT)",
        "CREATE TABLE rotations (at INTEGER NOT NULL)",
        "CREATE TABLE devices (id TEXT PRIMARY KEY NOT NULL, token TEXT NOT NULL, member TEXT)",
        "CREATE TABLE reminders (tasks INTEGER NOT NULL)",
        "CREATE TABLE erasures (title TEXT NOT NULL, client TEXT, tasks INTEGER NOT NULL)"
      ),
    ] + laterMigrations
  }

  func recordChanged(_ change: RecordChange, in transaction: Transaction) async throws {
    let held = try await transaction.record(.task, change.after.id)
    guard held == change.after, change.after.string(.title) != "Refuse me" else { throw Refused() }
    if change.after.string(.title) == "Reject me" { throw RejectionReason.invalidValue }
    try await transaction.execute(
      "INSERT INTO changes (task, before, after, pushed, client) VALUES (?, ?, ?, ?, ?)",
      [
        .text(change.after.id.uuidString),
        change.before.map { .text($0.string(.title)) } ?? .null,
        .text(change.after.string(.title)), .integer(change.pushed.fields.count),
        .text(change.arrival.client.description),
      ]
    )
  }

  func recordsToErase(
    _ request: ErasureRequest,
    in transaction: Transaction
  ) async throws -> [SyncRecord] {
    letsGo?(request) ?? []
  }

  // It notes how many tasks are left, too.
  func recordErased(_ erasure: RecordErasure, in transaction: Transaction) async throws {
    guard erasure.record.string(.title) != "Keep me" else { throw Refused() }
    try await transaction.execute(
      "INSERT INTO erasures (title, client, tasks) VALUES (?, ?, ?)",
      [
        .text(erasure.record.string(.title)),
        erasure.arrival.map { .text($0.client.description) } ?? .null,
        .integer(try await transaction.records(.task).count),
      ]
    )
  }

  func feedsRotated(at time: Int, in transaction: Transaction) async throws {
    try await transaction.execute("INSERT INTO rotations (at) VALUES (?)", [.integer(time)])
  }

  func routes(on server: Server) -> [ServerRoute] {
    [
      // Erases every task, as the server's own code may.
      ServerRoute(.delete, "/v1/tasks") { _ in
        try await server.write { transaction in
          try await transaction.erase(try await transaction.records(.task).map(\.key))
        }
        return .noContent
      },
      ServerRoute(.put, "/v1/devices/:id", needsMember: false) { request in
        guard let id = request.parameter("id"), id != "none" else {
          throw APIError.badRequest("The device has no ID.")
        }
        let device = try await request.json(Device.self, limit: 100)
        try await server.write { transaction in
          _ = try await transaction.execute(
            "INSERT INTO devices (id, token, member) VALUES (?, ?, ?)",
            [
              .text(id), .text(device.token),
              request.member.map { .text($0.uuidString) } ?? .null,
            ]
          )
        }
        return .noContent
      },
      ServerRoute(.get, "/v1/tasks/count") { request in
        guard let member = request.member else { throw APIError.notFound }
        let tasks = try await server.read { try await $0.records(.task) }
        let mine = tasks.filter { $0.id(.list) == member }
        guard let title = request.query("title") else { return try .json(["count": mine.count]) }
        return try .json(["count": mine.count { $0.string(.title) == title }], status: 203)
      },
      ServerRoute(.post, "/v1/fail") { _ in throw Refused() },
      ServerRoute(.delete, "/v1/teapot") { _ in
        throw APIError(status: 418, code: SyncErrorCode(rawValue: "TEAPOT"), "Short and stout.")
      },
    ]
  }

  // A reminder of how many tasks there are, after each commit that isn't its own.
  func services(on server: Server) -> [ServerService] {
    guard let reminderWait else { return [] }
    return [
      ServerService {
        let commits = server.commits()
        while true {
          try await commits.next(within: reminderWait)
          let count = try await server.read { try await $0.records(.task).count }
          let last = try await server.read {
            try await $0.execute("SELECT MAX(tasks) AS tasks FROM reminders").first?
              .column("tasks")?
              .integer
          }
          guard count != last else { continue }
          try await server.write { transaction in
            _ = try await transaction.execute(
              "INSERT INTO reminders (tasks) VALUES (?)",
              [.integer(count)]
            )
          }
        }
      },
      .daily("tidying", on: server) { throw Refused() },
    ]
  }
}
