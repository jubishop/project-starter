import AppSync
import AppSyncHarness
import AppSyncPhone
import Foundation
import GRDB
import SampleApps
import Testing

// Tasks that a phone, or the server's own code, erases for good, and those that must stay.
@Suite(.timeLimit(.minutes(5)))
struct ErasureTests {
  private let shed = uuid("8B000000-0000-4000-8000-000000000001")
  private let boat = uuid("8B000000-0000-4000-8000-000000000002")
  private let fence = uuid("8B000000-0000-4000-8000-000000000003")
  private let sunset = Data(jpeg(padding: 32))
  private let beach = Data(jpeg(padding: 48))

  private func add(
    _ id: UUID,
    _ title: String,
    isPrivate: Bool = false,
    photo: Data? = nil,
    on phone: TestPhone
  ) throws {
    try phone.store.edit { edit in
      var values: [FieldName: FieldValue] = [
        .title: .string(title), .list: .id(edit.member), .isPrivate: .bool(isPrivate),
      ]
      if let photo {
        let address = PhotoAddress.of(photo)
        try HeldPhotos.keep(photo, address: address, in: edit.db)
        values[.photo] = .string(address)
      }
      edit.write(.task, id, values)
    }
  }

  private func delete(_ ids: UUID..., on phone: TestPhone) throws {
    try phone.store.edit { edit in
      for id in ids { edit.write(.task, id, [.deleted: .bool(true)]) }
    }
  }

  // Erases tasks as one unit.
  private func erase(_ ids: UUID..., on phone: TestPhone) throws {
    try phone.store.edit { edit in try edit.erase(ids.map { RecordKey(type: .task, id: $0) }) }
  }

  // Expects a phone to hold nothing, not even to send.
  private func expectNothing(
    on phone: TestPhone,
    sourceLocation: SourceLocation = #_sourceLocation
  ) throws {
    #expect(try phone.records().isEmpty, sourceLocation: sourceLocation)
    #expect(try phone.photos().isEmpty, sourceLocation: sourceLocation)
    #expect(try phone.outbox().isEmpty, sourceLocation: sourceLocation)
    #expect(phone.reporter.reported.isEmpty, sourceLocation: sourceLocation)
  }

