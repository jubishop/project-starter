import AppTelemetry
import Foundation
// Sentry declares SentrySDK.metrics as a plain static variable, which Swift 6 otherwise refuses.
@unsafe @preconcurrency import Sentry
import Synchronization
import Testing

// What goes, of all that Sentry can send, while someone has the app's reports turned off, and once they
// turn them on again. These share the global SDK with the suite they are in, so they run among its tests.
extension TelemetryTests {
  @MainActor @Suite(.serialized)
  struct ReportChoiceTests {
    private struct Failure: Error {}

    private let telemetryTests = TelemetryTests()
    private var capture: SentryEnvelopeCapture { telemetryTests.capture }

    private func start(
      _ choice: ReportChoice?,
      userID: String? = nil,
      configureOptions: @escaping @Sendable (Options) -> Void = { _ in }
    ) -> Telemetry {
      telemetryTests.start(
        userID: userID,
        reportChoice: choice,
        configureOptions: configureOptions
      )
    }

    // Everything an app can turn on, other than what would catch this process's own hangs and crashes.
    nonisolated private static func turnOnEverythingSent(_ options: Options) {
      options.enableAutoSessionTracking = true
      options.tracesSampleRate = 1
      options.sendClientReports = true
    }

    private static func sendFeedback(_ telemetry: Telemetry) {
      telemetry.sendFeedback(
        "The list froze",
        attachments: [Sentry.Attachment(data: Data([0xFF, 0xD8]), filename: "screenshot.jpg")]
      )
    }

    // One of each thing an app sends.
    private static func sendEverything(_ telemetry: Telemetry) {
      TelemetryTests.openAndEndTheApp()
      // An app can record a session of its own, whatever the options say.
      SentrySDK.startSession()
      SentrySDK.endSession()
      SentrySDK.capture(error: Failure())
      SentrySDK.capture(event: TelemetryTests.crashEvent("mach", type: "EXC_BREAKPOINT"))
      SentrySDK.capture(event: TelemetryTests.earlierRunsEvent())
      SentrySDK.startTransaction(name: "Load feed", operation: "ui.load").finish()
      SentrySDK.logger.warn("Refresh failed")
      SentrySDK.metrics.count("refresh")
      SentrySDK.addBreadcrumb(Breadcrumb(level: .info, category: "touch"))
      // This one skips Sentry's breadcrumb callback.
      SentrySDK.configureScope { $0.addBreadcrumb(Breadcrumb(level: .info, category: "touch")) }
      sendFeedback(telemetry)
    }

    private static func json(_ type: String, in items: [SentryEnvelopeCapture.Item]) throws
      -> [String: Any]
    {
      try #require(items.filter { $0.type == type }.only).json
    }

    // The control for the next test: all of it goes, a count of what was dropped included.
    @Test func withReportsOnEverythingGoes() async throws {
      defer { capture.close() }
      let telemetry = start(.on(since: nil)) { options in
        Self.turnOnEverythingSent(options)
        options.beforeSendMetric = { $0.name == "dropped" ? nil : $0 }
      }

      SentrySDK.metrics.count("dropped")
      Self.sendEverything(telemetry)

      let types: Set = [
        "session", "event", "transaction", "log", "trace_metric", "client_report", "feedback",
        "attachment",
      ]
      let items = try await capture.items { types.isSubset(of: $0.map(\.type)) }
      #expect(try Self.json("feedback", in: items)["breadcrumbs"] != nil)
    }

    @Test func withReportsOffOnlyFeedbackGoes() async throws {
      defer { capture.close() }
      let telemetry = start(.off, userID: "user-7f3a") { options in
        Self.turnOnEverythingSent(options)
        options.enableCrashHandler = true
        options.enableAppHangTracking = true
        options.experimental.metrickit.enabledDiagnosticReports = [.hang]
        options.experimental.metrickit.enabledMetricReports = .all
      }

      Self.sendEverything(telemetry)

      _ = try await capture.items(ofType: "feedback")
      let items = try capture.items()
      #expect(items.map(\.type) == ["feedback", "attachment"])
      let feedback = try Self.json("feedback", in: items)
      #expect(feedback["breadcrumbs"] == nil)
      #expect(feedback["user"] as? [String: String] == ["id": "user-7f3a"])
      // Nothing is caught either, which would leave it on the device.
      let integrations = (feedback["sdk"] as? [String: Any])?["integrations"] as? [String]
      let catching: Set = ["Crash", "ANRTracking", "MetricKit"]
      #expect(catching.isDisjoint(with: try #require(integrations)))
    }

