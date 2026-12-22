import AppTelemetry
import Foundation
import Sentry
import Testing

// Telemetry starts the global Sentry SDK, so these run one at a time, each closing it as it ends.
@MainActor @Suite(.serialized)
struct TelemetryTests {
  private struct Failure: Error {}

  // The running build, which apps read from their Info.plist too. Sentry reads it there itself for
  // an event that names no build, and the test process's Info.plist is the test runner's.
  private static let build =
    Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "34"

  private let capture = SentryEnvelopeCapture()

  private func start(
    _ environment: TelemetryEnvironment = .release("production"),
    userID: String? = nil,
    hangReporting: HangReporting = .fatalOnly,
    attachments: @escaping @Sendable () -> [Sentry.Attachment] = { [] },
    processEvent: @escaping @Sendable (Event) -> Event? = { $0 },
    processBreadcrumb: @escaping @Sendable (Breadcrumb) -> Breadcrumb? = { $0 },
    configureOptions: @escaping @Sendable (Options) -> Void = { _ in }
  ) -> Telemetry {
    let capture = capture
    return Telemetry.start(
      TelemetryConfiguration(
        dsn: capture.dsn,
        bundleID: "com.example.App",
        version: "1.2",
        build: Self.build,
        gitCommit: "0123abc",
        environment: environment,
        userID: userID,
        hangReporting: hangReporting
      ),
      hooks: TelemetryHooks(
        attachments: attachments,
        processEvent: processEvent,
        processBreadcrumb: processBreadcrumb,
        configureOptions: { options in
          capture.configure(options)
          configureOptions(options)
        }
      )
    )
  }

  // An event of the App Hang tracker's, as it captures one.
  private static func hangEvent(_ type: String) -> Event {
    let exception = Exception(value: "App hanging for at least 2000 ms.", type: type)
    exception.mechanism = Mechanism(type: "AppHang")
    let event = Event(level: .error)
    event.exceptions = [exception]
    return event
  }

  private static func tags(_ json: [String: Any]) -> [String: String] {
    json["tags"] as? [String: String] ?? [:]
  }

  @Test func developmentBuildsLeaveSentryStoppedAndSendNothing() throws {
    defer { capture.close() }
    let telemetry = start(.development, userID: "user-7f3a")

    telemetry.setUser(id: "user-8b1c")
    telemetry.setEnvironment("testflight")
    SentrySDK.capture(error: Failure())

    #expect(!telemetry.isReporting)
    #expect(!SentrySDK.isEnabled)
    #expect(telemetry.sendFeedback("It froze") == .unavailable)
    #expect(try capture.items().isEmpty)
  }

  @Test func releaseBuildsNameTheBuildAndItsCommitAndEnableMetricKit() async throws {
    defer { capture.close() }
    let telemetry = start(.release("testflight"))

    SentrySDK.capture(error: Failure())

    #expect(telemetry.isReporting)
    let json = try #require(try await capture.items(ofType: "event").only).json
    #expect(json["release"] as? String == "com.example.App@1.2+\(Self.build)")
    #expect(json["dist"] as? String == Self.build)
    #expect(json["environment"] as? String == "testflight")
    #expect(Self.tags(json)["git-commit-hash"] == "0123abc")
    #expect(json["user"] == nil)
    let integrations = (json["sdk"] as? [String: Any])?["integrations"] as? [String] ?? []
    #expect(integrations.contains("MetricKit"), "Integrations: \(integrations)")
  }

  @Test func anEventKeepsTheBuildItNamesAndAnyOtherGetsTheRunningOne() async throws {
    defer { capture.close() }
    _ = start()

    // As an app sends a crash that MetricKit reports after an update.
    let earlier = Event(level: .fatal)
    earlier.releaseName = "com.example.App@1.1+30"
    earlier.dist = "30"
    SentrySDK.capture(event: earlier)
    SentrySDK.capture(event: Event(level: .error))

    let builds = try await capture.items(ofType: "event", count: 2)
      .map { event in
        let json = try event.json
        return [json["release"] as? String, json["dist"] as? String]
      }
    let running = ["com.example.App@1.2+\(Self.build)", Self.build]
    #expect(Set(builds) == [["com.example.App@1.1+30", "30"], running])
  }

  // Sentry saves the scope's build with a hang that it reports on the next launch, which can be a
  // later build's.
  @Test func theScopeNamesTheRunningBuildForAHangTheNextLaunchReports() {
    defer { capture.close() }
    _ = start()

    var dist: String?
    SentrySDK.configureScope { dist = $0.serialize()["dist"] as? String }

    #expect(dist == Self.build)
  }

