import AppSync
import AppSyncServer
import Foundation
import HTTPTypes
import HummingbirdTesting
import NIOCore
import SampleApps
import Testing

struct ChecksTests {
  @Test func healthNeedsNoHeaders() async throws {
    try await withServer { client in
      let response = try await client.execute(uri: SyncAPI.Path.health, method: .get)
      #expect(response.status == .ok)
      #expect(response.text == "ok")
      #expect(UUID(uuidString: try #require(response.requestID(market))) != nil)
    }
  }

  @Test func appKeyIsCheckedFirst() async throws {
    try await withServer { client in
      var phone = Phone(client: client)
      phone.key = "wrong-key"
      phone.build = -1
      for headers in [HTTPFields(), phone.headers] {
        let response = try await client.execute(
          uri: SyncAPI.Path.changes,
          method: .get,
          headers: headers
        )
        #expect(response.status == .unauthorized)
        #expect(response.errorCode == .appKeyInvalid)
      }
    }
  }

  @Test func clientHeaderIsRequired() async throws {
    try await withServer { client in
      for value in [nil, "ios/1.0.0", "android/1.0.0/10", "ios/1.0.0/ten"] {
        var headers = HTTPFields()
        headers[header(market.headers.appKey)] = appKey
        if let value { headers[header(market.headers.client)] = value }
        let response = try await client.execute(
          uri: SyncAPI.Path.changes,
          method: .get,
          headers: headers
        )
        #expect(response.status == .badRequest, "\(String(describing: value))")
        #expect(response.errorCode == .badRequest)
      }
    }
  }

  @Test func olderBuildsMustUpdate() async throws {
    try await withServer(minimumBuild: 12) { client in
      var phone = Phone(client: client)
      phone.build = 11
      let response = try await phone.pull()
      #expect(response.status == .upgradeRequired)
      let body = try response.decode(ErrorResponse.self)
      #expect(body.code == .updateRequired)
      #expect(body.minimumBuild == 12)

      phone.build = 12
      #expect(try await phone.pull().status == .ok)
    }
  }

  // Each member can sync from any phone, and nobody else can.
  @Test func onlyTheAppsMembersCanSync() async throws {
    try await withServer { client in
      for member in market.members {
        for _ in 1...2 {
          #expect(try await Phone(client: client, member: member).pull().status == .ok)
        }
      }

      var headers = Phone(client: client).headers
      let stranger = UUID().uuidString
      headers[header(market.headers.member)] = stranger
      let refused = try await client.execute(
        uri: SyncAPI.Path.changes,
        method: .get,
        headers: headers
      )
      #expect(refused.status == .forbidden)
      #expect(refused.errorCode == .memberUnknown)

      headers[header(market.headers.member)] = "not-a-member"
      let malformed = try await client.execute(
        uri: SyncAPI.Path.changes,
        method: .get,
        headers: headers
      )
      #expect(malformed.status == .badRequest)
    }
  }

  @Test func requestIDIsEchoed() async throws {
    try await withServer { client in
      let phone = Phone(client: client)
      var named = HTTPFields()
      named[header(market.headers.requestID)] = "sync-42_A"
      let echoed = try await phone.send(.get, SyncAPI.Path.changes, headers: named)
      #expect(echoed.status == .ok)
      #expect(echoed.requestID(market) == "sync-42_A")

      var malformed = HTTPFields()
      malformed[header(market.headers.requestID)] = "not allowed"
      let replaced = try await phone.send(.get, SyncAPI.Path.changes, headers: malformed)
      #expect(UUID(uuidString: try #require(replaced.requestID(market))) != nil)
    }
  }

  @Test func unknownRoutesAreNotFound() async throws {
    try await withServer { client in
      let phone = Phone(client: client)
      for (method, uri) in [
        (HTTPRequest.Method.get, "/v1/recipes"), (.delete, SyncAPI.Path.records),
      ] {
        let response = try await phone.send(method, uri)
        #expect(response.status == .notFound)
        #expect(response.errorCode == .notFound)
        #expect(response.requestID(market) != nil)
      }
    }
  }
}
