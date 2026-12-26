import AppSync
import Foundation
import SampleApps
import Testing

struct SyncDefinitionTests {
  @Test func namesWhatBothSidesUse() {
    #expect(market.identifier == "market")
    #expect(market.headers.member == "Market-Member")
    #expect(market.type("item") == .item)
    #expect(market.type("Item") == nil)
    #expect(market.types.contains(.event))
    #expect(!market.typesInFeeds.contains(.event))
  }

  @Test func oneFeedCarriesEverythingToEveryone() {
    #expect(!market.feeds.haveRule)
    #expect(market.feeds.names.count == 1)
    #expect(market.feeds.name(for: Person.ann) == market.feeds.name(for: Person.ben))
    #expect(market.feeds.carries(SyncRecord(type: .store, id: UUID()), in: "all"))
  }

  @Test func aRuleSaysWhatEachFeedCarries() {
    #expect(chores.feeds.haveRule)
    #expect(chores.feeds.names == ["ann", "ben"])
    #expect(chores.feeds.name(for: Person.ben) == "ben")
    #expect(chores.feeds.name(for: UUID()) == nil)
    let secret = record(
      .task,
      UUID(),
      clock(1),
      [.list: .id(Person.ann), .isPrivate: .bool(true)]
    )
    #expect(chores.feeds.carries(secret, in: "ann"))
    #expect(!chores.feeds.carries(secret, in: "ben"))
  }

  // Each would break a header, a table, or a feed only once the app runs.
  @Test func refusesWhatNoSideCouldUse() async {
    await #expect(processExitsWith: .failure) {
      _ = SyncDefinition(name: "Two Words", members: [], types: [])
    }
    await #expect(processExitsWith: .failure) {
      _ = SyncDefinition(name: "App", members: [Person.ann, Person.ann], types: [])
    }
    await #expect(processExitsWith: .failure) {
      let feeds = SyncFeeds(readBy: [Person.ann: "ann"]) { _, _ in true }
      _ = SyncDefinition(name: "App", members: Person.ids, feeds: feeds, types: [])
    }
    await #expect(processExitsWith: .failure) {
      let type = RecordType("note", ["text": .mutable(.bool), "textClock": .mutable(.bool)])
      _ = SyncDefinition(name: "App", members: [], types: [type])
    }
    await #expect(processExitsWith: .failure) {
      _ = SyncDefinition(name: "App", members: [], types: [RecordType("outbox", [:])])
    }
    await #expect(processExitsWith: .failure) {
      _ = SyncDefinition(name: "App", members: [], types: [.task, .task])
    }
    await #expect(processExitsWith: .failure) {
      let type = RecordType("card", ["photo": .mutable(.photo)])
      let feeds = SyncFeeds(readBy: [Person.ann: "ann"]) { _, _ in true }
      _ = SyncDefinition(name: "App", members: [Person.ann], feeds: feeds, types: [type])
    }
    await #expect(processExitsWith: .success) {
      _ = SyncDefinition(name: "App", members: [], types: [.task])
      let type = RecordType("card", ["front": .immutable(.photo), "back": .mutable(.photo)])
      _ = SyncDefinition(name: "App", members: [], types: [type])
    }
  }
}