  @Test func anAppsInitialScopeAddsToTelemetrysCommitTagAndEmptyUser() async throws {
    defer { capture.close() }
    _ = start(configureOptions: { options in
      options.initialScope = { scope in
        scope.setTag(value: "session-42", key: "log-session-id")
        return scope
      }
    })

    SentrySDK.capture(error: Failure())

    let json = try #require(try await capture.items(ofType: "event").only).json
    #expect(Self.tags(json)["git-commit-hash"] == "0123abc")
    #expect(Self.tags(json)["log-session-id"] == "session-42")
    #expect(json["user"] == nil)
  }

  @Test func sendsOnlyTheOpaqueUserIDAndNoPersonalData() async throws {
    defer { capture.close() }
    let telemetry = start(userID: "user-7f3a")
    // Data that must never leave the device, planted where Sentry would otherwise send it.
    SentrySDK.configureScope { scope in
      let user = User(userId: "user-7f3a")
      user.email = "alice@example.com"
      user.username = "alice"
      user.name = "Alice Smith"
      user.ipAddress = "203.0.113.7"
      scope.setUser(user)
      scope.setContext(value: ["name": "Alice's iPhone", "model": "iPhone18,1"], key: "device")
    }
    let crumb = Breadcrumb(level: .info, category: "http")
    crumb.setData(value: "https://api.example.com/search?q=dune#top", key: "url")
    crumb.setData(value: "q=dune", key: "http.query")
    crumb.message = "Loaded https://api.example.com/feed?token=s3cret"
    SentrySDK.addBreadcrumb(crumb)
    let event = Event(level: .error)
    event.message = SentryMessage(formatted: "Feed failed")
    event.serverName = "alices-mac"
    let request = SentryRequest()
    request.url = "https://alice:pa55word@api.example.com/feeds/7?token=s3cret#part"
    request.method = "GET"
    request.headers = ["Authorization": "Bearer s3cret"]
    request.cookies = "session=s3cret"
    request.queryString = "token=s3cret"
    event.request = request
    let exception = Exception(
      value: "Could not load https://api.example.com/feeds/7?token=s3cret",
      type: "FeedError"
    )
    event.exceptions = [exception]
    SentrySDK.capture(event: event)

    let json = try #require(try await capture.items(ofType: "event").only).json
    #expect(json["user"] as? [String: String] == ["id": "user-7f3a"])
    let sentRequest = json["request"] as? [String: Any]
    #expect(sentRequest?["url"] as? String == "https://api.example.com/feeds/7")
    #expect(sentRequest?["method"] as? String == "GET")
    let crumbs = json["breadcrumbs"] as? [[String: Any]] ?? []
    let urls = crumbs.compactMap { ($0["data"] as? [String: Any])?["url"] as? String }
    #expect(urls.contains("https://api.example.com/search"))
    #expect(crumbs.contains { $0["message"] as? String == "Loaded https://api.example.com/feed" })
    let text = String(decoding: try JSONSerialization.data(withJSONObject: json), as: UTF8.self)
    for leak in [
      "alice@example.com", "Alice", "203.0.113.7", "ip_address", "alices-mac", "s3cret", "pa55word",
      "dune", "#top", "#part",
    ] {
      #expect(!text.contains(leak), "The event contains \(leak).")
    }

    telemetry.setUser(id: nil)
    // A failed request's error holds its URL, query and all, in its details.
    let failing = try #require(URL(string: "https://api.example.com/feeds/7?token=s3cret"))
    SentrySDK.capture(error: URLError(.timedOut, userInfo: [NSURLErrorFailingURLErrorKey: failing]))
    let failed = try #require(try await capture.items(ofType: "event", count: 2).last)
    let contexts = try failed.json["contexts"] as? [String: Any]
    let details = contexts?["user info"] as? [String: Any]
    #expect(try failed.json["user"] == nil)
    #expect(details?[NSURLErrorFailingURLErrorKey] as? String == "https://api.example.com/feeds/7")
    #expect(!failed.text.contains("s3cret"), "The error's details keep its URL's query.")
  }

