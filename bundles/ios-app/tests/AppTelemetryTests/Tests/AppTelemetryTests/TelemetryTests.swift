import AppTelemetry
import CoreData
import Foundation
// Sentry declares SentrySDK.metrics as a plain static variable, which Swift 6 otherwise refuses.
@unsafe @preconcurrency import Sentry
import Testing

#if canImport(UIKit)
import UIKit

private typealias Application = UIApplication
#else
import AppKit

private typealias Application = NSApplication
#endif

// Telemetry starts the global Sentry SDK, so these run one at a time, each closing it as it ends.
@MainActor @Suite(.serialized)
struct TelemetryTests {
  private struct Failure: Error {}

  // The running build, which apps read from their Info.plist too. Sentry reads it there itself for
  // an event that names no build, and the test process's Info.plist is the test runner's.
  private static let build =
    Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "34"

  let capture = SentryEnvelopeCapture()

  func start(
    _ environment: TelemetryEnvironment = .release("production"),
    crashText: CrashText = .drop,
    userID: String? = nil,
    hangReporting: HangReporting = .fatalOnly,
    reportChoice: ReportChoice? = nil,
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
        crashText: crashText,
        userID: userID,
        hangReporting: hangReporting,
        reportChoice: reportChoice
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

  // A crash as Sentry's crash handler reports it on the next launch, with "Milk" everywhere its text
  // can hold what someone typed. A short Swift string sits in the registers themselves.
  static func crashEvent(_ mechanism: String, type: String) -> Event {
    let exception = Exception(value: "Milk > Oat Milk is on screen", type: type)
    exception.mechanism = Mechanism(type: mechanism)
    exception.mechanism?.desc = "Milk"
    exception.mechanism?.data = [
      "crash_info_messages": ["Fatal error: no store has Milk"], "relevant_address": "0x10",
    ]
    exception.mechanism?.meta = MechanismContext()
    exception.mechanism?.meta?.signal = ["number": 6, "name": "SIGABRT"]
    // The address of a bad access, which is text when the crash followed text as a pointer.
    exception.mechanism?.meta?.machException = [
      "name": "EXC_BAD_ACCESS", "exception": 1, "code": 1, "subcode": 0x6b6c_694d,
    ]
    exception.stacktrace = stacktrace()
    let thread = SentryThread(threadId: 0)
    thread.crashed = true
    thread.stacktrace = stacktrace()
    let event = Event(level: .fatal)
    event.exceptions = [exception]
    event.threads = [thread]
    event.context = ["user info": ["item": "Milk"]]
    return event
  }

  // The stack Sentry walks from the registers. The link register holds "Oat Milk", as when the
  // compiler reused it, so its low 36 bits, "Oat " and more, become a frame that is in no image.
  private static func stacktrace() -> SentryStacktrace {
    // MetricKit can know the app's own code only by its UUID, so the frame has an image but no name.
    let unnamed = Frame()
    unnamed.imageAddress = "0x0000000104a00000"
    unnamed.instructionAddress = "0x0000000104a1f00c"
    let caller = Frame()
    caller.package = "/App.app/App"
    caller.imageAddress = "0x0000000104a00000"
    caller.instructionAddress = "0x0000000104a1beef"
    let text = Frame()
    text.imageAddress = "0x0000000000000000"
    text.instructionAddress = "0x0000000d2074614f"
    let top = Frame()
    top.package = "/App.app/App"
    top.imageAddress = "0x0000000104a00000"
    top.instructionAddress = "0x0000000104a1c0de"
    return SentryStacktrace(
      frames: [unnamed, caller, text, top],
      registers: [
        "x0": "0x000000006b6c694d", "x1": "0xe400000000000000", "x8": "0x000000006b6c694d",
        "lr": "0x6b6c694d2074614f", "pc": "0x0000000104a1c0de", "fp": "0x000000016b5dd0c0",
        "sp": "0x000000016b5dd090",
      ]
    )
  }

  // What a dropped crash or hang keeps of that stack.
  private static let sentAddresses = [
    "0x0000000104a1f00c", "0x0000000104a1beef", "0x0000000000000000", "0x0000000104a1c0de",
  ]

  private static func addresses(_ holder: [String: Any]) -> [String]? {
    let stacktrace = holder["stacktrace"] as? [String: Any]
    return (stacktrace?["frames"] as? [[String: Any]])?
      .compactMap { $0["instruction_addr"] as? String }
  }

  // One of MetricKit's events as Sentry captures it, with iOS's raw diagnostic attached.
  private func captureMetricKitEvent(_ mechanism: String, value: String, diagnostic: String) {
    let exception = Exception(value: value, type: "MetricKit")
    exception.mechanism = Mechanism(type: mechanism)
    exception.mechanism?.data = ["termination_reason": "Namespace SIGNAL, Code 6"]
    let event = Event(level: .error)
    event.exceptions = [exception]
    SentrySDK.capture(event: event) { scope in
      scope.addAttachment(
        Sentry.Attachment(data: Data(diagnostic.utf8), filename: "DiagnosticReport.json")
      )
    }
  }

  private static func exception(_ item: SentryEnvelopeCapture.Item) throws -> [String: Any] {
    let values = (try item.json["exception"] as? [String: Any])?["values"] as? [[String: Any]]
    return try #require(values?.only)
  }

  // One of MetricKit's events of a run before this one, such as a hang iOS reports a day later. Sentry
  // marks it so, with no public way to, and sends it without the scope.
  static func earlierRunsEvent() -> Event {
    let event = Event(level: .warning)
    event.setValue(true, forKey: "isFromPreviousProcess")
    event.context = ["app": ["device_app_hash": "0123abc", "app_version": "1.1"]]
    return event
  }

  // Tells Sentry that a person opened the app and then that iOS ended it, which is one session. It
  // sends that session before the second call returns.
  static func openAndEndTheApp() {
    NotificationCenter.default.post(name: Application.didBecomeActiveNotification, object: nil)
    NotificationCenter.default.post(name: Application.willTerminateNotification, object: nil)
  }

  // The user.id attribute of each log or metric sent, by the log's text or the metric's name.
  static func userIDs(_ items: [SentryEnvelopeCapture.Item], by name: String) throws
    -> [String: String?]
  {
    let entries = try items.flatMap { try $0.json["items"] as? [[String: Any]] ?? [] }
    return Dictionary(
      uniqueKeysWithValues: entries.map { entry in
        let attributes = entry["attributes"] as? [String: [String: Any]]
        return (entry[name] as? String ?? "", attributes?["user.id"]?["value"] as? String)
      }
    )
  }

  static func tags(_ json: [String: Any]) -> [String: String] {
    json["tags"] as? [String: String] ?? [:]
  }

  @Test func developmentBuildsLeaveSentryStoppedAndSendNothing() throws {
    defer { capture.close() }
    let telemetry = start(.development, userID: "user-7f3a", reportChoice: .off)

    telemetry.setReportChoice(.on(since: Date()))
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

  // Sentry keeps a random ID for the install, and hashes the ID iOS gives the app's maker for the
  // device. Neither may leave an app that sets no user.
  @Test func anAppWithoutAUserSendsNothingThatIdentifiesTheInstallOrDevice() async throws {
    defer { capture.close() }
    let telemetry = start(configureOptions: { $0.tracesSampleRate = 1 })
    let installationID = try await capture.installationID()

    Self.openAndEndTheApp()
    SentrySDK.capture(error: Failure())
    SentrySDK.capture(event: Self.earlierRunsEvent())
    SentrySDK.startTransaction(name: "Load feed", operation: "ui.load").finish()
    SentrySDK.logger.warn("Refresh failed")
    SentrySDK.metrics.count("refresh")
    telemetry.sendFeedback("The list froze")

    let types = ["event", "transaction", "log", "trace_metric", "feedback"]
    let items = try await capture.items { items in
      types.allSatisfy { type in items.contains { $0.type == type } }
        && items.count { $0.type == "event" } == 2
    }
    #expect(Set(items.map(\.type)) == Set(types))
    for item in items {
      for id in ["\"did\"", "device_app_hash", installationID] {
        #expect(!item.text.contains(id), "The \(item.type) contains \(id).")
      }
    }
    // The rest of the app's context stays.
    for type in ["event", "feedback"] {
      let item = try #require(items.first { $0.type == type })
      let app = (try item.json["contexts"] as? [String: Any])?["app"] as? [String: Any]
      #expect(app?["app_start_time"] != nil, "In \(type)")
    }
  }

  // An earlier version with sessions on can leave one inside a watchdog termination that Sentry held.
  @Test func aHeldReportGoesWithoutItsSessionUnlessTheAppAsksForSessions() async throws {
    defer { capture.close() }
    for sessions in [false, true] {
      _ = start(configureOptions: { $0.enableAutoSessionTracking = sessions })
      try capture.leaveHeldReport(sessionOf: try await capture.installationID())
      SentrySDK.close()
      _ = start(configureOptions: { $0.enableAutoSessionTracking = sessions })
      let items = try await capture.items { $0.count { $0.type == "event" } == (sessions ? 2 : 1) }
      #expect(items.contains { $0.text.contains("\"crashed\"") } == sessions)
      SentrySDK.close()
    }
  }

  // iOS keeps an app, its data, and its app group in folders named with an ID of the install's own.
  // An app's code has that path in every stack and image, and an error about a file names it.
  @Test func reportsNameTheAppsFoldersWithoutTheirIDs() async throws {
    defer { capture.close() }
    _ = start(configureOptions: { $0.tracesSampleRate = 1 })
    let id = "7F3A0C52-1B7E-4D0A-9C55-2E8D4B6A9F10"
    let app = "/private/var/containers/Bundle/Application/"
    let group = "/private/var/mobile/Containers/Shared/AppGroup/"
    let data = "/var/mobile/Containers/Data/Application/"

    let frame = Frame()
    frame.package = "\(app)\(id)/App.app/App"
    let system = Frame()
    system.package = "/usr/lib/libobjc.A.dylib"
    let image = DebugMeta()
    image.codeFile = "\(app)\(id)/App.app/Frameworks/Kit.framework/Kit"
    let event = Event(level: .error)
    let exception = Exception(value: "No room in \(group)\(id)/list.sqlite.", type: "StoreError")
    exception.mechanism = Mechanism(type: "NSError")
    exception.mechanism?.desc = "file://\(data)\(id)"
    exception.stacktrace = SentryStacktrace(frames: [system, frame], registers: [:])
    let thread = SentryThread(threadId: 0)
    let threadFrame = Frame()
    threadFrame.package = frame.package
    thread.stacktrace = SentryStacktrace(frames: [threadFrame], registers: [:])
    event.exceptions = [exception]
    event.threads = [thread]
    event.debugMeta = [image]
    event.context = [
      "user info": [NSFilePathErrorKey: "\(data)\(id)/Library/Application Support/a"]
    ]
    SentrySDK.capture(event: event)
    let trace = SentrySDK.startTransaction(name: "Load feed", operation: "ui.load")
    let span = trace.startChild(operation: "file.read")
    for span in [trace, span] {
      span.setData(value: "\(data)\(id)/Documents/feed.json", key: "file.path")
    }
    span.finish()
    trace.finish()

    let sent = try #require(try await capture.items(ofType: "event").only)
    let json = try sent.json
    let values = (json["exception"] as? [String: Any])?["values"] as? [[String: Any]]
    let threads = (json["threads"] as? [String: Any])?["values"] as? [[String: Any]]
    let packages = ((values ?? []) + (threads ?? []))
      .flatMap { ($0["stacktrace"] as? [String: Any])?["frames"] as? [[String: Any]] ?? [] }
      .compactMap { $0["package"] as? String }
    #expect(packages == ["/usr/lib/libobjc.A.dylib", "\(app)App.app/App", "\(app)App.app/App"])
    let images = (json["debug_meta"] as? [String: Any])?["images"] as? [[String: Any]]
    #expect(
      images?.map { $0["code_file"] as? String } == ["\(app)App.app/Frameworks/Kit.framework/Kit"]
    )
    #expect(values?.first?["value"] as? String == "No room in \(group)list.sqlite.")
    let details = (json["contexts"] as? [String: Any])?["user info"] as? [String: String]
    #expect(details == [NSFilePathErrorKey: "\(data)Library/Application Support/a"])
    let transaction = try #require(try await capture.items(ofType: "transaction").only)
    #expect(!sent.text.contains(id))
    #expect(!transaction.text.contains(id))
    let spans = try transaction.json["spans"] as? [[String: Any]]
    let path = (spans?.first?["data"] as? [String: Any])?["file.path"] as? String
    #expect(path == "\(data)Documents/feed.json")
  }

  // An iPhone app on a Mac runs from a folder named for the Mac's user, in one named for the install,
  // and keeps its files in the user's home folder.
  @Test func reportsFromAMacNameNeitherItsUserNorTheInstall() async throws {
    defer { capture.close() }
    _ = start()
    let id = "7F3A0C52-1B7E-5D0A-9C55-2E8D4B6A9F10"
    let user = "q7/w1x2y3z45bcdfghjkmnpqrst0000gn"

    let frame = Frame()
    frame.package = "/private/var/folders/\(user)/X/\(id)/d/Wrapper/App.app/App"
    let image = DebugMeta()
    image.codeFile = frame.package
    let event = Event(level: .error)
    let exception = Exception(
      value: "No room in /Users/alice/Library/Containers/\(id)/Data/Documents/list.sqlite.",
      type: "StoreError"
    )
    exception.stacktrace = SentryStacktrace(frames: [frame], registers: [:])
    event.exceptions = [exception]
    event.debugMeta = [image]
    event.context = [
      "user info": [
        "group": "file:///Users/alice/Library/Group%20Containers/group.example/list.sqlite",
        "picked": "/Users/alice/Downloads/list.csv",
        "site": "https://example.com/Users/42/lists",
        "temporary": "/var/folders/\(user)/T/list.sqlite",
      ]
    ]
    SentrySDK.capture(event: event)

    let sent = try #require(try await capture.items(ofType: "event").only)
    for name in [id, "w1x2y3z45bcdfghjkmnpqrst0000gn", "alice"] {
      #expect(!sent.text.contains(name), "The event contains \(name).")
    }
    let json = try sent.json
    let app = "/private/var/folders/X/d/Wrapper/App.app/App"
    let value = try Self.exception(sent)
    let frames = (value["stacktrace"] as? [String: Any])?["frames"] as? [[String: Any]]
    #expect(frames?.map { $0["package"] as? String } == [app])
    let images = (json["debug_meta"] as? [String: Any])?["images"] as? [[String: Any]]
    #expect(images?.map { $0["code_file"] as? String } == [app])
    #expect(
      value["value"] as? String == "No room in ~/Library/Containers/Data/Documents/list.sqlite."
    )
    let details = (json["contexts"] as? [String: Any])?["user info"] as? [String: String]
    #expect(
      details == [
        "group": "file://~/Library/Group%20Containers/group.example/list.sqlite",
        "picked": "~/Downloads/list.csv",
        "site": "https://example.com/Users/42/lists",
        "temporary": "/var/folders/T/list.sqlite",
      ]
    )
  }

  // Sentry records each URL a session loads, a file's included, in a breadcrumb and a span.
  @Test func aFileLoadedByItsURLIsNamedWithoutTheFoldersID() async throws {
    defer { capture.close() }
    let telemetry = start(configureOptions: { $0.tracesSampleRate = 1 })
    let id = UUID().uuidString
    let root = FileManager.default.temporaryDirectory.appending(path: "file-url-\(UUID())")
    defer { try? FileManager.default.removeItem(at: root) }
    let folder = root.appending(path: "Containers/Data/Application/\(id)")
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    let file = folder.appending(path: "feed.json")
    try Data("{}".utf8).write(to: file)

    let trace = SentrySDK.startTransaction(
      name: "Load feed",
      operation: "ui.load",
      bindToScope: true
    )
    _ = try await URLSession.shared.data(from: file)
    // Sentry adds the breadcrumb as the task's state changes, which can follow its data.
    var crumbs = ""
    let deadline = ContinuousClock.now + .seconds(300)
    while !crumbs.contains("feed.json"), ContinuousClock.now < deadline {
      try await Task.sleep(for: .milliseconds(10))
      SentrySDK.configureScope { crumbs = "\($0.serialize()["breadcrumbs"] ?? "")" }
    }
    trace.finish()
    SentrySDK.capture(error: Failure())
    telemetry.sendFeedback("The feed is empty")

    for type in ["transaction", "event", "feedback"] {
      let sent = try #require(try await capture.items(ofType: type).only)
      #expect(sent.text.contains("feed.json"), "In \(type)")
      #expect(!sent.text.contains(id), "In \(type)")
    }
  }

  // A stack names the app's folder, and no callback sees the one Sentry puts in the span of a file or
  // a Core Data store used on the main thread.
  @Test func tracesCarryNoStacks() async throws {
    defer { capture.close() }
    _ = start(configureOptions: { $0.tracesSampleRate = 1 })
    let feed = NSEntityDescription()
    feed.name = "Feed"
    let model = NSManagedObjectModel()
    model.entities = [feed]
    let store = NSPersistentStoreCoordinator(managedObjectModel: model)
    _ = try store.addPersistentStore(type: .inMemory, at: URL(filePath: "/dev/null"))
    let context = NSManagedObjectContext(.mainQueue)
    context.persistentStoreCoordinator = store

    let trace = SentrySDK.startTransaction(
      name: "Save feed",
      operation: "ui.action",
      bindToScope: true
    )
    _ = NSManagedObject(entity: feed, insertInto: context)
    try context.save()
    #expect(NSData(contentsOfFile: #filePath) != nil)
    trace.finish()

    let transaction = try #require(try await capture.items(ofType: "transaction").only)
    #expect(!transaction.text.contains("call_stack"))
  }

  // Who used the earlier run isn't known, and Sentry fills in its own ID for the install.
  @Test func anEarlierRunsEventCarriesNoUserEvenOnceTheAppSetsOne() async throws {
    defer { capture.close() }
    _ = start(userID: "user-7f3a")

    SentrySDK.capture(event: Self.earlierRunsEvent())
    SentrySDK.capture(error: Failure())

    let events = try await capture.items(ofType: "event", count: 2)
    let users = try events.map { try $0.json["user"] as? [String: String] }
    #expect(users == [nil, ["id": "user-7f3a"]])
  }

  // An app whose ID names the install can set it on those events, since the hook sees no user there.
  @Test func theEventHookSeesNoUserOnAnEarlierRunsEventAndCanSetOne() async throws {
    defer { capture.close() }
    _ = start(
      userID: "user-7f3a",
      processEvent: { event in
        event.tags = ["seen": event.user?.userId ?? "nobody"]
        if event.user == nil { event.user = User(userId: "device-8b1c") }
        return event
      }
    )

    SentrySDK.capture(event: Self.earlierRunsEvent())
    SentrySDK.capture(error: Failure())

    let events = try await capture.items(ofType: "event", count: 2).map { try $0.json }
    #expect(events.map { Self.tags($0)["seen"] } == ["nobody", "user-7f3a"])
    #expect(
      events.map { $0["user"] as? [String: String] } == [
        ["id": "device-8b1c"], ["id": "user-7f3a"],
      ]
    )
  }

  @Test func logsAndMetricsCarryAUserIDOnlyWhileTheAppSetsOne() async throws {
    defer { capture.close() }
    let telemetry = start(
      userID: "user-7f3a",
      configureOptions: { options in
        options.beforeSendMetric = { $0.name == "dropped" ? nil : $0 }
      }
    )
    _ = try await capture.installationID()

    SentrySDK.logger.warn("Signed in")
    SentrySDK.metrics.count("signed-in")
    SentrySDK.metrics.count("dropped")
    telemetry.setUser(id: nil)
    SentrySDK.logger.warn("Signed out")
    SentrySDK.metrics.count("signed-out")

    let items = try await capture.items { items in
      ["Signed out", "signed-out"].allSatisfy { sent in items.contains { $0.text.contains(sent) } }
    }
    let logs = try Self.userIDs(items.filter { $0.type == "log" }, by: "body")
    #expect(logs == ["Signed in": "user-7f3a", "Signed out": nil])
    let metrics = try Self.userIDs(items.filter { $0.type == "trace_metric" }, by: "name")
    #expect(metrics == ["signed-in": "user-7f3a", "signed-out": nil])
  }

  // An app that asks for Sentry's release health gets sessions, which name the install and never
  // the user.
  @Test func anAppCanAskForSessionsWhichCarryTheInstallationID() async throws {
    defer { capture.close() }
    _ = start(userID: "user-7f3a", configureOptions: { $0.enableAutoSessionTracking = true })
    let installationID = try await capture.installationID()

    Self.openAndEndTheApp()

    let sessions = try await capture.items(ofType: "session", count: 2)
    #expect(try sessions.map { try $0.json["did"] as? String } == [installationID, installationID])
    #expect(!sessions.contains { $0.text.contains("user-7f3a") })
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

  @Test(arguments: [
    ("nsexception", "NSInvalidArgumentException"), ("cpp_exception", "C++ Exception"),
    ("mach", "EXC_BREAKPOINT"), ("signal", "SIGABRT"), ("user", "User Reported Exception"),
    ("a_later_sdks_crash", "Crash"),
  ])
  func aDroppedCrashKeepsItsTypeSignalAndStacksButNoText(_ mechanism: String, _ type: String)
    async throws
  {
    defer { capture.close() }
    _ = start(
      attachments: { [Sentry.Attachment(data: Data("{}".utf8), filename: "recent-log.ndjson")] },
      processEvent: { event in
        // The app's hook sees none of the text either, so it can't pass it on.
        event.tags = ["seen": event.exceptions?.first?.value ?? "nothing"]
        return event
      }
    )

    SentrySDK.capture(event: Self.crashEvent(mechanism, type: type)) { scope in
      scope.addAttachment(
        Sentry.Attachment(data: Data("Milk".utf8), filename: "view-hierarchy.json")
      )
    }

    let items = try await capture.items { $0.contains { $0.type == "event" } }
    let event = try #require(items.filter { $0.type == "event" }.only)
    for item in items {
      for leak in ["Milk", "6b6c694d", "2074614f", "\(0x6b6c_694d)", "e400000000000000"] {
        #expect(!item.text.contains(leak), "The \(item.type) contains \(leak).")
      }
    }
    #expect(items.filter { $0.type == "attachment" }.map(\.filename) == ["recent-log.ndjson"])
    #expect(Self.tags(try event.json)["seen"] == "nothing")
    let exception = try Self.exception(event)
    #expect(exception["type"] as? String == type)
    let sent = exception["mechanism"] as? [String: Any]
    #expect(sent?["type"] as? String == mechanism)
    let signal = (sent?["meta"] as? [String: Any])?["signal"] as? [String: Any]
    #expect(signal?["name"] as? String == "SIGABRT")
    let mach = (sent?["meta"] as? [String: Any])?["mach_exception"] as? [String: Any]
    #expect(mach?["name"] as? String == "EXC_BAD_ACCESS")
    #expect(mach?["code"] as? Int == 1)
    let threads = (try event.json["threads"] as? [String: Any])?["values"] as? [[String: Any]]
    for holder in [exception, try #require(threads?.only)] {
      let stacktrace = holder["stacktrace"] as? [String: Any]
      #expect(Self.addresses(holder) == Self.sentAddresses)
      #expect(
        stacktrace?["registers"] as? [String: String]
          == ["fp": "0x000000016b5dd0c0", "sp": "0x000000016b5dd090"]
      )
    }
  }

  @Test func aKeptCrashSendsItsText() async throws {
    defer { capture.close() }
    _ = start(crashText: .keep)

    SentrySDK.capture(event: Self.crashEvent("mach", type: "EXC_BREAKPOINT"))
    captureMetricKitEvent("MXCrashDiagnostic", value: "Signal:6", diagnostic: "Milk is on screen")

    let items = try await capture.items { $0.count { $0.type == "event" } == 2 }
    let crash = try #require(items.first { $0.text.contains("EXC_BREAKPOINT") })
    let exception = try Self.exception(crash)
    #expect(exception["value"] as? String == "Milk > Oat Milk is on screen")
    let data = (exception["mechanism"] as? [String: Any])?["data"] as? [String: Any]
    #expect(data?["crash_info_messages"] as? [String] == ["Fatal error: no store has Milk"])
    let contexts = try crash.json["contexts"] as? [String: Any]
    #expect((contexts?["user info"] as? [String: String]) == ["item": "Milk"])
    #expect(crash.text.contains("6b6c694d"))
    #expect(Self.addresses(exception)?.contains("0x0000000d2074614f") == true)
    #expect(crash.text.contains("\(0x6b6c_694d)"))
    #expect(items.filter { $0.type == "attachment" }.map(\.text) == ["Milk is on screen"])
  }

  // iOS's own report of a crash words it from numbers, but its raw diagnostic can hold the reason.
  // The others hold only measurements and stacks.
  @Test func droppingCrashTextWithholdsOnlyACrashsRawDiagnostic() async throws {
    defer { capture.close() }
    _ = start()

    captureMetricKitEvent(
      "MXCrashDiagnostic",
      value: "MachException Type:10 Code:0 Signal:6",
      diagnostic: "Milk is on screen"
    )
    let measured = [
      "mx_app_launch_diagnostic", "mx_cpu_exception", "mx_disk_write_exception",
      "mx_hang_diagnostic", "mx_memory_exception",
    ]
    for mechanism in measured {
      captureMetricKitEvent(mechanism, value: "\(mechanism) 2.5 s", diagnostic: mechanism)
    }

    let items = try await capture.items { $0.count { $0.type == "event" } == measured.count + 1 }
    let attached = items.filter { $0.type == "attachment" }
    #expect(attached.map(\.text).sorted() == measured)
    #expect(attached.allSatisfy { $0.filename == "DiagnosticReport.json" })
    let exceptions = try items.filter { $0.type == "event" }.map(Self.exception)
    #expect(
      Set(exceptions.compactMap { $0["value"] as? String })
        == Set(measured.map { "\($0) 2.5 s" } + ["MachException Type:10 Code:0 Signal:6"])
    )
    for exception in exceptions {
      let data = (exception["mechanism"] as? [String: Any])?["data"] as? [String: String]
      #expect(data == ["termination_reason": "Namespace SIGNAL, Code 6"])
    }
  }

  // What the app captures is its own to word, and hangs and terminations are worded by Sentry.
  @Test func droppingCrashTextLeavesTheAppsOwnErrorsAndHangsAlone() async throws {
    defer { capture.close() }
    _ = start()

    let own = Event(level: .error)
    own.exceptions = [Exception(value: "NSCocoaErrorDomain 512", type: "SaveFailure")]
    SentrySDK.capture(event: own)
    // A hang's words stay, but its stack is walked like a crash's.
    let hang = Self.hangEvent("Fatal App Hang Fully Blocked")
    let thread = SentryThread(threadId: 0)
    thread.stacktrace = Self.stacktrace()
    hang.exceptions?.first?.stacktrace = Self.stacktrace()
    hang.threads = [thread]
    SentrySDK.capture(event: hang)
    SentrySDK.capture(
      error: NSError(domain: "Feed", code: 7, userInfo: [NSDebugDescriptionErrorKey: "No feed"])
    )

    let events = try await capture.items(ofType: "event", count: 3)
    #expect(
      Set(try events.map { try Self.exception($0)["value"] as? String })
        == ["NSCocoaErrorDomain 512", "App hanging for at least 2000 ms.", "No feed (Code: 7)"]
    )
    let hung = try #require(events.first { $0.text.contains("Fatal App Hang") })
    let hungThreads = (try hung.json["threads"] as? [String: Any])?["values"] as? [[String: Any]]
    #expect(Self.addresses(try Self.exception(hung)) == Self.sentAddresses)
    #expect(try Self.addresses(#require(hungThreads?.first)) == Self.sentAddresses)
    let captured = try #require(events.first { $0.text.contains("No feed") })
    let contexts = try captured.json["contexts"] as? [String: Any]
    #expect(contexts?["user info"] != nil)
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
    // The trace's own span goes by another way than its children.
    transaction.spanDescription = span.spanDescription
    for span in [transaction, span] {
      span.setData(value: "https://api.example.com/feeds?token=s3cret", key: "url")
      span.setData(value: "token=s3cret", key: "http.query")
    }
    span.finish()
    transaction.finish()
    SentrySDK.capture(error: Failure())

    let sent = try #require(try await capture.items(ofType: "transaction").only)
    let spans = try #require(try sent.json["spans"] as? [[String: Any]])
    let root = try #require(
      (try sent.json["contexts"] as? [String: Any])?["trace"] as? [String: Any]
    )
    for span in spans + [root] {
      #expect(span["description"] as? String == "GET https://api.example.com/feeds")
      let url = (span["data"] as? [String: Any])?["url"] as? String
      #expect(url == "https://api.example.com/feeds")
    }
    #expect(spans.count == 1)
    #expect(!sent.text.contains("s3cret"))
    let event = try #require(try await capture.items(ofType: "event").only).json
    #expect((event["user"] as? [String: Any])?["ip_address"] == nil)
  }
}

extension Collection {
  // The only element, or nil when there are none or several.
  var only: Element? { count == 1 ? first : nil }
}
