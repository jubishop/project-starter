import AppSync
import AppSyncHarness
import AppSyncPhone
import Foundation
import GRDB
import SampleApps
import SamplePhones
import Testing

// Two people who both work through one task's checklist, each on a phone that may be offline.
struct ChecklistTests {
  private let shed = uuid("7A000000-0000-4000-8000-000000000001")
  private let sand = uuid("8B000000-0000-4000-8000-000000000001")
  private let paint = uuid("8B000000-0000-4000-8000-000000000002")
  private let sweep = uuid("8B000000-0000-4000-8000-000000000003")

  private func write(
    _ line: UUID,
    _ values: [FieldName: FieldValue],
    on phone: TestPhone
  ) throws {
    try phone.store.edit { edit in edit.write(.task, shed, .checklist, item: line, values) }
  }

  // Ann's task, which both see, with three lines.
  private func addTask(on phone: TestPhone) throws {
    try phone.store.edit { edit in
      edit.write(.task, shed, [.title: .string("Fix the shed"), .list: .id(edit.member)])
      for (line, text) in [(sand, "Sand"), (paint, "Paint"), (sweep, "Sweep")] {
        edit.write(.task, shed, .checklist, item: line, [.text: .string(text)])
      }
    }
  }

  // Each line that a phone shows, by its text, and whether it is checked.
  private func lines(on phone: TestPhone) throws -> [String: Bool] {
    let lines = try phone.record(.task, shed)?.items(.checklist).values.map(\.self) ?? []
    return Dictionary(uniqueKeysWithValues: lines.map { ($0.string(.text), $0.bool(.done)) })
  }

