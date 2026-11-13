import { CameraView, useCameraPermissions } from 'expo-camera';
import { useRef, useState } from 'react';
import { ActivityIndicator, type LayoutChangeEvent, Pressable, StyleSheet, Text, View } from 'react-native';

import { type Photo, type Size, cropForFrame, frameIn } from '../photo';
import { styles as shared } from '../theme';

interface CameraScreenProps {
  busy: string | null;
  error: string | null;
  onCapture: (photo: Photo, crop: ReturnType<typeof cropForFrame>) => void;
  onSettings: () => void;
}

export function CameraScreen({ busy, error, onCapture, onSettings }: CameraScreenProps) {
  const [permission, requestPermission] = useCameraPermissions();
  const camera = useRef<CameraView>(null);
  const [torch, setTorch] = useState(false);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [view, setView] = useState<Size | null>(null);

  if (!permission) return <View style={shared.screen} />;
  if (!permission.granted) {
    return (
      <View style={shared.screen}>
        <Text style={shared.title}>Camera access</Text>
        <Text style={shared.body}>ArtLens needs the camera to see the artwork. Photos are not stored.</Text>
        <Pressable accessibilityRole="button" style={shared.button} onPress={requestPermission}>
          <Text style={shared.buttonText}>Allow camera</Text>
        </Pressable>
      </View>
    );
  }

  async function capture() {
    setCaptureError(null);
    try {
      const picture = await camera.current?.takePictureAsync({ quality: 0.8, shutterSound: false });
      if (!picture) return;
      const photo = { uri: picture.uri, width: picture.width, height: picture.height };
      onCapture(photo, view ? cropForFrame(photo, view, frameIn(view)) : null);
    } catch {
      setCaptureError('The photo could not be taken. Try again.');
    }
  }

  const message = error ?? captureError;
  return (
    <View style={styles.container}>
      <View testID="camera-area" style={styles.camera} onLayout={(e: LayoutChangeEvent) => setView(e.nativeEvent.layout)}>
        <CameraView ref={camera} style={StyleSheet.absoluteFill} facing="back" enableTorch={torch} />
        {view ? (
          <View pointerEvents="none" style={[styles.frame, frameStyle(view)]}>
            <Text style={styles.hint}>Fit the artwork inside the frame</Text>
          </View>
        ) : null}
      </View>
      <View style={styles.panel}>
        {busy ? (
          <View style={styles.row}>
            <ActivityIndicator color="#ffffff" />
            <Text style={styles.status}>{busy}</Text>
          </View>
        ) : null}
        {message ? (
          <Text accessibilityRole="alert" style={styles.errorText}>
            {message}
          </Text>
        ) : null}
        <Pressable accessibilityRole="button" accessibilityLabel="Scan" style={styles.shutter} onPress={capture} disabled={!!busy}>
          <Text style={styles.shutterText}>{busy ? 'Scanning…' : 'Scan'}</Text>
        </Pressable>
        <View style={styles.row}>
          <Pressable accessibilityRole="button" onPress={() => setTorch((on) => !on)}>
            <Text style={styles.small}>{torch ? 'Light off' : 'Light on'}</Text>
          </Pressable>
          <Pressable accessibilityRole="button" onPress={onSettings}>
            <Text style={styles.small}>Settings</Text>
          </Pressable>
        </View>
      </View>
    </View>
  );
}

function frameStyle(view: Size) {
  const frame = frameIn(view);
  return { left: frame.x, top: frame.y, width: frame.width, height: frame.height };
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#000000' },
  camera: { flex: 1 },
  frame: { position: 'absolute', borderWidth: 2, borderColor: '#ffffff', borderRadius: 12, justifyContent: 'flex-start' },
  hint: { color: '#ffffff', fontSize: 14, textAlign: 'center', marginTop: -28, textShadowColor: '#000000', textShadowRadius: 4 },
  panel: { padding: 20, paddingBottom: 36, backgroundColor: '#000000', gap: 12 },
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 12 },
  status: { color: '#ffffff', fontSize: 15, flex: 1 },
  errorText: { color: '#fca5a5', fontSize: 15 },
  shutter: { backgroundColor: '#ffffff', borderRadius: 40, paddingVertical: 16, alignItems: 'center' },
  shutterText: { color: '#000000', fontSize: 18, fontWeight: '700' },
  small: { color: '#ffffff', fontSize: 15, paddingVertical: 8 },
});
