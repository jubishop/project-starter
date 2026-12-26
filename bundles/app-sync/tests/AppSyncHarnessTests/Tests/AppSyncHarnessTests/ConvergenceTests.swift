import AppSync
import AppSyncHarness
import AppSyncPhone
import Foundation
import GRDB
import SampleApps
import Testing

// Two phones whose people read one feed, through the faults between them and the server.
struct ConvergenceTests {
  private let milk = RecordID.item(name: "Milk")
  private let shop = UUID()

  @Test(arguments: [false, true])
  func offlineEditsMergeFieldByField(laterPushesFirst: Bool) async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) {
        try ann.write(.item, milk, [.name: .string("Milk")])
        #expect(try await server.settle(ann, ben) == [])
        for phone in [ann, ben] { phone.link.goOffline() }
        ann.time.set(10)
        try ann.write(.item, milk, [.note: .string("2%"), .barcode: .string("0123")])
        #expect(await ann.sync() == .offline)
        ben.time.set(20)
        try ben.write(.item, milk, [.note: .string("Whole")])
        try ben.write(.store, shop, [.name: .string("Costco")])
        for phone in [ann, ben] { phone.link.reconnect() }
        let differences =
          laterPushesFirst ? try await server.settle(ben, ann) : try await server.settle(ann, ben)
        #expect(differences == [])
        for phone in [ann, ben] {
          #expect(try phone.text(.note, of: .item, milk) == "Whole")
          #expect(try phone.text(.barcode, of: .item, milk) == "0123")
          #expect(try phone.text(.name, of: .store, shop) == "Costco")
        }
      }
    }
  }

  // With one phone ID, the clocks of each pair of writes would be the same, and neither phone would
  // take the other's value.
  @Test(arguments: [false, true])
  func aPhoneSetUpFromAnothersBackupSettlesWithIt(copyPushesFirst: Bool) async throws {
    try await withPhones(market) { server, ann, _ in
      let copy = try TestPhone(market, of: nil, from: ann)
      #expect(try copy.store.member() == Person.ann)
      try await server.session([ann, copy]) {
        for phone in [ann, copy] { phone.link.goOffline() }
        for (phone, name) in [(ann, "Milk"), (copy, "MILK")] {
          try phone.store.edit { edit in
            edit.write(.item, milk, [.name: .string(name)], clock: edit.zero)
            edit.write(.item, milk, [.note: .string("\(name), 2%")])
          }
        }
        for phone in [ann, copy] { phone.link.reconnect() }
        let differences =
          copyPushesFirst ? try await server.settle(copy, ann) : try await server.settle(ann, copy)
        #expect(differences == [])
        for field in [FieldName.name, .note] {
          #expect(try ann.text(field, of: .item, milk) == copy.text(field, of: .item, milk))
        }
      }
      try copy.remove()
    }
  }

  // The edits a phone made before it took a new ID still go once each, with the clocks they have, and
  // one it makes after them still comes later.
  @Test func editsFromBeforeANewIDStillGoInOrder() async throws {
    try await withPhones(market) { server, ann, ben in
      ann.time.set(10)
      try ann.write(.item, milk, [.name: .string("Milk"), .note: .string("Whole")])
      let before = try #require(try ann.record(.item, milk))
      let renewed = try TestPhone(market, of: nil, from: ann)
      #expect(try renewed.id() != ann.id())
      #expect(try renewed.record(.item, milk) == before)
      // Its own time is behind, so only the clocks it holds can put this edit later.
      try renewed.write(.item, milk, [.note: .string("2%")])
      let differences = try await server.session([renewed, ben]) {
        try await server.settle(renewed, ben)
      }
      #expect(differences == [])
      #expect(try renewed.outbox().pendingEdits == 0)
      for phone in [renewed, ben] {
        #expect(try phone.text(.note, of: .item, milk) == "2%")
        #expect(try phone.record(.item, milk)?.fields[.name] == before.fields[.name])
      }
      try renewed.remove()
    }
  }

  @Test func aPushRepeatedAfterALostResponseChangesNothing() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) {
        try ann.write(.item, milk, [.name: .string("Milk")])
        ann.link.fail(.lostResponse)
        #expect(await ann.sync() == .failed)
        #expect(ann.link.handled == ["POST /v1/records"])
        #expect(try ann.outbox().pendingEdits == 1)
        let tag = try await server.feedTag(of: ann)
        #expect(await ann.sync() == .synced)
        #expect(try await server.feedTag(of: ann) == tag)
        #expect(try await server.settle(ann, ben) == [])
      }
    }
  }

  // Neither what an older build doesn't know nor what it writes loses anything for the others.
  @Test func anOlderBuildLosesNothing() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) {
        ben.link.hide([.item: [.note], .store: Set(RecordType.store.fieldNames)])
        try ann.write(.item, milk, [.name: .string("Milk"), .note: .string("2%")])
        try ann.write(.store, shop, [.name: .string("Costco")])
        #expect(await ann.sync() == .synced)
        #expect(await ben.sync() == .synced)
        #expect(try ben.record(.store, shop) == nil)
        #expect(try ben.record(.item, milk)?.fields[.note] == nil)
        try ben.write(.item, milk, [.barcode: .string("0123")])
        #expect(await ben.sync() == .synced)
        #expect(await ann.sync() == .synced)
        #expect(try ann.text(.note, of: .item, milk) == "2%")
        #expect(try ann.text(.barcode, of: .item, milk) == "0123")

        // The update reconciles, as its migration has it do, for what the older build skipped.
        ben.link.hide([:])
        try await ben.store.writer.write { db in try SyncTables.reconcile(in: db) }
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.name, of: .store, shop) == "Costco")
      }
    }
  }

  @Test func aPhotoReachesTheOtherPhone() async throws {
    try await withPhones(market) { server, ann, ben in
      let photo = Data(jpeg())
      let address = PhotoAddress.of(photo)
      try await server.session([ann, ben]) {
        try ann.store.edit { edit in
          try HeldPhotos.keep(photo, address: address, in: edit.db)
          edit.write(.item, milk, [.name: .string("Milk"), .photo: .string(address)])
        }
        // The cycle's push and pull get through, and the upload after them doesn't.
        ann.link.fail(nil, nil, .status(503))
        #expect(await ann.sync() == .synced)
        #expect(try ann.outbox().waitingPhotos == 1)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.photos() == [address])
        try ben.write(.item, milk, [.photo: .null])
        #expect(try await server.settle(ben, ann) == [])
        #expect(try ann.photos().isEmpty)
        #expect(try ben.photos().isEmpty)
      }
    }
  }

  @Test func aRestoredServerGetsBackWhatItLost() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) {
        try ann.write(.item, milk, [.name: .string("Milk")])
        #expect(await ann.sync() == .synced)
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        // More records than one push carries.
        try ann.store.edit { edit in
          for index in 0..<SyncLimits.pushRecords {
            edit.write(.store, UUID(), [.name: .string("Store \(index)")])
          }
        }
        #expect(try await server.settle(ann, ben) == [])
      }
      let clock = SharedClock()
      clock.advance(by: .seconds(90))
      try await server.restore(clock: clock)
      // The app hears of it at the time that the test's clock tells, not the Mac's.
      #expect(
        try rotations(in: server) == [Int(PhoneTime.start.timeIntervalSince1970 * 1_000) + 90_000]
      )

      try await server.session([ann, ben]) { () async throws in
        // The pull finds the feed reset. The reconcile's first push lands and its second fails.
        ann.link.fail(nil, nil, .status(503))
        #expect(await ann.sync() == .failed)
        #expect(try await server.feed(of: ann).records.count == SyncLimits.pushRecords)
        #expect(try ann.outbox().isEmpty)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.records().count == SyncLimits.pushRecords + 1)
      }
    }
  }

  // A push without a cursor can't tell the server's feed, so until a pull has, a restore would lose
  // what the server took with nothing to say so.
  @Test func aRestoreBeforeTheFirstPullLosesNothing() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) { () async throws in
        #expect(await ben.sync() == .synced)
      }
      try server.backUp()
      try await server.session([ann, ben]) { () async throws in
        try ann.write(.item, milk, [.name: .string("Milk")])
        ann.link.fail(nil, .lostResponse)
        #expect(await ann.sync() == .failed)
        #expect(try ann.outbox().isEmpty)
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.name, of: .item, milk) == "Milk")
      }
    }
  }

  @Test func aSecondRestoreLosesNothing() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) { () async throws in
        try ann.write(.item, milk, [.name: .string("Milk")])
        #expect(await ann.sync() == .synced)
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        // The reconcile gets through, but not the pull that follows it.
        ann.link.fail(nil, nil, .lostResponse)
        #expect(await ann.sync() == .failed)
        #expect(try await server.feed(of: ann).records.map(\.id) == [milk])
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.name, of: .item, milk) == "Milk")
      }
    }
  }

  @Test func anOldBuildWaitsForTheUpdate() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben], minimumBuild: 8) {
        try ann.write(.item, milk, [.name: .string("Milk")])
        #expect(await ann.sync() == .updateRequired(minimumBuild: 8))
        #expect(try ann.outbox().pendingEdits == 1)
      }
    }
  }

  // The harness itself says how phones that aren't in step differ.
  @Test func settlingTellsWhatDiffers() async throws {
    try await withPhones(market) { server, ann, ben in
      try await server.session([ann, ben]) {
        try ann.write(.item, milk, [.name: .string("Milk")])
        try ann.write(.store, shop, [.name: .string("Costco")])
        #expect(try await server.settle(ann, ben) == [])
        let stray = UUID()
        try await ben.store.writer.write { db in
          try db.execute(sql: "UPDATE item SET note = 'Lost', noteClock = nameClock")
          try db.execute(sql: "DELETE FROM store")
          try db.execute(sql: "INSERT INTO store (id) VALUES (?)", arguments: [stray.uuidString])
        }
        try ann.write(.item, RecordID.item(name: "Eggs"), [.name: .string("Eggs")])
        ann.link.goOffline()
        #expect(
          Set(try await server.settle(ann, ben)) == [
            "phone 1 came to offline", "phone 1 still has writes waiting",
            "phone 1 holds item \(RecordID.item(name: "Eggs")), which its feed doesn't carry",
            "phone 2 holds another copy of item \(milk)", "phone 2 lacks store \(shop)",
            "phone 2 holds store \(stray), which its feed doesn't carry",
          ]
        )
      }
    }
  }

  private func rotations(in server: HarnessServer<some Any>) throws -> [Int] {
    try DatabaseQueue(path: server.databasePath)
      .read { db in
        try Int.fetchAll(db, sql: "SELECT at FROM rotations")
      }
  }
}
