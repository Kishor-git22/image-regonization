// Runs the module's own Swift code on a Mac, so ai/tests/test_phone_finder.py can compare it with
// the Python the model and the artwork file were made with. Never part of the app.
//
//   check prepare PHOTO            the model's input, as 32-bit floats
//   check search FILE VECTORS      each photo vector's closest artwork: id, similarity, lead
//   check find FOLDER PHOTO...     the same for whole photos, with the model
import Foundation

func say(_ found: Catalogue.Closest) { print("\(found.id) \(found.similarity) \(found.lead)") }

let given = Array(CommandLine.arguments.dropFirst())
do {
  switch given.first {
  case "prepare" where given.count == 2:
    let input = try PhotoInput.prepare(URL(fileURLWithPath: given[1]))
    FileHandle.standardOutput.write(input.withUnsafeBytes { Data($0) })
  case "search" where given.count == 3:
    let catalogue = try Catalogue(Data(contentsOf: URL(fileURLWithPath: given[1])))
    let vectors = try Data(contentsOf: URL(fileURLWithPath: given[2])).withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
    for start in stride(from: 0, to: vectors.count, by: catalogue.dim) {
      say(try catalogue.closest(to: Array(vectors[start..<start + catalogue.dim])))
    }
  case "find" where given.count > 2:
    let recogniser = try await Recogniser(folder: URL(fileURLWithPath: given[1]))
    for photo in given.dropFirst(2) {
      do { say(try recogniser.find(URL(fileURLWithPath: photo))) } catch { print("- \(error.localizedDescription)") }
    }
  default:
    throw CocoaError(.featureUnsupported)
  }
} catch {
  FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
  exit(1)
}
