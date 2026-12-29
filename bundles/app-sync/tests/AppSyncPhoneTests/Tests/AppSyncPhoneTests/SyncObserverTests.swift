import AppSync
import Foundation
import GRDB
import SampleApps
import Synchronization
import Testing

@testable import AppSyncPhone

// What an app that keeps a record of its sync is told.
@Suite(.timeLimit(.minutes(5)))
struct SyncObserverTests {
  private final class Observer: SyncObserver {
    private let state = Mutex(([CycleReport](), [PhotoReport]()))

    var cycles: [CycleReport] { state.withLock { $0.0 } }
    var photos: [PhotoReport] { state.withLock { $0.1 } }

    func cycleEnded(_ report: CycleReport) { state.withLock { $0.0.append(report) } }
    func photoMoved(_ report: PhotoReport) { state.withLock { $0.1.append(report) } }
  }

  private static let theirs = SyncClock(time: 1_000, counter: 0, phone: UUID())

  private static func item(_ name: String) -> SyncRecord {
    record(.item, RecordID.item(name: name), theirs, [.name: .string(name)])
  }

  private static func page(_ changes: [SyncRecord], _ seq: Int, more: Bool = false) throws -> Data {
    try SyncJSON.encode(
      PullResponse(
        changes: changes.map { WireRecord($0) },
        cursor: FeedCursor(feedID: ScriptedTransport.feed, seq: seq).description,
        more: more
      )
    )
  }

  @Test func aCycleTellsWhatItSentAndWhatOthersChanged() async throws {
    let observer = Observer()
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, observer: observer) { store, engine, _ throws in
      let milk = try store.added("Milk")
      #expect(await engine.sync(for: .opened) == .synced)
      try store.note(milk, "2%", byPerson: false)
      let mine = try #require(try store.record(.item, milk))
      transport.answer { request in
        guard request.httpMethod == "GET" else { return try ScriptedTransport.accepting(request) }
        // What this phone wrote comes back with what another did.
        return (200, try Self.page([mine, Self.item("Bread")], 2))
      }
      #expect(await engine.sync(for: .change) == .synced)
      transport.answer { _ in throw URLError(.timedOut) }
      #expect(await engine.sync(for: .retry) == .failed)

      let cycles = observer.cycles
      try #require(cycles.map(\.cause) == [.opened, .change, .retry])
      #expect(cycles.map(\.pushed) == [1, 1, 0])
      #expect(cycles.map(\.pulled) == [0, 2, 0])
      #expect(cycles.map(\.failure) == [nil, nil, "NSURLErrorDomain -1001"])
      let now = store.time.milliseconds
      let edit = try #require(cycles[0].edits.first)
      #expect(cycles[0].edits.count == 1)
      #expect(edit.record.id == milk)
      #expect(edit.at == now)
      // A write that no person made is no edit.
      #expect(cycles[1].edits.isEmpty)
      #expect(cycles[1].news.map(\.record) == [Self.item("Bread")])
      #expect(cycles[1].news.map(\.at) == [now])
    }
  }

  // Two errors of one type have names of their own.
  @Test func aCycleNamesTheErrorThatStoppedIt() async throws {
    let observer = Observer()
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, observer: observer) { _, engine, _ in
      for code in [ResultCode.SQLITE_FULL, .SQLITE_CORRUPT] {
        transport.answer { _ in throw DatabaseError(resultCode: code) }
        #expect(await engine.sync() == .failed)
      }
      #expect(
        observer.cycles.map(\.failure) == ["GRDB.DatabaseError 13", "GRDB.DatabaseError 11"]
      )
    }
  }

  // Everything is news to a new phone, however old it is, through the last page, even when a
  // request between two of them fails.
  @Test func aPullOfEverythingTellsNoNews() async throws {
    let observer = Observer()
    let answers = Mutex([
      (200, try Self.page([Self.item("Apples")], 1, more: true)), (503, Data()),
      (200, try Self.page([Self.item("Bread")], 2)), (200, try Self.page([Self.item("Milk")], 3)),
    ])
    let transport = ScriptedTransport { _ in answers.withLock { $0.removeFirst() } }
    try await withEngine(transport: transport, observer: observer) { _, engine, _ in
      for outcome in [SyncOutcome.failed, .synced, .synced] {
        #expect(await engine.sync() == outcome)
      }
      #expect(observer.cycles.map(\.pulled) == [1, 1, 1])
      #expect(observer.cycles.map { $0.news.map(\.record) } == [[], [], [Self.item("Milk")]])
    }
  }

  @Test func aPhotoTellsHowItsMoveWent() async throws {
    let observer = Observer()
    let photo = Photo()
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, observer: observer) { store, engine, _ in
      let milk = try store.added("Milk")
      try store.setPhoto(photo, of: milk)
      transport.answer { _ in throw URLError(.timedOut) }
      #expect(await engine.movePhoto(.upload) == .failed)
      transport.answer(ScriptedTransport.accepting)
      #expect(await engine.movePhoto(.upload) == .moved)
      #expect(observer.photos.map(\.direction) == [.upload, .upload])
      #expect(observer.photos.map(\.bytes) == [photo.jpeg.count, photo.jpeg.count])
      #expect(observer.photos.map(\.failure) == ["NSURLErrorDomain -1001", nil])
    }
  }
}
