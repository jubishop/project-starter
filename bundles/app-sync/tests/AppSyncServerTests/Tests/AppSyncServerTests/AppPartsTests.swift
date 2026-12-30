import AppSync
import AppSyncServer
import Foundation
import HTTPTypes
import HummingbirdTesting
import NIOCore
import SQLiteNIO
import SampleApps
import Testing

// What an app adds to the server: its tables, hooks, routes, and services.
@Suite(.timeLimit(.minutes(5)))
struct AppPartsTests {
  private static let task = uuid("7A000000-0000-4000-8000-000000000001")

  private static func task(_ clock: SyncClock, _ title: String, _ id: UUID = task) -> SyncRecord {
    record(.task, id, clock, [.title: .string(title), .list: .id(Person.ann)])
  }

  private func withChores(
    reminderWait: Duration? = nil,
    _ body: @Sendable (Phone, TestServer<ChoresServer>) async throws -> Void
  ) async throws {
    let server = try TestServer(ChoresServer(reminderWait: reminderWait))
    try await server.run { client in
      try await body(Phone(client: client, definition: chores), server)
    }
  }

  @Test func theMergeHookSeesEachRecordAPushChanges() async throws {
    try await withChores { phone, server in
      let rake = Self.task(phone.clock(2), "Rake")
      _ = try await phone.push([rake])
      // One the server already has, and one that lost to it, change nothing.
      _ = try await phone.push([rake, Self.task(phone.clock(1), "Sweep")])
      _ = try await phone.push([
        record(.task, Self.task, phone.clock(3), [.title: .string("Rake leaves")])
      ])
      let rows = try await server.query("SELECT * FROM changes ORDER BY rowid")
      #expect(rows.map { $0.column("before")?.string } == [nil, "Rake"])
      #expect(rows.map { $0.column("after")?.string } == ["Rake", "Rake leaves"])
      #expect(rows.map { $0.column("pushed")?.integer } == [2, 1])
      #expect(Set(rows.map { $0.column("client")?.string }) == ["ios/1.0.0/10"])
    }
  }

  // Even an error that would reject the record before it was saved.
  @Test(arguments: ["Refuse me", "Reject me"])
  func aMergeHookThatThrowsRollsBackThePush(title: String) async throws {
    try await withChores { phone, server in
      let push = try await phone.push([
        Self.task(phone.clock(1), "Rake"), Self.task(phone.clock(1), title, UUID()),
      ])
      #expect(push.status == .internalServerError)
      #expect(try await phone.pull().decode(PullResponse.self).changes.isEmpty)
      #expect(try await server.query("SELECT * FROM changes").isEmpty)
      let report = String(decoding: try await server.transport.next(), as: UTF8.self)
      #expect(report.contains("request failed"))
      #expect(!report.contains("Rake"))
    }
  }

  // The app hears of an erasure once everything that goes with it is gone, and can still stop it.
  @Test(arguments: ["Sweep", "Keep me"])
  func theErasureHookEndsATransactionOrRollsItBack(title: String) async throws {
    try await withChores { phone, server in
      _ = try await phone.push([
        Self.task(phone.clock(1), "Rake"), Self.task(phone.clock(1), title, UUID()),
      ])
      let before = try await phone.pull()
      let answer = try await phone.send(.delete, "/v1/tasks")
      let rows = try await server.query("SELECT * FROM erasures ORDER BY title")
      let after = try await phone.pull()
      if title == "Keep me" {
        #expect(answer.status == .internalServerError)
        #expect(rows.isEmpty)
        #expect(after.body == before.body)
        #expect(try await server.query("SELECT * FROM records").count == 2)
      } else {
        #expect(answer.status == .noContent)
        #expect(rows.map { $0.column("title")?.string } == ["Rake", "Sweep"])
        #expect(rows.map { $0.column("tasks")?.integer } == [0, 0])
        #expect(rows.allSatisfy { $0.column("client")?.isNull == true })
        #expect(try after.decode(PullResponse.self).removed.count == 2)
      }
    }
  }

  @Test func recordsKeptApartGoToTheAppAndNoPhone() async throws {
    let server = try TestServer()
    try await server.run { client in
      let phone = Phone(client: client)
      let before = try await phone.pull()
      var broken = Records.event(3)
      broken.fields[.kind] = nil
      let events = [Records.event(1), broken, Records.event(2)]
      // The phone pushes again when it never heard the answer.
      for _ in 1...2 {
        let rejections = try await phone.push(events).decode(PushResponse.self).rejections
        #expect(rejections.map(\.reason) == [.invalidValue])
        #expect(rejections.first?.id == broken.id.uuidString)
      }
      let after = try await phone.pull()
      #expect(after.headers[.eTag] == before.headers[.eTag])
      #expect(after.body == before.body)
      let rows = try await server.query("SELECT * FROM events")
      #expect(rows.count == 2)
      #expect(rows.first?.column("payload")?.string == #"{"note":"Secret Sauce"}"#)
      #expect(rows.first?.column("member")?.string == Person.ann.uuidString)
      #expect(rows.first?.column("received")?.integer == 1_765_931_234_000)
      #expect(try await server.query("SELECT * FROM records").isEmpty)
    }
  }

  // The report says what failed, and nothing of the records.
  @Test func aFailureToKeepARecordReportsNothingOfIt() async throws {
    let server = try TestServer()
    try await server.run { client in
      try await server.query(
        """
        CREATE TRIGGER failure BEFORE INSERT ON events
        BEGIN SELECT RAISE(ABORT, 'failure'); END
        """
      )
      let response = try await Phone(client: client).push([Records.event(1)])
      #expect(response.status == .internalServerError)
      let report = String(decoding: try await server.transport.next(), as: UTF8.self)
      #expect(report.contains("request failed"))
      #expect(!report.contains("Secret Sauce"))
      #expect(!response.text.contains("Secret Sauce"))
    }
  }

