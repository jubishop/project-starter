// Renders the clip art sets, the ones --set names, or only the drawings whose
// keys it is given, into one contact sheet PNG for review: each drawing large
// on a white card, with its name and key, then at list-row size on a light and
// a dark background. --compact draws each smaller, with only its name, to fit a
// whole set in one image. AppKit draws the SVGs through CoreSVG, the framework
// that draws them in iOS asset catalogs, so the sheet shows what the app would.
// Then it names each drawing that paints outside the canvas's 16-unit margin or
// more than 4 units off its center, and exits 1 if any does.
//
// Run it from any directory; the sheet goes to .cache/ in this checkout unless
// --output names another path:
//
//   swift bundles/clip-art/contact-sheet.swift [--set NAME ...] [--compact] [--columns N]
//     [--title TEXT] [--output PATH] [KEY ...]

import AppKit

private enum SheetError: Error, CustomStringConvertible {
  case usage
  case unknownSet(String)
  case unknownKey(String)
  case unreadable(URL)
  case drawing(String)
  case writing(URL)

  var description: String {
    switch self {
    case .usage:
      "usage: swift bundles/clip-art/contact-sheet.swift [--set NAME ...] [--compact] [--columns N]"
        + " [--title TEXT] [--output PATH] [KEY ...]"
    case .unknownSet(let name): "there is no set \(name)"
    case .unknownKey(let key): "no set has a drawing \(key)"
    case .unreadable(let url): "AppKit couldn't read \(url.path)"
    case .drawing(let reason): reason
    case .writing(let url): "couldn't write \(url.path)"
    }
  }
}

private struct Catalog: Decodable {
  struct Item: Decodable {
    let key: String
    let name: String
  }

  let items: [Item]
}

private struct Options {
  var layout = Layout.regular
  var columns: Int?
  var title: String?
  var output: URL
  var sets: [String] = []
  var keys: [String] = []

  init(arguments: [String], defaultOutput: URL) throws {
    output = defaultOutput
    var remaining = arguments[...]
    while let argument = remaining.popFirst() {
      switch argument {
      case "--columns":
        guard let value = remaining.popFirst(), let columns = Int(value), columns > 0 else {
          throw SheetError.usage
        }
        self.columns = columns
      case "--set":
        guard let value = remaining.popFirst() else { throw SheetError.usage }
        sets.append(value)
      case "--compact":
        layout = .compact
      case "--title":
        guard let value = remaining.popFirst() else { throw SheetError.usage }
        title = value
      case "--output":
        guard let value = remaining.popFirst() else { throw SheetError.usage }
        output = URL(fileURLWithPath: value)
      default:
        guard !argument.hasPrefix("-") else { throw SheetError.usage }
        keys.append(argument)
      }
    }
  }
}

// The canvas's side and margin, in the drawings' units, and how far a
// drawing's painted center may stray from the canvas's.
private enum Canvas {
  static let side = 256
  static let margin = 16
  static let centerTolerance = 4
}

// Where a drawing paints on its canvas, in canvas units, or nil when it
// paints nothing.
private func paintedBounds(of image: NSImage) throws -> (
  minX: Int, minY: Int, maxX: Int, maxY: Int
)? {
  guard
    let bitmap = NSBitmapImageRep(
      bitmapDataPlanes: nil,
      pixelsWide: Canvas.side,
      pixelsHigh: Canvas.side,
      bitsPerSample: 8,
      samplesPerPixel: 4,
      hasAlpha: true,
      isPlanar: false,
      colorSpaceName: .deviceRGB,
      bytesPerRow: 0,
      bitsPerPixel: 0
    ),
    let context = NSGraphicsContext(bitmapImageRep: bitmap)
  else {
    throw SheetError.drawing("couldn't create a canvas bitmap")
  }
  NSGraphicsContext.saveGraphicsState()
  NSGraphicsContext.current = context
  image.draw(in: NSRect(x: 0, y: 0, width: Canvas.side, height: Canvas.side))
  NSGraphicsContext.restoreGraphicsState()
  var bounds: (minX: Int, minY: Int, maxX: Int, maxY: Int)?
  var pixel = [Int](repeating: 0, count: 4)
  for y in 0..<Canvas.side {
    for x in 0..<Canvas.side {
      bitmap.getPixel(&pixel, atX: x, y: y)
      // Skip what antialiasing leaves nearly transparent.
      guard pixel[3] > 12 else { continue }
      if let found = bounds {
        bounds = (min(found.minX, x), min(found.minY, y), max(found.maxX, x), max(found.maxY, y))
      } else {
        bounds = (x, y, x, y)
      }
    }
  }
  return bounds
}

