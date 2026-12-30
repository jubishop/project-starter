import AppSync
import AppSyncHarness
import AppSyncPhone
import AppSyncServer
import Foundation
import GRDB
import SQLiteNIO
import SampleApps
import SamplePhones
import Synchronization
import Testing

// Either app's server, which notes when its feeds rotated and what was erased.
struct SampleServer: ServerApp {
  let definition: SyncDefinition
  // Whether it erases every deleted task as it starts and then daily.
  var erasesDaily = false
  let migrations: [Migration] = [
    .syncTables, Migration("CREATE TABLE rotations (at INTEGER NOT NULL)"),
    Migration("CREATE TABLE erased (id TEXT NOT NULL, title TEXT NOT NULL, member TEXT)"),
  ]

  func feedsRotated(at time: Int, in transaction: Transaction) async throws {
    try await transaction.execute("INSERT INTO rotations (at) VALUES (?)", [.integer(time)])
  }

  // A unit goes only while its first task is deleted, and then without the others that aren't.
  func recordsToErase(
    _ request: ErasureRequest,
    in transaction: Transaction
  ) async throws -> [SyncRecord] {
    guard let first = request.records.first, first.key == request.asked.first, first.deleted else {
      return []
    }
    return request.records.filter(\.deleted)
  }

  func recordErased(_ erasure: RecordErasure, in transaction: Transaction) async throws {
    try await transaction.execute(
      "INSERT INTO erased (id, title, member) VALUES (?, ?, ?)",
      [
        .text(erasure.record.id.uuidString), .text(erasure.record.string(.title)),
        erasure.arrival.map { .text($0.member.uuidString) } ?? .null,
      ]
    )
  }

  func services(on server: Server) -> [ServerService] {
    guard erasesDaily else { return [] }
    return [
      .daily("erasing", on: server) {
        try await server.write { transaction in
          let deleted = try await transaction.records(.task).filter(\.deleted)
          try await transaction.erase(deleted.map(\.key))
        }
      }
    ]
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

  // What the app heard was erased, by title, each with the member who asked, or nil for the server.
  func erased() async throws -> [String: UUID?] {
    let rows = try await query("SELECT title, member FROM erased")
    let erased = rows.map { row in
      (
        row.column("title")?.string ?? "",
        row.column("member")?.string.flatMap { UUID(uuidString: $0) }
      )
    }
    // Hearing of one twice is a mistake.
    try #require(Set(erased.map(\.0)).count == erased.count)
    return Dictionary(uniqueKeysWithValues: erased)
  }

  // The file that the server keeps a photo in.
  func file(of photo: Data) -> URL {
    let address = PhotoAddress.of(photo)
    return directory.appending(path: "photos/\(address.prefix(2))/\(address).jpg")
  }

  func has(_ photo: Data) -> Bool {
    FileManager.default.fileExists(atPath: file(of: photo).path(percentEncoded: false))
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

// A link to a server from before phones could erase, which reads past what they erased and says
// nothing of it, until the server is updated.
final class OlderServerLink: HTTPTransport {
  private let link: ServerLink
  private let isOlder = Mutex(false)

  init(_ link: ServerLink) { self.link = link }

  func use(olderServer: Bool) { isOlder.withLock { $0 = olderServer } }

  func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
    var request = request
    if isOlder.withLock({ $0 }), request.httpMethod == "POST", let body = request.httpBody {
      var push = try JSONDecoder().decode(PushRequest.self, from: body)
      push.erasures = nil
      request.httpBody = try JSONEncoder().encode(push)
    }
    return try await link.send(request)
  }
}

// One person's phone, with a database and a time of its own.
struct TestPhone: HarnessPhone {
  let store: PhoneStore
  let engine: SyncEngine
  let link = ServerLink()
  let olderLink: OlderServerLink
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
    olderLink = OlderServerLink(link)
    engine = SyncEngine(
      store: store,
      server: .harness(definition, client: client),
      transport: olderLink,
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
  erasesDaily: Bool = false,
  clock: SharedClock? = nil,
  _ body: (HarnessServer<SampleServer>, TestPhone, TestPhone) async throws -> Result
) async throws -> Result {
  let server = HarnessServer(SampleServer(definition: definition, erasesDaily: erasesDaily))
  defer { server.remove() }
  let now: @Sendable () -> ContinuousClock.Instant = { clock?.instant ?? ContinuousClock.now }
  let ann = try TestPhone(definition, of: Person.ann, now: now)
  let ben = try TestPhone(definition, of: Person.ben, now: now)
  let result = try await body(server, ann, ben)
  try ann.remove()
  try ben.remove()
  return result
}
