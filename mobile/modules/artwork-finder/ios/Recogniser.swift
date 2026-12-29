import CoreML
import Foundation

/// The model and the artworks together: a photo in, the closest artwork out.
final class Recogniser {
  let catalogue: Catalogue
  private let model: MLModel

  init(folder: URL) async throws {
    // The small file first: a missing or broken one is found before the slow part.
    let file = folder.appendingPathComponent("catalogue.bin")
    guard let data = try? Data(contentsOf: file) else { throw FinderError.catalogue("missing") }
    catalogue = try Catalogue(data)
    let settings = MLModelConfiguration()
    // The processor alone was the fastest and quickest to start: 8 ms a photo on an iPhone 14 Pro Max (#271).
    settings.computeUnits = .cpuOnly
    model = try MLModel(contentsOf: try await Self.compiled(in: folder), configuration: settings)
    let about = model.modelDescription.metadata[.creatorDefinedKey] as? [String: String]
    guard about?["onnx_sha256"] == catalogue.modelSHA256 else {
      throw FinderError.model("it is not the one the artwork file was made with")
    }
  }

  /// iOS runs a compiled copy of the model, made once and kept beside it.
  private static func compiled(in folder: URL) async throws -> URL {
    let kept = folder.appendingPathComponent("model.mlmodelc")
    let files = FileManager.default
    if files.fileExists(atPath: kept.path) { return kept }
    let package = folder.appendingPathComponent("model.mlpackage")
    guard files.fileExists(atPath: package.path) else { throw FinderError.model("missing") }
    let fresh = try await MLModel.compileModel(at: package)
    try files.moveItem(at: fresh, to: kept)
    return kept
  }

  func vector(_ input: [Float]) throws -> [Float] {
    let side = NSNumber(value: PhotoInput.side)
    let array = try MLMultiArray(shape: [1, 3, side, side], dataType: .float32)
    array.withUnsafeMutableBufferPointer(ofType: Float.self) { target, _ in _ = target.update(fromContentsOf: input) }
    let picture = try MLDictionaryFeatureProvider(dictionary: ["pixel_values": array])
    guard let output = try model.prediction(from: picture).featureValue(for: "embedding")?.multiArrayValue else {
      throw FinderError.model("it gave no answer")
    }
    return (0..<output.count).map { output[$0].floatValue }
  }

  func find(_ photo: URL) throws -> Catalogue.Closest {
    try catalogue.closest(to: try vector(try PhotoInput.prepare(photo)))
  }
}
