import AppSync
import AppSyncServer
import SampleApps

// The chores' server, whose people read different feeds, with a setting of its own to start.
struct ChoresServer: ServerApp {
  let definition = chores
  let migrations: [Migration] = [.syncTables]
  let owner: String
}

await ServerCommand.run(chores, help: ["CHORES_OWNER: Who set it up."]) { settings in
  ChoresServer(owner: try settings.required("OWNER"))
}
