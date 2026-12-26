import AppSync
import AppSyncServer
import SampleApps

// The market's server, whose people read one feed.
struct MarketServer: ServerApp {
  let definition = market
  let migrations: [Migration] = [.syncTables]
}

await ServerCommand.run(market) { _ in MarketServer() }
