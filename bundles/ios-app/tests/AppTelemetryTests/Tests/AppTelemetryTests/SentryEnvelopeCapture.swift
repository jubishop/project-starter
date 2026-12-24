import Foundation
import Sentry
import Synchronization
import Testing

// Points the Sentry SDK that Telemetry starts at a URLSession that answers every request locally,
// so a test reads the envelopes Sentry would have sent. Telemetry starts the global SDK, so the
// tests run one at a time and close it when they end.
final class SentryEnvelopeCapture: Sendable {
  struct Item: Sendable {
    let type: String
    let filename: String?
    let payload: Data

    var json: [String: Any] {
      get throws {
        try #require(try JSONSerialization.jsonObject(with: payload) as? [String: Any])
      }
    }

    var text: String { String(decoding: payload, as: UTF8.self) }
  }

  struct Timeout: Error {}

  // How requests fare: each gets an answer, fails as with no connection, or gets none.
  enum Network: Sendable { case online, offline, stalled }

  private let host = "\(UUID().uuidString.lowercased()).invalid"
  let cache = FileManager.default.temporaryDirectory
    .appending(path: "app-telemetry-tests-\(UUID().uuidString)", directoryHint: .isDirectory)

  init() {
    CapturingURLProtocol.listen(for: host)
  }

  var dsn: String { "https://public@\(host)/1" }

  func setNetwork(_ network: Network) {
    CapturingURLProtocol.inboxes.withLock { $0[host]?.network = network }
  }

  // How many requests got no answer.
  var stalled: Int {
    CapturingURLProtocol.inboxes.withLock { $0[host]?.stalled ?? 0 }
  }

  // Telemetry's configureOptions hook: sends to this capture and keeps the SDK's files apart.
  func configure(_ options: Options) {
    let session = URLSessionConfiguration.ephemeral
    session.protocolClasses = [CapturingURLProtocol.self]
    options.urlSession = URLSession(configuration: session)
    options.cacheDirectoryPath = cache.path()
    options.sendClientReports = false
    options.enableCrashHandler = false
    // A busy Mac can stall the main thread past the tracker's threshold, so the tests send the
    // tracker's events themselves.
    options.enableAppHangTracking = false
  }

  // Sends what Sentry has queued and returns the items of every envelope so far.
  func items() throws -> [Item] {
    SentrySDK.flush(timeout: 10)
    return try received()
  }

  // Waits until done accepts the items so far, since Sentry sends from background queues. Only a
  // hang takes this long; it matches HANG_GUARD in ios_fixture.py.
  func items(until done: ([Item]) throws -> Bool) async throws -> [Item] {
    let deadline = ContinuousClock.now + .seconds(300)
    while ContinuousClock.now < deadline {
      let found = try items()
      if try done(found) { return found }
      try await Task.sleep(for: .milliseconds(100))
    }
    throw Timeout()
  }

  func items(ofType type: String, count: Int = 1) async throws -> [Item] {
    try await items { $0.count { $0.type == type } >= count }.filter { $0.type == type }
  }

  // The random ID Sentry makes for the install and keeps among its files, in the background as it
  // starts. It stands in for a user wherever the SDK finds none.
  func installationID() async throws -> String {
    let file = cache.appending(path: "INSTALLATION")
    let deadline = ContinuousClock.now + .seconds(300)
    while ContinuousClock.now < deadline {
      if let id = try? String(contentsOf: file, encoding: .utf8), !id.isEmpty { return id }
      try await Task.sleep(for: .milliseconds(10))
    }
    throw Timeout()
  }

  // Leaves a watchdog termination as Sentry holds one back, with its run's session, for the next
  // start to send. Each start looks for one in the background and deletes one it can't read, so close
  // Sentry first, and the file appears whole.
  func leaveHeldReport(sessionOf installationID: String) throws {
    let report: [String: Any] = [
      "run_id": UUID().uuidString, "source": "watchdogTermination",
      "event": [
        "event_id": "0123456789abcdef0123456789abcdef", "timestamp": 1_798_000_000,
        "platform": "cocoa", "level": "fatal",
      ],
      "session": [
        "sid": UUID().uuidString, "did": installationID, "init": true, "status": "crashed",
        "started": "2026-12-23T18:00:00.000Z", "timestamp": "2026-12-23T18:01:00.000Z", "seq": 1,
        "errors": 1, "attrs": ["release": "com.example.App@1.1+1"],
      ],
    ]
    try JSONSerialization.data(withJSONObject: report)
      .write(to: project.appending(path: "held-fatal-report.json"), options: .atomic)
  }

