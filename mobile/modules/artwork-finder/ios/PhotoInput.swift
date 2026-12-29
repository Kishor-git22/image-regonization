import CoreGraphics
import Foundation
import ImageIO

/// A photo as the model's input, worked out the same way as `prepare()` in ai/artlens_ai/embedding.py.
/// The model and the artwork file were made with that code, so any difference here costs accuracy;
/// ai/tests/test_phone_finder.py compares the two on a Mac.
enum PhotoInput {
  static let side = 224
  private static let workingSide = 768
  private static let mean: [Float] = [0.485, 0.456, 0.406]
  private static let deviation: [Float] = [0.229, 0.224, 0.225]

  /// Pixels as red, green, blue, row by row, 0 to 255.
  struct Pixels {
    var width: Int
    var height: Int
    var values: [Float]
  }

  static func prepare(_ url: URL) throws -> [Float] {
    normalised(try square(try read(url)))
  }

  static func read(_ url: URL) throws -> Pixels {
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else { throw FinderError.photo("not a readable picture") }
    // The app's prepared photos are always upright. One stored turned would be read sideways here.
    let about = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    guard (about?[kCGImagePropertyOrientation] as? Int ?? 1) == 1 else { throw FinderError.photo("not upright") }
    let width = image.width, height = image.height
    // The picture's own colours, not converted: the server ignores colour profiles too.
    let own = image.colorSpace.flatMap { $0.model == .rgb && $0.supportsOutput ? $0 : nil }
    guard let space = own ?? CGColorSpace(name: CGColorSpace.sRGB) else { throw FinderError.photo("no colours") }
    var bytes = [UInt8](repeating: 0, count: width * height * 4)
    let drawn = bytes.withUnsafeMutableBytes { raw -> Bool in
      guard
        let context = CGContext(
          data: raw.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4, space: space,
          bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
      else { return false }
      context.interpolationQuality = .none
      context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
      return true
    }
    guard drawn else { throw FinderError.photo("can't be drawn") }
    var values = [Float](repeating: 0, count: width * height * 3)
    for pixel in 0..<width * height {
      for colour in 0..<3 { values[pixel * 3 + colour] = Float(bytes[pixel * 4 + colour]) }
    }
    return Pixels(width: width, height: height, values: values)
  }

  /// Longest side to 768, then shortest side to 224, then the middle square.
  static func square(_ photo: Pixels) throws -> Pixels {
    var picture = photo
    let first = Double(workingSide) / Double(max(picture.width, picture.height))
    if first < 1 { picture = shrink(picture, scaled(picture.width, first), scaled(picture.height, first)) }
    let second = Double(side) / Double(min(picture.width, picture.height))
    // Too small or too narrow to only shrink. The server enlarges these its own way, so they go there.
    guard second <= 1 else { throw FinderError.photo("smaller than \(side) pixels") }
    picture = shrink(picture, max(side, scaled(picture.width, second)), max(side, scaled(picture.height, second)))
    let left = (picture.width - side) / 2, top = (picture.height - side) / 2
    var middle = Pixels(width: side, height: side, values: [])
    middle.values.reserveCapacity(side * side * 3)
    for row in top..<top + side {
      let start = (row * picture.width + left) * 3
      middle.values += picture.values[start..<start + side * 3]
    }
    return middle
  }

  /// 0–255 pixels as the model wants them: all red, then all green, then all blue.
  static func normalised(_ square: Pixels) -> [Float] {
    let count = side * side
    var output = [Float](repeating: 0, count: count * 3)
    for colour in 0..<3 {
      for pixel in 0..<count {
        output[colour * count + pixel] = (square.values[pixel * 3 + colour] / 255 - mean[colour]) / deviation[colour]
      }
    }
    return output
  }

  /// Python's round(): halves go to the even number.
  private static func scaled(_ length: Int, _ scale: Double) -> Int {
    Int((Double(length) * scale).rounded(.toNearestOrEven))
  }

  /// Each new pixel is the average of the area it covers, in whole numbers, as OpenCV's INTER_AREA.
  static func shrink(_ picture: Pixels, _ width: Int, _ height: Int) -> Pixels {
    if width == picture.width && height == picture.height { return picture }
    let across = shares(from: picture.width, to: width), down = shares(from: picture.height, to: height)
    let rowLength = width * 3
    var output = [Float](repeating: 0, count: rowLength * height)
    var narrow = [Float](repeating: 0, count: rowLength * picture.height)
    picture.values.withUnsafeBufferPointer { source in
      narrow.withUnsafeMutableBufferPointer { target in
        for row in 0..<picture.height {
          let from = row * picture.width * 3, into = row * rowLength
          for (column, parts) in across.enumerated() {
            var red: Float = 0, green: Float = 0, blue: Float = 0
            for (offset, share) in parts.shares.enumerated() {
              let at = from + (parts.start + offset) * 3
              red += source[at] * share
              green += source[at + 1] * share
              blue += source[at + 2] * share
            }
            let at = into + column * 3
            target[at] = red
            target[at + 1] = green
            target[at + 2] = blue
          }
        }
      }
    }
    narrow.withUnsafeBufferPointer { source in
      output.withUnsafeMutableBufferPointer { target in
        for (row, parts) in down.enumerated() {
          let into = row * rowLength
          for (offset, share) in parts.shares.enumerated() {
            let from = (parts.start + offset) * rowLength
            for at in 0..<rowLength { target[into + at] += source[from + at] * share }
          }
          for at in into..<into + rowLength { target[at] = target[at].rounded(.toNearestOrEven) }
        }
      }
    }
    return Pixels(width: width, height: height, values: output)
  }

  private struct Parts {
    var start: Int
    var shares: [Float]
  }

  /// Which old pixels each new one covers along one side, and how much of it each makes up.
  private static func shares(from old: Int, to new: Int) -> [Parts] {
    let scale = Double(old) / Double(new)
    return (0..<new).map { place in
      let begin = Double(place) * scale, end = min(begin + scale, Double(old))
      let first = Int(begin), last = min(Int(end.rounded(.up)), old)
      let covered = (first..<last).map { min(end, Double($0 + 1)) - max(begin, Double($0)) }
      let total = covered.reduce(0, +)
      return Parts(start: first, shares: covered.map { Float($0 / total) })
    }
  }
}