  @Test func environmentChangesReachEventsAndLogs() async throws {
    defer { capture.close() }
    let telemetry = start(.release("deployed"))

    telemetry.setEnvironment("testflight")
    SentrySDK.capture(error: Failure())
    SentrySDK.logger.warn("Refresh failed", attributes: ["user.email": "alice@example.com"])

    let event = try #require(try await capture.items(ofType: "event").only).json
    #expect(event["environment"] as? String == "testflight")
    let log = try #require(try await capture.items(ofType: "log").only)
    let entries = try #require(try log.json["items"] as? [[String: Any]])
    let attributes = try #require(entries.only?["attributes"] as? [String: [String: Any]])
    #expect(attributes["sentry.environment"]?["value"] as? String == "testflight")
    #expect(!log.text.contains("alice@example.com"))
  }

  @Test(arguments: [HangReporting.fatalOnly, .all])
  func hangReportingDecidesWhichTrackerEventsGoOut(_ policy: HangReporting) async throws {
    defer { capture.close() }
    _ = start(hangReporting: policy)

    SentrySDK.capture(event: Self.hangEvent("App Hang Fully Blocked"))
    SentrySDK.capture(event: Self.hangEvent("App Hang Non Fully Blocked"))
    SentrySDK.capture(event: Self.hangEvent("Fatal App Hang Fully Blocked"))

    let expected =
      policy == .all
      ? ["App Hang Fully Blocked", "App Hang Non Fully Blocked", "Fatal App Hang Fully Blocked"]
      : ["Fatal App Hang Fully Blocked"]
    let events = try await capture.items(ofType: "event", count: expected.count)
    let types = try events.compactMap {
      ((try $0.json["exception"] as? [String: Any])?["values"] as? [[String: Any]])?.first?["type"]
        as? String
    }
    #expect(types.sorted() == expected)
  }

  @Test func hooksAttachFilesToEachErrorEventAndProcessItBeforeTheScrub() async throws {
    defer { capture.close() }
    _ = start(
      attachments: {
        [Sentry.Attachment(data: Data("{\"line\":1}\n".utf8), filename: "recent-log.ndjson")]
      },
      processEvent: { event in
        guard event.message?.formatted != "Drop me" else { return nil }
        event.tags = (event.tags ?? [:]).merging(["processed": "yes"]) { $1 }
        let user = User(userId: "user-7f3a")
        user.email = "alice@example.com"
        event.user = user
        return event
      },
      configureOptions: { $0.tracesSampleRate = 1 }
    )

    let dropped = Event(level: .error)
    dropped.message = SentryMessage(formatted: "Drop me")
    SentrySDK.capture(event: dropped)
    // A transaction, which holds only timings, goes without the app's files.
    SentrySDK.startTransaction(name: "Load feed", operation: "ui.load").finish()
    SentrySDK.capture(error: Failure())

    let items = try await capture.items { items in
      ["event", "transaction"].allSatisfy { type in items.contains { $0.type == type } }
    }
    let event = try #require(items.filter { $0.type == "event" }.only)
    let json = try event.json
    #expect(Self.tags(json)["processed"] == "yes")
    #expect(json["user"] as? [String: String] == ["id": "user-7f3a"])
    #expect(!event.text.contains("Drop me"))
    #expect(items.filter { $0.type == "attachment" }.map(\.filename) == ["recent-log.ndjson"])
  }

  @Test func feedbackGoesOutWithItsAttachments() async throws {
    defer { capture.close() }
    let telemetry = start(userID: "user-7f3a")

    let result = telemetry.sendFeedback(
      "The list froze",
      email: "alice@example.com",
      attachments: [
        Sentry.Attachment(
          data: Data([0xFF, 0xD8]),
          filename: "screenshot.jpg",
          contentType: "image/jpeg"
        )
      ]
    )

    #expect(result == .queued)
    let items = try await capture.items { $0.contains { $0.type == "feedback" } }
    let feedback = try #require(items.filter { $0.type == "feedback" }.only).json
    let contexts = feedback["contexts"] as? [String: Any]
    let form = contexts?["feedback"] as? [String: Any]
    #expect(form?["message"] as? String == "The list froze")
    #expect(form?["contact_email"] as? String == "alice@example.com")
    #expect(items.filter { $0.type == "attachment" }.map(\.filename) == ["screenshot.jpg"])
  }