  // A rejection would have the older build delete its own copy.
  @Test func aRetiredTypeIsDroppedAndNotRejected() async throws {
    try await withServer { client in
      let phone = Phone(client: client)
      let before = try await phone.pull().headers[.eTag]
      let coupon = WireRecord(
        type: "coupon",
        id: "anything",
        fields: ["code": WireField(value: .string("X"), clock: "?")]
      )
      #expect(try await phone.push(wire: [coupon]).decode(PushResponse.self).rejections.isEmpty)
      #expect(try await phone.pull().headers[.eTag] == before)
      let store = WireRecord(Records.store(name: "Costco", clock: phone.clock(2_000)))
      let both = try await phone.push(wire: [coupon, store])
      #expect(try both.decode(PushResponse.self).rejections.isEmpty)
      #expect(try await phone.pull().decode(PullResponse.self).changes.map(\.type) == ["store"])
    }
  }

  @Test func aRouteAnswersThroughTheSameChecks() async throws {
    try await withChores { phone, _ in
      _ = try await phone.push([
        Self.task(phone.clock(1), "Rake"), Self.task(phone.clock(1), "Sweep", UUID()),
      ])
      let all = try await phone.send(.get, "/v1/tasks/count")
      #expect(all.status == .ok)
      #expect(all.headers[.contentType] == "application/json; charset=utf-8")
      #expect(try all.decode([String: Int].self) == ["count": 2])
      #expect(all.requestID(chores) != nil)
      let some = try await phone.send(.get, "/v1/tasks/count?title=Rake")
      #expect(some.status == .nonAuthoritativeInformation)
      #expect(try some.decode([String: Int].self) == ["count": 1])
      var ben = phone
      ben.member = Person.ben
      let none = try await ben.send(.get, "/v1/tasks/count")
      #expect(try none.decode([String: Int].self) == ["count": 0])

      var stranger = phone
      stranger.member = UUID()
      #expect(try await stranger.send(.get, "/v1/tasks/count").errorCode == .memberUnknown)
      stranger.key = "wrong"
      #expect(try await stranger.send(.get, "/v1/tasks/count").errorCode == .appKeyInvalid)
    }
  }

  @Test func aRouteCanAnswerAPhoneNobodyHasChosen() async throws {
    try await withChores { phone, server in
      var headers = phone.headers
      headers[header(chores.headers.member)] = nil
      func put(_ id: String, _ body: String) async throws -> TestResponse {
        try await phone.client.execute(
          uri: "/v1/devices/\(id)",
          method: .put,
          headers: headers,
          body: ByteBuffer(string: body)
        )
      }
      #expect(try await put("one", #"{"token": "abc"}"#).status == .noContent)
      let rows = try await server.query("SELECT * FROM devices")
      #expect(rows.map { $0.column("id")?.string } == ["one"])
      #expect(rows.map { $0.column("token")?.string } == ["abc"])
      #expect(rows.first?.column("member")?.isNull == true)

      #expect(try await put("two", "{}").errorCode == .badRequest)
      #expect(try await put("none", "{}").errorCode == .badRequest)
      let long = String(repeating: "a", count: 101)
      #expect(try await put("two", long).errorCode == .tooLarge)
      headers[header(chores.headers.appKey)] = nil
      #expect(try await put("two", "{}").errorCode == .appKeyInvalid)
    }
  }

  @Test func aRoutesErrorsAreItsOwnOrTheServers() async throws {
    try await withChores { phone, server in
      let refused = try await phone.send(.delete, "/v1/teapot")
      #expect(refused.status.code == 418)
      #expect(refused.errorCode == SyncErrorCode(rawValue: "TEAPOT"))
      let failed = try await phone.send(.post, "/v1/fail")
      #expect(failed.status == .internalServerError)
      #expect(failed.errorCode == SyncErrorCode(rawValue: "SERVER_ERROR"))
      let event = try await RecordingTransport.event(server.transport.next())
      let failure = (event["contexts"] as? [String: Any])?["failure"] as? [String: Any]
      #expect(failure?["route"] as? String == "/v1/fail")
    }
  }

  @Test func aServiceRunsAfterEachCommitAndByTheClock() async throws {
    try await withChores(reminderWait: .seconds(60)) { phone, server in
      func reminders() async throws -> [Int?] {
        try await server.query("SELECT tasks FROM reminders ORDER BY rowid")
          .map { $0.column("tasks")?.integer }
      }
      // The sweep's day, the tidying's, and the reminder's minute.
      await server.clock.waitForSleepers(3)
      #expect(try await reminders() == [])
      server.clock.advance(by: .seconds(60))
      await eventually { try await reminders() == [0] }
      _ = try await phone.push([Self.task(phone.clock(1), "Rake")])
      await eventually { try await reminders() == [0, 1] }
    }
  }

  @Test func aDailyServiceThatFailsIsReportedAndGoesOn() async throws {
    try await withChores(reminderWait: .seconds(60)) { _, server in
      let event = try await RecordingTransport.event(server.transport.next())
      #expect((event["tags"] as? [String: String])?["event"] == "tidying failed")
      await server.clock.waitForSleepers(3)
      server.clock.advance(by: .seconds(86_400))
      let next = try await RecordingTransport.event(server.transport.next())
      #expect((next["tags"] as? [String: String])?["event"] == "tidying failed")
    }
  }

  // Waits until the server gets to something it does on its own, for as long as the test's time
  // limit allows.
  private func eventually(_ holds: () async throws -> Bool) async {
    do {
      while try await !holds() { try await Task.sleep(for: .milliseconds(10)) }
    } catch {
      Issue.record(error)
    }
  }
}