  @Test func aTaskThatAPhoneErasesIsGoneEverywhere() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.photos() == [PhotoAddress.of(sunset)])
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])

        try erase(shed, on: ann)
        #expect(try ann.records().isEmpty)
        #expect(try ann.outbox().pendingEdits == 1)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        for phone in [ann, ben] {
          try expectNothing(on: phone)
          #expect(try await server.feed(of: phone).removed.map(\.id) == [shed.uuidString])
        }
        #expect(try await server.erased() == ["Paint the shed": Person.ann])
      }
    }
  }

  @Test func theServersOwnCodeErasesTasksToo() async throws {
    let clock = SharedClock()
    try await withPhones(chores, erasesDaily: true, clock: clock) { server, ann, ben in
      try await server.session([ann, ben], clock: clock) {
        // The erasing's day and the photo sweep's.
        await clock.sleeping(for: .seconds(86_400), by: 2)
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try add(fence, "Mend the fence", on: ben)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])

        clock.advance(by: .seconds(86_400))
        await clock.sleeping(for: .seconds(86_400), by: 2)
        #expect(try await server.storedIDs() == [fence.uuidString])
        #expect(try await server.settle(ann, ben) == [])
        for phone in [ann, ben] {
          #expect(try phone.records().map(\.id) == [fence])
          #expect(try phone.photos().isEmpty)
        }
        #expect(try await server.erased() == ["Paint the shed": nil])
      }
    }
  }

  // Whoever erases it, Ben's feed doesn't so much as move.
  @Test(arguments: [false, true])
  func aHiddenTaskThatIsErasedShowsTheOtherPersonNothing(byServer: Bool) async throws {
    let clock = SharedClock()
    try await withPhones(chores, erasesDaily: byServer, clock: clock) { server, ann, ben in
      try await server.session([ann, ben], clock: clock) {
        await clock.sleeping(for: .seconds(86_400), by: byServer ? 2 : 1)
        try add(shed, "Wrap the gift", isPrivate: true, on: ann)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        let tag = try await server.feedTag(of: ben)
        if byServer {
          clock.advance(by: .seconds(86_400))
          await clock.sleeping(for: .seconds(86_400), by: 2)
        } else {
          try erase(shed, on: ann)
        }
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        try expectNothing(on: ann)
        #expect(try await server.feedTag(of: ben) == tag)
        #expect(try await server.feed(of: ben).removed.isEmpty)
      }
    }
  }

  // Added, deleted, and erased while the phone had no connection, in one edit or several.
  @Test(arguments: [false, true])
  func aTaskThatTheServerNeverSawLeavesNothingAnywhere(atOnce: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      ann.link.goOffline()
      if atOnce {
        try ann.store.edit { edit in
          let address = PhotoAddress.of(sunset)
          try HeldPhotos.keep(sunset, address: address, in: edit.db)
          edit.write(
            .task,
            shed,
            [
              .title: .string("Paint the shed"), .list: .id(edit.member),
              .photo: .string(address), .deleted: .bool(true),
            ]
          )
          try edit.erase([RecordKey(type: .task, id: shed)])
        }
      } else {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try delete(shed, on: ann)
        try erase(shed, on: ann)
      }
      #expect(try ann.records().isEmpty)
      try await server.session([ann, ben]) {
        #expect(await ann.sync() == .offline)
        ann.link.reconnect()
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        #expect(!server.has(sunset))
        try expectNothing(on: ann)
        try expectNothing(on: ben)
        #expect(try await server.feed(of: ben).removed.isEmpty)
      }
    }
  }

  @Test func aTaskDeletedAndErasedOfflineIsGoneEverywhere() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ann.link.goOffline()
        try delete(shed, on: ann)
        try erase(shed, on: ann)
        #expect(await ann.sync() == .offline)
        ann.link.reconnect()
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        try expectNothing(on: ann)
        try expectNothing(on: ben)
      }
    }
  }

  // Ben takes back the unit's first task, or its second, before Ann's phone gets through. The app
  // keeps the whole unit for the first, with two tasks that are still deleted, and the one task for
  // the second.
  @Test(arguments: [false, true])
  func whatTheAppKeepsOfAUnitComesBackWhole(keepsAll: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try add(boat, "Oil the boat", photo: beach, on: ann)
        try add(fence, "Mend the fence", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ann.link.goOffline()
        try delete(shed, boat, fence, on: ann)
        try erase(shed, boat, fence, on: ann)
        #expect(try ann.records().isEmpty)

        let taken = keepsAll ? shed : boat
        try ben.store.edit { edit in edit.write(.task, taken, [.title: .string("Sand it first")]) }
        ben.time.set(10)
        try ben.write(.task, taken, [.deleted: .bool(false)])
        #expect(await ben.sync() == .synced)
        ann.link.reconnect()
        #expect(try await server.settle(ann, ben) == [])

        let kept = keepsAll ? [shed, boat, fence] : [boat]
        let photos = keepsAll ? [sunset, beach] : [beach]
        for phone in [ann, ben] {
          #expect(try phone.records().map(\.id) == kept)
          #expect(try phone.text(.title, of: .task, taken) == "Sand it first")
          #expect(try phone.photos() == Set(photos.map(PhotoAddress.of)))
          #expect(phone.reporter.reported.isEmpty)
        }
        #expect(
          try await server.erased()
            == (keepsAll ? [:] : ["Paint the shed": Person.ann, "Mend the fence": Person.ann])
        )
        // What came back can be edited like any other.
        ann.time.set(20)
        try ann.write(.task, boat, [.title: .string("Oil the boat twice")])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.title, of: .task, boat) == "Oil the boat twice")
      }
    }
  }

  // The app keeps the shed, which isn't deleted. Ann's phone had yet to upload its photo, its first or
  // one that replaces it, and uploads none while the erasure waits.
  @Test(arguments: [false, true])
  func whatTheAppKeepsHasThePhotoThatNeverWentUp(replaces: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        if replaces {
          try add(shed, "Paint the shed", photo: sunset, on: ann)
          #expect(try await server.settle(ann, ben) == [])
        }
        ann.olderLink.use(olderServer: true)
        ann.time.set(10)
        try add(shed, "Paint it blue", photo: beach, on: ann)
        try erase(shed, on: ann)
        #expect(await ann.sync() == .synced)
        #expect(try ann.records().isEmpty)
        #expect(!server.has(beach))

        // It is back with its photo even before that goes up.
        ann.olderLink.use(olderServer: false)
        #expect(await ann.engine.sync() == .synced)
        #expect(try ann.record(.task, shed)?.photos == [PhotoAddress.of(beach)])
        #expect(!server.has(beach))

        #expect(try await server.settle(ann, ben) == [])
        for phone in [ann, ben] {
          #expect(try phone.text(.title, of: .task, shed) == "Paint it blue")
          #expect(try phone.record(.task, shed)?.photos == [PhotoAddress.of(beach)])
          #expect(try phone.photos() == [PhotoAddress.of(beach)])
          #expect(try phone.outbox().isEmpty)
          #expect(phone.reporter.reported.isEmpty)
        }
        #expect(try await server.erased() == [:])
      }
    }
  }

  // The most that a unit can hold, all added offline.
  @Test func aUnitHoldsAsManyTasksAsAPush() async throws {
    try await withPhones(chores) { server, ann, ben in
      let ids = (0..<SyncLimits.pushRecords).map { _ in UUID() }
      try ann.store.edit { edit in
        for id in ids {
          edit.write(.task, id, [.title: .string("\(id)"), .list: .id(edit.member)])
        }
      }
      try add(shed, "Paint the shed", on: ann)
      try ann.store.edit { edit in
        for id in ids { edit.write(.task, id, [.deleted: .bool(true)]) }
        try edit.erase(ids.map { RecordKey(type: .task, id: $0) })
      }
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [shed.uuidString])
        #expect(try await server.erased().count == ids.count)
        for phone in [ann, ben] { #expect(try phone.records().map(\.id) == [shed]) }
      }
    }
  }

  @Test func anErasureSentTwiceChangesNothingMore() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", on: ann)
        try add(boat, "Oil the boat", photo: beach, on: ann)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        // The server takes the shed and keeps the boat, which isn't deleted.
        try erase(shed, boat, on: ann)
        ann.link.fail(.lostResponse)
        #expect(await ann.sync() == .failed)
        #expect(try await server.storedIDs() == [boat.uuidString])
        #expect(try ann.records().isEmpty)
        #expect(try ann.outbox().pendingEdits == 1)
        let tags = [try await server.feedTag(of: ann), try await server.feedTag(of: ben)]

        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [boat.uuidString])
        #expect(
          [try await server.feedTag(of: ann), try await server.feedTag(of: ben)] == tags
        )
        #expect(try await server.erased() == ["Paint the shed": Person.ann])
        for phone in [ann, ben] {
          #expect(try phone.records().map(\.id) == [boat])
          #expect(try phone.photos() == [PhotoAddress.of(beach)])
        }
      }
    }
  }

  // Ben's phone edits the task offline, or sends all it holds, before it hears that Ann erased it.
  @Test(arguments: [false, true])
  func aPhoneThatStillHoldsAnErasedTaskDropsIt(reconciles: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ben.link.goOffline()
        if reconciles {
          try await ben.store.writer.write { db in try SyncTables.reconcile(in: db) }
        } else {
          ben.time.set(10)
          try ben.write(.task, shed, [.title: .string("Paint it blue")])
        }
        try delete(shed, on: ann)
        try erase(shed, on: ann)
        #expect(await ann.sync() == .synced)
        ben.link.reconnect()
        #expect(try await server.settle(ben, ann) == [])
        #expect(try await server.storedIDs() == [])
        try expectNothing(on: ann)
        try expectNothing(on: ben)
      }
    }
  }

  // Until the server is updated, the task stays off the phone that erased it, whatever comes of it
  // meanwhile, and everything else goes through.
  @Test(arguments: [false, true])
  func anErasureWaitsForAServerThatTakesOne(takenBack: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      ann.olderLink.use(olderServer: true)
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        try erase(shed, on: ann)
        try add(fence, "Mend the fence", on: ann)
        for title in ["Paint it blue", "Paint it red"] {
          #expect(await ann.sync() == .synced)
          #expect(try ann.records().map(\.id) == [fence])
          #expect(try ann.outbox().pendingEdits == 1)
          #expect(try await server.storedIDs() == [shed, fence].map(\.uuidString))
          ben.time.set(title == "Paint it blue" ? 10 : 20)
          try ben.write(.task, shed, [.title: .string(title), .deleted: .bool(!takenBack)])
          #expect(await ben.sync() == .synced)
        }
        #expect(try ben.text(.title, of: .task, fence) == "Mend the fence")
        await #expect(throws: PhoneStore.Failure.unsynced) {
          try await ann.engine.change(to: Person.ben)
        }
        #expect(try await server.erased() == [:])

        ann.olderLink.use(olderServer: false)
        #expect(try await server.settle(ann, ben) == [])
        for phone in [ann, ben] {
          #expect(try phone.records().map(\.id) == (takenBack ? [shed, fence] : [fence]))
          #expect(try phone.photos() == (takenBack ? [PhotoAddress.of(sunset)] : []))
          #expect(phone.reporter.reported.isEmpty)
        }
        #expect(
          try await server.erased() == (takenBack ? [:] : ["Paint it red": Person.ann])
        )
      }
    }
  }

  // The shed and the boat share a photo, which has to stay while the boat names it.
  @Test func anErasedTasksPhotoGoesUnlessAnotherTaskNamesIt() async throws {
    let clock = SharedClock()
    try await withPhones(chores, clock: clock) { server, ann, ben in
      try await server.session([ann, ben], clock: clock) {
        await clock.sleeping(for: .seconds(86_400), by: 1)
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try add(boat, "Oil the boat", photo: sunset, on: ann)
        try add(fence, "Mend the fence", photo: beach, on: ann)
        try delete(shed, fence, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        try erase(shed, fence, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        for phone in [ann, ben] { #expect(try phone.photos() == [PhotoAddress.of(sunset)]) }

        // Both went up more than a week before the next sweep.
        for photo in [sunset, beach] {
          #expect(server.has(photo))
          try FileManager.default.setAttributes(
            [.modificationDate: clock.now.addingTimeInterval(-8 * 86_400)],
            ofItemAtPath: server.file(of: photo).path(percentEncoded: false)
          )
        }
        clock.advance(by: .seconds(86_400))
        await clock.sleeping(for: .seconds(86_400), by: 1)
        #expect(server.has(sunset))
        #expect(!server.has(beach))
      }
    }
  }

  // Ann hides the task from Ben before his phone, which holds it, erases it.
  @Test func aPhoneErasesNoTaskThatItMayNotSee() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ben.link.goOffline()
        try erase(shed, on: ben)
        try ann.write(.task, shed, [.isPrivate: .bool(true)])
        #expect(await ann.sync() == .synced)
        ben.link.reconnect()
        #expect(try await server.settle(ben, ann) == [])
        try expectNothing(on: ben)
        #expect(try await server.erased() == [:])
        #expect(try ann.records().map(\.id) == [shed])
        #expect(try ann.photos() == [PhotoAddress.of(sunset)])
      }
    }
  }

  // The server refuses the write that deleted the task for its checklist, which got too long as Ben
  // added to it too, and takes the rest of it before the erasure.
  @Test func aRefusedWriteDoesNotKeepItsTask() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ann.link.goOffline()
        for phone in [ann, ben] {
          try phone.store.edit { edit in
            for text in ["Sand", "Prime", "Paint"] {
              edit.write(.task, shed, .checklist, item: UUID(), [.text: .string(text)])
            }
          }
        }
        #expect(await ben.sync() == .synced)
        try delete(shed, on: ann)
        try erase(shed, on: ann)
        ann.link.reconnect()
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        try expectNothing(on: ann)
        try expectNothing(on: ben)
      }
    }
  }

  // The photo went up, and the server lost it before the write that names it got there. A task that
  // the app keeps, since it isn't deleted, has its photo upload again.
  @Test(arguments: [false, true])
  func aLostPhotoDoesNotHoldUpItsTasksErasure(isKept: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", photo: sunset, on: ann)
        #expect(await ann.engine.sync() == .synced)
        #expect(await ann.engine.movePhoto(.upload) == .moved)
        try FileManager.default.removeItem(at: server.file(of: sunset))
        if !isKept { try delete(shed, on: ann) }
        try erase(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == (isKept ? [shed.uuidString] : []))
        guard isKept else {
          try expectNothing(on: ann)
          try expectNothing(on: ben)
          return
        }
        for phone in [ann, ben] {
          #expect(try phone.record(.task, shed)?.photos == [PhotoAddress.of(sunset)])
          #expect(try phone.photos() == [PhotoAddress.of(sunset)])
          #expect(phone.reporter.reported.isEmpty)
        }
      }
    }
  }

  // The backup is from before Ann erased one task and added another. The first comes back with the
  // backup, as everything does, and the second, which she erased since, stays gone.
  @Test func aRestoredServerStillTakesAnErasure() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add(shed, "Paint the shed", on: ann)
        try delete(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        try erase(shed, on: ann)
        #expect(await ann.sync() == .synced)
      }
      try add(boat, "Oil the boat", photo: beach, on: ann)
      try delete(boat, on: ann)
      try erase(boat, on: ann)
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [shed.uuidString])
        for phone in [ann, ben] {
          #expect(try phone.records().map(\.id) == [shed])
          #expect(try phone.photos().isEmpty)
        }
        try erase(shed, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        try expectNothing(on: ann)
        try expectNothing(on: ben)
      }
    }
  }
}
