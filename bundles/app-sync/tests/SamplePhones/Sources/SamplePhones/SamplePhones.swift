import AppSync
import AppSyncPhone
import Foundation
import GRDB
import SampleApps

// The database of one of the sample apps on one phone, in a directory of its own.
public struct SamplePhone: Sendable {
  public let store: PhoneStore
  public let directory: URL

  // Opens the app's database, as at a launch, making it if the directory has none. Each is on a
  // device of its own unless `device` says otherwise.
  public init(
    _ definition: SyncDefinition,
    in directory: URL,
    device: UUID? = UUID(),
    time: TimeSource,
    configuration: Configuration = Configuration()
  ) throws {
    self.directory = directory
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let writer = try DatabasePool(
      path: Self.path(of: definition, in: directory),
      configuration: configuration
    )
    try Self.migrator(of: definition).migrate(writer)
    store = try PhoneStore(definition, writer: writer, device: device, time: time)
  }

  // Copies the app's database into another directory, as setting up a phone from this one's backup
  // does.
  public func copyDatabase(to directory: URL) throws {
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let copy = try DatabaseQueue(path: Self.path(of: store.definition, in: directory))
    try store.writer.backup(to: copy)
    try copy.close()
  }

  private static func path(of definition: SyncDefinition, in directory: URL) -> String {
    directory.appending(path: "\(definition.identifier).sqlite").path(percentEncoded: false)
  }

  // The tables that each app's own migrations make.
  public static func migrator(of definition: SyncDefinition) -> DatabaseMigrator {
    var migrator = DatabaseMigrator()
    migrator.registerMigration("sync") { db in
      try SyncTables.create(in: db)
      try SyncTables.addDevice(in: db)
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
    // The chores' tasks got checklists in a later build.
    if definition.type("task")?.rule(.checklist) != nil {
      migrator.registerMigration("checklists") { db in
        try SyncTables.addFields(["checklist": .text], to: "task", in: db)
        try SyncTables.reconcile(in: db)
      }
    }
    return migrator
  }
}