  // Where Sentry keeps this DSN's files.
  var project: URL {
    get throws {
      let projects = try FileManager.default.contentsOfDirectory(
        at: cache.appending(path: "io.sentry"),
        includingPropertiesForKeys: nil
      )
      return try #require(projects.first { $0.hasDirectoryPath })
    }
  }

  // The envelopes that wait on the device.
  var waiting: [URL] {
    get throws {
      try FileManager.default.contentsOfDirectory(
        at: project.appending(path: "envelopes"),
        includingPropertiesForKeys: nil
      )
    }
  }

  func close() {
    SentrySDK.close()
    CapturingURLProtocol.forget(host)
    try? FileManager.default.removeItem(at: cache)
  }

  private func received() throws -> [Item] {
    try CapturingURLProtocol.bodies(for: host).flatMap(Self.items(in:))
  }

  private static func items(in body: Data) throws -> [Item] {
    let envelope = try gunzip(body)
    // The envelope header line, then each item: a header line, and a payload of the length the
    // header gives, or up to the next newline.
    var cursor = try #require(envelope.firstIndex(of: 0x0A)) + 1
    var items: [Item] = []
    while cursor < envelope.endIndex, let end = envelope[cursor...].firstIndex(of: 0x0A) {
      let header = try #require(
        try JSONSerialization.jsonObject(with: envelope[cursor..<end]) as? [String: Any]
      )
      let start = end + 1
      let length =
        header["length"] as? Int
        ?? (envelope[start...].firstIndex(of: 0x0A) ?? envelope.endIndex) - start
      let payload = envelope[start..<min(start + length, envelope.endIndex)]
      items.append(
        Item(
          type: header["type"] as? String ?? "",
          filename: header["filename"] as? String,
          payload: Data(payload)
        )
      )
      cursor = start + length + 1
    }
    return items
  }

  // Sentry gzips each envelope with no optional header fields: 10 header bytes, a raw DEFLATE
  // stream, and an 8-byte trailer.
  private static func gunzip(_ data: Data) throws -> Data {
    guard data.starts(with: [0x1F, 0x8B, 0x08, 0x00]) else { return data }
    let deflated = Data(data.dropFirst(10).dropLast(8))
    return try (deflated as NSData).decompressed(using: .zlib) as Data
  }
}

// Answers every request with an empty success and keeps its body, by host, unless the host's network
// is down.
private final class CapturingURLProtocol: URLProtocol {
  struct Inbox {
    var bodies: [Data] = []
    var network = SentryEnvelopeCapture.Network.online
    var stalled = 0
  }

  static let inboxes = Mutex<[String: Inbox]>([:])

  static func listen(for host: String) {
    inboxes.withLock { $0[host] = Inbox() }
  }

  static func bodies(for host: String) -> [Data] {
    inboxes.withLock { $0[host]?.bodies ?? [] }
  }

  static func forget(_ host: String) {
    _ = inboxes.withLock { $0.removeValue(forKey: host) }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }

  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

  override func startLoading() {
    guard let url = request.url, let host = url.host(),
      let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)
    else {
      client?.urlProtocol(self, didFailWithError: URLError(.badURL))
      return
    }
    var body = request.httpBody ?? Data()
    if let stream = request.httpBodyStream {
      body = Self.read(stream)
    }
    let network = Self.inboxes.withLock { inboxes in
      let network = inboxes[host]?.network ?? .offline
      switch network {
      case .online: inboxes[host]?.bodies.append(body)
      case .offline: break
      case .stalled: inboxes[host]?.stalled += 1
      }
      return network
    }
    if network == .offline {
      client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    }
    guard network == .online else { return }
    client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
    client?.urlProtocol(self, didLoad: Data("{}".utf8))
    client?.urlProtocolDidFinishLoading(self)
  }

  override func stopLoading() {}

  private static func read(_ stream: InputStream) -> Data {
    stream.open()
    defer { stream.close() }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 16_384)
    while stream.hasBytesAvailable {
      let count = unsafe stream.read(&buffer, maxLength: buffer.count)
      guard count > 0 else { break }
      data.append(contentsOf: buffer[..<count])
    }
    return data
  }
}
