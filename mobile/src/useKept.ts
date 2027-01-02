import { useCallback, useEffect, useRef, useState } from 'react';

import { RETRY_EVERY_MS, onBackOnline } from './backOnline';
import { GalleryError } from './galleries';
import type { Settings } from './settings';

/** What was loaded with these settings, by name: in memory only, gone when the app closes. */
const kept = new WeakMap<Settings, Map<string, unknown>>();

interface Kept<T> {
  /** The newest answer, also while it is refreshed and when that fails for now. */
  data: T | null;
  /** Why there is nothing to show; null while loading. */
  error: string | null;
  retry: () => void;
}

/**
 * Loads something for a page and keeps it, so coming back shows it at once and refreshes it quietly.
 * After a failure that may clear up, it tries again by itself when the signal returns.
 * `load` must be stable (useCallback).
 */
export function useKept<T>(settings: Settings, name: string, load: () => Promise<T>): Kept<T> {
  const [data, setData] = useState<T | null>(() => (kept.get(settings)?.get(name) as T | undefined) ?? null);
  const [failure, setFailure] = useState<{ message: string; retry: boolean } | null>(null);
  // Only the newest request counts: an older one may still be timing out.
  const turn = useRef(0);

  const refresh = useCallback(() => {
    turn.current += 1;
    const mine = turn.current;
    load().then(
      (next) => {
        if (mine !== turn.current) return;
        kept.set(settings, (kept.get(settings) ?? new Map<string, unknown>()).set(name, next));
        setData(next);
        setFailure(null);
      },
      (error: unknown) => {
        if (mine !== turn.current) return;
        const retry = error instanceof GalleryError && error.retry;
        if (!retry) {
          // A refused key or a gallery that is gone: what was loaded no longer holds.
          kept.get(settings)?.delete(name);
          setData(null);
        }
        // A new object each time, so the wait for the next try starts again.
        setFailure({ message: error instanceof GalleryError ? error.message : 'Something went wrong. Please try again.', retry });
      },
    );
  }, [settings, name, load]);

  useEffect(() => {
    refresh();
    return () => {
      turn.current += 1; // the page is closed: ignore what is still on its way
    };
  }, [refresh]);

  const waiting = failure?.retry ?? false;
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setTimeout(refresh, RETRY_EVERY_MS);
    return () => clearTimeout(timer);
  }, [waiting, failure, refresh]);
  // Listens once for all tries: an iPhone may report "connected" right when a listener is added.
  useEffect(() => (waiting ? onBackOnline(refresh) : undefined), [waiting, refresh]);

  const retry = useCallback(() => {
    setFailure(null);
    refresh();
  }, [refresh]);

  return { data, error: data === null ? (failure?.message ?? null) : null, retry };
}
