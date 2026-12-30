import AppSync
import Foundation
import GRDB
import SampleApps
import Synchronization
import Testing

@testable import AppSyncPhone

// Records that an edit erases: what leaves the phone, what stays, and how the erasure waits and goes.
@Suite(.timeLimit(.minutes(5)))
struct ErasureTests {
  private static let rake = key("7A000000-0000-4000-8000-000000000001")
  private static let sweep = key("7A000000-0000-4000-8000-000000000002")
  private static let mow = key("7A000000-0000-4000-8000-000000000003")

  private static func key(_ id: String) -> RecordKey { RecordKey(type: .task, id: uuid(id)) }

  // Answers each push with the next of these, then with none taken up, and everything else as usual.
  private static func answering(_ answers: PushResponse...) -> ScriptedTransport {
    let left = Mutex(answers)
    return ScriptedTransport { request in
      guard request.httpMethod == "POST",
        let answer = left.withLock({ $0.isEmpty ? nil : $0.removeFirst() })
      else { return try ScriptedTransport.accepting(request) }
      return (200, try SyncJSON.encode(answer))
    }
  }

  // What each push so far carried: the IDs of its records, and of those in each unit it erased.
  private static func pushes(
    _ transport: ScriptedTransport
  ) throws -> [(records: [String], erased: [[String]])] {
    try transport.requests.filter { $0.httpMethod == "POST" }
      .map { request in
        let push = try SyncJSON.decode(PushRequest.self, from: try #require(request.httpBody))
        return (push.records.map(\.id), (push.erasures ?? []).map { $0.records.map(\.id) })
      }
  }

  // Until the erasure goes, neither an edit nor a pull brings the task back.
  @Test func anErasedTaskStaysGoneWhileItWaits() throws {
    try withStore(chores) { store, _ in
      try store.add(Self.rake, "Rake")
      try store.erase(Self.rake)
      #expect(try store.record(.task, Self.rake.id) == nil)
      let waiting = try store.outbox()
      #expect(waiting.pendingEdits == 2)

      try store.edit { edit in edit.write(.task, Self.rake.id, [.title: .string("Rake leaves")]) }
      let later = SyncClock(time: 1_999_999_999_999, counter: 0, phone: UUID())
      try store.receive(record(.task, Self.rake.id, later, [.title: .string("Rake it all")]))
      #expect(try store.record(.task, Self.rake.id) == nil)
      #expect(try store.outbox() == waiting)
      // The phone's clock still moves past what it pulled.
      #expect(try store.syncState()?.latest.time == later.time)
    }
  }

  // One photo is the erased task's alone, and the other is still to upload for the sweep as well.
  @Test func anErasureKeepsAPhotoThatAnotherTaskWaitsToUpload() async throws {
    let (alone, shared) = (Photo(1), Photo(2))
    let transport = Self.answering(
      PushResponse(rejections: [], erasures: [ErasureAnswer(), ErasureAnswer()])
    )
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      try store.add(Self.rake, "Rake", photo: shared)
      try store.add(Self.sweep, "Sweep", photo: shared)
      try store.add(Self.mow, "Mow", photo: alone)
      try store.erase(Self.rake)
      try store.erase(Self.mow)
      #expect(await engine.syncWithPhotos() == .synced)
      #expect(transport.calls.filter { $0.hasPrefix("PUT") }.count == 1)
      let named = try transport.pushed(in: chores).filter { !$0.photos.isEmpty }
      #expect(named.map(\.id) == [Self.sweep.id])
      #expect(try store.held() == [shared.address])
      #expect(try store.outbox().isEmpty)
    }
  }

