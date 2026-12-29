import AppSync
import AppSyncHarness
import AppSyncPhone
import AppSyncServer
import Foundation
import GRDB
import SQLiteNIO
import SampleApps
import SamplePhones
import Testing

// Either app's server, which notes when its feeds rotated.
struct SampleServer: ServerApp {
  let definition: SyncDefinition
  let migrations: [Migration] = [
    .syncTables, Migration("CREATE TABLE rotations (at INTEGER NOT NULL)"),
  ]

  func feedsRotated(at time: Int, in transaction: Transaction) async throws {
    try await transaction.execute("INSERT INTO rotations (at) VALUES (?)", [.integer(time)])
  }
}

extension HarnessServer {
  // Erases a record from an app with a feed rule, beside the running server, as the adopter page says
  // to.
  func erase(_ type: RecordType, _ id: UUID) async throws {
    let record = "type = '\(type.rawValue)' AND id = '\(id.uuidString)'"
    try await query(
      "BEGIN IMMEDIATE",
      """
      UPDATE feeds SET head = head + 1
      WHERE name IN (SELECT feed FROM entries WHERE \(record) AND removed = 0)
      """,
      """
      UPDATE entries SET removed = 1, seq = (SELECT head FROM feeds WHERE name = feed)
      WHERE \(record) AND removed = 0
      """,
      "DELETE FROM records WHERE \(record)",
      "COMMIT"
    )
  }

  // The ID of each record that the server stores, whether or not a feed carries it.
  func storedIDs() async throws -> [String] {
    try await query("SELECT id FROM records ORDER BY id").compactMap { $0.column("id")?.string }
  }

  // Runs statements on the server's database, from a connection of its own, and returns the last
  // one's rows.
  @discardableResult
  private func query(_ statements: String...) async throws -> [SQLiteRow] {
    let connection = try await SQLiteConnection.open(storage: .file(path: databasePath))
    // In a task of its own, since a cancelled task runs nothing on the connection.
    func close() async throws { try await Task { try await connection.close() }.value }
    do {
      var rows: [SQLiteRow] = []
      for statement in statements { rows = try await connection.query(statement) }
      try await close()
      return rows
    } catch {
      try await close()
      throw error
    }
  }
}

// One person's phone, with a database and a time of its own.
struct TestPhone: HarnessPhone {
  let store: PhoneStore
  let engine: SyncEngine
  let link = ServerLink()
  let client: ClientHeader
  let time = PhoneTime()
  let reporter = RecordingReporter()
  private let phone: SamplePhone

  // A new phone, or one set up from the backup of `original`.
  init(
    _ definition: SyncDefinition,
    of member: UUID?,
    from original: TestPhone? = nil,
    now: @escaping @Sendable () -> ContinuousClock.Instant = { ContinuousClock.now }
  ) throws {
    let directory = URL.temporaryDirectory
      .appending(path: "AppSyncHarnessTests-\(UUID().uuidString)")
    try original?.phone.copyDatabase(to: directory)
    phone = try SamplePhone(definition, in: directory, time: time.source)
    store = phone.store
    if let member { try store.choose(member) }
    client = try #require(ClientHeader(version: "1.0", build: 7))
    engine = SyncEngine(
      store: store,
      server: .harness(definition, client: client),
      transport: link,
      reporter: reporter,
      now: now
    )
  }

  func remove() throws { try FileManager.default.removeItem(at: phone.directory) }

  // Writes fields of one record in one edit.
  func write(_ type: RecordType, _ id: UUID, _ values: [FieldName: FieldValue]) throws {
    try store.edit { edit in edit.write(type, id, values) }
  }

  func text(_ field: FieldName, of type: RecordType, _ id: UUID) throws -> String? {
    try record(type, id)?.string(field)
  }
}

// Runs `body` with Ann's and Ben's phones and the app's server, none of which has anything yet.
func withPhones<Result>(
  _ definition: SyncDefinition,
  clock: SharedClock? = nil,
  _ body: (HarnessServer<SampleServer>, TestPhone, TestPhone) async throws -> Result
) async throws -> Result {
  let server = HarnessServer(SampleServer(definition: definition))
  defer { server.remove() }
  let now: @Sendable () -> ContinuousClock.Instant = { clock?.instant ?? ContinuousClock.now }
  let ann = try TestPhone(definition, of: Person.ann, now: now)
  let ben = try TestPhone(definition, of: Person.ben, now: now)
  let result = try await body(server, ann, ben)
  try ann.remove()
  try ben.remove()
  return result
}
