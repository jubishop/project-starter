import AppSync
import Foundation
import SampleApps
import Testing

private let chore = uuid("7A000000-0000-4000-8000-000000000001")
private let sand = uuid("8B000000-0000-4000-8000-000000000001")
private let paint = uuid("8B000000-0000-4000-8000-000000000002")

private func write(
  _ item: UUID,
  _ clock: SyncClock,
  _ values: [FieldName: FieldValue]
) -> SyncRecord {
  line(item, of: chore, clock, values)
}

private func removal(of item: UUID, _ clock: SyncClock) -> SyncRecord {
  line(item, of: chore, clock, nil)
}

private func checklist(_ items: [UUID: SyncItem], _ clock: SyncClock) -> SyncRecord {
  record(.task, chore, clock, [.checklist: .items(items)])
}

// Defines an app whose only field this is.
private func define(_ lines: FieldRule) {
  _ = SyncDefinition(name: "App", members: [], types: [RecordType("list", ["lines": lines])])
}

private func merged(_ writes: [SyncRecord]) -> SyncRecord {
  var copy = SyncRecord(type: .task, id: chore)
  for write in writes { copy.merge(write.fields) }
  return copy
}

// What two phones do to a checklist that both hold, with one line to sand.
struct ItemMergeTests {
  private let start = write(sand, clock(1), [.text: .string("Sand"), .done: .bool(false)])

  // The checklist after the phones' writes have arrived one way and the other, which must agree.
  private func settled(_ first: SyncRecord, _ second: SyncRecord) -> SyncRecord {
    let copy = merged([start, first, second])
    #expect(merged([start, second, first]) == copy)
    // As when a phone merges both before it pushes them.
    #expect(merged([start, merged([second, first])]) == copy)
    return copy
  }

  @Test func changesToDifferentItemsBothStay() {
    let start = merged([start, write(paint, clock(1), [.text: .string("Paint")])])
    let check = write(sand, clock(2), [.done: .bool(true)])
    let reword = write(paint, clock(3, 0, phoneB), [.text: .string("Paint it blue")])
    for writes in [[check, reword], [reword, check]] {
      let copy = merged([start] + writes)
      #expect(copy.items(.checklist)[sand]?.bool(.done) == true)
      #expect(copy.items(.checklist)[sand]?.string(.text) == "Sand")
      #expect(copy.items(.checklist)[paint]?.string(.text) == "Paint it blue")
      #expect(copy.fields[.checklist]?.clock == clock(3, 0, phoneB))
    }
  }

  @Test func changesToDifferentFieldsOfOneItemBothStay() {
    let copy = settled(
      write(sand, clock(2), [.done: .bool(true)]),
      write(sand, clock(3, 0, phoneB), [.text: .string("Sand it well")])
    )
    let line = copy.items(.checklist)[sand]
    #expect(line?.bool(.done) == true)
    #expect(line?.string(.text) == "Sand it well")
  }

  @Test func theLaterChangeToOneFieldWins() {
    let copy = settled(
      write(sand, clock(2), [.text: .string("Sand by hand")]),
      write(sand, clock(3, 0, phoneB), [.text: .string("Sand it well")])
    )
    #expect(copy.items(.checklist)[sand]?.string(.text) == "Sand it well")
    #expect(copy.items(.checklist)[sand]?.fields[.text]?.clock == clock(3, 0, phoneB))
  }