    private var crashReport: URL {
      capture.cache.appending(path: "SentryCrash/App/Reports/App-report-1.json")
    }

    // Leaves what the app's last run can: an error, a log, and feedback with a count of dropped reports,
    // from while the device had no connection, a termination Sentry held back with its session, and a
    // crash.
    private func leaveAnEarlierRun() async throws {
      capture.setNetwork(.offline)
      let telemetry = start(.on(since: Date())) { $0.sendClientReports = true }
      SentrySDK.capture(error: Failure())
      SentrySDK.logger.warn("Refresh failed")
      let dropped = TelemetryTests.earlierRunsEvent()
      dropped.timestamp = .distantPast
      SentrySDK.capture(event: dropped)
      Self.sendFeedback(telemetry)
      #expect(try capture.items().isEmpty)
      #expect(try capture.waiting.count == 3)
      SentrySDK.close()
      try capture.leaveHeldReport(sessionOf: try await capture.installationID())
      try FileManager.default.createDirectory(
        at: crashReport.deletingLastPathComponent(),
        withIntermediateDirectories: true
      )
      try Data("{}".utf8).write(to: crashReport)
      // Sentry puts one here for the next launch to start with the profiler on.
      try Data().write(to: capture.cache.appending(path: "io.sentry/profileLaunch"))
      capture.setNetwork(.online)
    }

    // The control for the next test.
    @Test func withReportsOnWhatAnEarlierRunLeftGoes() async throws {
      defer { capture.close() }
      try await leaveAnEarlierRun()

      _ = start(.on(since: nil))

      let types = try await capture.items { $0.count >= 6 }.map(\.type)
      #expect(
        types.sorted() == ["attachment", "client_report", "event", "event", "feedback", "log"]
      )
    }

    @Test func withReportsOffOnlyFeedbackThatAnEarlierRunLeftGoes() async throws {
      defer { capture.close() }
      try await leaveAnEarlierRun()

      _ = start(.off)

      let items = try await capture.items { $0.contains { $0.type == "feedback" } }
      #expect(items.map(\.type) == ["feedback", "attachment"])
      #expect(items.last?.filename == "screenshot.jpg")
      #expect(items.last?.payload == Data([0xFF, 0xD8]))
      #expect(!FileManager.default.fileExists(atPath: crashReport.path(percentEncoded: false)))
    }

    // Sentry deletes an envelope it can't read, so one with reports off holds up nothing either.
    @Test func withReportsOffABrokenEnvelopeIsDeleted() async throws {
      defer { capture.close() }
      try await leaveAnEarlierRun()
      let envelopes = try capture.project.appending(path: "envelopes")
      let lengths = [-1, 9, Int.max].map { "{}\n{\"type\":\"feedback\",\"length\":\($0)}\n{}\n" }
      for (index, broken) in (["", "{}", "{}\n{}\n", "not\nan envelope\n"] + lengths).enumerated() {
        try Data(broken.utf8).write(to: envelopes.appending(path: "0-\(index).json"))
      }

      _ = start(.off)

      _ = try await capture.items(ofType: "feedback")
      #expect(try capture.items().map(\.type) == ["feedback", "attachment"])
      #expect(try capture.waiting.isEmpty)
    }

