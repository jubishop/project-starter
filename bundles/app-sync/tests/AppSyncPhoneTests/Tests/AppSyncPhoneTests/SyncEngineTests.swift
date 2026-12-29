import AppSync
import Foundation
import GRDB
import SampleApps
import Synchronization
import Testing

@testable import AppSyncPhone

struct OutboxTests {
  @Test func eachEditAppendsItsWritesAsOneEdit() throws {
    try withStore { store, _ in
      // Choosing who uses the phone writes nothing.
      #expect(try store.outbox().pendingEdits == 0)
      let milk = try store.added("Milk")
      #expect(try store.outbox().pendingEdits == 1)
      let (batch, _) = try #require(try store.batch())
      #expect(batch.record(RecordKey(type: .item, id: milk)) == (try store.record(.item, milk)))
    }
  }

  @Test func aBatchMergesWritesToOneRecord() throws {
    try withStore { store, time in
      let milk = try store.added("Milk")
      time.advance(by: 1)
      try store.note(milk, "2%")
      time.advance(by: 1)
      try store.note(milk, "Whole")
      let (batch, rows) = try #require(try store.batch(cursor: "feed:3"))
      #expect(batch.request.cursor == "feed:3")
      #expect(batch.request.records.count == 1)
      #expect(batch.record(RecordKey(type: .item, id: milk))?.string(.note) == "Whole")
      #expect(batch.record(RecordKey(type: .item, id: milk)) == (try store.record(.item, milk)))
      try store.writer.write { db in try Outbox.remove(rows, in: db) }
      #expect(
        try store.outbox()
          == Outbox.Summary(pendingEdits: 0, waitingPhotos: 0, newest: 0, newestEdit: 0)
      )
    }
  }

  @Test func aBatchStaysWithinTheRecordLimit() throws {
    try withStore { store, _ in
      try store.edit { edit in
        for index in 0...SyncLimits.pushRecords {
          let name = "Item \(index)"
          edit.write(.item, RecordID.item(name: name), [.name: .string(name)])
        }
      }
      let (first, rows) = try #require(try store.batch())
      #expect(first.request.records.count == SyncLimits.pushRecords)
      try store.writer.write { db in try Outbox.remove(rows, in: db) }
      let (second, _) = try #require(try store.batch())
      #expect(second.request.records.count == 1)
    }
  }

  @Test func aBatchStaysWithinTheByteLimit() throws {
    try withStore { store, _ in
      // Four bytes a character, so 300 notes pass the byte limit well under the record limit.
      let note = String(repeating: "\u{1F34E}", count: 1_000)
      try store.edit { edit in
        for index in 0..<300 {
          let name = "Item \(index)"
          edit.write(
            .item,
            RecordID.item(name: name),
            [.name: .string(name), .note: .string(note)]
          )
        }
      }
      var total = 0
      while let (batch, rows) = try store.batch() {
        let size = try SyncJSON.encode(batch.request).count
        #expect(size <= SyncLimits.pushBytes)
        total += batch.request.records.count
        try store.writer.write { db in try Outbox.remove(rows, in: db) }
      }
      #expect(total == 300)
    }
  }
}

extension PhoneStore {
  fileprivate func batch(cursor: String? = nil) throws -> (PushBatch, rows: [Int64])? {
    try read { db in
      try Outbox.nextBatch(db, in: definition, through: .max, cursor: cursor)
    }
    .map { ($0.push, $0.rows) }
  }
}

@Suite(.timeLimit(.minutes(5)))
struct SyncEngineTests {
  private let cursor = FeedCursor(feedID: ScriptedTransport.feed, seq: 1)

