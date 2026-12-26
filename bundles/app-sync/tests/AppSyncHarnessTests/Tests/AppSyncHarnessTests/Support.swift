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