    // The connection is back by the time someone turns reports off, when Sentry would send what waits.
    @Test func turningReportsOffDropsWhatWaitsButFeedback() async throws {
      defer { capture.close() }
      capture.setNetwork(.offline)
      let telemetry = start(.on(since: nil)) { $0.tracesSampleRate = 1 }
      SentrySDK.capture(error: Failure())
      Self.sendFeedback(telemetry)
      #expect(try capture.items().isEmpty)
      #expect(try capture.waiting.count == 2)
      capture.setNetwork(.online)
      // Sentry has yet to store these.
      SentrySDK.logger.warn("Refresh failed")
      SentrySDK.metrics.count("refresh")
      SentrySDK.capture(error: Failure())
      let trace = SentrySDK.startTransaction(name: "Load feed", operation: "ui.load")

      telemetry.setReportChoice(.off)
      trace.finish()
      SentrySDK.capture(error: Failure())
      SentrySDK.logger.warn("Refresh failed again")

      // Sentry can store what it held only after the change, and the next upload then deletes it.
      let items = try await capture.items { items in
        try items.contains { $0.type == "feedback" } && capture.waiting.isEmpty
      }
      #expect(items.map(\.type) == ["feedback", "attachment"])
    }

    @Test(arguments: [ReportChoice.off, .on(since: Date())])
    func changingTheChoiceOfflineDeletesWhatWaitsButFeedback(_ choice: ReportChoice) async throws {
      defer { capture.close() }
      capture.setNetwork(.offline)
      let telemetry = start(.on(since: nil))
      SentrySDK.capture(error: Failure())
      Self.sendFeedback(telemetry)
      #expect(try capture.items().isEmpty)
      #expect(try capture.waiting.count == 2)

      telemetry.setReportChoice(choice)

      #expect(try capture.waiting.count == 1)
      capture.setNetwork(.online)
      Self.sendFeedback(telemetry)
      _ = try await capture.items(ofType: "feedback", count: 2)
      let types = try capture.items().map(\.type)
      #expect(types == ["feedback", "attachment", "feedback", "attachment"])
    }

    @Test func turningReportsOffCancelsAnUploadUnderWay() async throws {
      defer { capture.close() }
      let delegate = RecordingDelegate()
      capture.setNetwork(.stalled)
      let telemetry = start(.on(since: nil)) { Self.setDelegate(delegate, ofSessionIn: $0) }
      SentrySDK.capture(error: Failure())
      try await Self.wait { capture.stalled == 1 }

      telemetry.setReportChoice(.off)

      try await Self.wait { !delegate.ends.isEmpty }
      // Once that upload ends, Sentry can try it again as it closes, which the gate refuses.
      #expect(delegate.ends.allSatisfy { $0 == .cancelled })
      capture.setNetwork(.online)
      Self.sendFeedback(telemetry)
      _ = try await capture.items(ofType: "feedback")
      #expect(try capture.items().map(\.type) == ["feedback", "attachment"])
    }

    // Sentry waits as it closes for an upload under way to end, which its background queues can be slow
    // to do.
    @Test func changingTheChoiceDoesNotWaitForAnUploadUnderWay() async throws {
      defer { capture.close() }
      let delegate = HoldingDelegate()
      capture.setNetwork(.stalled)
      let telemetry = start(.on(since: nil)) { options in
        Self.setDelegate(delegate, ofSessionIn: options)
        options.shutdownTimeInterval = 60
      }
      SentrySDK.capture(error: Failure())
      try await Self.wait { capture.stalled == 1 }

      let elapsed = ContinuousClock().measure { telemetry.setReportChoice(.off) }

      delegate.release()
      #expect(elapsed < .seconds(30))
      capture.setNetwork(.online)
      Self.sendFeedback(telemetry)
      _ = try await capture.items(ofType: "feedback")
      #expect(try capture.items().map(\.type) == ["feedback", "attachment"])
    }

    // Only a hang takes this long; it matches HANG_GUARD in ios_fixture.py.
    private static func wait(until done: () -> Bool) async throws {
      let deadline = ContinuousClock.now + .seconds(300)
      while !done() {
        guard ContinuousClock.now < deadline else { throw SentryEnvelopeCapture.Timeout() }
        try await Task.sleep(for: .milliseconds(10))
      }
    }

