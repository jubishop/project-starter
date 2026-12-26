import AppSync
import Foundation
import SampleApps
import Testing

@testable import AppSyncServer

struct ServerCommandTests {
  private func settings(_ environment: [String: String]) -> ServerSettings {
    ServerSettings(prefix: "MARKET", environment: environment)
  }

  @Test func readsWhatTheServerRunsOn() throws {
    let configuration = try settings([
      "MARKET_DATA_DIRECTORY": "/var/lib/market", "MARKET_APP_KEY": "key",
      "MARKET_IOS_MINIMUM_BUILD": "12", "HOST": "0.0.0.0", "PORT": "9000",
    ])
    .configuration(for: market, serving: true, release: nil)
    #expect(configuration.databasePath == "/var/lib/market/market.sqlite")
    #expect(configuration.photosDirectory == "/var/lib/market/photos")
    #expect(configuration.appKey == "key")
    #expect(configuration.minimumBuild == 12)
    #expect(configuration.host == "0.0.0.0")
    #expect(configuration.port == 9_000)
  }

  @Test func leavesOutWhatIsOptional() throws {
    let configuration = try settings([
      "MARKET_DATA_DIRECTORY": "/data", "MARKET_APP_KEY": "key", "MARKET_IOS_MINIMUM_BUILD": "",
      "SENTRY_DSN": "",
    ])
    .configuration(for: market, serving: true, release: nil)
    #expect(configuration.minimumBuild == nil)
    #expect(configuration.host == "127.0.0.1")
    #expect(configuration.port == 8_080)
  }

  @Test(
    arguments: [
      ([:], "MARKET_DATA_DIRECTORY is required."),
      (["MARKET_DATA_DIRECTORY": "/data"], "MARKET_APP_KEY is required."),
      (
        ["MARKET_DATA_DIRECTORY": "/data", "MARKET_APP_KEY": "key", "PORT": "+80"],
        "PORT must be a whole number."
      ),
      (
        ["MARKET_DATA_DIRECTORY": "/data", "MARKET_APP_KEY": "key", "SENTRY_DSN": "nonsense"],
        "SENTRY_DSN is not a valid DSN."
      ),
    ] as [([String: String], String)]
  )
  func saysWhatIsWrong(_ environment: [String: String], _ message: String) {
    #expect {
      try settings(environment).configuration(for: market, serving: true, release: nil)
    } throws: { error in
      String(describing: error) == message
    }
  }

  @Test func givesAnAppItsOwnSettings() throws {
    let settings = settings(["MARKET_OWNER": "Ann", "MARKET_EMPTY": "", "OWNER": "Ben"])
    #expect(settings.own("OWNER") == "Ann")
    #expect(settings.own("EMPTY") == nil)
    #expect(settings.value("OWNER") == "Ben")
    #expect(throws: StartupError.self) { try settings.required("EMPTY") }
  }

  @Test func printsItsUsage() async throws {
    let help = await #expect(
      processExitsWith: .success,
      observing: [\.standardOutputContent]
    ) {
      await ServerCommand.run(
        market,
        help: ["MARKET_OWNER: Whose list it is."],
        arguments: ["--help"],
        environment: [:]
      ) { _ in MarketServer() }
    }
    let text = String(decoding: try #require(help).standardOutputContent, as: UTF8.self)
    #expect(text.contains("Usage: market-server [rotate-feed]"))
    #expect(text.contains("MARKET_DATA_DIRECTORY"))
    #expect(text.contains("  MARKET_OWNER: Whose list it is."))

    await #expect(processExitsWith: .exitCode(2)) {
      await ServerCommand.run(market, help: [], arguments: ["nonsense"], environment: [:]) { _ in
        MarketServer()
      }
    }
  }

  @Test func rotatesADatabaseThatExistsAndNoOther() async throws {
    let missing = await #expect(
      processExitsWith: .exitCode(1),
      observing: [\.standardErrorContent]
    ) {
      await ServerCommand.run(
        market,
        help: [],
        arguments: ["rotate-feed"],
        environment: ["MARKET_DATA_DIRECTORY": "/nonexistent"]
      ) { _ in MarketServer() }
    }
    let error = String(decoding: try #require(missing).standardErrorContent, as: UTF8.self)
    #expect(error.contains("market-server: there is no database at /nonexistent/market.sqlite."))

    let rotated = await #expect(
      processExitsWith: .success,
      observing: [\.standardOutputContent]
    ) {
      let server = try TestServer(ChoresServer())
      try await server.runKeepingFiles { _ in }
      await ServerCommand.run(
        chores,
        help: [],
        arguments: ["rotate-feed"],
        environment: ["CHORES_DATA_DIRECTORY": server.directory.path]
      ) { _ in ChoresServer() }
    }
    let text = String(decoding: try #require(rotated).standardOutputContent, as: UTF8.self)
    #expect(text.contains(" for ann."))
    #expect(text.contains(" for ben."))
  }
}
