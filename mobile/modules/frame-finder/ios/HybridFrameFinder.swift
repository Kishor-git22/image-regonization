import CoreVideo
import Foundation
import NitroModules
import Vision

/// Finds four-sided shapes (a framed painting, a picture on a screen) with Apple Vision, on the phone.
/// Frames are only read, never stored or sent.
class HybridFrameFinder: HybridFrameFinderSpec {
  /// Shapes this small (share of the frame's shorter side) or smaller are ignored.
  private static let minimumSize: Float = 0.12
  /// How far from a right angle a corner may be, in degrees (a painting seen at an angle).
  private static let quadratureTolerance: Float = 20
  private static let minimumConfidence: VNConfidence = 0.5
  private static let maximumObservations = 8

  func findRectangles(bufferPointer: UInt64, orientation: String) throws -> [FoundRectangle] {
    guard let raw = UnsafeRawPointer(bitPattern: UInt(bufferPointer)) else { return [] }
    // The caller holds the buffer until this returns, and releases it afterwards.
    let pixelBuffer = Unmanaged<CVPixelBuffer>.fromOpaque(raw).takeUnretainedValue()

    let request = VNDetectRectanglesRequest()
    request.minimumSize = Self.minimumSize
    request.quadratureTolerance = Self.quadratureTolerance
    request.minimumConfidence = Self.minimumConfidence
    request.maximumObservations = Self.maximumObservations
    request.minimumAspectRatio = 0.2
    request.maximumAspectRatio = 1.0

    let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, orientation: Self.orientation(orientation), options: [:])
    do {
      try handler.perform([request])
    } catch {
      // A frame Vision cannot read gives no shapes; the app then uses its own finder for this frame.
      return []
    }
    let found = request.results ?? []
    return found.map { observation in
      let box = observation.boundingBox
      return FoundRectangle(
        x: Double(box.origin.x),
        y: Double(box.origin.y),
        width: Double(box.size.width),
        height: Double(box.size.height),
        confidence: Double(observation.confidence)
      )
    }
  }

  /// Android only (OpenCV); iOS uses Apple Vision in `findRectangles`.
  func findRectanglesInLuma(luma: ArrayBuffer, width: Double, height: Double, bytesPerRow: Double) throws -> [FoundRectangle] {
    return []
  }

  /// VisionCamera's orientation of the pixel data, as Vision expects it.
  private static func orientation(_ value: String) -> CGImagePropertyOrientation {
    switch value {
    case "right": return .right
    case "left": return .left
    case "down": return .down
    default: return .up
    }
  }
}
