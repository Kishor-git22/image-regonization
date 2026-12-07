import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { type ScanResult, ScanError, scan } from './src/api';
import { deviceHeaders } from './src/device';
import type { FrameMode } from './src/frameModes';
import { type Photo, cropForFrame, prepareForUpload } from './src/photo';
import type { Gallery, GalleryEvent } from './src/galleries';
import { shouldQueue } from './src/queue';
import { QueueBanner } from './src/screens/QueueBanner';
import { CameraScreen } from './src/screens/CameraScreen';
import { GalleryMapScreen } from './src/screens/GalleryMapScreen';
import { GalleryScreen } from './src/screens/GalleryScreen';
import { ResultScreen } from './src/screens/ResultScreen';
import { SettingsScreen } from './src/screens/SettingsScreen';
import { UploadScreen } from './src/screens/UploadScreen';
import { type Settings, loadSettings, saveSettings } from './src/settings';
import { styles } from './src/theme';
import { startScanTimer } from './src/scanTiming';
import { useScanQueue } from './src/useScanQueue';

// Sample results for the development-only preview; left out of release builds.
// eslint-disable-next-line @typescript-eslint/no-require-imports -- a static import would bundle the samples into release builds
const DEV_SAMPLES: (typeof import('./src/devSamples'))['DEV_SAMPLES'] = __DEV__ ? require('./src/devSamples').DEV_SAMPLES : [];

type Screen = 'loading' | 'settings' | 'camera' | 'result' | 'galleries' | 'gallery' | 'upload';

export default function App() {
  const [screen, setScreen] = useState<Screen>('loading');
  const [settings, setSettings] = useState<Settings | null>(null);
  const [result, setResult] = useState<ScanResult | null>(null);
  const [gallery, setGallery] = useState<Gallery | null>(null);
  const [event, setEvent] = useState<GalleryEvent | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [device, setDevice] = useState<Record<string, string>>({});
  // Development builds only: which sample result is being previewed.
  const [preview, setPreview] = useState<number | null>(null);
  // Kept here, not in the camera screen, so the chosen frame mode survives a result, Settings or Galleries.
  const [frameMode, setFrameMode] = useState<FrameMode>('portrait');
  // After the first scan, Hands-free must not re-scan the artwork still in front of the camera.
  const [hasScanned, setHasScanned] = useState(false);
  // Hands-free re-scanned the artwork already shown: stay on the camera and keep watching.
  const [sameArtwork, setSameArtwork] = useState(false);
  const queue = useScanQueue(settings, device);

  useEffect(() => {
    loadSettings()
      .then((saved) => {
        setSettings(saved);
        setScreen(saved ? 'camera' : 'settings');
      })
      .catch(() => setScreen('settings'));
  }, []);

  function showPreview(index: number) {
    setPreview(index);
    setResult(DEV_SAMPLES[index].result);
    setScreen('result');
  }

  function handleResultDone() {
    if (preview === null) {
      setScreen('camera');
    } else if (preview + 1 < DEV_SAMPLES.length) {
      showPreview(preview + 1);
    } else {
      setPreview(null);
      setScreen('settings');
    }
  }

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
    let small: Photo | null = null;
    const timer = startScanTimer();
    try {
      setBusy('Preparing the photo…');
      small = await prepareForUpload(photo, crop);
      timer.prepared();
      setBusy('Sending to ArtLens… this can take a while on a weak signal');
      const labels = await deviceHeaders();
      setDevice(labels);
      const answer = await scan(small, settings, { device: labels });
      timer.answered();
      if (automatic && answer.status === 'match' && result?.status === 'match' && answer.artwork.id === result.artwork.id) {
        setSameArtwork(true);
        return;
      }
      setResult(answer);
      setScreen('result');
      if (__DEV__) requestAnimationFrame(() => timer.shown(answer));
    } catch (failure: unknown) {
      if (queue.enabled && small && shouldQueue(failure)) {
        await queue.keep(small).then(
          () => setError('No signal. Saved — ArtLens will scan it when you are back online.'),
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
      {screen === 'settings' ? <SettingsScreen initial={settings} onSave={handleSave} onPreviewResults={__DEV__ && settings ? () => showPreview(0) : undefined} /> : null}
      {screen === 'camera' ? (
        <CameraScreen
          busy={busy}
          error={error}
          onCapture={handleCapture}
          onSettings={() => setScreen('settings')}
          onGalleries={() => setScreen('galleries')}
          mode={frameMode}
          onModeChange={setFrameMode}
          waitForNewArtwork={hasScanned}
          sameArtwork={sameArtwork}
          banner={
            <QueueBanner
              waiting={queue.waiting}
              ready={queue.ready}
              onOpen={(id, finished) => {
                queue.dismiss(id);
                setResult(finished);
                setScreen('result');
              }}
            />
          }
        />
      ) : null}
      {screen === 'result' && result && settings ? (
        <ResultScreen key={preview ?? 'scan'} result={result} settings={settings} device={device} onDone={handleResultDone} />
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
          onDone={() => setScreen('gallery')}
          onBack={() => setScreen('gallery')}
        />
      ) : null}
    </SafeAreaProvider>
  );
}
