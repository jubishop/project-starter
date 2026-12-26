import AppSync
import Foundation
import SampleApps
import Testing

struct RecordIDTests {
  // Expected IDs are from an independent SHA-256 of each key.
  @Test func derivesAnIDFromItsKeyAlone() {
    #expect(RecordID.derived(key: "item:milk") == uuid("BEDB500B-0392-8E58-B9AC-EA362432EA46"))
    #expect(
      RecordID.derived(key: "item:caf\u{E9}") == uuid("0DAB5AFB-7F3D-80D5-A991-9AB8AC41B75B")
    )
    #expect(RecordID.derived(key: "item:milks") != RecordID.derived(key: "item:milk"))
  }

  // A key longer than one block of the hash.
  @Test func hashesALongKey() {
    let address = PhotoAddress.of(String(repeating: "a", count: 200).utf8)
    #expect(address == "c2a908d98f5df987ade41b5fce213067efbcc21ef2240212a41e54b5e7c28ae5")
  }

  @Test func setsTheVersion8AndVariantBits() {
    for key in ["item:milk", "item:eggs", "drag:all", "", "sighting:1"] {
      let id = RecordID.derived(key: key).uuid
      #expect(id.6 >> 4 == 8)
      #expect(id.8 >> 6 == 0b10)
    }
  }

  @Test(
    arguments: [
      ("\n Oat  Milk \u{2003}", "Oat  Milk"), ("\u{2028}\u{85}", ""), ("", ""), ("a", "a"),
    ]
  )
  func trimsOnlyTheEnds(_ text: String, _ trimmed: String) {
    #expect(SyncText.trimmed(text) == trimmed)
  }

  @Test(
    arguments: [
      (PhotoAddress.of("jpeg".utf8), true), ("", false), (String(repeating: "a", count: 63), false),
      (String(repeating: "A", count: 64), false), (String(repeating: "g", count: 64), false),
    ]
  )
  func knowsAPhotosAddress(_ text: String, _ valid: Bool) {
    #expect(PhotoAddress.isValid(text) == valid)
  }
}
