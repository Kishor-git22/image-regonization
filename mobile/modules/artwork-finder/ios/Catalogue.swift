import Accelerate
import Foundation

/// Every artwork's numbers, read from the file that ai/artlens_ai/phone_catalogue.py writes.
/// Its layout is described at the top of that file.
struct Catalogue {
  struct Closest: Equatable {
    var id: String
    var similarity: Float
    var lead: Float
  }

  private struct Header: Decodable {
    var format: Int
    var model_sha256: String
    var count: Int
    var dim: Int
    var ids: [String]
  }

  let ids: [String]
  let dim: Int
  let modelSHA256: String
  private let scales: [Float]
  private let numbers: [Float]

  init(_ data: Data) throws {
    // A copy whose places count from 0, whatever slice we were given.
    let bytes = [UInt8](data)
    guard bytes.count >= 12, bytes[0..<8].elementsEqual("ARTLENS1".utf8) else {
      throw FinderError.catalogue("not an ArtLens artwork file")
    }
    let length = Int(bytes[8]) | Int(bytes[9]) << 8 | Int(bytes[10]) << 16 | Int(bytes[11]) << 24
    let start = 12 + length
    guard start <= bytes.count, let header = try? JSONDecoder().decode(Header.self, from: Data(bytes[12..<start])) else {
      throw FinderError.catalogue("its header is broken")
    }
    let count = header.ids.count, dim = header.dim
    guard header.format == 1, header.count == count, count >= 2, (1...4096).contains(dim), Set(header.ids).count == count,
      bytes.count == start + count * 4 + count * dim
    else { throw FinderError.catalogue("incomplete, or of another format") }
    let (scales, numbers) = bytes.withUnsafeBytes { raw -> ([Float], [Float]) in
      let scales = (0..<count).map {
        Float(bitPattern: UInt32(littleEndian: raw.loadUnaligned(fromByteOffset: start + 4 * $0, as: UInt32.self)))
      }
      var numbers = [Float](repeating: 0, count: count * dim)
      let packed = raw.baseAddress!.advanced(by: start + 4 * count).assumingMemoryBound(to: Int8.self)
      vDSP_vflt8(packed, 1, &numbers, 1, vDSP_Length(numbers.count))
      return (scales, numbers)
    }
    guard scales.allSatisfy({ $0.isFinite && $0 > 0 }) else { throw FinderError.catalogue("it has a broken scale") }
    ids = header.ids
    self.dim = dim
    modelSHA256 = header.model_sha256
    self.scales = scales
    self.numbers = numbers
  }

  /// The closest artwork to a photo's vector, of any length but zero.
  func closest(to vector: [Float]) throws -> Closest {
    guard vector.count == dim else { throw FinderError.model("it gives \(vector.count) numbers, not \(dim)") }
    let norm = vDSP.sumOfSquares(vector).squareRoot()
    guard norm.isFinite, norm > 0 else { throw FinderError.model("it gave an empty answer") }
    let unit = vDSP.divide(vector, norm)
    var scores = [Float](repeating: 0, count: ids.count)
    vDSP_mmul(numbers, 1, unit, 1, &scores, 1, vDSP_Length(ids.count), 1, vDSP_Length(dim))
    scores = vDSP.multiply(scores, scales)
    let (place, best) = vDSP.indexOfMaximum(scores)
    scores[Int(place)] = -.infinity
    return Closest(id: ids[Int(place)], similarity: best, lead: best - vDSP.maximum(scores))
  }
}