    // PodHaven learns its environment, and Screenr its user, only after launch, and an app's initial
    // scope can name others.
    @Test(arguments: ["user-8b1c", nil], [false, true])
    func turningReportsOnAgainKeepsTheUserAndEnvironment(user: String?, setWhileOff: Bool)
      async throws
    {
      defer { capture.close() }
      let telemetry = start(.on(since: nil), userID: "user-7f3a") { options in
        options.initialScope = { scope in
          scope.setUser(User(userId: "user-7f3a"))
          scope.setEnvironment("production")
          scope.setTag(value: "session-42", key: "log-session-id")
          return scope
        }
      }
      if setWhileOff { telemetry.setReportChoice(.off) }
      telemetry.setUser(id: user)
      telemetry.setEnvironment("testflight")
      telemetry.setReportChoice(.off)
      telemetry.setReportChoice(.on(since: Date()))

      SentrySDK.capture(error: Failure())
      SentrySDK.logger.warn("Refresh failed")

      let items = try await capture.items { Set($0.map(\.type)) == ["event", "log"] }
      let event = try Self.json("event", in: items)
      #expect(event["user"] as? [String: String] == user.map { ["id": $0] })
      #expect(event["environment"] as? String == "testflight")
      #expect(TelemetryTests.tags(event)["git-commit-hash"] == "0123abc")
      #expect(TelemetryTests.tags(event)["log-session-id"] == "session-42")
      let app = (event["contexts"] as? [String: Any])?["app"] as? [String: Any]
      #expect(app?["app_start_time"] != nil)
      #expect(app?["device_app_hash"] == nil)
      let logs = try #require(try Self.json("log", in: items)["items"] as? [[String: Any]])
      let attributes = try #require(logs.only?["attributes"] as? [String: [String: Any]])
      #expect(attributes["user.id"]?["value"] as? String == user)
      #expect(attributes["sentry.environment"]?["value"] as? String == "testflight")
    }

    // iOS can hand over its report of an earlier run days later, even one from while reports were off,
    // so the app passes when they were turned on again at each launch too.
    @Test(arguments: [false, true])
    func afterReportsAreTurnedOnAgainNoneFromBeforeGoes(relaunched: Bool) async throws {
      defer { capture.close() }
      let telemetry = start(.off)
      SentrySDK.capture(error: Failure())
      let turnedOn = Date()
      telemetry.setReportChoice(.on(since: turnedOn))
      if relaunched {
        SentrySDK.close()
        _ = start(.on(since: turnedOn))
      }

      let earlier = TelemetryTests.earlierRunsEvent()
      earlier.timestamp = turnedOn.addingTimeInterval(-60)
      SentrySDK.capture(event: earlier)
      SentrySDK.metrics.count(
        "earlier",
        value: 1,
        options: SentryMetricOptions(timestamp: earlier.timestamp)
      )
      let later = TelemetryTests.earlierRunsEvent()
      later.tags = ["run": "later"]
      SentrySDK.capture(event: later)
      SentrySDK.metrics.count("later")

      let items = try await capture.items { Set($0.map(\.type)) == ["event", "trace_metric"] }
      #expect(TelemetryTests.tags(try Self.json("event", in: items)) == ["run": "later"])
      let metrics = items.filter { $0.type == "trace_metric" }
      #expect(try Array(TelemetryTests.userIDs(metrics, by: "name").keys) == ["later"])
    }

    // Nothing goes while a report is still there to go with it.
    @Test func nothingGoesWhileAReportCannotBeDeleted() async throws {
      defer { capture.close() }
      try await leaveAnEarlierRun()
      let reports = crashReport.deletingLastPathComponent().path(percentEncoded: false)
      let files = FileManager.default
      try files.setAttributes([.posixPermissions: 0o500], ofItemAtPath: reports)
      defer { try? files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: reports) }

