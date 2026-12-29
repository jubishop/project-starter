import AppSync
import AppSyncHarness
import AppSyncPhone
import AppSyncServer
import Foundation
import GRDB
import SampleApps
import Testing

// Both phones with the app open, so each syncs when the app's own model says to.
@Suite(.timeLimit(.minutes(5)))
struct OpenPhoneTests {
  @Test func anEditReachesTheOtherPhoneInUnderASecond() async throws {
    try await withOpenPhones(market) { ann, ben, clock in
      let start = clock.instant
      let milk = RecordID.item(name: "Milk")
      try ann.phone.write(.item, milk, [.name: .string("Milk")])
      // The usual half second before an edit goes, though the server holds a request of Ann's.
      await clock.sleeping(for: .milliseconds(500), by: 1)
      clock.advance(by: .milliseconds(500))
      try await ben.phone.shows(.item, milk)
      #expect(clock.instant - start < .seconds(1))
    }
  }

  @Test func aQuietMinuteCostsEachPhoneThreeRequests() async throws {
    try await withOpenPhones(market) { ann, ben, clock in
      let before = [ann, ben].map { $0.phone.link.made.count }
      for _ in 0..<2 {
        clock.advance(by: .seconds(25))
        await clock.sleeping(for: .seconds(25), by: 2)
      }
      clock.advance(by: .seconds(10))
      for (open, before) in zip([ann, ben], before) {
        // The minute started with the request that the server held for each.
        #expect(open.phone.link.made.dropFirst(before).count + 1 == 3)
      }
    }
  }

  // Ben's phone can't tell that Ann added something he may not see: the server goes on holding his
  // request. One he may see answers it.
  @Test func aHiddenEditWakesNoOtherPhone() async throws {
    try await withOpenPhones(chores) { ann, ben, clock in
      let requests = ben.phone.link.made.count
      let (hidden, shown) = (UUID(), UUID())
      for (id, isPrivate) in [(hidden, true), (shown, false)] {
        try ann.phone.write(
          .task,
          id,
          [.title: .string("Rake"), .list: .id(Person.ann), .isPrivate: .bool(isPrivate)]
        )
        await clock.sleeping(for: .milliseconds(500), by: 1)
        // The edit dropped the request that the server held for Ann, which may take it a moment to
        // notice. Counted below, that one would pass for her next, and the next edit would come
        // during a cycle, which it follows without a wait.
        await clock.sleeping(for: .seconds(25), by: 1)
        clock.advance(by: .milliseconds(500))
        if isPrivate {
          // Ann's phone waits on the server again once her edit is through.
          await clock.sleeping(for: .milliseconds(500), by: 0)
          await clock.sleeping(for: .seconds(25), by: 2)
          #expect(ben.phone.link.made.count == requests)
        }
      }
      try await ben.phone.shows(.task, shown)
      #expect(try ben.phone.record(.task, hidden) == nil)
    }
  }

  // The new person's tasks come at once, without an edit or a wait.
  @Test func changingWhoUsesAPhoneBringsTheirTasksAtOnce() async throws {
    try await withOpenPhones(chores) { ann, ben, clock in
      let sweep = UUID()
      try ben.phone.write(
        .task,
        sweep,
        [.title: .string("Sweep"), .list: .id(Person.ben), .isPrivate: .bool(true)]
      )
      #expect(await ben.phone.sync() == .synced)
      let start = clock.instant
      try await ann.phone.engine.change(to: Person.ben)
      try await ann.phone.shows(.task, sweep)
      #expect(clock.instant == start)
    }
  }

  @MainActor
  private struct OpenPhone {
    let phone: TestPhone
    let app: SyncModel
  }

  // Runs `body` with Ann's and Ben's phones, in step and with the app open, once the server holds
  // a request for each. Only `clock` moves the time that the phones and the server wait on.
  @MainActor
  private func withOpenPhones(
    _ definition: SyncDefinition,
    _ body: @MainActor (OpenPhone, OpenPhone, SharedClock) async throws -> Void
  ) async throws {
    let clock = SharedClock()
    try await withPhones(definition, clock: clock) { server, ann, ben in
      try await server.session([ann, ben], clock: clock) { @MainActor in
        #expect(try await server.settle(ann, ben) == [])
        let open = [ann, ben]
          .map { phone in
            OpenPhone(
              phone: phone,
              app: SyncModel(
                store: phone.store,
                engine: phone.engine,
                sleeper: clock,
                photoSleeper: clock,
                network: SteadyNetwork()
              )
            )
          }
        defer { for phone in open { phone.app.stop() } }
        for phone in open {
          phone.app.start()
          phone.app.setActive(true)
        }
        await clock.sleeping(for: .seconds(25), by: 2)
        try await body(open[0], open[1], clock)
        #expect(open.allSatisfy { $0.app.status == .current })
        #expect(ann.reporter.reported.isEmpty)
        #expect(ben.reporter.reported.isEmpty)
      }
    }
  }
}

extension TestPhone {
  // Returns once the phone holds the record.
  fileprivate func shows(_ type: RecordType, _ id: UUID) async throws {
    let records = ValueObservation.tracking { db in try RecordColumns.fetch(type, id: id, in: db) }
      .values(in: store.writer)
    for try await record in records where record != nil { return }
  }
}

private struct SteadyNetwork: NetworkMonitor {
  func paths() -> AsyncStream<Bool> { AsyncStream { $0.yield(true) } }
}
