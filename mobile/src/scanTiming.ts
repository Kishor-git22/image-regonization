import type { ScanResult } from './api';

export type ScanTimes = { prepareMs: number; requestMs: number; shownMs: number; totalMs: number };

/**
 * Times one scan on the phone: shrinking the photo, the request (reading the device labels,
 * then network and server), and the result screen up to the next frame (not the moment the
 * image is painted). Development builds only, so live scans can be compared with the
 * server's `ms=` log line; release builds log nothing.
 */
export function startScanTimer(now: () => number = Date.now) {
  const start = now();
  let prepared = start;
  let answered = start;
  return {
    prepared() {
      prepared = now();
    },
    answered() {
      answered = now();
    },
    shown(result: ScanResult): ScanTimes {
      const end = now();
      const times = {
        prepareMs: prepared - start,
        requestMs: answered - prepared,
        shownMs: end - answered,
        totalMs: end - start,
      };
      logScanTimes(result, times);
      return times;
    },
  };
}

export function logScanTimes(result: ScanResult, times: ScanTimes, dev: boolean = __DEV__, log: (line: string) => void = console.log) {
  if (!dev) return;
  const artwork = result.status === 'match' ? ` artwork=${result.artwork.id}` : '';
  log(
    `scan timing result=${result.status}${artwork} prepare=${times.prepareMs}ms request=${times.requestMs}ms ` +
      `shown=${times.shownMs}ms total=${times.totalMs}ms`,
  );
}
