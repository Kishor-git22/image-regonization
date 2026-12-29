import Foundation
import NitroModules

/// Recognises an artwork on the phone. The photo is only read, never kept or sent.
class HybridArtworkFinder: HybridArtworkFinderSpec {
  private let lock = NSLock()
  private var recogniser: Recogniser?

  func open(folder: String) throws -> Promise<Double> {
    let place = try Self.file(folder)
    return Promise.async {
      let opened = try await Recogniser(folder: place)
      self.lock.withLock { self.recogniser = opened }
      return Double(opened.catalogue.ids.count)
    }
  }

  func find(uri: String) throws -> Promise<ClosestArtwork> {
    let photo = try Self.file(uri)
    return Promise.async(.userInitiated) {
      guard let recogniser = self.lock.withLock({ self.recogniser }) else { throw FinderError.notOpen }
      let found = try recogniser.find(photo)
      return ClosestArtwork(id: found.id, similarity: Double(found.similarity), lead: Double(found.lead))
    }
  }

  private static func file(_ uri: String) throws -> URL {
    guard let url = URL(string: uri), url.isFileURL else { throw FinderError.photo("not a file on this phone") }
    return url
  }
}
