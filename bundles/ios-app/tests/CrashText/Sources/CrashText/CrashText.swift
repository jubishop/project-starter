import AppKit
import AppTelemetry
import Crashes
import Foundation
import Sentry

/// Crashes with the text it is given, or sends the crash of its last run, with Sentry set up as an
/// app sets it up.
///
/// Usage: CrashText <setting> <DSN> <folder for Sentry's files> <crash> [text ...]
/// A crash is exception <reason> <user info>, fatal-error <message>, registers <8 bytes> <text in
/// memory>, or address <6 bytes>. In a crash's place, send sends what the last run left until
/// standard input closes. A setting is a crash text policy, drop or keep, which also asks Sentry for
/// sessions, or a report choice, on or off, turned-off once Sentry runs, or turned-on again after that.
/// With a choice, send first sends feedback, which goes either way.
@main
struct CrashText {
  static func main() async throws {
    let arguments = CommandLine.arguments
    guard arguments.count > 4 else { fatalError("See this program's usage in CrashText.swift.") }
    let setting = arguments[1]
    let folder = arguments[3]
    // An app has this before it starts Sentry. Without it, Sentry's own first use of it has AppKit
    // replace the exception handler Sentry has just set, and an exception arrives as a bare abort.
    _ = NSApplication.shared
    crashes_end_quietly()
    let choice: ReportChoice? =
      switch setting {
      case "drop", "keep": nil
      // An app that forgets to pass one still turns its reports off. Only a release build shows that,
      // since a debug one stops to say so.
      case "turned-off": nil
      case "off": .off
      default: .on(since: nil)
      }
    let telemetry = Telemetry.start(
      TelemetryConfiguration(
        dsn: arguments[2],
        bundleID: "com.example.crash-text",
        version: "1.0",
        build: "1",
        gitCommit: "0000000",
        environment: .release("test"),
        crashText: setting == "keep" ? .keep : .drop,
        reportChoice: choice
      ),
      hooks: TelemetryHooks(
        configureOptions: { options in
          options.cacheDirectoryPath = folder
          // Off by default, but an app can turn it on, and .drop holds then too.
          options.enableMemoryIntrospection = arguments[4] == "registers"
          if setting == "keep" { options.enableAutoSessionTracking = true }
        }
      )
    )
    if setting.hasPrefix("turned-") {
      telemetry.setUser(id: "user-7f3a")
      telemetry.setEnvironment("testflight")
      // This is gathered before the change, so no crash after it may carry it.
      SentrySDK.configureScope { $0.setTag(value: "Grocery list", key: "screen") }
      telemetry.setReportChoice(.off)
      if setting == "turned-on" { telemetry.setReportChoice(.on(since: Date())) }
    }
    if arguments[4] == "send" {
      if choice != nil { telemetry.sendFeedback("The list froze") }
    } else {
      // A crash carries its run's scope, where the package before Project Starter 4.34.0 left
      // Sentry's hash of the device's ID.
      SentrySDK.configureScope { scope in
        scope.setContext(value: ["device_app_hash": "0123abc"], key: "app")
      }
    }
    let text = Array(arguments.dropFirst(5))
    switch arguments[4] {
    case "exception":
      NSException(name: .genericException, reason: text[0], userInfo: ["item": text[1]]).raise()
    case "fatal-error":
      fatalError(text[0])
    case "registers":
      crashes_with_registers(text[0], text[1])
    case "address":
      crashes_at_address(text[0])
    case "send":
      // The main thread stays free while this waits, as an app's does.
      for try await _ in FileHandle.standardInput.bytes {}
      SentrySDK.flush(timeout: 30)
    default:
      fatalError("No crash is named \(arguments[4]).")
    }
  }
}
