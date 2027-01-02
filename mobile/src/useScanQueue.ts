import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { type ScanResult, scan } from './api';
import { RETRY_EVERY_MS, onBackOnline } from './backOnline';
import { deviceHeaders } from './device';
import { features } from './features';
import type { Photo } from './photo';
import { ANSWER_MAX_AGE_MS, type Finished, clearLost as forgetLost, enqueue, flush, forgetAnswer, readAnswers, readLost, readQueue } from './queue';
import { builtInApiUrl } from './register';
import { type Settings, followMove } from './settings';

/** Sends one scan. The app passes one that renews a refused key (#272); plain `scan` otherwise. */
export type SendScan = (photo: Photo, settings: Settings, device: Record<string, string>) => Promise<ScanResult>;

const plainSend: SendScan = (photo, settings, device) => scan(photo, settings, { device });

export interface ScanQueue {
  enabled: boolean;
  waiting: number;
  ready: Finished[];
  /** Waiting scans given up without an answer since the visitor last closed that message. */
  lost: number;
  keep: (photo: Photo) => Promise<void>;
  dismiss: (id: string) => void;
  clearLost: () => void;
}

/** Both lists in order, each answer once, without those older than a week. */
function merge(first: Finished[], second: Finished[]): Finished[] {
  const now = Date.now();
  return [...first, ...second.filter(({ id }) => !first.some((item) => item.id === id))].filter(({ createdAt }) => now - createdAt <= ANSWER_MAX_AGE_MS);
}

/** Sends waiting scans when the phone comes back online, the app is reopened, and every so often while any wait. */
export function useScanQueue(settings: Settings | null, device: Record<string, string>, sendScan: SendScan = plainSend): ScanQueue {
  const enabled = features.offlineQueue;
  const [waiting, setWaiting] = useState(0);
  const [answers, setAnswers] = useState<Finished[]>([]);
  const [lost, setLost] = useState(0);
  const dismissed = useRef(new Set<string>());
  const latest = useRef({ settings, device, sendScan });
  useEffect(() => {
    latest.current = { settings, device, sendScan };
  }, [settings, device, sendScan]);

  const sendWaiting = useCallback(async () => {
    const current = latest.current.settings;
    if (!enabled || !current) return;
    // Answers from before the app was closed; those older than a week go.
    const saved = await readAnswers().catch((): Finished[] => []);
    // Read or sent meanwhile: what the visitor has put away stays away.
    const open = (items: Finished[]) => items.filter(({ id }) => !dismissed.current.has(id));
    setAnswers((before) => merge(open(saved), before));
    // Labels for the API log; scans saved before any normal scan this session still get them.
    const labels = Object.keys(latest.current.device).length ? latest.current.device : await deviceHeaders();
    const sendOne = latest.current.sendScan;
    const send = (photo: Photo): Promise<ScanResult> => sendOne(photo, current, labels);
    const finished = await flush(send, current.apiUrl);
    if (finished.length) setAnswers((before) => merge(before, open(finished)));
    setLost(await readLost());
    setWaiting((await readQueue()).length);
  }, [enabled]);

  useEffect(() => {
    if (!enabled) return undefined;
    sendWaiting().catch(() => undefined);
    return onBackOnline(() => {
      sendWaiting().catch(() => undefined);
    });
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
    setLost(await readLost()); // a sixth scan takes the place of the oldest
  }, []);

  const dismiss = useCallback((id: string) => {
    dismissed.current.add(id);
    setAnswers((before) => before.filter((item) => item.id !== id));
    forgetAnswer(id);
  }, []);

  const clearLost = useCallback(() => {
    setLost(0);
    forgetLost().catch(() => undefined);
  }, []);

  // Only this server's answers: another one has other artworks. A server ArtLens has moved from counts as the new one.
  const apiUrl = settings?.apiUrl;
  const ready = useMemo(() => answers.filter(({ server }) => followMove({ apiUrl: server, apiKey: '' }, builtInApiUrl()).apiUrl === apiUrl), [answers, apiUrl]);

  return { enabled, waiting, ready, lost, keep, dismiss, clearLost };
}
