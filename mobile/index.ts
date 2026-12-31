import { registerRootComponent } from 'expo';

import App from './App';
import { initErrorTracking } from './src/errors';

// Crashes and unhandled errors to GlitchTip, only when EXPO_PUBLIC_GLITCHTIP_DSN is set (#388)
// and the visitor hasn't turned them off in Settings (#405).
try {
  initErrorTracking();
} catch {
  // Error tracking must never stop the app from starting.
}

// registerRootComponent calls AppRegistry.registerComponent('main', () => App);
// It also ensures that whether you load the app in Expo Go or in a native build,
// the environment is set up appropriately
registerRootComponent(App);
