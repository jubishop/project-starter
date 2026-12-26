// A JPEG's markers up to its frame header, which is all the server reads, followed by `padding`
// bytes of image data.
public func jpeg(width: Int = 640, height: Int = 480, padding: Int = 16) -> [UInt8] {
  var bytes: [UInt8] = [0xFF, 0xD8]
  // A JFIF application segment before the frame header.
  bytes += [0xFF, 0xE0, 0x00, 0x10] + Array("JFIF".utf8) + [0, 1, 1, 0, 0, 1, 0, 1, 0, 0]
  bytes += [0xFF, 0xC0, 0x00, 0x11, 0x08]
  bytes += [UInt8(height >> 8), UInt8(height & 0xFF), UInt8(width >> 8), UInt8(width & 0xFF)]
  bytes += [0x03, 0x01, 0x22, 0x00, 0x02, 0x11, 0x01, 0x03, 0x11, 0x01]
  bytes += [0xFF, 0xDA, 0x00, 0x02] + Array(repeating: 0x2A, count: padding) + [0xFF, 0xD9]
  return bytes
}