// The problem with where a drawing paints, if any.
private func placementProblem(_ item: Catalog.Item, image: NSImage) throws -> String? {
  guard let bounds = try paintedBounds(of: image) else { return "\(item.key) paints nothing" }
  let far = Canvas.side - 1 - Canvas.margin
  let painted = "x \(bounds.minX)-\(bounds.maxX), y \(bounds.minY)-\(bounds.maxY)"
  if bounds.minX < Canvas.margin || bounds.minY < Canvas.margin || bounds.maxX > far
    || bounds.maxY > far
  {
    return "\(item.key) paints at \(painted), outside the \(Canvas.margin)-unit margin"
  }
  let middle = Canvas.side / 2
  let offsets = [bounds.minX + bounds.maxX + 1, bounds.minY + bounds.maxY + 1]
    .map {
      abs($0 / 2 - middle)
    }
  if offsets.contains(where: { $0 > Canvas.centerTolerance }) {
    return "\(item.key) paints at \(painted), off the canvas's center"
  }
  return nil
}

// The sheet's layout in points; it renders at twice that in pixels.
private struct Layout {
  static let scale: CGFloat = 2
  static let margin: CGFloat = 24
  static let titleHeight: CGFloat = 44
  // A list row's image size.
  static let rowImage: CGFloat = 40
  static let chip: CGFloat = 52

  // The full layout shows each drawing's key and its list-row size too.
  static let regular = Layout(
    columns: 6,
    cellWidth: 184,
    card: 168,
    drawingInset: 12,
    nameSize: 14,
    detailed: true
  )
  static let compact = Layout(
    columns: 14,
    cellWidth: 104,
    card: 96,
    drawingInset: 8,
    nameSize: 11,
    detailed: false
  )

  let columns: Int
  let cellWidth: CGFloat
  let card: CGFloat
  let drawingInset: CGFloat
  let nameSize: CGFloat
  let detailed: Bool

  var nameHeight: CGFloat { nameSize + 6 }
  var keyHeight: CGFloat { detailed ? 16 : 0 }
  var cellHeight: CGFloat {
    card + 8 + nameHeight + keyHeight + (detailed ? 6 + Layout.chip : 0) + 20
  }
}

private func color(_ hex: Int) -> NSColor {
  NSColor(
    srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
    green: CGFloat((hex >> 8) & 0xFF) / 255,
    blue: CGFloat(hex & 0xFF) / 255,
    alpha: 1
  )
}

private func fill(_ rect: NSRect, radius: CGFloat, color fillColor: NSColor) {
  fillColor.setFill()
  NSBezierPath(roundedRect: rect, xRadius: radius, yRadius: radius).fill()
}

private func draw(_ text: String, in rect: NSRect, font: NSFont, color textColor: NSColor) {
  let paragraph = NSMutableParagraphStyle()
  paragraph.alignment = .center
  paragraph.lineBreakMode = .byTruncatingTail
  text.draw(
    in: rect,
    withAttributes: [.font: font, .foregroundColor: textColor, .paragraphStyle: paragraph]
  )
}

private func drawCell(
  _ item: Catalog.Item,
  image: NSImage,
  at origin: NSPoint,
  layout: Layout
) {
  let cardRect = NSRect(
    x: origin.x + (layout.cellWidth - layout.card) / 2,
    y: origin.y,
    width: layout.card,
    height: layout.card
  )
  fill(cardRect, radius: layout.card / 10, color: color(0xFFFFFF))
  image.draw(
    in: cardRect.insetBy(dx: layout.drawingInset, dy: layout.drawingInset),
    from: .zero,
    operation: .sourceOver,
    fraction: 1,
    respectFlipped: true,
    hints: nil
  )
  var y = cardRect.maxY + 8
  draw(
    item.name,
    in: NSRect(x: origin.x, y: y, width: layout.cellWidth, height: layout.nameHeight),
    font: .systemFont(ofSize: layout.nameSize, weight: .semibold),
    color: color(0x1C1C1E)
  )
  guard layout.detailed else { return }
  y += layout.nameHeight
  draw(
    item.key,
    in: NSRect(x: origin.x, y: y, width: layout.cellWidth, height: layout.keyHeight),
    font: .monospacedSystemFont(ofSize: 11, weight: .regular),
    color: color(0x6C6C70)
  )
  y += layout.keyHeight + 6
  // The drawing at list-row size, on the light and dark list backgrounds.
  let chipsWidth = Layout.chip * 2 + 12
  var x = origin.x + (layout.cellWidth - chipsWidth) / 2
  for background in [0xFFFFFF, 0x1C1C1E] {
    let chipRect = NSRect(x: x, y: y, width: Layout.chip, height: Layout.chip)
    fill(chipRect, radius: 10, color: color(background))
    let inset = (Layout.chip - Layout.rowImage) / 2
    image.draw(
      in: chipRect.insetBy(dx: inset, dy: inset),
      from: .zero,
      operation: .sourceOver,
      fraction: 1,
      respectFlipped: true,
      hints: nil
    )
    x += Layout.chip + 12
  }
}

