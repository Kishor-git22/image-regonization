import { addNetworkStateListener } from 'expo-network';
import { AppState } from 'react-native';

/** While something waits for signal, try again this often: a hotspot or a changed server address raises no network event. */
export const RETRY_EVERY_MS = 30_000;

/** Calls `run` whenever the phone comes back online or the app is reopened. Returns how to stop. */
export function onBackOnline(run: () => void): () => void {
  const network = addNetworkStateListener(({ isConnected, isInternetReachable }) => {
    if (isConnected && isInternetReachable !== false) run();
  });
  const app = AppState.addEventListener('change', (state) => {
    if (state === 'active') run();
  });
  return () => {
    network.remove();
    app.remove();
  };
}
