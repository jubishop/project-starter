import AppSync
import AppSyncServer
import Foundation
import HTTPTypes
import HummingbirdTesting
import SampleApps
import Testing

// Pushes to a task's checklist, which hold only the lines and fields that an edit changed.
@Suite(.timeLimit(.minutes(5)))
struct ItemPushTests {
  private static let task = uuid("7A000000-0000-4000-8000-000000000001")
  private static let sand = uuid("8B000000-0000-4000-8000-000000000001")
  private static let paint = uuid("8B000000-0000-4000-8000-000000000002")

  // The phones of both people, once the server holds Ann's task with a line to sand and Ben's own
  // line to paint.
  private func withTask(
    _ body: @Sendable (Phone, Phone, _ task: SyncRecord) async throws -> Void
  ) async throws {
    try await TestServer(ChoresServer())
      .run { client in
        let ann = Phone(client: client, definition: chores)
        let ben = Phone(client: client, definition: chores, member: Person.ben)
        var task = record(
          .task,
          Self.task,
          ann.clock(1),
          [.title: .string("Fix the shed"), .list: .id(Person.ann)]
        )
        task.merge(line(Self.sand, of: Self.task, ann.clock(2), [.text: .string("Sand")]).fields)
        #expect(try await Self.rejections(ann.push([task])) == [])
        let paint = line(Self.paint, of: Self.task, ben.clock(5), [.text: .string("Paint")])
        #expect(try await Self.rejections(ben.push([paint])) == [])
        task.merge(paint.fields)
        try await body(ann, ben, task)
      }
  }

  private static func rejections(_ response: TestResponse) throws -> [Rejection] {
    #expect(response.status == .ok)
    return try response.decode(PushResponse.self).rejections
  }

  private static func held(by phone: Phone) async throws -> SyncRecord? {
    let changes = try await phone.pull().decode(PullResponse.self).changes
    return try changes.first.flatMap { try SyncRecord(pulled: $0, in: chores) }
  }

  @Test func aPushChangesOnlyTheItemsAndFieldsItHolds() async throws {
    try await withTask { ann, ben, task in
      #expect(try await Self.held(by: ben) == task)
      let tag = try await ben.pull().headers[.eTag]
      // Older than Ben's line, and so than the checklist's own clock.
      let check = line(Self.sand, of: Self.task, ann.clock(3), [.done: .bool(true)])
      #expect(try await Self.rejections(ann.push([check])) == [])
      let checked = try #require(try await Self.held(by: ben))
      #expect(checked.items(.checklist)[Self.sand]?.bool(.done) == true)
      #expect(checked.items(.checklist)[Self.sand]?.string(.text) == "Sand")
      #expect(checked.items(.checklist)[Self.paint]?.string(.text) == "Paint")
      let changed = try await ben.pull().headers[.eTag]
      #expect(changed != tag)

      // Again, it changes nothing.
      #expect(try await Self.rejections(ann.push([check])) == [])
      #expect(try await ben.pull().headers[.eTag] == changed)

      let removal = line(Self.sand, of: Self.task, ben.clock(4), nil)
      #expect(try await Self.rejections(ben.push([removal])) == [])
      let late = line(Self.sand, of: Self.task, ann.clock(9), [.text: .string("Sand it")])
      #expect(try await Self.rejections(ann.push([late])) == [])
      #expect(try await Self.held(by: ann)?.items(.checklist).keys.map(\.self) == [Self.paint])
      #expect(try await !ann.pull().text.contains("Sand"))
    }
  }

  // The task goes back whole with each refusal, and is as it was.
  @Test func refusesWhatAChecklistDoesNotTake() async throws {
    try await withTask { ann, _, task in
      let clock = ann.clock(9)
      var unknown = WireRecord(line(Self.sand, of: Self.task, clock, [:]))
      unknown.fields["checklist"]?.value = .object([
        Self.sand.uuidString: .object([
          "colour": .object(["value": .string("blue"), "clock": .string(clock.description)])
        ])
      ])
      let long = line(
        Self.sand,
        of: Self.task,
        clock,
        [.text: .string(String(repeating: "a", count: 101))]
      )
      // The checklist holds two lines and takes five.
      var tooMany = SyncRecord(type: .task, id: Self.task)
      for index in 0..<4 {
        let added = line(UUID(), of: Self.task, clock, [.text: .string("Line \(index)")])
        tooMany.merge(added.fields)
      }
      let pushes = [unknown, WireRecord(long), WireRecord(tooMany)]
      let rejections = try await Self.rejections(ann.push(wire: pushes))
      #expect(rejections.map(\.reason) == [.unknownField, .outsideLimits, .outsideLimits])
      #expect(rejections.map(\.current) == Array(repeating: WireRecord(task), count: 3))
      #expect(try await Self.held(by: ann) == task)
    }
  }
}
