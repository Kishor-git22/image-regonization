// Test-only stand-ins for native modules that have no phone to talk to under Jest.
jest.mock('react-native-safe-area-context', () => require('react-native-safe-area-context/jest/mock').default);
// The phone's own frame finder (a Nitro native module) is not there under Jest, just as on an app build without it.
jest.mock('react-native-nitro-modules', () => ({
  NitroModules: {
    createHybridObject: () => {
      throw new Error('No native modules under Jest');
    },
  },
}));
// The error reporter needs its native side as well; no test may start a real one.
jest.mock('@sentry/react-native', () => ({ init: jest.fn() }));