  @Test func theBreadcrumbHookChangesWhatEventsAndFeedbackCarry() async throws {
    defer { capture.close() }
    // An app's content rules, as Screenr's would: a member's path becomes its route pattern, a
    // title naming content goes, and a clipboard breadcrumb goes entirely.
    let telemetry = start(processBreadcrumb: { crumb in
      guard crumb.category != "clipboard" else { return nil }
      if let url = crumb.data?["url"] as? String {
        crumb.setData(
          value: url.replacing(/\/members\/[^\/?#]+/, with: "/members/:member"),
          key: "url"
        )
      }
      crumb.setData(value: nil, key: "title")
      return crumb
    })
    let visit = Breadcrumb(level: .info, category: "navigation")
    visit.setData(value: "https://screenr.example/members/alice-kim?tab=videos", key: "url")
    visit.setData(value: "Alice's surprise party", key: "title")
    visit.setData(value: "grid", key: "layout")
    SentrySDK.addBreadcrumb(visit)
    let copied = Breadcrumb(level: .info, category: "clipboard")
    copied.message = "Copied Alice's address"
    SentrySDK.addBreadcrumb(copied)

    SentrySDK.capture(error: Failure())
    telemetry.sendFeedback("The list froze")

    let items = try await capture.items { items in
      ["event", "feedback"].allSatisfy { type in items.contains { $0.type == type } }
    }
    for type in ["event", "feedback"] {
      let item = try #require(items.filter { $0.type == type }.only)
      let crumbs = try item.json["breadcrumbs"] as? [[String: Any]] ?? []
      let visits = crumbs.filter { $0["category"] as? String == "navigation" }
      let data = visits.only?["data"] as? [String: Any]
      #expect(data?["url"] as? String == "https://screenr.example/members/:member", "In \(type)")
      #expect(data?["layout"] as? String == "grid", "In \(type)")
      #expect(!crumbs.contains { $0["category"] as? String == "clipboard" }, "In \(type)")
      for leak in ["alice-kim", "surprise party", "Alice's address", "tab=videos"] {
        #expect(!item.text.contains(leak), "The \(type) contains \(leak).")
      }
    }
  }

  // Sentry runs beforeBreadcrumbWithHint in place of beforeBreadcrumb when an app sets it.
  @diagnose(
    DeprecatedDeclaration,
    as: ignored,
    reason: "An app could set sentry-cocoa 9's deprecated beforeBreadcrumbWithHint"
  )
  @Test func anAppsBreadcrumbCallbackSkipsNeitherTheHookNorTheScrub() async throws {
    defer { capture.close() }
    let telemetry = start(
      processBreadcrumb: { crumb in
        crumb.setData(value: nil, key: "title")
        return crumb
      },
      configureOptions: { options in
        options.beforeBreadcrumbWithHint = { crumb, _ in crumb }
      }
    )
    let search = Breadcrumb(level: .info, category: "navigation")
    search.setData(value: "https://api.example.com/search?q=dune", key: "url")
    search.setData(value: "Dune Messiah", key: "title")
    SentrySDK.addBreadcrumb(search)

    telemetry.sendFeedback("Search is slow")

    let feedback = try #require(try await capture.items(ofType: "feedback").only)
    let crumbs = try feedback.json["breadcrumbs"] as? [[String: Any]] ?? []
    let urls = crumbs.compactMap { ($0["data"] as? [String: Any])?["url"] as? String }
    #expect(urls.contains("https://api.example.com/search"))
    for leak in ["q=dune", "Dune Messiah"] {
      #expect(!feedback.text.contains(leak), "The feedback contains \(leak).")
    }
  }

  @Test func appOptionsSetTracingWhileSpansKeepNoQueries() async throws {
    defer { capture.close() }
    _ = start(configureOptions: { options in
      options.tracesSampleRate = 1
      options.sendDefaultPii = true
    })

    let transaction = SentrySDK.startTransaction(name: "Load feed", operation: "ui.load")
    let span = transaction.startChild(
      operation: "http.client",
      description: "GET https://api.example.com/feeds?token=s3cret"
    )
    span.setData(value: "https://api.example.com/feeds?token=s3cret", key: "url")
    span.setData(value: "token=s3cret", key: "http.query")
    span.finish()
    transaction.finish()
    SentrySDK.capture(error: Failure())

    let sent = try #require(try await capture.items(ofType: "transaction").only)
    let spans = try #require(try sent.json["spans"] as? [[String: Any]])
    #expect(spans.first?["description"] as? String == "GET https://api.example.com/feeds")
    #expect(!sent.text.contains("s3cret"))
    let event = try #require(try await capture.items(ofType: "event").only).json
    #expect((event["user"] as? [String: Any])?["ip_address"] == nil)
  }
}

extension Collection {
  // The only element, or nil when there are none or several.
  fileprivate var only: Element? { count == 1 ? first : nil }
}
