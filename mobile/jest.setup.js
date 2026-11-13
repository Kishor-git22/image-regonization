// Test-only stand-ins for native modules that have no phone to talk to under Jest.
jest.mock('react-native-safe-area-context', () => require('react-native-safe-area-context/jest/mock').default);
