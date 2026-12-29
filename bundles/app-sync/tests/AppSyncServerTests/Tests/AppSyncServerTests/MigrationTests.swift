import AppSync
import AppSyncServer
import Foundation
import HTTPTypes
import HummingbirdTesting
import SQLiteNIO
import SampleApps
import Testing

struct MigrationTests {
  // What Groceries' server made before it used this package, which its production database holds.
  private static let firstTables = [
    """
    CREATE TABLE metadata (
      singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
      feed_id TEXT NOT NULL,
      head INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE records (
      type TEXT NOT NULL,
      id TEXT NOT NULL,
      fields TEXT NOT NULL,
      seq INTEGER NOT NULL,
      PRIMARY KEY (type, id)
    ) WITHOUT ROWID
    """,
    "CREATE UNIQUE INDEX records_by_seq ON records (seq)",
  ]

  @Test func aDatabaseFromBeforeThePackageGoesOnAsItWas() async throws {
    let server = try TestServer()
    defer { server.remove() }
    let feed = uuid("FEED0000-0000-4000-8000-000000000000")
    let clock = "2000:0:\(Person.ann.uuidString)"
    for statement in Self.firstTables { try await server.query(statement) }
    try await server.query(
      "INSERT INTO metadata (singleton, feed_id, head) VALUES (1, '\(feed.uuidString)', 7)",
      """
      INSERT INTO records (type, id, fields, seq) VALUES ('store', '\(Records.storeID.uuidString)',
        '{"name":{"clock":"\(clock)","value":"Costco"}}', 7)
      """,
      "PRAGMA user_version = 1"
    )
    try await server.runKeepingFiles { client in
      let phone = Phone(client: client)
      let caughtUp = FeedCursor(feedID: feed, seq: 7)
      let poll = try await phone.pull(
        after: caughtUp.description,
        ifNoneMatch: caughtUp.entityTag
      )
      #expect(poll.status == .notModified)
      let page = try await phone.pull(after: "\(feed.uuidString):6").decode(PullResponse.self)
      #expect(page.changes.first?.fields["name"]?.value == .string("Costco"))
      _ = try await phone.push([Records.store(UUID(), name: "Safeway", clock: phone.clock(3_000))])
      let next = try await phone.pull(after: caughtUp.description).decode(PullResponse.self)
      #expect(next.cursor == "\(feed.uuidString):8")
      #expect(next.changes.count == 1)
    }
    // The app's own later migration has run beside it.
    #expect(try await server.query("SELECT * FROM events").isEmpty)
  }

  // A database that ran the first migration never runs it again, so what it makes can't change.
  @Test func theFirstMigrationMakesTheSameTablesForGood() async throws {
    let server = try TestServer()
    defer { server.remove() }
    try await server.runKeepingFiles { _ in }
    let rows = try await server.query(
      """
      SELECT sql FROM sqlite_schema
      WHERE sql IS NOT NULL AND name IN ('metadata', 'records', 'records_by_seq') ORDER BY name
      """
    )
    #expect(rows.compactMap { $0.column("sql")?.string } == Self.firstTables)

    let ruled = try TestServer(ChoresServer())
    defer { ruled.remove() }
    try await ruled.runKeepingFiles { _ in }
    let tables = try await ruled.query(
      """
      SELECT name, group_concat(column) AS columns FROM (
        SELECT m.name, p.name || ' ' || p.type || p.pk AS column
        FROM sqlite_schema AS m JOIN pragma_table_info(m.name) AS p
        WHERE m.name IN ('feeds', 'records', 'entries') ORDER BY m.name, p.cid
      ) GROUP BY name ORDER BY name
      """
    )
    #expect(
      tables.compactMap { $0.column("columns")?.string } == [
        "feed TEXT1,type TEXT2,id TEXT3,seq INTEGER0,removed INTEGER0",
        "name TEXT1,id TEXT0,head INTEGER0", "type TEXT1,id TEXT2,fields TEXT0",
      ]
    )
  }

  // One that fails leaves the database as it was, for the next start to try again.
  @Test func aMigrationThatFailsRollsBack() async throws {
    let server = try TestServer(ChoresServer())
    defer { server.remove() }
    try await server.runKeepingFiles { _ in }
    let broken = ChoresServer(
      laterMigrations: [Migration("CREATE TABLE extra (id TEXT)", "CREATE NONSENSE")]
    )
    await #expect(throws: (any Error).self) {
      try await buildApplication(broken, server.configuration).test(.router) { _ in }
    }
    #expect(
      try await server.query("SELECT name FROM sqlite_schema WHERE name = 'extra'").isEmpty
    )
    let version = try await server.query("PRAGMA user_version").first
    #expect(version?.column("user_version")?.integer == 2)
  }

  // As a test's time limit cancels one. A connection left open would end the whole test process.
  @Test func aStartCancelledInAMigrationClosesTheDatabase() async throws {
    let server = try TestServer(ChoresServer())
    defer { server.remove() }
    let cancelled = ChoresServer(
      laterMigrations: [Migration { _ in unsafe withUnsafeCurrentTask { unsafe $0?.cancel() } }]
    )
    let start = Task { try await rotateFeeds(of: cancelled, databasePath: server.databasePath) }
    await #expect(throws: CancellationError.self) { try await start.value }
    // The next start opens it and goes on from there.
    try await server.runKeepingFiles { _ in }
  }
}