private func render(_ items: [(Catalog.Item, NSImage)], options: Options) throws -> Data {
  let layout = options.layout
  let columns = min(options.columns ?? layout.columns, items.count)
  let rows = (items.count + columns - 1) / columns
  let count = "\(items.count) drawing\(items.count == 1 ? "" : "s")"
  let title = options.title.map { "\($0): \(count)" } ?? "Clip art: \(count)"
  let titleAttributes: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 22, weight: .bold), .foregroundColor: color(0x1C1C1E),
  ]
  let width =
    Layout.margin * 2
    + max(CGFloat(columns) * layout.cellWidth, title.size(withAttributes: titleAttributes).width)
  let height =
    Layout.margin * 2 + Layout.titleHeight + CGFloat(rows) * layout.cellHeight
  guard
    let bitmap = NSBitmapImageRep(
      bitmapDataPlanes: nil,
      pixelsWide: Int(width * Layout.scale),
      pixelsHigh: Int(height * Layout.scale),
      bitsPerSample: 8,
      samplesPerPixel: 4,
      hasAlpha: true,
      isPlanar: false,
      colorSpaceName: .deviceRGB,
      bytesPerRow: 0,
      bitsPerPixel: 0
    ),
    let bitmapContext = NSGraphicsContext(bitmapImageRep: bitmap)
  else {
    throw SheetError.drawing("couldn't create the sheet's bitmap")
  }
  // Flip to a top-left origin in points.
  let context = bitmapContext.cgContext
  context.translateBy(x: 0, y: height * Layout.scale)
  context.scaleBy(x: Layout.scale, y: -Layout.scale)
  NSGraphicsContext.saveGraphicsState()
  defer { NSGraphicsContext.restoreGraphicsState() }
  NSGraphicsContext.current = NSGraphicsContext(cgContext: context, flipped: true)
  // The iOS grouped list background.
  color(0xF2F2F7).setFill()
  NSRect(x: 0, y: 0, width: width, height: height).fill()
  title.draw(at: NSPoint(x: Layout.margin, y: Layout.margin), withAttributes: titleAttributes)
  for (index, (item, image)) in items.enumerated() {
    let origin = NSPoint(
      x: Layout.margin + CGFloat(index % columns) * layout.cellWidth,
      y: Layout.margin + Layout.titleHeight + CGFloat(index / columns) * layout.cellHeight
    )
    drawCell(item, image: image, at: origin, layout: layout)
  }
  guard let png = bitmap.representation(using: .png, properties: [:]) else {
    throw SheetError.drawing("couldn't encode the sheet as PNG")
  }
  return png
}

let bundle = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let sets = bundle.appending(path: "choices/sets")

do {
  let options = try Options(
    arguments: Array(CommandLine.arguments.dropFirst()),
    defaultOutput: bundle.deletingLastPathComponent().deletingLastPathComponent()
      .appending(path: ".cache/clip-art-contact-sheet.png")
  )
  let names = try FileManager.default.contentsOfDirectory(atPath: sets.path)
    .filter { !$0.hasPrefix(".") }.sorted()
  if let unknown = options.sets.first(where: { !names.contains($0) }) {
    throw SheetError.unknownSet(unknown)
  }
  var drawings: [(item: Catalog.Item, file: URL)] = []
  for name in options.sets.isEmpty ? names : options.sets {
    let package = sets.appending(path: "\(name)/Packages/ClipArt")
    let catalog = try JSONDecoder()
      .decode(
        Catalog.self,
        from: try Data(contentsOf: package.appending(path: "catalog.json"))
      )
    drawings += catalog.items.map { ($0, package.appending(path: "Drawings/\($0.key).svg")) }
  }
  if !options.keys.isEmpty {
    drawings = try options.keys.map { key in
      guard let drawing = drawings.first(where: { $0.item.key == key }) else {
        throw SheetError.unknownKey(key)
      }
      return drawing
    }
  }
  let items = try drawings.map { item, file in
    guard let image = NSImage(contentsOf: file) else { throw SheetError.unreadable(file) }
    return (item, image)
  }
  guard !items.isEmpty else { throw SheetError.drawing("the sets named have no drawings") }
  let png = try render(items, options: options)
  try FileManager.default.createDirectory(
    at: options.output.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )
  do {
    try png.write(to: options.output)
  } catch {
    throw SheetError.writing(options.output)
  }
  print("Wrote \(options.output.path)")
  let problems = try items.compactMap { try placementProblem($0.0, image: $0.1) }
  for problem in problems {
    FileHandle.standardError.write(Data("contact-sheet: \(problem)\n".utf8))
  }
  if !problems.isEmpty { exit(1) }
} catch {
  FileHandle.standardError.write(Data("contact-sheet: \(error)\n".utf8))
  exit(1)
}