  @Test func anItemAddedOnEachPhoneStays() {
    let copy = settled(
      write(paint, clock(2), [.text: .string("Paint")]),
      write(chore, clock(2, 0, phoneB), [.text: .string("Clean up")])
    )
    #expect(
      copy.items(.checklist).mapValues { $0.string(.text) } == [
        sand: "Sand", paint: "Paint", chore: "Clean up",
      ]
    )
  }

  // The item stays gone, and leaves nothing of what it said.
  @Test(arguments: [2, 9])
  func aRemovalWinsOverAnEarlierAndALaterChange(changedAt time: Int) {
    let copy = settled(
      removal(of: sand, clock(5)),
      write(sand, clock(time, 0, phoneB), [.done: .bool(true), .text: .string("Sand it well")])
    )
    #expect(copy.items(.checklist).isEmpty)
    #expect(copy.value(.checklist) == .items([sand: .removed(clock(5))]))
  }

  @Test func theLaterOfTwoRemovalsStays() {
    let copy = settled(removal(of: sand, clock(5)), removal(of: sand, clock(6, 0, phoneB)))
    #expect(copy.value(.checklist) == .items([sand: .removed(clock(6, 0, phoneB))]))
  }

  @Test func otherFieldsMergeAsTheyDid() {
    let copy = settled(
      record(.task, chore, clock(2), [.title: .string("Fix the shed")]),
      write(sand, clock(3, 0, phoneB), [.done: .bool(true)])
    )
    #expect(copy.string(.title) == "Fix the shed")
    #expect(copy.items(.checklist)[sand]?.bool(.done) == true)
  }

  @Test func readsWhatWasNeverWrittenAsEmpty() {
    let task = SyncRecord(type: .task, id: chore)
    #expect(task.value(.checklist) == .items([:]))
    #expect(task.items(.checklist).isEmpty)
    #expect(task.items(.title).isEmpty)
    let line = write(sand, clock(1), [:]).items(.checklist)[sand]
    #expect(line?.value(.done) == .null)
    #expect(line?.bool(.done) == false)
    #expect(line?.string(.text) == "")
    #expect(line?.integer(.doneAt) == nil)
  }

  // Whatever looks for the greatest clock of a record finds one inside a field too.
  @Test func aFieldsClockIsNoEarlierThanThoseInside() {
    let done = SyncField(.bool(true), clock: clock(9, 2, phoneB))
    let late = checklist([sand: .held([.done: done])], clock(1))
    #expect(late.fields[.checklist]?.clock == clock(9, 2, phoneB))
    var latest = LatestClock()
    latest.observe(late)
    #expect(latest == LatestClock(time: 9, counter: 2))
    let removed = checklist([sand: .removed(clock(9))], clock(1))
    #expect(removed.fields[.checklist]?.clock == clock(9))
  }

  @Test func tellsWhatAMergeChanged() {
    let before = merged([
      start, write(paint, clock(6), [.text: .string("Paint")]),
      record(.task, chore, clock(6), [.title: .string("Fix the shed")]),
    ])
    var after = before
    // Older than the checklist's clock, as when the phone was offline.
    let check = write(sand, clock(4, 0, phoneB), [.done: .bool(true)])
    after.merge(check.fields)
    #expect(after.changes(since: before) == check)
    #expect(after.changes(since: after).fields.isEmpty)
    #expect(after.changes(since: nil) == after)

    let gone = removal(of: paint, clock(5, 0, phoneB))
    after.merge(gone.fields)
    #expect(after.changes(since: before) == merged([check, gone]))
    #expect(after.writes { $0.phone == phoneB } == merged([check, gone]))
    #expect(
      after.writes { $0.phone == phoneA }
        == merged([
          write(sand, clock(1), [.text: .string("Sand")]),
          record(.task, chore, clock(6), [.title: .string("Fix the shed")]),
        ])
    )
  }

  // A change to a removed item says nothing new, though its clock still counts.
  @Test func aLateChangeToARemovedItemIsNoNews() {
    let before = merged([start, removal(of: sand, clock(5))])
    var after = before
    let changed = after.merge(write(sand, clock(9), [.done: .bool(true)]).fields)
    #expect(changed)
    #expect(after.fields[.checklist]?.clock == clock(9))
    #expect(after.changes(since: before).fields.isEmpty)
  }

  // What is left adds no item, so no limit on their number refuses it.
  @Test func leavesOutOnlyTheItemsAWriteAdds() {
    let current = merged([start, removal(of: paint, clock(1))])
    let kept = merged([
      record(.task, chore, clock(2), [.title: .string("Fix the shed")]),
      write(sand, clock(2), [.done: .bool(true)]), write(paint, clock(2), [.done: .bool(true)]),
      removal(of: UUID(), clock(4)),
    ])
    #expect(kept.withoutItems(addedTo: current) == kept)
    let added = write(chore, clock(3), [.text: .string("Clean up")])
    #expect(merged([kept, added]).withoutItems(addedTo: current) == kept)
    #expect(added.withoutItems(addedTo: current).fields.isEmpty)
    #expect(merged([start, added]).withoutItems(addedTo: nil).fields.isEmpty)
  }

  // Generated writes and removals, as the server and phones may receive them.
  @Test(arguments: 0..<50)
  func convergesInAnyOrderAndGrouping(seed: Int) {
    var random = SplitMix64(seed: UInt64(seed))
    let writes = Self.writes(count: 24, using: &random)
    let expected = Self.latestOfEverything(writes)
    for _ in 0..<5 {
      let shuffled = writes.shuffled(using: &random)
      #expect(merged(shuffled) == expected)
      let split = Int.random(in: 0...writes.count, using: &random)
      let (some, others) = (merged(Array(shuffled[..<split])), merged(Array(shuffled[split...])))
      #expect(merged([some, others]) == expected)
      #expect(merged([others, some, others]) == expected)
    }
  }

  @Test(arguments: 0..<50)
  func reportsAChangeExactlyWhenTheChecklistChanges(seed: Int) {
    var random = SplitMix64(seed: UInt64(seed))
    let writes = Self.writes(count: 24, using: &random)
    var copy = merged(writes.filter { _ in Bool.random(using: &random) })
    for write in writes.shuffled(using: &random) {
      let before = copy
      let changed = copy.merge(write.fields)
      #expect(changed == (copy != before))
      // What it says changed is all that the copy from before needs.
      let changes = copy.changes(since: before)
      #expect(merged([before, changes]).items(.checklist) == copy.items(.checklist))
    }
  }

  private static func writes(count: Int, using random: inout SplitMix64) -> [SyncRecord] {
    let items = (0..<4).map { _ in random.uuid() }
    var clocks = Set<SyncClock>()
    while clocks.count < count {
      let phone = [phoneA, phoneB, phoneC].randomElement(using: &random) ?? phoneA
      clocks.insert(
        clock(Int.random(in: 0...6, using: &random), Int.random(in: 0...2, using: &random), phone)
      )
    }
    return clocks.sorted()
      .map { clock in
        let item = items.randomElement(using: &random) ?? sand
        if Int.random(in: 0..<8, using: &random) == 0 { return removal(of: item, clock) }
        var values: [FieldName: FieldValue] = [:]
        if Bool.random(using: &random) { values[.done] = .bool(Bool.random(using: &random)) }
        if Bool.random(using: &random) {
          values[.text] = .string(String(Int.random(in: 0...999, using: &random)))
        }
        return write(item, clock, values)
      }
  }

  // Each item as its latest removal left it, or without one, each field as its latest write did.
  private static func latestOfEverything(_ writes: [SyncRecord]) -> SyncRecord {
    var items: [UUID: SyncItem] = [:]
    for case .items(let written)? in writes.map({ $0.fields[.checklist]?.value }) {
      for (id, item) in written {
        switch (items[id], item) {
        case (.removed(let held)?, .removed(let clock)): items[id] = .removed(max(held, clock))
        case (.removed?, .held): break
        case (_, .removed): items[id] = item
        case (let held, .held(let fields)):
          // The writes come in the order of their clocks.
          items[id] = .held((held?.fields ?? [:]).merging(fields) { $1 })
        }
      }
    }
    let clocks = writes.compactMap { $0.fields[.checklist]?.clock }
    return checklist(items, clocks.max() ?? clock(0))
  }
}