  // The person taps twice, and the server takes up one unit after the other. The task was deleted, so
  // the phone wouldn't fetch its photo again.
  @Test(arguments: [false, true])
  func anErasedTasksPhotoStaysUntilTheServerAnswers(isKept: Bool) async throws {
    let photo = Photo(1)
    let transport = ScriptedTransport()
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      try store.add(Self.rake, "Rake", photo: photo)
      try store.edit { edit in edit.write(.task, Self.rake.id, [.deleted: .bool(true)]) }
      #expect(await engine.syncWithPhotos() == .synced)
      let rake = try #require(try store.record(.task, Self.rake.id))
      let kept = ErasureAnswer(kept: [WireRecord(rake)])
      for _ in 0..<2 { try store.erase(Self.rake) }

      let answers: [[ErasureAnswer?]?] = [nil, [kept, nil], [isKept ? kept : ErasureAnswer()]]
      for (answer, waiting) in zip(answers, [2, 1, 0]) {
        #expect(try store.record(.task, Self.rake.id) == nil)
        #expect(try store.held() == [photo.address])
        transport.answer { request in
          guard request.httpMethod == "POST" else { return try ScriptedTransport.accepting(request) }
          return (200, try SyncJSON.encode(PushResponse(rejections: [], erasures: answer)))
        }
        #expect(await engine.sync() == .synced)
        #expect(try store.outbox().pendingEdits == waiting)
      }
      #expect(try store.record(.task, Self.rake.id) == (isKept ? rake : nil))
      #expect(try store.held() == (isKept ? [photo.address] : []))
    }
  }

  // Two units of one push name the task. The server keeps it for the first and erases it for the
  // second, and the phone has no copy of it even before it pulls.
  @Test func theLastAnswerAboutATaskHolds() async throws {
    let rake = record(
      .task,
      Self.rake.id,
      SyncClock(time: 5, counter: 0, phone: UUID()),
      [.title: .string("Rake")]
    )
    let transport = Self.answering(
      PushResponse(
        rejections: [],
        erasures: [ErasureAnswer(kept: [WireRecord(rake)]), ErasureAnswer()]
      )
    )
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      try store.erase(Self.sweep, Self.rake)
      try store.erase(Self.rake)
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.rake.id) == nil)
      #expect(try store.outbox().isEmpty)
    }
  }

  @Test func aUnitHasALimit() throws {
    try withStore(chores) { store, _ in
      try store.add(Self.rake, "Rake")
      let before = try store.outbox()
      let others = (0..<SyncLimits.pushRecords).map { _ in RecordKey(type: .task, id: UUID()) }
      #expect(throws: RecordEdit.Failure.tooManyErased) {
        try store.edit { edit in try edit.erase([Self.rake] + others) }
      }
      #expect(try store.record(.task, Self.rake.id) != nil)
      #expect(try store.outbox() == before)
      // One that is named twice counts once, and a unit of none is nothing to send.
      try store.edit { edit in
        try edit.erase([])
        try edit.erase([Self.rake] + others.dropLast() + [Self.rake])
      }
      #expect(try store.outbox().pendingEdits == before.pendingEdits + 1)
      #expect(try store.record(.task, Self.rake.id) == nil)
    }
  }

  // The server merges a push's records before it erases, so what was written later goes later. The
  // units go together as far as a push's limit allows.
  @Test func writesAndErasuresGoInOrder() async throws {
    let taken = PushResponse(rejections: [], erasures: [ErasureAnswer()])
    let transport = Self.answering(taken, taken, taken)
    try await withEngine(chores, transport: transport) { store, engine, _ throws in
      let many = (0..<2).map { _ in
        (0..<300).map { _ in RecordKey(type: .task, id: UUID()) }
      }
      try store.add(Self.rake, "Rake")
      try store.edit { edit in
        try edit.erase([Self.rake])
        edit.write(.task, Self.sweep.id, [.title: .string("Sweep")])
      }
      try store.add(Self.mow, "Mow")
      for unit in many { try store.edit { edit in try edit.erase(unit) } }
      #expect(await engine.sync() == .synced)
      let pushes = try Self.pushes(transport)
      let ids = [Self.rake, Self.sweep, Self.mow].map(\.id.uuidString)
      #expect(pushes.map(\.records) == [[ids[0], ids[1]], [ids[2]], []])
      #expect(
        pushes.map(\.erased) == [[[ids[0]]]] + many.map { [$0.map(\.id.uuidString)] }
      )
      #expect(try store.outbox().isEmpty)
    }
  }

  // A push's size counts what it erases, down to the byte.
  @Test func aPushsBytesBoundWhatItErases() throws {
    let units = (0..<3).map { _ in [RecordKey(type: .task, id: UUID())] }
    var whole = try PushBatch(cursor: "feed:9")
    for unit in units { #expect(try whole.add(erasing: unit)) }
    let size = try SyncJSON.encode(whole.request).count
    for (limit, fits) in [(size, true), (size - 1, false)] {
      var batch = try PushBatch(cursor: "feed:9", bytes: limit)
      for unit in units.dropLast() { #expect(try batch.add(erasing: unit)) }
      #expect(try batch.add(erasing: units[2]) == fits)
    }
  }

  // The server takes up the second of two units and leaves the first for later, which the next cycle
  // sends again, and only once. What the server kept comes back with the answer.
  @Test func onlyAnAnsweredErasureStopsWaiting() async throws {
    let kept = record(
      .task,
      Self.mow.id,
      SyncClock(time: 5, counter: 0, phone: UUID()),
      [.title: .string("Mow")]
    )
    let transport = Self.answering(
      PushResponse(rejections: [], erasures: [nil, ErasureAnswer(kept: [WireRecord(kept)])]),
      PushResponse(rejections: []),
      PushResponse(rejections: [], erasures: []),
      PushResponse(rejections: [], erasures: [ErasureAnswer()])
    )
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      try store.erase(Self.rake)
      try store.erase(Self.sweep, Self.mow)
      let rake = [[Self.rake.id.uuidString]]
      for waiting in [1, 1, 1, 0] {
        #expect(await engine.sync() == .synced)
        #expect(try store.outbox().pendingEdits == waiting)
        #expect(try store.record(.task, Self.mow.id) == kept)
      }
      #expect(
        try Self.pushes(transport).map(\.erased)
          == [rake + [[Self.sweep, Self.mow].map(\.id.uuidString)], rake, rake, rake]
      )
      #expect(reporter.reported.isEmpty)
    }
  }

  // The person erases the task while the push that adds it is on its way, and the server refuses
  // that push with a copy of its own.
  @Test func aRefusalDoesNotBringBackWhatWasErasedMeanwhile() async throws {
    let theirs = record(
      .task,
      Self.rake.id,
      SyncClock(time: 5, counter: 0, phone: UUID()),
      [.title: .string("Rake")]
    )
    let refusal = Rejection(
      type: "task",
      id: Self.rake.id.uuidString,
      reason: .invalidValue,
      current: WireRecord(theirs)
    )
    let transport = Self.answering(
      PushResponse(rejections: [refusal]),
      PushResponse(rejections: [], erasures: [ErasureAnswer()])
    )
    let gate = Gate()
    transport.hold("POST /v1/records", at: gate)
    try await withEngine(chores, transport: transport) { store, engine, reporter throws in
      try store.add(Self.rake, "Rake")
      async let outcome = engine.sync()
      await gate.arrival()
      try store.erase(Self.rake)
      gate.open()
      #expect(await outcome == .synced)
      #expect(try store.record(.task, Self.rake.id) == nil)
      #expect(await engine.sync() == .synced)
      #expect(try store.record(.task, Self.rake.id) == nil)
      #expect(try store.outbox().isEmpty)
      #expect(reporter.reported.isEmpty)
    }
  }

  @Test func theUITestsServerLetsGoOfWhatAPhoneErases() async throws {
    let server = FakeServerTransport(.accepting)
    let push = PushRequest(
      cursor: nil,
      records: [],
      erasures: [WireErasure(records: [WireKey(Self.rake)])]
    )
    let request = testServer.request(
      "POST",
      SyncAPI.Path.records,
      member: Person.ann,
      body: try SyncJSON.encode(push)
    )
    let answer = try SyncJSON.decode(PushResponse.self, from: try await server.send(request).0)
    #expect(answer == PushResponse(rejections: [], erasures: [ErasureAnswer()]))
  }
}

extension PhoneStore {
  fileprivate func add(_ task: RecordKey, _ title: String, photo: Photo? = nil) throws {
    try edit { edit in
      var values: [FieldName: FieldValue] = [
        .title: .string(title), .list: .id(edit.member), .deleted: .bool(true),
      ]
      if let photo {
        try HeldPhotos.keep(photo.jpeg, address: photo.address, in: edit.db)
        values[.photo] = .string(photo.address)
        values[.deleted] = .bool(false)
      }
      edit.write(.task, task.id, values)
    }
  }

  // Erases tasks as one unit.
  fileprivate func erase(_ tasks: RecordKey...) throws {
    try edit { edit in try edit.erase(tasks) }
  }
}
