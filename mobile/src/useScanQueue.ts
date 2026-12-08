import { addNetworkStateListener } from 'expo-network';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';

import { type ScanResult, scan } from './api';
import { deviceHeaders } from './device';
import { features } from './features';
import type { Photo } from './photo';
import { type Finished, enqueue, flush, readQueue } from './queue';
import type { Settings } from './settings';

/** Sends one scan. The app passes one that renews a refused key (#272); plain `scan` otherwise. */
export type SendScan = (photo: Photo, settings: Settings, device: Record<string, string>) => Promise<ScanResult>;

const plainSend: SendScan = (photo, settings, device) => scan(photo, settings, { device });

export interface ScanQueue {
  enabled: boolean;
  waiting: number;
  ready: Finished[];
  keep: (photo: Photo) => Promise<void>;
  dismiss: (id: string) => void;
}

/** While scans wait, try them again this often: a hotspot or a changed server address raises no network event. */
export const RETRY_EVERY_MS = 30_000;

/** Sends waiting scans when the phone comes back online, the app is reopened, and every so often while any wait. */
export function useScanQueue(settings: Settings | null, device: Record<string, string>, sendScan: SendScan = plainSend): ScanQueue {
  const enabled = features.offlineQueue;
  const [waiting, setWaiting] = useState(0);
  const [ready, setReady] = useState<Finished[]>([]);
  const latest = useRef({ settings, device, sendScan });
  useEffect(() => {
    latest.current = { settings, device, sendScan };
  }, [settings, device, sendScan]);

  const sendWaiting = useCallback(async () => {
    const current = latest.current.settings;
    if (!enabled || !current) return;
    // Labels for the API log; scans saved before any normal scan this session still get them.
    const labels = Object.keys(latest.current.device).length ? latest.current.device : await deviceHeaders();
    const sendOne = latest.current.sendScan;
    const send = (photo: Photo): Promise<ScanResult> => sendOne(photo, current, labels);
    const finished = await flush(send);
    if (finished.length) setReady((before) => [...before, ...finished]);
    setWaiting((await readQueue()).length);
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return undefined;
    sendWaiting().catch(() => undefined);
    const network = addNetworkStateListener(({ isConnected, isInternetReachable }) => {
      if (isConnected && isInternetReachable !== false) sendWaiting().catch(() => undefined);
    });
    const app = AppState.addEventListener('change', (state) => {
      if (state === 'active') sendWaiting().catch(() => undefined);
    });
    return () => {
      network.remove();
      app.remove();
    };
  }, [enabled, sendWaiting, settings]);

  useEffect(() => {
    if (!enabled || waiting === 0) return undefined;
    const timer = setInterval(() => {
      sendWaiting().catch(() => undefined);
    }, RETRY_EVERY_MS);
    return () => clearInterval(timer);
  }, [enabled, waiting, sendWaiting]);

  const keep = useCallback(async (photo: Photo) => {
    setWaiting(await enqueue(photo));
  }, []);

  const dismiss = useCallback((id: string) => setReady((before) => before.filter((item) => item.id !== id)), []);

  return { enabled, waiting, ready, keep, dismiss };
}