  @Test func pushesThenPulls() async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport) { store, engine, reporter throws in
      let member = Person.ann
      let milk = try store.added("Milk")
      #expect(await engine.sync() == .synced)
      #expect(transport.calls == ["POST /v1/records", "GET /v1/changes"])
      let first = try transport.pushed()
      #expect(first.map(\.type) == [.item])
      #expect(first.first == (try store.record(.item, milk)))
      for request in transport.requests {
        #expect(request.value(forHTTPHeaderField: "Market-App-Key") == "test-app-key")
        #expect(request.value(forHTTPHeaderField: "Market-Client") == "ios/1.0/7")
        #expect(request.value(forHTTPHeaderField: "Market-Member") == member.uuidString)
        #expect(
          SyncAPI.isRequestID(request.value(forHTTPHeaderField: "Market-Request-Id") ?? "")
        )
        #expect(request.timeoutInterval == 10)
      }
      #expect(try store.outbox().pendingEdits == 0)
      #expect(
        try store.progress()
          == SyncProgress(cursor: cursor.description, reconciling: false)
      )

      // Caught up, it pushes the new edit and polls with its cursor and ETag.
      let eggs = try store.added("Eggs")
      #expect(await engine.sync() == .synced)
      try #require(transport.calls.count == 4)
      let push = try ScriptedTransport.pushed(transport.requests[2])
      #expect(push.map(\.type) == [.item])
      #expect(push.first == (try store.record(.item, eggs)))
      let poll = transport.requests[3]
      #expect(poll.url?.query() == "after=\(cursor.description)")
      #expect(poll.value(forHTTPHeaderField: "If-None-Match") == cursor.entityTag)

      // With nothing waiting, it only polls.
      #expect(await engine.sync() == .synced)
      #expect(transport.calls.suffix(1) == ["GET /v1/changes"])
      #expect(reporter.reported.isEmpty)
    }
  }

  // Were each push to take the writes made during the one before, steady ones, such as guesses at
  // several items' art while the link is slow, would keep the cycle from pulling the other phone's
  // changes.
  @Test func writesMadeDuringAPushWaitForTheNextCycle() async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport) { store, engine, _ throws in
      let milk = try store.added("Milk")
      #expect(await engine.sync() == .synced)
      let guesses = Refusals(count: 3)
      transport.answer { request in
        if request.httpMethod == "POST", guesses.take() {
          try store.edit(byPerson: false) { edit in
            edit.write(.item, milk, [.note: .string(UUID().uuidString)])
          }
        }
        return try ScriptedTransport.accepting(request)
      }
      try store.added("Eggs")
      let cycle = ["POST /v1/records", "GET /v1/changes"]
      for _ in 0..<4 {
        #expect(await engine.sync() == .synced)
        #expect(transport.calls.suffix(3) == ["GET /v1/changes"] + cycle)
      }
      #expect(try store.outbox().newest == 0)
    }
  }

  @Test func pullsEveryPageAndRaisesLatest() async throws {
    let eggs = RecordID.item(name: "Eggs")
    let clock = SyncClock(time: 9_000_000_000_000, counter: 3, phone: Person.ben)
    let item = record(.item, eggs, clock, [.name: .string("Eggs"), .deleted: .bool(false)])
    let shop = record(.store, UUID(), clock, [.name: .string("Market")])
    let transport = ScriptedTransport { request in
      guard request.httpMethod == "GET" else { return try ScriptedTransport.accepting(request) }
      let page =
        request.url?.query() == nil
        ? PullResponse(
          changes: [WireRecord(item)],
          cursor: "feed:5",
          more: true
        )
        : PullResponse(changes: [WireRecord(shop)], cursor: "feed:6", more: false)
      return (200, try SyncJSON.encode(page))
    }
    try await withEngine(transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      #expect(transport.requests.last?.url?.query() == "after=feed:5")
      #expect(try store.names() == ["Eggs"])
      #expect(try store.record(.store, shop.id) == shop)
      #expect(try store.progress()?.cursor == "feed:6")
      #expect(try store.syncState()?.latest == LatestClock(time: clock.time, counter: 3))
    }
  }

  @Test func aRejectionTakesTheServersCopy() async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport) { store, engine, reporter throws in
      let kept = try store.added("Milk")
      let removed = try store.added("Eggs")
      let clock = SyncClock(time: 2_000, counter: 0, phone: Person.ben)
      let current = record(
        .item,
        kept,
        clock,
        [.name: .string("Milk"), .note: .string("Server's")]
      )
      transport.answer { request in
        guard request.httpMethod == "POST" else { return try ScriptedTransport.accepting(request) }
        let rejections = [
          Rejection(
            type: "item",
            id: kept.uuidString,
            reason: .outsideLimits,
            current: WireRecord(current)
          ),
          Rejection(type: "item", id: removed.uuidString, reason: .outsideLimits, current: nil),
        ]
        return (200, try SyncJSON.encode(PushResponse(rejections: rejections)))
      }
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.item, kept) == current)
      #expect(try store.record(.item, removed) == nil)
      #expect(try store.outbox().pendingEdits == 0)
      #expect(reporter.reported == [.rejected(type: "item", reason: "OUTSIDE_LIMITS")])
    }
  }

  // The phone doesn't hold the photo, as one it hadn't fetched, so it can't upload it again.
  @Test func aMissingPhotoThePhoneLacksIsRetriedWithoutIt() async throws {
    let photo = String(repeating: "ab", count: 32)
    let transport = ScriptedTransport { request in
      guard request.httpMethod == "POST" else { return try ScriptedTransport.accepting(request) }
      let rejections = try ScriptedTransport.pushed(request)
        .filter { $0.fields[.photo] != nil }
        .map {
          Rejection(
            type: $0.type.rawValue,
            id: $0.id.uuidString,
            reason: .photoMissing,
            current: nil
          )
        }
      return (200, try SyncJSON.encode(PushResponse(rejections: rejections)))
    }
    try await withEngine(transport: transport) { store, engine, reporter throws in
      let itemID = try store.added("Milk")
      try store.edit { edit in edit.write(.item, itemID, [.photo: .string(photo)]) }
      #expect(await engine.sync() == .synced)
      let pushes = transport.requests.filter { $0.httpMethod == "POST" }
      try #require(pushes.count == 2)
      let retried = try #require(try ScriptedTransport.pushed(pushes[1]).first)
      #expect(retried.id == itemID)
      #expect(retried.fields[.photo] == nil)
      #expect(retried.string(.name) == "Milk")
      // The phone keeps its own copy.
      #expect(try store.record(.item, itemID)?.value(.photo) == .string(photo))
      #expect(reporter.reported == [.rejected(type: "item", reason: "PHOTO_MISSING")])
    }
  }

  @Test func refusalsAreReportedOncePerLaunch() async throws {
    let transport = ScriptedTransport { _ in
      (401, try SyncJSON.encode(ErrorResponse(error: "No.", code: .appKeyInvalid)))
    }
    try await withEngine(transport: transport) { store, engine, reporter throws in
      try store.added("Milk")
      #expect(await engine.sync() == .failed)
      #expect(await engine.sync() == .failed)
      #expect(reporter.reported == [.refused(status: 401, code: "APP_KEY_INVALID")])
      #expect(try store.outbox().pendingEdits == 1)
    }
  }

  @Test(arguments: [
    (URLError.Code.notConnectedToInternet, SyncOutcome.offline),
    (.timedOut, .failed),
    (.cannotConnectToHost, .failed),
    (.networkConnectionLost, .failed),
  ])
  func aRequestThatFailsStopsTheCycle(error: URLError.Code, outcome: SyncOutcome) async throws {
    let transport = ScriptedTransport { _ in throw URLError(error) }
    try await withEngine(transport: transport) { store, engine, reporter throws in
      try store.added("Milk")
      #expect(await engine.sync() == outcome)
      #expect(transport.requests.count == 1)
      #expect(try store.outbox().pendingEdits == 1)
      #expect(reporter.reported.isEmpty)
    }
  }

  @Test func aServerErrorFailsWithoutAReport() async throws {
    let transport = ScriptedTransport { _ in (503, Data()) }
    try await withEngine(transport: transport) { _, engine, reporter throws in
      #expect(await engine.sync() == .failed)
      #expect(reporter.reported.isEmpty)
    }
  }

  @Test func aRequiredUpdateKeepsTheOutbox() async throws {
    let transport = ScriptedTransport { _ in
      let body = ErrorResponse(error: "Update.", code: .updateRequired, minimumBuild: 12)
      return (426, try SyncJSON.encode(body))
    }
    try await withEngine(transport: transport) { store, engine, _ throws in
      try store.added("Milk")
      #expect(await engine.sync() == .updateRequired(minimumBuild: 12))
      #expect(try store.outbox().pendingEdits == 1)
    }
  }

  @Test func anUnreadableResponseFails() async throws {
    let transport = ScriptedTransport { request in
      guard request.httpMethod == "GET" else { return try ScriptedTransport.accepting(request) }
      return (200, Data("<html>".utf8))
    }
    try await withEngine(transport: transport) { store, engine, reporter throws in
      #expect(await engine.sync() == .failed)
      #expect(reporter.reported == [.unreadable(path: SyncAPI.Path.changes)])
      #expect(try store.progress()?.cursor == nil)
    }
  }

  @Test func aPhoneNobodyHasChosenSendsNothing() async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, member: nil) { _, engine, _ throws in
      #expect(await engine.sync() == .noMember)
      #expect(transport.requests.isEmpty)
    }
  }

  // The server takes requests only from the two members, so a refusal would be a bug, and is
  // reported.
  @Test func aRefusedMemberIsReported() async throws {
    let transport = ScriptedTransport { _ in
      (403, try SyncJSON.encode(ErrorResponse(error: "No.", code: .memberUnknown)))
    }
    try await withEngine(transport: transport) { store, engine, reporter throws in
      try store.added("Milk")
      #expect(await engine.sync() == .failed)
      #expect(transport.requests.count == 1)
      #expect(try store.outbox().pendingEdits == 1)
      #expect(reporter.reported == [.refused(status: 403, code: "MEMBER_UNKNOWN")])
    }
  }

  @Test func aFeedResetReconcilesBeforeTheOutbox() async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport) { store, engine, _ throws in
      #expect(await engine.sync() == .synced)
      transport.answer { request in
        if request.httpMethod == "POST",
          let body = request.httpBody,
          try SyncJSON.decode(PushRequest.self, from: body).cursor != nil
        {
          return (410, try SyncJSON.encode(ErrorResponse(error: "Reset.", code: .feedReset)))
        }
        return try ScriptedTransport.accepting(request)
      }
      let milk = try store.added("Milk")
      #expect(await engine.sync() == .synced)
      let requests = Array(transport.requests.suffix(4))
      try #require(requests.map(\.httpMethod) == ["POST", "POST", "POST", "GET"])
      // Every record the phone holds, whole, then the outbox, then a pull from the beginning.
      let everything = try ScriptedTransport.pushed(requests[1])
      #expect(Set(everything.map(\.type)) == [.item])
      #expect(everything.contains(try #require(try store.record(.item, milk))))
      #expect(try ScriptedTransport.pushed(requests[2]).map(\.type) == [.item])
      #expect(requests[3].url?.query() == nil)
      #expect(try store.progress()?.reconciling == false)
    }
  }
}

// Refuses a set number of requests, then lets the rest through.
final class Refusals: Sendable {
  private let remaining: Mutex<Int>

  init(count: Int) {
    remaining = Mutex(count)
  }

  // Whether to refuse this request.
  func take() -> Bool {
    remaining.withLock { remaining in
      guard remaining > 0 else { return false }
      remaining -= 1
      return true
    }
  }
}
