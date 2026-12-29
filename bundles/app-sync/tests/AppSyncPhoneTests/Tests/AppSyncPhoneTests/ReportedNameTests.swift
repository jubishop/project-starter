import AppSync
import Foundation
import GRDB
import SampleApps
import Testing

@testable import AppSyncPhone

// What reports call an error: its domain and code, which tell apart two errors of one type.
@Suite(.timeLimit(.minutes(5)))
struct ReportedNameTests {
  // Everything the engine does that can fail on the phone.
  enum Work: CaseIterable {
    case cycle, wait, photo, apart
  }

  private struct OneEvent: ApartQueue {
    func next(from member: UUID, on phone: UUID, in db: Database) throws -> ApartBatch? {
      var batch = try PushBatch(bytes: 4_096)
      let event = record(
        .event,
        UUID(),
        .zero(phone: phone),
        [.kind: .string("opened"), .happenedAt: .integer(1), .payload: .object([:])]
      )
      _ = try batch.add(event)
      return ApartBatch(push: batch, rows: [], more: false)
    }

    func remove(_ batch: ApartBatch, in db: Database) throws {}
  }

  enum Loss: Error {
    case edit(of: String)
  }

  // A full disk, a damaged file, and one iOS won't let the app read are all database errors.
  private static let faults = [
    DatabaseError(resultCode: .SQLITE_FULL, message: "Milk"),
    DatabaseError(resultCode: .SQLITE_CORRUPT, message: "Milk"),
    DatabaseError(resultCode: .SQLITE_IOERR_READ, message: "Milk"),
  ]

  @Test(arguments: Work.allCases)
  func theEngineReportsEachErrorOfATypeOnce(in work: Work) async throws {
    let transport = ScriptedTransport()
    try await withEngine(transport: transport, apart: OneEvent()) { store, engine, reporter in
      try store.setPhoto(Photo(), of: try store.added("Milk"))
      #expect(await engine.sync() == .synced)
      for fault in Self.faults + Self.faults {
        transport.answer { _ in throw fault }
        switch work {
        case .cycle: #expect(await engine.sync() == .failed)
        case .wait: #expect(await engine.waitForChange() == .failed)
        case .photo: #expect(await engine.movePhoto(.upload) == .failed)
        case .apart: #expect(await engine.pushApart() == false)
        }
      }
      #expect(
        reporter.reported == [
          .failure("GRDB.DatabaseError 13"), .failure("GRDB.DatabaseError 11"),
          .failure("GRDB.DatabaseError 266"),
        ]
      )
    }
  }

  // Nothing an error carries can name a record.
  @Test(arguments: [
    (
      CocoaError(.fileWriteOutOfSpace, userInfo: [NSFilePathErrorKey: "Milk"]) as any Error,
      "NSCocoaErrorDomain 640"
    ),
    (URLError(.timedOut), "NSURLErrorDomain -1001"),
    (Loss.edit(of: "Milk"), "AppSyncPhoneTests.ReportedNameTests.Loss 0"),
  ])
  func aNameSaysNothingOfWhatTheErrorHolds(error: any Error, name: String) {
    #expect(error.reportedName == name)
  }
}
