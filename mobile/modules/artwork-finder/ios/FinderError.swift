import Foundation

/// Why the phone could not answer. The app then asks the server, so these are for developers only.
enum FinderError: LocalizedError {
  case notOpen
  case catalogue(String)
  case model(String)
  case photo(String)

  var errorDescription: String? {
    switch self {
    case .notOpen: return "The artwork finder is not open"
    case .catalogue(let reason): return "The artwork file can't be used: \(reason)"
    case .model(let reason): return "The model can't be used: \(reason)"
    case .photo(let reason): return "The photo can't be used: \(reason)"
    }
  }
}
