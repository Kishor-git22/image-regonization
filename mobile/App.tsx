import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { type ScanResult, ScanError, scan } from './src/api';
import type { StickyArtwork } from './src/autoFrame/sticky';
import { deviceHeaders } from './src/device';
import { features } from './src/features';
import type { FrameMode } from './src/frameModes';
import { type Photo, cropForFrame, prepareForUpload } from './src/photo';
import type { Gallery, GalleryEvent } from './src/galleries';
import { shouldQueue } from './src/queue';
import { QueueBanner } from './src/screens/QueueBanner';
import { builtInApiUrl, register } from './src/register';
import { CameraScreen } from './src/screens/CameraScreen';
import { ConnectScreen } from './src/screens/ConnectScreen';
import { GalleryMapScreen } from './src/screens/GalleryMapScreen';
import { GalleryScreen } from './src/screens/GalleryScreen';
import { ResultScreen } from './src/screens/ResultScreen';
import { SettingsScreen } from './src/screens/SettingsScreen';
import { UploadScreen } from './src/screens/UploadScreen';
import { type Settings, followMove, loadSettings, saveSettings } from './src/settings';
import { styles } from './src/theme';
import { startScanTimer } from './src/scanTiming';
import { useAndroidBack } from './src/useAndroidBack';
import { useScanQueue } from './src/useScanQueue';

// Sample results for the development-only preview; left out of release builds.
// eslint-disable-next-line @typescript-eslint/no-require-imports -- a static import would bundle the samples into release builds
const DEV_SAMPLES: (typeof import('./src/devSamples'))['DEV_SAMPLES'] = __DEV__ ? require('./src/devSamples').DEV_SAMPLES : [];

const SAVED_OFFLINE = 'No signal. Saved for when you are back online.';

type Screen = 'loading' | 'connecting' | 'settings' | 'camera' | 'result' | 'galleries' | 'gallery' | 'upload';

