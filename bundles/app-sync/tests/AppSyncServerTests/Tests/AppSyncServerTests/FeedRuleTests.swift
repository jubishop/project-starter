import AppSync
import AppSyncServer
import Foundation
import HTTPTypes
import HummingbirdTesting
import NIOCore
import SQLiteNIO
import SampleApps
import Testing

// An app whose feeds differ by person: what each one's says of a task as it becomes theirs to see
// and stops being so.
@Suite(.timeLimit(.minutes(1)))
struct FeedRuleTests {
  private static let task = uuid("7A000000-0000-4000-8000-000000000001")

  // The phones of both people, on a server of their chores.
  private struct Phones {
    let ann: Phone
    let ben: Phone

    init(_ client: any TestClientProtocol) {
      ann = Phone(client: client, definition: chores)
      ben = Phone(client: client, definition: chores, member: Person.ben)
    }
  }

  private func withPhones(
    _ body: @Sendable (Phones, TestServer<ChoresServer>) async throws -> Void
  ) async throws {
    let server = try TestServer(ChoresServer())
    try await server.run { client in try await body(Phones(client), server) }
  }

  // A task in Ann's list, or `list`'s.
  private static func whole(
    _ clock: SyncClock,
    list: UUID = Person.ann,
    isPrivate: Bool = false,
    photo: String? = nil
  ) -> SyncRecord {
    var values: [FieldName: FieldValue] = [
      .title: .string("Wrap the gift"), .list: .id(list), .isPrivate: .bool(isPrivate),
    ]
    if let photo { values[.photo] = .string(photo) }
    return record(.task, task, clock, values)
  }

  private static func hide(_ clock: SyncClock, _ isPrivate: Bool = true) -> SyncRecord {
    record(.task, task, clock, [.isPrivate: .bool(isPrivate)])
  }

  @Test func aTaskHiddenFromSomeoneChangesNothingTheyGet() async throws {
    try await withPhones { phones, _ in
      let before = try await phones.ben.pull()
      _ = try await phones.ann.push([Self.whole(phones.ann.clock(1), isPrivate: true)])
      _ = try await phones.ann.push([
        record(.task, Self.task, phones.ann.clock(2), [.title: .string("Hide the gift")])
      ])
      let after = try await phones.ben.pull()
      #expect(after.headers[.eTag] == before.headers[.eTag])
      #expect(after.body == before.body)
      #expect(try await phones.ann.pull().decode(PullResponse.self).changes.count == 1)
    }
  }

