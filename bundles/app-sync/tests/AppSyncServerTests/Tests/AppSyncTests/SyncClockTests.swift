import AppSync
import Foundation
import SampleApps
import Testing

struct SyncClockTests {
  @Test func readsAndWritesTheWireForm() throws {
    let text = "1765931234567:0:5F0E1C2A-9B3D-4E8F-A1B2-C3D4E5F60718"
    let clock = try #require(SyncClock(text))
    #expect(clock.time == 1_765_931_234_567)
    #expect(clock.counter == 0)
    #expect(clock.phone == uuid("5F0E1C2A-9B3D-4E8F-A1B2-C3D4E5F60718"))
    #expect(clock.description == text)
  }

  @Test func writesThePhoneInUppercase() throws {
    let clock = try #require(SyncClock("5:1:5f0e1c2a-9b3d-4e8f-a1b2-c3d4e5f60718"))
    #expect(clock.description == "5:1:5F0E1C2A-9B3D-4E8F-A1B2-C3D4E5F60718")
  }

  @Test(
    arguments: [
      "", "1:2", "1:2:3:4", ":0:1A000000-0000-4000-8000-000000000000",
      "1::1A000000-0000-4000-8000-000000000000", "-1:0:1A000000-0000-4000-8000-000000000000",
      "+1:0:1A000000-0000-4000-8000-000000000000", "1:-1:1A000000-0000-4000-8000-000000000000",
      " 1:0:1A000000-0000-4000-8000-000000000000", "1.5:0:1A000000-0000-4000-8000-000000000000",
      "99999999999999999999:0:1A000000-0000-4000-8000-000000000000", "1:0:not-a-phone",
      "1:0:1A000000-0000-4000-8000-000000000000:2",
    ]
  )
  func rejectsAMalformedClock(_ text: String) {
    #expect(SyncClock(text) == nil)
  }

  @Test func comparesByTimeThenCounterThenPhone() {
    #expect(clock(1, 9, phoneC) < clock(2, 0, phoneA))
    #expect(clock(2, 0, phoneC) < clock(2, 1, phoneA))
    #expect(clock(2, 1, phoneA) < clock(2, 1, phoneB))
    #expect(!(clock(2, 1, phoneB) < clock(2, 1, phoneB)))
  }

  // As uppercase strings, digits sort before letters, so "9…" ranks below "A…".
  @Test func comparesPhonesAsUppercaseStrings() {
    let digit = uuid("9FFFFFFF-FFFF-4FFF-BFFF-FFFFFFFFFFFF")
    let letter = uuid("A0000000-0000-4000-8000-000000000000")
    #expect(clock(5, 0, digit) < clock(5, 0, letter))
  }

  @Test func ranksTheZeroClockBelowEveryRealClock() {
    let zero = SyncClock.zero(phone: phoneC)
    #expect(zero.description == "0:0:3C000000-0000-4000-8000-000000000000")
    #expect(zero < clock(1, 0, phoneA))
    #expect(SyncClock.zero(phone: phoneA) < zero)
  }

  // An app's own guesses rank by their counters, and any real clock above them all.
  @Test func ranksAGuessByItsCounterBelowEveryRealClock() {
    let guess = clock(0, 2, phoneA)
    #expect(clock(0, 1, phoneC) < guess)
    #expect(.zero(phone: phoneC) < guess)
    #expect(guess < clock(1, 0, phoneA))
  }

  @Test func stampsANewClockFromTheTime() {
    var latest = LatestClock()
    #expect(latest.next(now: 1_000, phone: phoneA) == clock(1_000, 0, phoneA))
    #expect(latest.next(now: 2_000, phone: phoneA) == clock(2_000, 0, phoneA))
  }

  @Test func countsWritesWithinOneMillisecond() {
    var latest = LatestClock()
    _ = latest.next(now: 1_000, phone: phoneA)
    #expect(latest.next(now: 1_000, phone: phoneA) == clock(1_000, 1, phoneA))
    #expect(latest.next(now: 1_000, phone: phoneA) == clock(1_000, 2, phoneA))
  }

  @Test func keepsCountingWhenTheTimeGoesBack() {
    var latest = LatestClock(time: 5_000, counter: 3)
    #expect(latest.next(now: 4_000, phone: phoneA) == clock(5_000, 4, phoneA))
    #expect(latest.time == 5_000)
    #expect(latest.counter == 4)
  }

  @Test func raisesLatestToTheGreatestClockInAMergedRecord() {
    var latest = LatestClock(time: 2_000, counter: 0)
    var item = SyncRecord(type: .item, id: UUID())
    item.fields[.name] = SyncField(.string("Milk"), clock: .zero(phone: phoneB))
    item.fields[.note] = SyncField(.string("2%"), clock: clock(3_000, 2, phoneB))
    item.fields[.deleted] = SyncField(.bool(false), clock: clock(2_500, 0, phoneC))
    latest.observe(item)
    #expect(latest == LatestClock(time: 3_000, counter: 2))
  }

  @Test func neverLowersLatest() {
    var latest = LatestClock(time: 2_000, counter: 5)
    latest.observe(clock(2_000, 4, phoneC))
    latest.observe(clock(1_000, 9, phoneC))
    latest.observe(.zero(phone: phoneC))
    #expect(latest == LatestClock(time: 2_000, counter: 5))
  }

  // A phone whose own time runs behind still beats an edit it has seen from a phone whose time runs
  // ahead.
  @Test func beatsEveryClockItHasSeen() {
    var latest = LatestClock()
    let fast = clock(9_000, 0, phoneC)
    latest.observe(fast)
    let next = latest.next(now: 1_000, phone: phoneA)
    #expect(fast < next)
    #expect(next == clock(9_000, 1, phoneA))
  }
}