      _ = start(.off)
      SentrySDK.flush(timeout: 60)
      #expect(try capture.items().isEmpty)
      SentrySDK.close()
      try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: reports)
      _ = start(.off)

      _ = try await capture.items(ofType: "feedback")
      #expect(try capture.items().map(\.type) == ["feedback", "attachment"])
    }

    // Sentry sends the envelopes that wait as they are, with no callback to judge their dates, so the
    // next launch tries again, though reports are on by then.
    @Test func whatCouldNotBeDeletedStillDoesNotGoOnceReportsAreOnAgain() async throws {
      defer { capture.close() }
      try await leaveAnEarlierRun()
      let reports = crashReport.deletingLastPathComponent().path(percentEncoded: false)
      let files = FileManager.default
      try files.setAttributes([.posixPermissions: 0o500], ofItemAtPath: reports)
      defer { try? files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: reports) }
      let telemetry = start(.off)
      let turnedOn = Date()
      telemetry.setReportChoice(.on(since: turnedOn))
      let later = TelemetryTests.earlierRunsEvent()
      later.tags = ["run": "later"]
      SentrySDK.capture(event: later)
      SentrySDK.flush(timeout: 60)
      #expect(try capture.items().isEmpty)
      SentrySDK.close()
      try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: reports)

      _ = start(.on(since: turnedOn))

      let items = try await capture.items { $0.count { $0.type == "event" } >= 1 && $0.count >= 3 }
      #expect(items.map(\.type).sorted() == ["attachment", "event", "feedback"])
      let events = items.filter { $0.type == "event" }
      #expect(try events.map { TelemetryTests.tags(try $0.json) } == [["run": "later"]])
      #expect(!files.fileExists(atPath: crashReport.path(percentEncoded: false)))
    }

    // An app might check the server's certificate in a delegate of its own.
    @Test(arguments: [false, true])
    func theAppsURLSessionDelegateStillGetsItsCalls(ofItsOwnSession: Bool) async throws {
      defer { capture.close() }
      let delegate = RecordingDelegate()
      let telemetry = start(.on(since: nil)) { options in
        if ofItsOwnSession {
          Self.setDelegate(delegate, ofSessionIn: options)
        } else {
          options.urlSession = nil
          options.urlSessionDelegate = delegate
        }
      }

      Self.sendFeedback(telemetry)

      // Sentry's own session reaches for the network, which has no such host.
      try await Self.wait { delegate.ends.count == 1 }
      #expect(delegate.created == 1)
    }

    nonisolated private static func setDelegate(
      _ delegate: any URLSessionDelegate,
      ofSessionIn options: Options
    ) {
      guard let configuration = options.urlSession?.configuration else { return }
      options.urlSession = URLSession(
        configuration: configuration,
        delegate: delegate,
        delegateQueue: nil
      )
    }

    // Apps store the choice, so a later version must read what this one wrote.
    @Test func aStoredChoiceStaysReadable() throws {
      let since = Date(timeIntervalSinceReferenceDate: 820_000_000)
      let stored: [(ReportChoice, String)] = [
        (.off, #"{"off":{}}"#), (.on(since: nil), #"{"on":{}}"#),
        (.on(since: since), #"{"on":{"since":820000000}}"#),
      ]
      for (choice, json) in stored {
        #expect(String(decoding: try JSONEncoder().encode(choice), as: UTF8.self) == json)
        #expect(try JSONDecoder().decode(ReportChoice.self, from: Data(json.utf8)) == choice)
      }
    }
  }
}

// Records each upload as it is created and as it ends, with the error that ended it, if any.
private final class RecordingDelegate: NSObject, URLSessionTaskDelegate {
  private let record = Mutex<(created: Int, ends: [URLError.Code?])>((0, []))

  var created: Int { record.withLock { $0.created } }
  var ends: [URLError.Code?] { record.withLock { $0.ends } }

  func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
    record.withLock { $0.created += 1 }
  }

  func urlSession(
    _ session: URLSession,
    task: URLSessionTask,
    didFinishCollecting metrics: URLSessionTaskMetrics
  ) {
    let end = (task.error as? URLError)?.code
    record.withLock { $0.ends.append(end) }
  }
}

// Holds back the end of each upload until released.
private final class HoldingDelegate: NSObject, URLSessionTaskDelegate {
  private let held = DispatchSemaphore(value: 0)

  func release() { held.signal() }

  func urlSession(
    _ session: URLSession,
    task: URLSessionTask,
    didFinishCollecting metrics: URLSessionTaskMetrics
  ) {
    held.wait()
    // Lets the next one through too.
    held.signal()
  }
}
