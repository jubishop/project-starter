import AppSync
import AppSyncHarness
import AppSyncPhone
import Foundation
import GRDB
import SampleApps
import Testing

// Two phones whose people read different feeds, as a task comes into and out of the other's sight.
struct PersonalFeedTests {
  private let gift = uuid("7A000000-0000-4000-8000-000000000001")
  private let photo = Data(jpeg())

  private func add(_ title: String, isPrivate: Bool = false, on phone: TestPhone) throws {
    let address = PhotoAddress.of(photo)
    try phone.store.edit { edit in
      try HeldPhotos.keep(photo, address: address, in: edit.db)
      edit.write(
        .task,
        gift,
        [
          .title: .string(title), .list: .id(edit.member), .isPrivate: .bool(isPrivate),
          .photo: .string(address),
        ]
      )
    }
  }

  // The task leaves Ben's phone with its photo, says nothing of itself while it is hidden, and
  // comes back with everything written meanwhile.
  @Test func aTaskStopsAndStartsBeingVisible() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.record(.task, gift) == ann.record(.task, gift))
        #expect(try ben.photos() == ann.photos())

        try ann.write(.task, gift, [.isPrivate: .bool(true)])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.records().isEmpty)
        #expect(try ben.photos().isEmpty)
        #expect(try ann.record(.task, gift) != nil)
        #expect(try await server.feed(of: ben).removed.map(\.id) == [gift.uuidString])

        let tag = try await server.feedTag(of: ben)
        let requests = ben.link.made.count
        ann.time.set(10)
        try ann.write(.task, gift, [.title: .string("Wrap Ben's gift")])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.feedTag(of: ben) == tag)
        #expect(ben.link.made.count == requests + 1)

        try ann.write(.task, gift, [.isPrivate: .bool(false)])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.title, of: .task, gift) == "Wrap Ben's gift")
        #expect(try ben.photos() == [PhotoAddress.of(photo)])
        #expect(try await server.feed(of: ben).removed.isEmpty)
        #expect(ann.reporter.reported.isEmpty)
        #expect(ben.reporter.reported.isEmpty)
      }
    }
  }

  // Puts another photo in place of the task's, in the edit that also writes `values`.
  private func replacePhoto(
    with other: Data,
    _ values: [FieldName: FieldValue] = [:],
    on phone: TestPhone
  ) throws {
    let address = PhotoAddress.of(other)
    try phone.store.edit { edit in
      try HeldPhotos.keep(other, address: address, in: edit.db)
      edit.write(.task, gift, values.merging([.photo: .string(address)]) { $1 })
    }
  }

  // Ann replaces a hidden task's photo and then shares the task, or does both at once. The server
  // hears of the sharing first, since the new photo is still to upload, and must not show Ben the
  // old one.
  @Test(arguments: [false, true])
  func aSharedTaskNeverShowsThePhotoItHadWhileHidden(atOnce: Bool) async throws {
    let other = Data(jpeg(padding: 32))
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", isPrivate: true, on: ann)
        #expect(try await server.settle(ann, ben) == [])
        if atOnce {
          try replacePhoto(with: other, [.isPrivate: .bool(false)], on: ann)
        } else {
          try replacePhoto(with: other, on: ann)
          try ann.write(.task, gift, [.isPrivate: .bool(false)])
        }
        // A cycle alone, which moves no photo.
        #expect(await ann.engine.sync() == .synced)
        #expect(await ben.sync() == .synced)
        #expect(try ben.text(.title, of: .task, gift) == "Wrap the gift")
        #expect(try ben.record(.task, gift)?.photos == [])
        #expect(try ben.photos().isEmpty)
        #expect(try ann.record(.task, gift)?.photos == [PhotoAddress.of(other)])

        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.photos() == [PhotoAddress.of(other)])
        #expect(ann.reporter.reported.isEmpty)
      }
    }
  }

  // A restore brings back the hidden task with its old photo, and loses the new one's file. Ann's
  // phone may hold the new one to upload again, or never have fetched it.
  @Test(arguments: [false, true])
  func aRestoreNeverShowsThePhotoATaskHadWhileHidden(annHoldsTheNewOne: Bool) async throws {
    let other = Data(jpeg(padding: 32))
    let address = PhotoAddress.of(other)
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", isPrivate: true, on: ann)
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        try replacePhoto(with: other, [.isPrivate: .bool(false)], on: ann)
        #expect(await ann.sync() == .synced)
        if !annHoldsTheNewOne {
          try await ann.store.writer.write { db in
            try db.execute(sql: "DELETE FROM photo WHERE address = ?", arguments: [address])
          }
        }
      }
      try await server.restore()
      try FileManager.default.removeItem(
        at: server.directory.appending(path: "photos/\(address.prefix(2))/\(address).jpg")
      )
      try await server.session([ann, ben]) { () async throws in
        #expect(await ann.engine.sync() == .synced)
        #expect(await ben.sync() == .synced)
        #expect(try ben.text(.title, of: .task, gift) == "Wrap the gift")
        #expect(try ben.record(.task, gift)?.photos == [])
        #expect(try ben.photos().isEmpty)
        _ = await ann.sync()
        #expect(await ben.sync() == .synced)
        #expect(try ben.photos() == (annHoldsTheNewOne ? [address] : []))
      }
    }
  }

  // Ann shares the task offline, with more edits than one push carries, and the restored server lacks
  // its new photo. The write that shares it must not go ahead of the one that clears the old photo.
  @Test func aRetryInALaterPushNeverShowsThePhotoATaskHadWhileHidden() async throws {
    let other = Data(jpeg(padding: 32))
    let address = PhotoAddress.of(other)
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", isPrivate: true, on: ann)
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        try replacePhoto(with: other, on: ann)
        #expect(await ann.sync() == .synced)
      }
      try ann.write(.task, gift, [.isPrivate: .bool(false)])
      try ann.store.edit { edit in
        for index in 0..<SyncLimits.pushRecords {
          edit.write(.task, UUID(), [.title: .string("Task \(index)"), .list: .id(Person.ann)])
        }
      }
      try await server.restore()
      try FileManager.default.removeItem(
        at: server.directory.appending(path: "photos/\(address.prefix(2))/\(address).jpg")
      )
      try await server.session([ann, ben]) { () async throws in
        // The feed reset, the reconcile's two pushes, and one of the outbox's get through.
        ann.link.fail(nil, nil, nil, nil, .status(503))
        #expect(await ann.engine.sync() == .failed)
        #expect(await ben.sync() == .synced)
        #expect(try ben.records().count >= SyncLimits.pushRecords)
        #expect(try ben.photos().isEmpty)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.text(.title, of: .task, gift) == "Wrap the gift")
        #expect(try ben.photos() == [address])
      }
    }
  }

  // Ben edits the task offline before his phone hears that Ann hid it.
  @Test func anEditToATaskHiddenMeanwhileStillCounts() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Rake", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        ben.link.goOffline()
        ben.time.set(10)
        try ben.write(.task, gift, [.title: .string("Rake the leaves")])
        try ann.write(.task, gift, [.isPrivate: .bool(true)])
        #expect(await ann.sync() == .synced)
        ben.link.reconnect()
        #expect(try await server.settle(ben, ann) == [])
        #expect(try ann.text(.title, of: .task, gift) == "Rake the leaves")
        #expect(try ben.records().isEmpty)
      }
    }
  }

  // As from a notification that arrived before the phone pulled its task.
  @Test func aPhoneWritesATaskItDoesNotHold() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Rake", on: ann)
        #expect(await ann.sync() == .synced)
        try ben.write(.task, gift, [.deleted: .bool(true)])
        #expect(try ben.text(.title, of: .task, gift) == "")
        #expect(try await server.settle(ben, ann) == [])
        #expect(try ben.text(.title, of: .task, gift) == "Rake")
        #expect(try ann.record(.task, gift)?.deleted == true)
      }
    }
  }

  // A restore can bring back a time before the task was hidden, and can lose tasks altogether.
  @Test(arguments: [false, true])
  func aRestoredServerHidesItAgain(benSyncsFirst: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      let lost = UUID()
      try await server.session([ann, ben]) {
        try add("Wrap the gift", on: ann)
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        try ann.write(.task, gift, [.isPrivate: .bool(true)])
        try ben.write(.task, lost, [.title: .string("Sweep"), .list: .id(Person.ben)])
        #expect(try await server.settle(ann, ben) == [])
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        if benSyncsFirst {
          // Until Ann's phone syncs, the server knows no better than to show it.
          #expect(await ben.sync() == .synced)
          #expect(try ben.record(.task, gift) != nil)
        }
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.records().map(\.id) == [lost])
        #expect(try ann.record(.task, lost) != nil)
      }
    }
  }

  // Both phones update, to a build whose migration has them push all they hold, before either has
  // pulled the removal.
  @Test func anErasedTaskStaysErasedAsPhonesReconcile() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        try await server.erase(.task, gift)
        for phone in [ann, ben] {
          try await phone.store.writer.write { db in try SyncTables.reconcile(in: db) }
        }
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [])
        for phone in [ann, ben] {
          #expect(try phone.records().isEmpty)
          #expect(try phone.photos().isEmpty)
          #expect(phone.reporter.reported.isEmpty)
        }
      }
    }
  }

  // The backup is from after a task was erased and before another was added. Ben's phone still holds
  // the first, and Ann's has both to push.
  @Test func aRestoredServerTakesBackWhatItLostButNothingErased() async throws {
    try await withPhones(chores) { server, ann, ben in
      let lost = UUID()
      try await server.session([ann, ben]) {
        try add("Wrap the gift", on: ann)
        #expect(try await server.settle(ann, ben) == [])
        try await server.erase(.task, gift)
      }
      try server.backUp()
      try await server.session([ann]) {
        try ann.write(.task, lost, [.title: .string("Sweep"), .list: .id(Person.ann)])
        // It reaches the server, and the pull that would bring the removal doesn't get through.
        ann.link.fail(nil, .status(503))
        #expect(await ann.engine.sync() == .failed)
        #expect(try ann.records().count == 2)
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.storedIDs() == [])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try await server.storedIDs() == [lost.uuidString])
        for phone in [ann, ben] { #expect(try phone.records().map(\.id) == [lost]) }
      }
    }
  }

  @Test func aPhoneChangesHands() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try add("Wrap the gift", isPrivate: true, on: ann)
        try ann.write(.task, UUID(), [.title: .string("Rake"), .list: .id(Person.ann)])
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ann.records().count == 2)
        #expect(try ben.records().count == 1)
        let id = try ann.id()

        try ann.write(.task, gift, [.title: .string("Hide the gift")])
        try await ann.engine.change(to: Person.ben)
        #expect(try ann.records().isEmpty)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ann.records() == ben.records())
        #expect(try ann.id() == id)
        #expect(try ann.id() != ben.id())
        #expect(try ann.photos().isEmpty)

        try await ann.engine.change(to: Person.ann)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try ann.text(.title, of: .task, gift) == "Hide the gift")
        #expect(try ann.photos() == [PhotoAddress.of(photo)])
      }
    }
  }
}