  @Test(arguments: [false, true])
  func offlineEditsToOneChecklistAllStay(laterPushesFirst: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try addTask(on: ann)
        #expect(try await server.settle(ann, ben) == [])
        #expect(try lines(on: ben) == ["Sand": false, "Paint": false, "Sweep": false])

        for phone in [ann, ben] { phone.link.goOffline() }
        // Ben checks two lines off and adds one.
        ben.time.set(10)
        try write(sand, [.done: .bool(true)], on: ben)
        try write(sweep, [.done: .bool(true)], on: ben)
        try write(UUID(), [.text: .string("Lock up")], on: ben)
        // Meanwhile Ann rewords one of them, removes the other, and adds one too.
        ann.time.set(20)
        try write(sand, [.text: .string("Sand by hand")], on: ann)
        try ann.store.edit { edit in edit.remove(.task, shed, .checklist, item: sweep) }
        try write(UUID(), [.text: .string("Buy paint")], on: ann)
        // Both reword the third, Ben last.
        try write(paint, [.text: .string("Paint it red")], on: ann)
        ben.time.set(30)
        try write(paint, [.text: .string("Paint it blue")], on: ben)
        for phone in [ann, ben] { #expect(await phone.sync() == .offline) }

        for phone in [ann, ben] { phone.link.reconnect() }
        let differences =
          laterPushesFirst ? try await server.settle(ben, ann) : try await server.settle(ann, ben)
        // Every phone holds what the server does.
        #expect(differences == [])
        for phone in [ann, ben] {
          #expect(
            try lines(on: phone) == [
              "Sand by hand": true, "Paint it blue": false, "Lock up": false, "Buy paint": false,
            ]
          )
          #expect(phone.reporter.reported.isEmpty)
        }
      }
    }
  }

  // Together the phones add more lines than the checklist's five. The server refuses the later push,
  // which costs only the lines it adds.
  @Test(arguments: [false, true])
  func aPushPastTheLimitLosesOnlyTheLinesItAdds(laterPushesFirst: Bool) async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try addTask(on: ann)
        #expect(try await server.settle(ann, ben) == [])

        ben.time.set(10)
        try write(sand, [.done: .bool(true)], on: ben)
        for text in ["Lock up", "Clean up"] { try write(UUID(), [.text: .string(text)], on: ben) }
        try ben.write(.task, shed, [.due: .string("2026-12-31")])
        ann.time.set(20)
        try write(sand, [.text: .string("Sand by hand")], on: ann)
        try write(UUID(), [.text: .string("Buy paint")], on: ann)
        try write(paint, [.done: .bool(true)], on: ann)
        try ann.write(.task, shed, [.title: .string("Mend the shed")])

        let differences =
          laterPushesFirst ? try await server.settle(ann, ben) : try await server.settle(ben, ann)
        #expect(differences == [])
        var expected = ["Sand by hand": true, "Paint": true, "Sweep": false]
        for text in laterPushesFirst ? ["Buy paint"] : ["Lock up", "Clean up"] {
          expected[text] = false
        }
        for phone in [ann, ben] {
          #expect(try lines(on: phone) == expected)
          #expect(try phone.text(.title, of: .task, shed) == "Mend the shed")
          #expect(try phone.text(.due, of: .task, shed) == "2026-12-31")
        }
        let refused = laterPushesFirst ? ben : ann
        #expect(refused.reporter.reported == [.rejected(type: "task", reason: "OUTSIDE_LIMITS")])
      }
    }
  }

  // Ann hides the task before Ben's push goes past the limit. The server can't send him a copy, from
  // which his phone would tell the lines he added from those he changed, so it takes them all.
  @Test func aPushPastTheLimitOfAHiddenTaskLosesNothing() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try addTask(on: ann)
        #expect(try await server.settle(ann, ben) == [])

        ben.time.set(10)
        try write(sand, [.done: .bool(true)], on: ben)
        try write(paint, [.text: .string("Paint it blue")], on: ben)
        for text in ["Lock up", "Clean up"] { try write(UUID(), [.text: .string(text)], on: ben) }
        ann.time.set(20)
        try write(UUID(), [.text: .string("Buy paint")], on: ann)
        try ann.write(.task, shed, [.isPrivate: .bool(true)])

        #expect(try await server.settle(ann, ben) == [])
        #expect(try ben.records().isEmpty)
        #expect(
          try lines(on: ann) == [
            "Sand": true, "Paint it blue": false, "Sweep": false, "Buy paint": false,
            "Lock up": false, "Clean up": false,
          ]
        )
        #expect(ben.reporter.reported.isEmpty)
      }
    }
  }

  // A restored server gets the lines and the removals it lost, even from a phone that still holds
  // a line the other removed.
  @Test func aRestoredServerGetsTheChecklistBack() async throws {
    try await withPhones(chores) { server, ann, ben in
      try await server.session([ann, ben]) {
        try addTask(on: ann)
        #expect(try await server.settle(ann, ben) == [])
      }
      try server.backUp()
      try await server.session([ann, ben]) {
        try ann.store.edit { edit in edit.remove(.task, shed, .checklist, item: sweep) }
        try write(sand, [.done: .bool(true)], on: ann)
        #expect(await ann.sync() == .synced)
      }
      try await server.restore()
      try await server.session([ann, ben]) { () async throws in
        #expect(try await server.settle(ben, ann) == [])
        #expect(try lines(on: ben) == ["Sand": true, "Paint": false])
      }
    }
  }

  // The app as it was before tasks had checklists.
  private static let before = SyncDefinition(
    name: chores.name,
    members: chores.members,
    feeds: chores.feeds,
    types: [
      RecordType(
        "task",
        [
          .title: .mutable(.name(1...200)), .list: .mutable(.member(Person.ids)),
          .isPrivate: .mutable(.bool), .due: .mutable(.optional(.dateOrTime)),
          .photo: .mutable(.optional(.photo)), .deleted: .mutable(.bool),
        ]
      )
    ]
  )

  // The older build syncs the rest of the task, and the update brings the checklist, since its
  // migration adds the field and reconciles.
  @Test func anUpdateBringsWhatAnOlderBuildSkipped() async throws {
    try await withPhones(chores) { server, ann, _ in
      let old = try TestPhone(Self.before, of: Person.ben)
      let task = try #require(Self.before.type("task"))
      try await server.session([ann, old]) {
        try addTask(on: ann)
        #expect(await ann.sync() == .synced)
        #expect(await old.sync() == .synced)
        #expect(try old.text(.title, of: task, shed) == "Fix the shed")
        #expect(try old.record(task, shed)?.fields[.checklist] == nil)
        old.time.set(10)
        try old.write(task, shed, [.title: .string("Mend the shed")])
        #expect(await old.sync() == .synced)
        #expect(await ann.sync() == .synced)
        #expect(try ann.text(.title, of: .task, shed) == "Mend the shed")
        #expect(try lines(on: ann).count == 3)
        #expect(old.reporter.reported.isEmpty)
      }

      let updated = try TestPhone(chores, of: nil, from: old)
      try await server.session([ann, updated]) { () async throws in
        #expect(try updated.record(.task, shed)?.fields[.checklist] == nil)
        #expect(try await server.settle(ann, updated) == [])
        #expect(try lines(on: updated) == ["Sand": false, "Paint": false, "Sweep": false])
        #expect(try updated.text(.title, of: .task, shed) == "Mend the shed")
      }
      try old.remove()
      try updated.remove()
    }
  }

  // Either would lose what other writes to the checklist say, or the title.
  @Test func anEditTakesItemsOnlyOneByOneAndWhereTheyGo() async {
    await #expect(processExitsWith: .success) {
      try edit { edit in
        edit.write(.task, UUID(), .checklist, item: UUID(), [.text: .string("Sand")])
      }
    }
    await #expect(processExitsWith: .failure) {
      try edit { edit in edit.write(.task, UUID(), [.checklist: .items([:])]) }
    }
    await #expect(processExitsWith: .failure) {
      try edit { edit in edit.remove(.task, UUID(), .title, item: UUID()) }
    }
  }
}

// Makes an edit on a phone that keeps nothing on disk, since the process may end in it.
private func edit(_ body: (inout RecordEdit) throws -> Void) throws {
  let writer = try DatabaseQueue()
  try SamplePhone.migrator(of: chores).migrate(writer)
  let store = try PhoneStore(chores, writer: writer, device: UUID())
  try store.choose(Person.ann)
  try store.edit(body)
}
