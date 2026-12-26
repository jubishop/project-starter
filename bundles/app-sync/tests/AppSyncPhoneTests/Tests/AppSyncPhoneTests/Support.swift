import AppSync
import Foundation
import GRDB
import SampleApps
import SamplePhones
import Synchronization
import Testing

@testable import AppSyncPhone

// A time source the test sets.
final class FakeTime: Sendable {
  private let date: Mutex<Date>

  init(_ date: Date = Date(timeIntervalSince1970: 1_765_931_234)) {
    self.date = Mutex(date)
  }

  var source: TimeSource { TimeSource { [self] in date.withLock { $0 } } }

  var now: Date { date.withLock { $0 } }

  func advance(by seconds: TimeInterval) {
    date.withLock { $0 += seconds }
  }
}

// Runs `body` with a directory that it removes afterward.
@discardableResult
func withTemporaryDirectory<Result>(_ body: (URL) throws -> Result) throws -> Result {
  let directory = temporaryDirectory()
  defer { remove(directory) }
  return try body(directory)
}

@discardableResult
func withAsyncTemporaryDirectory<Result>(
  _ body: (URL) async throws -> Result
) async throws -> Result {
  let directory = temporaryDirectory()
  defer { remove(directory) }
  return try await body(directory)
}

private func temporaryDirectory() -> URL {
  URL.temporaryDirectory.appending(path: "AppSyncPhoneTests-\(UUID().uuidString)")
}

private func remove(_ directory: URL) {
  guard FileManager.default.fileExists(atPath: directory.path(percentEncoded: false)) else {
    return
  }
  do {
    try FileManager.default.removeItem(at: directory)
  } catch {
    Issue.record(error, "Could not remove \(directory)")
  }
}

// Runs `body` with a store on a fresh database, on a phone that Ann uses unless `member` says
// otherwise. With nil, nobody has chosen who uses it.
@discardableResult
func withStore<Result>(
  _ definition: SyncDefinition = market,
  member: UUID? = Person.ann,
  _ body: (PhoneStore, FakeTime) throws -> Result
) throws -> Result {
  try withTemporaryDirectory { directory in
    let time = FakeTime()
    let store = try SamplePhone(definition, in: directory, time: time.source).store
    if let member { try store.choose(member) }
    return try body(store, time)
  }
}

// What the market does with its records, as an app's own code would.
extension PhoneStore {
  // Adds an item by name and returns its ID, which derives from the name.
  @discardableResult
  func added(_ name: String) throws -> UUID {
    let id = RecordID.item(name: name)
    try edit { edit in
      edit.write(.item, id, [.name: .string(name)], clock: edit.zero)
      edit.write(.item, id, [.deleted: .bool(false)])
    }
    return id
  }

  func note(_ id: UUID, _ note: String, byPerson: Bool = true) throws {
    try edit(byPerson: byPerson) { edit in edit.write(.item, id, [.note: .string(note)]) }
  }

  // Sets an item's photo, or removes it for nil.
  func setPhoto(_ photo: Photo?, of id: UUID, note: String? = nil) throws {
    try edit { edit in
      if let photo { try HeldPhotos.keep(photo.jpeg, address: photo.address, in: edit.db) }
      var values: [FieldName: FieldValue] = [.photo: photo.map { .string($0.address) } ?? .null]
      if let note { values[.note] = .string(note) }
      edit.write(.item, id, values)
    }
  }

  func receive(_ records: SyncRecord...) throws { try receive(records) }

  func record(_ type: RecordType, _ id: UUID) throws -> SyncRecord? {
    try read { db in try RecordColumns.fetch(type, id: id, in: db) }
  }

  // The names of the items the phone holds.
  func names() throws -> Set<String> {
    Set(try read { db in try RecordColumns.fetchAll(.item, in: db) }.map { $0.string(.name) })
  }

  func syncState() throws -> SyncState? { try read(SyncState.fetch) }

  // Everything the phone holds but whose it is: its records, how far sync has come, what waits to be
  // sent, and its photos.
  func contents() throws -> [[Row]] {
    let tables = ["item", "store", "purchase", "drag", "outbox", "photo"]
    let queries =
      tables.map { "SELECT * FROM \($0)" } + ["SELECT cursor, reconciling FROM syncState"]
    return try read { db in try queries.map { try Row.fetchAll(db, sql: $0) } }
  }

  func progress() throws -> SyncProgress? { try read(SyncProgress.fetch) }

  func outbox() throws -> Outbox.Summary { try read(Outbox.summary) }

  // The addresses of the photos the phone holds.
  func held() throws -> Set<String> { try read(HeldPhotos.addresses) }
}

// A made-up photo, different for each seed. Nothing on the phone reads what a JPEG holds.
struct Photo {
  let jpeg: Data
  let address: String

  init(_ seed: Int = 0) {
    jpeg = Data("photo \(seed)".utf8) + Data(repeating: UInt8(seed), count: 2_000)
    address = PhotoAddress.of(jpeg)
  }
}
