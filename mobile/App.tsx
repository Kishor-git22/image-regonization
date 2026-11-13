import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';

import { type ScanResult, ScanError, scan } from './src/api';
import { deviceHeaders } from './src/device';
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
import { useScanQueue } from './src/useScanQueue';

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
  const queue = useScanQueue(settings, device);

  useEffect(() => {
    loadSettings()
      .then((saved) => {
        setSettings(saved);
        setScreen(saved ? 'camera' : 'settings');
      })
      .catch(() => setScreen('settings'));
  }, []);

  async function handleSave(next: Settings) {
    await saveSettings(next);
    setSettings(next);
    setScreen('camera');
  }

  async function handleCapture(photo: Photo, crop: ReturnType<typeof cropForFrame>) {
    if (!settings) return;
    setError(null);
    let small: Photo | null = null;
    try {
      setBusy('Preparing the photo…');
      small = await prepareForUpload(photo, crop);
      setBusy('Sending to ArtLens… this can take a while on a weak signal');
      const labels = await deviceHeaders();
      setDevice(labels);
      const answer = await scan(small, settings, { device: labels });
      setResult(answer);
      setScreen('result');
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
      {screen === 'settings' ? <SettingsScreen initial={settings} onSave={handleSave} /> : null}
      {screen === 'camera' ? (
        <CameraScreen
          busy={busy}
          error={error}
          onCapture={handleCapture}
          onSettings={() => setScreen('settings')}
          onGalleries={() => setScreen('galleries')}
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
        <ResultScreen result={result} settings={settings} device={device} onDone={() => setScreen('camera')} />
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
