import AppSync
import Foundation
import SampleApps
import SamplePhones
import Synchronization
import Testing

@testable import AppSyncPhone

// Sending all that waits in one call, as a background task does, or before the person changes.
@MainActor
@Suite(.timeLimit(.minutes(1)))
struct SendEverythingTests {
  private struct Fixture {
    let store: PhoneStore
    let model: SyncModel
    let transport: ScriptedTransport
    let sleeper: ManualSleeper
    let activity: RecordingActivity
  }

  private func withFixture(_ body: @escaping @Sendable @MainActor (Fixture) async throws -> Void)
    async throws
  {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport) { @MainActor store, engine, _ in
      let (sleeper, activity) = (ManualSleeper(), RecordingActivity())
      let model = SyncModel(
        store: store,
        engine: engine,
        sleeper: sleeper,
        photoSleeper: ManualSleeper(),
        network: FakeNetwork(),
        activity: activity
      )
      defer { model.stop() }
      try raiseMainThread()
      try await body(
        Fixture(
          store: store,
          model: model,
          transport: transport,
          sleeper: sleeper,
          activity: activity
        )
      )
    }
  }

  @Test func triesUntilNothingWaits() async throws {
    try await withFixture { fixture in
      let photo = Photo()
      try fixture.store.setPhoto(photo, of: try fixture.store.added("Milk"))
      let refusals = Refusals(count: 2)
      fixture.transport.answer { request in
        if refusals.take() { throw URLError(.networkConnectionLost) }
        return try ScriptedTransport.accepting(request)
      }
      async let sent = fixture.model.sendEverything()
      #expect(await fixture.sleeper.requests(1) == [.seconds(3)])
      fixture.sleeper.wake()
      #expect(await fixture.sleeper.requests(2) == [.seconds(3), .seconds(6)])
      fixture.sleeper.wake()
      #expect(await sent)
      #expect(try fixture.store.outbox().isEmpty)
      #expect(fixture.transport.calls.contains("PUT /v1/photos/\(photo.address)"))
      #expect(fixture.activity.recorded == ["Market sync"])
      // Following the outbox runs no cycle beside it.
      #expect(fixture.sleeper.pendingCount == 0)
    }
  }

  @Test func finishesAReconcileFirst() async throws {
    try await withFixture { fixture in
      let milk = try fixture.store.added("Milk")
      #expect(await fixture.model.sendEverything())
      let pushes = fixture.transport.requests.count
      let refusals = Refusals(count: 1)
      fixture.transport.answer { request in
        if request.httpMethod == "POST", refusals.take() { throw URLError(.networkConnectionLost) }
        if request.value(forHTTPHeaderField: "If-None-Match") != nil {
          return (410, try SyncJSON.encode(ErrorResponse(error: "Reset.", code: .feedReset)))
        }
        return try ScriptedTransport.accepting(request)
      }
      async let sent = fixture.model.sendEverything()
      #expect(await fixture.sleeper.requests(1) == [.seconds(3)])
      #expect(try fixture.store.outbox().isEmpty)
      fixture.sleeper.wake()
      #expect(await sent)
      #expect(try fixture.store.progress()?.reconciling == false)
      let last = try #require(
        fixture.transport.requests.dropFirst(pushes).last { $0.httpMethod == "POST" }
      )
      #expect(try ScriptedTransport.pushed(last).map(\.id) == [milk])
    }
  }

  // Nothing waits here, but only the server can say whether it still has what the phone sent.
  @Test func saysNoWithoutTheServersWord() async throws {
    try await withFixture { fixture in
      fixture.transport.answer { _ in throw URLError(.notConnectedToInternet) }
      #expect(await fixture.model.sendEverything() == false)
      #expect(fixture.transport.requests.count == 1)
      #expect(fixture.sleeper.requestedCount == 0)
    }
  }

  @Test(arguments: [true, false])
  func stopsWhenItsTimeIsUp(byCaller: Bool) async throws {
    try await withFixture { fixture in
      try fixture.store.added("Milk")
      fixture.transport.answer { _ in throw URLError(.timedOut) }
      let model = fixture.model
      let sending = Task { await model.sendEverything() }
      _ = await fixture.sleeper.requests(1)
      if byCaller { sending.cancel() } else { fixture.activity.expire() }
      #expect(await sending.value == false)
      await until { fixture.sleeper.pendingCount == 0 }
      #expect(try fixture.store.outbox().pendingEdits == 1)
    }
  }

  // iOS can end the time it allows any app sooner than a background task's own, as half a minute
  // is up long before a processing task's.
  @Test func aBackgroundTasksOwnTimeBoundsIt() async throws {
    try await withFixture { fixture in
      try fixture.store.added("Milk")
      let refusals = Refusals(count: 1)
      fixture.transport.answer { request in
        if refusals.take() { throw URLError(.timedOut) }
        return try ScriptedTransport.accepting(request)
      }
      async let sent = fixture.model.sendEverything(inBackgroundTask: true)
      _ = await fixture.sleeper.requests(1)
      #expect(fixture.activity.recorded.isEmpty)
      fixture.sleeper.wake()
      #expect(await sent)

      try fixture.store.added("Eggs")
      fixture.transport.answer { _ in throw URLError(.timedOut) }
      let model = fixture.model
      let sending = Task { await model.sendEverything(inBackgroundTask: true) }
      _ = await fixture.sleeper.requests(2)
      sending.cancel()
      #expect(await sending.value == false)
    }
  }

  @Test func aRequiredUpdateEndsIt() async throws {
    try await withFixture { fixture in
      try fixture.store.added("Milk")
      fixture.transport.answer { _ in
        (426, try SyncJSON.encode(ErrorResponse(error: "Update.", code: .updateRequired)))
      }
      #expect(await fixture.model.sendEverything() == false)
      #expect(fixture.model.status == .updateRequired)
      #expect(fixture.sleeper.requestedCount == 0)
    }
  }
}