export default function App() {
  const [screen, setScreen] = useState<Screen>('loading');
  const [settings, setSettings] = useState<Settings | null>(null);
  const [result, setResult] = useState<ScanResult | null>(null);
  // The photo of a scan that found no match, which its page offers to send (#494). Never kept for long:
  // the next scan replaces it, and it is only a file in the app's temporary folder.
  const [unmatched, setUnmatched] = useState<Photo | null>(null);
  const [gallery, setGallery] = useState<Gallery | null>(null);
  const [event, setEvent] = useState<GalleryEvent | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [device, setDevice] = useState<Record<string, string>>({});
  // Development builds only: which sample result is being previewed.
  const [preview, setPreview] = useState<number | null>(null);
  // Kept here, not in the camera screen, so the chosen frame mode survives a result, Settings or Galleries.
  const [frameMode, setFrameMode] = useState<FrameMode>('portrait');
  // After the first scan, Hands-free must not re-scan the artwork still in front of the camera.
  const [hasScanned, setHasScanned] = useState(false);
  // Hands-free re-scanned the artwork already shown: stay on the camera and keep watching.
  const [sameArtwork, setSameArtwork] = useState(false);
  // Sticky Lens (#376): the artwork just matched, labelled on the camera until it is lost.
  const [sticky, setSticky] = useState<StickyArtwork | null>(null);
  const clearSticky = useCallback(() => setSticky(null), []);
  // A scan's answer opens its page from the camera only: someone who went to Settings or Galleries
  // while it was sending keeps that screen, and sees the answer once back on the camera.
  const [answerWaiting, setAnswerWaiting] = useState(false);
  if (answerWaiting && screen === 'camera') {
    setAnswerWaiting(false);
    setScreen('result');
  }
  // One renewal at a time: two scans refused together share it, so only one new key is made.
  const renewing = useRef<Promise<Settings> | null>(null);
  // The server refused to renew (cut off, already set up, or too many sign-ups): don't ask again
  // this session, so a refused phone doesn't keep using up the sign-up limits.
  const renewRefused = useRef(false);
  const queue = useScanQueue(settings, device, scanWithRenewal);

  useEffect(() => {
    loadSettings()
      .then((stored) => {
        const saved = stored && followMove(stored, builtInApiUrl());
        // If saving fails, the phone still uses the new address now and tries again next time.
        if (saved && saved !== stored) saveSettings(saved).catch(() => {});
        setSettings(saved);
        if (saved) setScreen('camera');
        else if (builtInApiUrl()) void connect();
        else setScreen('settings');
      })
      .catch(() => setScreen('settings'));
  }, []);

  /** First launch with a built-in server: get this install's own key, then open the camera (#272). */
  async function connect() {
    const apiUrl = builtInApiUrl();
    if (!apiUrl) {
      setScreen('settings');
      return;
    }
    setConnectError(null);
    setScreen('connecting');
    try {
      const labels = await deviceHeaders();
      const next = await register(apiUrl, labels);
      await saveSettings(next);
      setSettings(next);
      setScreen('camera');
    } catch (failure: unknown) {
      setConnectError(failure instanceof ScanError ? failure.message : 'Could not set up ArtLens on this phone. Try again.');
    }
  }

  /** Scan; if the saved server is the built-in one and it refuses the key, get a new key once and retry. */
  async function scanWithRenewal(photo: Photo, current: Settings, labels: Record<string, string>): Promise<ScanResult> {
    try {
      return await scan(photo, current, { device: labels });
    } catch (failure: unknown) {
      if (!(failure instanceof ScanError && failure.status === 401 && current.apiUrl === builtInApiUrl())) throw failure;
      if (renewRefused.current) throw failure;
      if (!renewing.current) {
        renewing.current = register(current.apiUrl, labels)
          .then(async (renewed) => {
            await saveSettings(renewed);
            setSettings(renewed);
            return renewed;
          })
          .catch((refused: unknown) => {
            if (refused instanceof ScanError && [403, 409, 429].includes(refused.status ?? 0)) renewRefused.current = true;
            throw refused;
          })
          .finally(() => {
            renewing.current = null;
          });
      }
      const renewed = await renewing.current;
      return scan(photo, renewed, { device: labels });
    }
  }

  function showPreview(index: number) {
    setPreview(index);
    setUnmatched(null);
    setResult(DEV_SAMPLES[index].result);
    setScreen('result');
  }

  function handleResultDone() {
    setSticky(null);
    if (preview === null) {
      setScreen('camera');
    } else if (preview + 1 < DEV_SAMPLES.length) {
      showPreview(preview + 1);
    } else {
      setPreview(null);
      setScreen('settings');
    }
  }

  // Android's Back goes where the page's own arrow goes. From the camera, or before the app is set up,
  // there is no page to go back to, so it leaves the app.
  useAndroidBack(() => {
    if (screen === 'result') handleResultDone();
    else if (screen === 'galleries' || (screen === 'settings' && settings)) setScreen('camera');
    else if (screen === 'gallery') setScreen('galleries');
    else if (screen === 'upload') setScreen('gallery');
    else return false;
    return true;
  });

  async function handleSave(next: Settings) {
    await saveSettings(next);
    setSettings(next);
    setScreen('camera');
  }

  async function handleCapture(photo: Photo, crop: ReturnType<typeof cropForFrame>, automatic = false) {
    if (!settings) return;
    setHasScanned(true);
    setError(null);
    setSameArtwork(false);
    // A tap on the shutter aims at something new; Hands-free re-checks the labelled artwork and keeps it meanwhile.
    if (!automatic) setSticky(null);
    let small: Photo | null = null;
    const timer = startScanTimer();
    try {
      setBusy('Preparing the photo…');
      small = await prepareForUpload(photo, crop);
      timer.prepared();
      setBusy('Sending to ArtLens… this can take a while on a weak signal');
      const labels = await deviceHeaders();
      setDevice(labels);
      const answer = await scanWithRenewal(small, settings, labels);
      timer.answered();
      if (automatic && answer.status === 'match' && result?.status === 'match' && answer.artwork.id === result.artwork.id) {
        setSameArtwork(true);
        // Back on the artwork after its label was lost: label it again.
        if (features.stickyLens) setSticky((before) => (before?.id === answer.artwork.id ? before : stickyFor(answer)));
        return;
      }
      setResult(answer);
      setUnmatched(answer.status === 'no_match' ? small : null);
      if (features.stickyLens && answer.status === 'match') {
        // Stay on the camera: the label follows the artwork, and Details opens the full result.
        setSticky(stickyFor(answer));
        return;
      }
      setSticky(null);
      setAnswerWaiting(true);
      if (__DEV__) requestAnimationFrame(() => timer.shown(answer));
    } catch (failure: unknown) {
      // The error card is about this scan: an older label beside it would read as its answer.
      setSticky(null);
      if (queue.enabled && small && shouldQueue(failure)) {
        await queue.keep(small).then(
          () => setError(SAVED_OFFLINE),
          () => setError(failure instanceof ScanError ? failure.message : 'Something went wrong. Please try again.'),
        );
        return;
      }
      setError(failure instanceof ScanError ? failure.message : 'Something went wrong. Please try again.');
    } finally {
      setBusy(null);
    }
  }

  return (
    <SafeAreaProvider>
      <StatusBar style={screen === 'camera' ? 'light' : 'dark'} />
      {screen === 'loading' ? <View style={styles.screen} /> : null}
      {screen === 'connecting' ? <ConnectScreen error={connectError} onRetry={() => void connect()} onManual={() => setScreen('settings')} /> : null}
      {screen === 'settings' ? <SettingsScreen initial={settings} onSave={handleSave} onBack={settings ? () => setScreen('camera') : undefined} onPreviewResults={__DEV__ && settings ? () => showPreview(0) : undefined} /> : null}
      {screen === 'camera' ? (
        <CameraScreen
          busy={busy}
          // The saved scan has been sent: nothing waits for a signal any more.
          error={error === SAVED_OFFLINE && !queue.waiting ? null : error}
          onCapture={handleCapture}
          onSettings={() => {
            setSticky(null);
            setScreen('settings');
          }}
          onGalleries={() => {
            setSticky(null);
            setScreen('galleries');
          }}
          mode={frameMode}
          onModeChange={setFrameMode}
          waitForNewArtwork={hasScanned}
          sameArtwork={sameArtwork}
          sticky={sticky}
          onDetails={() => setScreen('result')}
          onStickyLost={clearSticky}
          banner={
            <QueueBanner
              waiting={queue.waiting}
              ready={queue.ready}
              lost={queue.lost}
              onLostSeen={queue.clearLost}
              onDismiss={queue.dismiss}
              onOpen={(id, finished) => {
                queue.dismiss(id);
                setUnmatched(null); // a waiting scan's photo is deleted once it is scanned
                setResult(finished);
                setScreen('result');
              }}
            />
          }
        />
      ) : null}
      {screen === 'result' && result && settings ? (
        <ResultScreen key={preview ?? 'scan'} result={result} photo={unmatched} settings={settings} device={device} onDone={handleResultDone} />
      ) : null}
      {screen === 'galleries' && settings ? (
        <GalleryMapScreen
          settings={settings}
          onBack={() => setScreen('camera')}
          onOpen={(chosen) => {
            setGallery(chosen);
            setScreen('gallery');
          }}
        />
      ) : null}
      {screen === 'gallery' && gallery && settings ? (
        <GalleryScreen
          settings={settings}
          gallery={gallery}
          onBack={() => setScreen('galleries')}
          onUpload={(chosen) => {
            setEvent(chosen);
            setScreen('upload');
          }}
        />
      ) : null}
      {screen === 'upload' && gallery && event && settings ? (
        <UploadScreen
          settings={settings}
          galleryName={gallery.name}
          event={event}
          // Someone who went back while it was saving stays where they are.
          onDone={() => setScreen((current) => (current === 'upload' ? 'gallery' : current))}
          onBack={() => setScreen('gallery')}
        />
      ) : null}
    </SafeAreaProvider>
  );
}

/** The label Sticky Lens shows for a match. */
function stickyFor(answer: Extract<ScanResult, { status: 'match' }>): StickyArtwork {
  return { id: answer.artwork.id, title: answer.artwork.title, artist: answer.artist?.name ?? null };
}