// What a checklist looks like on the wire, and what the server refuses of one.
struct ItemWireTests {
  private static let clockText = "5:0:1A000000-0000-4000-8000-000000000000"

  private static func field(_ value: JSONValue, clock: String = clockText) -> JSONValue {
    .object(["value": value, "clock": .string(clock)])
  }

  // A pushed chore whose checklist holds this JSON.
  private static func wire(_ checklist: JSONValue) -> WireRecord {
    WireRecord(
      type: "task",
      id: chore.uuidString,
      fields: ["checklist": WireField(value: checklist, clock: clockText)]
    )
  }

  private static func reason(_ checklist: JSONValue) -> RejectionReason? {
    do {
      _ = try SyncRecord(pushed: wire(checklist), in: chores)
      return nil
    } catch {
      return error
    }
  }

  // Phones, servers, and their databases hold this, so it never changes.
  @Test func writesItemsOneWay() throws {
    let task = merged([
      write(sand, clock(4), [.text: .string("Sand"), .doneAt: .null]),
      removal(of: paint, clock(5)),
    ])
    let phone = phoneA.uuidString
    let text =
      #"{"fields":{"checklist":{"clock":"5:0:\#(phone)","value":{"#
      + #""\#(sand)":{"doneAt":{"clock":"4:0:\#(phone)","value":null},"#
      + #""text":{"clock":"4:0:\#(phone)","value":"Sand"}},"#
      + #""\#(paint)":"5:0:\#(phone)"}}},"id":"\#(chore)","type":"task"}"#
    #expect(try json(WireRecord(task)) == text)
    #expect(try SyncRecord(pushed: decode(WireRecord.self, text), in: chores) == task)
    #expect(try SyncRecord(pulled: decode(WireRecord.self, text), in: chores) == task)
  }

  @Test func refusesAnUnknownFieldOfAnItem() {
    let item = JSONValue.object(["colour": Self.field(.string("blue"))])
    #expect(Self.reason(.object([sand.uuidString: item])) == .unknownField)
  }

