import AppSync
import AppSyncPhone
import Foundation
import GRDB
import SampleApps

// The database of one of the sample apps on one phone, in a directory of its own.
public struct SamplePhone: Sendable {
  public let store: PhoneStore
  public let directory: URL

  // Opens the app's database, as at a launch, making it if the directory has none.
  public init(
    _ definition: SyncDefinition,
    in directory: URL,
    time: TimeSource,
    configuration: Configuration = Configuration()
  ) throws {
    self.directory = directory
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let writer = try DatabasePool(
      path: directory.appending(path: "\(definition.identifier).sqlite")
        .path(percentEncoded: false),
      configuration: configuration
    )
    try Self.migrator(of: definition).migrate(writer)
    store = try PhoneStore(definition, writer: writer, time: time)
  }

  // The tables that each app's own migrations make.
  public static func migrator(of definition: SyncDefinition) -> DatabaseMigrator {
    var migrator = DatabaseMigrator()
    migrator.registerMigration("sync") { db in
      try SyncTables.create(in: db)
      if definition.name == market.name {
        try SyncTables.createRecords(
          of: "item",
          [
            "name": .text, "stores": .text, "note": .text, "photo": .text, "renamedTo": .text,
            "neededBy": .dateOrTime, "barcode": .text, "deleted": .integer,
          ],
          in: db
        )
        try SyncTables.createRecords(
          of: "store",
          [
            "name": .text, "address": .text, "latitude": .number, "longitude": .number,
            "open": .integer, "deleted": .integer,
          ],
          in: db
        )
        try SyncTables.createRecords(
          of: "purchase",
          ["itemID": .text, "boughtBy": .text, "boughtAt": .integer, "boughtIn": .text],
          in: db
        )
        try SyncTables.createRecords(
          of: "drag",
          ["order": .text, "seen": .text, "stores": .text],
          in: db
        )
      } else {
        try SyncTables.createRecords(
          of: "task",
          [
            "title": .text, "list": .text, "private": .integer, "due": .dateOrTime,
            "photo": .text, "deleted": .integer,
          ],
          in: db
        )
      }
    }
    return migrator
  }
}
