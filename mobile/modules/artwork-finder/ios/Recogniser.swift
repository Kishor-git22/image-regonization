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
    // iOS runs a compiled copy of the model, made once and kept beside it. A copy that no longer loads,
    // or whose training run is not the artwork file's, is made again. A new export of the same run looks
    // the same from here, so whoever puts one in the folder also deletes this copy.
    let kept = folder.appendingPathComponent("model.mlmodelc")
    if let ready = Self.load(kept, madeWith: catalogue.modelSHA256) {
      model = ready
      return
    }
    let files = FileManager.default
    let package = folder.appendingPathComponent("model.mlpackage")
    guard files.fileExists(atPath: package.path) else { throw FinderError.model("missing") }
    let fresh = try await MLModel.compileModel(at: package)
    if files.fileExists(atPath: kept.path) { try files.removeItem(at: kept) }
    try files.moveItem(at: fresh, to: kept)
    guard let ready = Self.load(kept, madeWith: catalogue.modelSHA256) else {
      throw FinderError.model("it does not load, or is not the one the artwork file was made with")
    }
    model = ready
  }

  /// The compiled model, or nil when it does not load or the artwork file was made with another one.
  private static func load(_ compiled: URL, madeWith sha256: String) -> MLModel? {
    let settings = MLModelConfiguration()
    // The processor alone was the fastest and quickest to start: 8 ms a photo on an iPhone 14 Pro Max (#271).
    settings.computeUnits = .cpuOnly
    guard let model = try? MLModel(contentsOf: compiled, configuration: settings) else { return nil }
    let about = model.modelDescription.metadata[.creatorDefinedKey] as? [String: String]
    return about?["onnx_sha256"] == sha256 ? model : nil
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