  @Test(
    arguments: [
      ("text", JSONValue.string(String(repeating: "a", count: 101)), RejectionReason.outsideLimits),
      ("text", .string(" "), .outsideLimits), ("text", .null, .invalidValue),
      ("done", .integer(1), .invalidValue), ("doneAt", .string("now"), .invalidValue),
    ]
  )
  func refusesAValueAnItemsFieldDoesNotTake(
    _ name: String,
    _ value: JSONValue,
    _ reason: RejectionReason
  ) {
    let item = JSONValue.object([name: Self.field(value)])
    #expect(Self.reason(.object([sand.uuidString: item])) == reason)
  }

  @Test(
    arguments: [
      (JSONValue.null, RejectionReason.invalidValue), (.array([]), .invalidValue),
      (.object(["sand": .object([:])]), .invalidValue),
      (.object([sand.uuidString: .null]), .invalidValue),
      (
        .object([sand.uuidString: .object([:]), sand.uuidString.lowercased(): .object([:])]),
        .invalidValue
      ),
      (.object([sand.uuidString: .object(["text": .string("Sand")])]), .invalidValue),
      (.object([sand.uuidString: .object(["text": .object(["value": .null])])]), .invalidValue),
      (
        .object([sand.uuidString: .object(["text": field(.string("Sand"), clock: "5:0")])]),
        .invalidClock
      ), (.object([sand.uuidString: .string("5:0")]), .invalidClock),
    ]
  )
  func refusesMalformedItems(_ checklist: JSONValue, _ reason: RejectionReason) {
    #expect(Self.reason(checklist) == reason)
  }

  // A newer server may add fields to items, and raise limits.
  @Test func pulledLeavesOutWhatThisBuildDoesNotKnowAndSkipsLimits() throws {
    let long = String(repeating: "a", count: 200)
    let item = JSONValue.object([
      "text": Self.field(.string(long)), "colour": Self.field(.string("blue")),
    ])
    let task = try SyncRecord(pulled: Self.wire(.object([sand.uuidString: item])), in: chores)
    #expect(task == write(sand, clock(5), [.text: .string(long)]))
  }

  // The field takes 5 items, not counting those removed.
  @Test func refusesItemsPastTheLimit() throws {
    func lines(_ count: Int) -> SyncRecord {
      merged((0..<count).map { _ in write(UUID(), clock(5), [.text: .string("Line")]) })
    }
    func reason(_ push: SyncRecord, against current: SyncRecord?) -> RejectionReason? {
      do {
        try push.validate(against: current)
        return nil
      } catch {
        return error
      }
    }
    #expect(reason(lines(5), against: nil) == nil)
    #expect(reason(lines(6), against: nil) == .outsideLimits)
    let full = lines(5)
    let one = try #require(full.items(.checklist).keys.first)
    #expect(reason(lines(1), against: full) == .outsideLimits)
    #expect(reason(write(one, clock(6), [.done: .bool(true)]), against: full) == nil)
    #expect(reason(merged([lines(1), removal(of: one, clock(6))]), against: full) == nil)
    let emptied = merged(
      [full] + full.items(.checklist).keys.map { removal(of: $0, clock(6)) } + [lines(4)]
    )
    #expect(reason(lines(1), against: emptied) == nil)
    // A copy from before the limit was lowered takes a write that adds nothing.
    let over = lines(7)
    let another = try #require(over.items(.checklist).keys.first)
    #expect(reason(write(another, clock(6), [.done: .bool(true)]), against: over) == nil)
    #expect(reason(removal(of: another, clock(6)), against: over) == nil)
    #expect(reason(lines(1), against: over) == .outsideLimits)
  }

  // Each would lose an edit, or a photo, only once the app runs.
  @Test func refusesAFieldWhoseItemsCannotMerge() async {
    await #expect(processExitsWith: .failure) {
      define(.immutable(.items(upTo: 5, ["text": .text(5)])))
    }
    await #expect(processExitsWith: .failure) {
      define(.mutable(.optional(.items(upTo: 5, ["text": .text(5)]))))
    }
    await #expect(processExitsWith: .failure) {
      define(.mutable(.items(upTo: 5, ["photo": .optional(.photo)])))
    }
    await #expect(processExitsWith: .failure) {
      define(.mutable(.items(upTo: 5, ["lines": .items(upTo: 5, ["text": .text(5)])])))
    }
    await #expect(processExitsWith: .success) {
      define(.mutable(.items(upTo: 5, ["text": .text(5)])))
    }
  }
}