  @Test func aTaskThatIsHiddenAndShownAgainLeavesAndComesBackWhole() async throws {
    try await withPhones { phones, _ in
      let shared = Self.whole(phones.ann.clock(1))
      _ = try await phones.ann.push([shared])
      let first = try await phones.ben.pull().decode(PullResponse.self)
      #expect(first.changes == [WireRecord(shared)])
      #expect(first.removed.isEmpty)

      _ = try await phones.ann.push([Self.hide(phones.ann.clock(2))])
      let hidden = try await phones.ben.pull(after: first.cursor)
      let second = try hidden.decode(PullResponse.self)
      #expect(second.changes.isEmpty)
      #expect(second.removed == [WireKey(type: "task", id: Self.task.uuidString)])
      #expect(!hidden.text.contains("gift"))
      // Its owner goes on seeing it, and a phone that pulls from the beginning hears it is gone.
      #expect(try await phones.ann.pull().decode(PullResponse.self).changes.count == 1)
      #expect(try await phones.ben.pull().decode(PullResponse.self).removed == second.removed)

      // While it is hidden, another edit says nothing to the other person.
      _ = try await phones.ann.push([
        record(.task, Self.task, phones.ann.clock(3), [.title: .string("Hide the gift")])
      ])
      let tag = "\"\(second.cursor)\""
      #expect(
        try await phones.ben.pull(after: second.cursor, ifNoneMatch: tag).status == .notModified
      )

      _ = try await phones.ann.push([Self.hide(phones.ann.clock(4), false)])
      let third = try await phones.ben.pull(after: second.cursor).decode(PullResponse.self)
      #expect(third.removed.isEmpty)
      let fields = try #require(third.changes.first).fields
      #expect(third.changes.count == 1)
      #expect(fields["title"]?.value == .string("Hide the gift"))
      #expect(fields["list"]?.value == .string(Person.ann.uuidString))
      #expect(fields["private"]?.value == .bool(false))
    }
  }

  // Giving someone a private task takes it from the one who gave it, whose phone holds it.
  @Test func aPrivateTaskMovedToSomeoneElseLeavesItsOldOwner() async throws {
    try await withPhones { phones, _ in
      _ = try await phones.ann.push([Self.whole(phones.ann.clock(1), isPrivate: true)])
      let cursor = try await phones.ann.pull().decode(PullResponse.self).cursor
      let move = record(.task, Self.task, phones.ann.clock(2), [.list: .id(Person.ben)])
      let push = try await phones.ann.push([move], cursor: cursor)
      #expect(try push.decode(PushResponse.self).rejections.isEmpty)
      let left = try await phones.ann.pull(after: cursor).decode(PullResponse.self)
      #expect(left.changes.isEmpty)
      #expect(left.removed == [WireKey(type: "task", id: Self.task.uuidString)])
      let given = try await phones.ben.pull().decode(PullResponse.self).changes
      #expect(given.first?.fields["title"]?.value == .string("Wrap the gift"))
    }
  }

  // Ben's phone edits a task offline that Ann hides meanwhile. The edit counts, and his phone,
  // which still holds the task, hears that it is gone.
  @Test func aPhoneThatEditsAHiddenTaskIsTold() async throws {
    try await withPhones { phones, _ in
      _ = try await phones.ann.push([Self.whole(phones.ann.clock(1))])
      let seen = try await phones.ben.pull().decode(PullResponse.self).cursor
      _ = try await phones.ann.push([Self.hide(phones.ann.clock(2))])
      let edit = record(.task, Self.task, phones.ben.clock(3), [.title: .string("Buy the gift")])

      // The removal is already on its way to a phone that hasn't pulled it.
      let before = try await phones.ben.pull().headers[.eTag]
      let push = try await phones.ben.push([edit], cursor: seen)
      #expect(try push.decode(PushResponse.self).rejections.isEmpty)
      #expect(try await phones.ben.pull().headers[.eTag] == before)
      let pulled = try await phones.ben.pull(after: seen).decode(PullResponse.self)
      #expect(pulled.removed.count == 1)

      // One that has pulled it, and then wrote to the task again, gets another.
      let later = record(.task, Self.task, phones.ben.clock(4), [.title: .string("Buy ribbon")])
      _ = try await phones.ben.push([later], cursor: pulled.cursor)
      let again = try await phones.ben.pull(after: pulled.cursor).decode(PullResponse.self)
      #expect(again.removed.count == 1)
      #expect(again.changes.isEmpty)
      let task = try await phones.ann.pull().decode(PullResponse.self).changes.first
      #expect(task?.fields["title"]?.value == .string("Buy ribbon"))
    }
  }

  // As when a restored server's phones push all they hold, a task that a person may not see reaches
  // a feed that never carried it.
  @Test func aPushedTaskItsFeedNeverCarriedIsRemoved() async throws {
    try await withPhones { phones, _ in
      _ = try await phones.ben.push([Self.whole(phones.ann.clock(1), isPrivate: true)])
      let page = try await phones.ben.pull().decode(PullResponse.self)
      #expect(page.changes.isEmpty)
      #expect(page.removed == [WireKey(type: "task", id: Self.task.uuidString)])
    }
  }

  // Erases the task beside the running server, as the adopter page says to.
  private func erase(on server: TestServer<ChoresServer>) async throws {
    let task = "type = 'task' AND id = '\(Self.task.uuidString)'"
    try await server.query(
      "BEGIN IMMEDIATE",
      """
      UPDATE feeds SET head = head + 1
      WHERE name IN (SELECT feed FROM entries WHERE \(task) AND removed = 0)
      """,
      """
      UPDATE entries SET removed = 1, seq = (SELECT head FROM feeds WHERE name = feed)
      WHERE \(task) AND removed = 0
      """,
      "DELETE FROM records WHERE \(task)",
      "COMMIT"
    )
  }

  @Test func anErasedTaskStaysErased() async throws {
    try await withPhones { phones, server in
      let held = Self.whole(phones.ann.clock(1), isPrivate: true)
      _ = try await phones.ann.push([held])
      try await erase(on: server)

      // The removal is already on its way to a phone that reconciles, which pushes without a cursor.
      let before = try await phones.ann.pull()
      let push = try await phones.ann.push([held])
      #expect(try push.decode(PushResponse.self).rejections.isEmpty)
      let after = try await phones.ann.pull()
      #expect(after.headers[.eTag] == before.headers[.eTag])
      let page = try after.decode(PullResponse.self)
      #expect(page.changes.isEmpty)
      #expect(page.removed == [WireKey(type: "task", id: Self.task.uuidString)])

      // One that has pulled it, and then wrote to the task again, gets another.
      let share = Self.hide(phones.ann.clock(2), false)
      _ = try await phones.ann.push([share], cursor: page.cursor)
      let again = try await phones.ann.pull(after: page.cursor).decode(PullResponse.self)
      #expect(again.changes.isEmpty)
      #expect(again.removed == page.removed)

      // So does someone whose feed never carried the task, and the photo, which the server no longer
      // has, isn't asked for.
      let photo = PhotoAddress.of(jpeg())
      let copy = Self.whole(phones.ben.clock(3), list: Person.ben, photo: photo)
      let other = try await phones.ben.push([copy])
      #expect(try other.decode(PushResponse.self).rejections.isEmpty)
      let theirs = try await phones.ben.pull().decode(PullResponse.self)
      #expect(theirs.changes.isEmpty)
      #expect(theirs.removed == page.removed)

      #expect(try await server.query("SELECT id FROM records").isEmpty)
      // The app hears of the first push alone.
      #expect(try await server.query("SELECT task FROM changes").count == 1)
    }
  }

  // A removal without its task would say that the task had been erased.
  @Test func aTaskFirstPushedWithoutFieldsIsNotErased() async throws {
    try await withPhones { phones, _ in
      _ = try await phones.ann.push([SyncRecord(type: .task, id: Self.task)])
      let page = try await phones.ann.pull().decode(PullResponse.self)
      #expect(page.removed == [WireKey(type: "task", id: Self.task.uuidString)])
      let task = Self.whole(phones.ann.clock(1))
      _ = try await phones.ann.push([task], cursor: page.cursor)
      let pulled = try await phones.ann.pull(after: page.cursor).decode(PullResponse.self)
      #expect(pulled.changes == [WireRecord(task)])
      #expect(pulled.removed.isEmpty)
    }
  }

  @Test func aRejectionGivesTheServersCopyOnlyToWhoSeesIt() async throws {
    try await withPhones { phones, _ in
      _ = try await phones.ann.push([Self.whole(phones.ann.clock(1), isPrivate: true)])
      for (phone, sees) in [(phones.ann, true), (phones.ben, false)] {
        let long = String(repeating: "a", count: 201)
        let bad = record(.task, Self.task, phone.clock(9), [.title: .string(long)])
        let rejections = try await phone.push([bad]).decode(PushResponse.self).rejections
        #expect(rejections.map(\.reason) == [.outsideLimits])
        #expect((rejections.first?.current != nil) == sees)
      }
    }
  }

  @Test func aPhotoIsServedWhileTheFeedCarriesARecordThatNamesIt() async throws {
    try await withPhones { phones, _ in
      let photo = jpeg()
      let path = SyncAPI.Path.photo(PhotoAddress.of(photo))
      #expect(
        try await phones.ann.send(.put, path, body: ByteBuffer(bytes: photo)).status == .noContent
      )
      // Nobody's record names it yet, which looks the same as one the server lacks.
      let unnamed = try await phones.ben.send(.get, path)
      #expect(unnamed.status == .notFound)
      #expect(unnamed.errorCode == .notFound)

      let task = Self.whole(phones.ann.clock(1), photo: PhotoAddress.of(photo))
      _ = try await phones.ann.push([task])
      #expect(try await phones.ben.send(.get, path).status == .ok)
      _ = try await phones.ann.push([Self.hide(phones.ann.clock(2))])
      #expect(try await phones.ben.send(.get, path).status == .notFound)
      #expect(try await phones.ann.send(.get, path).status == .ok)
    }
  }

  @Test func eachFeedHasItsOwnCursors() async throws {
    try await withPhones { phones, _ in
      let cursor = try await phones.ann.pull().decode(PullResponse.self).cursor
      #expect(try await phones.ben.pull(after: cursor).status == .gone)
      let push = try await phones.ben.push([Self.whole(phones.ben.clock(1))], cursor: cursor)
      #expect(push.status == .gone)
    }
  }

  @Test func aHeldPullEndsOnlyForItsOwnFeed() async throws {
    try await withPhones { phones, server in
      await server.clock.waitForSleepers(1)
      var pulls: [Task<HTTPResponse.Status, any Error>] = []
      for phone in [phones.ann, phones.ben] {
        let cursor = try await phone.pull().decode(PullResponse.self).cursor
        pulls.append(
          Task {
            try await phone.pull(after: cursor, ifNoneMatch: "\"\(cursor)\"", wait: "25").status
          }
        )
      }
      await server.clock.waitForSleepers(3)
      _ = try await phones.ann.push([Self.whole(phones.ann.clock(1), isPrivate: true)])
      #expect(try await pulls[0].value == .ok)
      // It would have answered with a 200 had anything ended its wait.
      server.clock.advance(by: .seconds(25))
      #expect(try await pulls[1].value == .notModified)
    }
  }

  @Test func rotatingGivesEveryFeedANewIDAndTellsTheApp() async throws {
    let server = try TestServer(ChoresServer())
    defer { server.remove() }
    try await server.runKeepingFiles { client in
      _ = try await Phones(client).ann.push([Self.whole(Phones(client).ann.clock(1))])
    }
    let rotated = try await rotateFeeds(
      of: server.app,
      databasePath: server.databasePath,
      clock: server.clock
    )
    #expect(rotated.map(\.name) == ["ann", "ben"])
    let rows = try await server.query("SELECT at FROM rotations")
    #expect(rows.map { $0.column("at")?.integer } == [1_765_931_234_000])
    try await server.runKeepingFiles { client in
      for (phone, feed) in zip([Phones(client).ann, Phones(client).ben], rotated) {
        let page = try await phone.pull().decode(PullResponse.self)
        #expect(FeedCursor(page.cursor)?.feedID == feed.id)
        #expect(page.changes.count == 1)
      }
    }
  }

  // The app's next release shows everyone only the tasks in their own list.
  @Test func aChangedRuleReachesPhonesThroughAMigration() async throws {
    let server = try TestServer(ChoresServer())
    defer { server.remove() }
    try await server.runKeepingFiles { client in
      let ann = Phones(client).ann
      _ = try await ann.push([
        Self.whole(ann.clock(1)),
        record(
          .task,
          uuid("7A000000-0000-4000-8000-000000000002"),
          ann.clock(1),
          [.title: .string("Rake"), .list: .id(Person.ben)]
        ),
      ])
      #expect(try await ann.pull().decode(PullResponse.self).changes.count == 2)
    }
    let next = ChoresServer(
      definition: SyncDefinition(
        name: "Chores",
        members: Person.ids,
        feeds: SyncFeeds(readBy: [Person.ann: "ann", Person.ben: "ben"]) { feed, task in
          task.id(.list) == (feed == "ann" ? Person.ann : Person.ben)
        },
        types: [.task]
      ),
      laterMigrations: [.applyFeedRule()]
    )
    try await buildApplication(next, server.configuration)
      .test(.router) { client in
        let ann = try await Phones(client).ann.pull().decode(PullResponse.self)
        #expect(ann.changes.map(\.id) == [Self.task.uuidString])
        #expect(ann.removed.map(\.id) == ["7A000000-0000-4000-8000-000000000002"])
        let ben = try await Phones(client).ben.pull().decode(PullResponse.self)
        #expect(ben.changes.map(\.id) == ["7A000000-0000-4000-8000-000000000002"])
        #expect(ben.removed.map(\.id) == [Self.task.uuidString])
      }
  }
}
