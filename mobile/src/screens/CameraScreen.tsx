import { Ionicons } from '@expo/vector-icons';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { type ReactNode, useRef, useState } from 'react';
import { ActivityIndicator, type LayoutChangeEvent, Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { type FrameMode, currentFrame, hintFor } from '../frameModes';
import { type Photo, type Rect, type Size, cropForFrame } from '../photo';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { FrameModePicker } from './FrameModePicker';

interface CameraScreenProps {
  busy: string | null;
  error: string | null;
  onCapture: (photo: Photo, crop: ReturnType<typeof cropForFrame>) => void;
  onSettings: () => void;
  /** Shown at the top of the camera view, for example scans waiting for signal. */
  banner?: ReactNode;
}

export function CameraScreen({ busy, error, onCapture, onSettings, banner }: CameraScreenProps) {
  const [permission, requestPermission] = useCameraPermissions();
  const camera = useRef<CameraView>(null);
  const [torch, setTorch] = useState(false);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [view, setView] = useState<Size | null>(null);
  const [mode, setMode] = useState<FrameMode>('portrait');

  if (!permission) return <View style={shared.screen} />;
  if (!permission.granted) {
    return (
      <SafeAreaView style={[shared.screen, styles.permission]}>
        <Ionicons name="camera-outline" size={56} color={colors.accent} />
        <Text style={[shared.title, styles.center]}>Camera access</Text>
        <Text style={[shared.body, styles.center]}>
          ArtLens looks at the artwork through your camera. Photos are only used to find the artwork, and are not stored.
        </Text>
        <Button label="Allow camera" icon="camera-outline" onPress={requestPermission} />
      </SafeAreaView>
    );
  }

  async function capture() {
    setCaptureError(null);
    try {
      const picture = await camera.current?.takePictureAsync({ quality: 0.8, shutterSound: false });
      if (!picture) return;
      const photo = { uri: picture.uri, width: picture.width, height: picture.height };
      onCapture(photo, view ? cropForFrame(photo, view, currentFrame(view, mode)) : null);
    } catch {
      setCaptureError('The photo could not be taken. Try again.');
    }
  }

  const message = error ?? captureError;
  const frame = view ? currentFrame(view, mode) : null;
  return (
    <SafeAreaView style={styles.container} edges={['top', 'bottom']}>
      <View style={styles.topBar}>
        <FrameModePicker mode={mode} onChange={setMode} />
        <Pressable accessibilityRole="button" accessibilityLabel="Settings" onPress={onSettings} style={styles.iconButton} hitSlop={8}>
          <Ionicons name="settings-outline" size={22} color={colors.onChrome} />
        </Pressable>
      </View>

      <View testID="camera-area" style={styles.camera} onLayout={(e: LayoutChangeEvent) => setView(e.nativeEvent.layout)}>
        <CameraView ref={camera} style={StyleSheet.absoluteFill} facing="back" enableTorch={torch} />
        {view && frame ? <FrameOverlay view={view} frame={frame} hint={hintFor(mode)} /> : null}
        {banner ? <View style={styles.banner}>{banner}</View> : null}
        {busy || message ? (
          <View style={styles.statusArea} pointerEvents="none">
            {busy ? (
              <View style={styles.statusCard}>
                <ActivityIndicator color={colors.ink} />
                <Text style={styles.statusText}>{busy}</Text>
              </View>
            ) : (
              <View accessible accessibilityRole="alert" style={[styles.statusCard, styles.errorCard]}>
                <Ionicons name="alert-circle-outline" size={20} color={colors.error} />
                <Text style={styles.errorText}>{message}</Text>
              </View>
            )}
          </View>
        ) : null}
      </View>

      <View style={styles.bottomBar}>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={torch ? 'Light off' : 'Light on'}
          accessibilityState={{ selected: torch }}
          onPress={() => setTorch((on) => !on)}
          style={[styles.sideButton, torch && styles.sideButtonOn]}
          hitSlop={8}
        >
          <Ionicons name={torch ? 'flashlight' : 'flashlight-outline'} size={24} color={torch ? colors.chrome : colors.onChrome} />
        </Pressable>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Scan"
          accessibilityState={{ busy: !!busy, disabled: !!busy }}
          onPress={capture}
          disabled={!!busy}
          style={({ pressed }) => [styles.shutterRing, pressed && styles.shutterPressed]}
        >
          <View style={styles.shutter}>{busy ? <ActivityIndicator color={colors.chrome} /> : null}</View>
        </Pressable>
        <View style={styles.sideButton} />
      </View>
    </SafeAreaView>
  );
}

/** Dims everything outside the frame and marks its corners, so the target is unmistakable. */
function FrameOverlay({ view, frame, hint }: { view: Size; frame: Rect; hint: string }) {
  const below = frame.y + frame.height;
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <View style={[styles.dim, { top: 0, left: 0, right: 0, height: frame.y }]} />
      <View style={[styles.dim, { top: below, left: 0, right: 0, bottom: 0 }]} />
      <View style={[styles.dim, { top: frame.y, left: 0, width: frame.x, height: frame.height }]} />
      <View style={[styles.dim, { top: frame.y, left: frame.x + frame.width, right: 0, height: frame.height }]} />
      <View testID="frame" style={[styles.frame, { left: frame.x, top: frame.y, width: frame.width, height: frame.height }]}>
        <View style={[styles.corner, styles.topLeft]} />
        <View style={[styles.corner, styles.topRight]} />
        <View style={[styles.corner, styles.bottomLeft]} />
        <View style={[styles.corner, styles.bottomRight]} />
      </View>
      <View style={[styles.hintWrap, { top: Math.min(below + space.md, view.height - 44) }]}>
        <Text style={styles.hint}>{hint}</Text>
      </View>
    </View>
  );
}

const CORNER = 28;
const CORNER_WIDTH = 4;

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: colors.chrome },
  permission: { alignItems: 'center', justifyContent: 'center', padding: space.xxl, gap: space.lg },
  center: { textAlign: 'center' },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
  },
  iconButton: { width: 40, height: 40, borderRadius: 20, alignItems: 'center', justifyContent: 'center' },
  camera: { flex: 1, overflow: 'hidden', borderRadius: radius.lg, marginHorizontal: space.sm },
  dim: { position: 'absolute', backgroundColor: 'rgba(16,15,13,0.55)' },
  frame: { position: 'absolute' },
  corner: { position: 'absolute', width: CORNER, height: CORNER, borderColor: colors.onChrome },
  topLeft: { top: 0, left: 0, borderTopWidth: CORNER_WIDTH, borderLeftWidth: CORNER_WIDTH, borderTopLeftRadius: 10 },
  topRight: { top: 0, right: 0, borderTopWidth: CORNER_WIDTH, borderRightWidth: CORNER_WIDTH, borderTopRightRadius: 10 },
  bottomLeft: { bottom: 0, left: 0, borderBottomWidth: CORNER_WIDTH, borderLeftWidth: CORNER_WIDTH, borderBottomLeftRadius: 10 },
  bottomRight: { bottom: 0, right: 0, borderBottomWidth: CORNER_WIDTH, borderRightWidth: CORNER_WIDTH, borderBottomRightRadius: 10 },
  hintWrap: { position: 'absolute', left: 0, right: 0, alignItems: 'center' },
  hint: {
    color: colors.onChrome,
    fontSize: 15,
    fontWeight: '600',
    backgroundColor: 'rgba(16,15,13,0.7)',
    paddingVertical: 6,
    paddingHorizontal: 14,
    borderRadius: radius.pill,
    overflow: 'hidden',
  },
  banner: { position: 'absolute', top: space.md, left: space.md, right: space.md },
  statusArea: { position: 'absolute', left: space.md, right: space.md, bottom: space.md },
  statusCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    backgroundColor: colors.wall,
    borderRadius: radius.md,
    paddingVertical: space.md,
    paddingHorizontal: space.lg,
  },
  statusText: { flex: 1, color: colors.ink, fontSize: 15 },
  errorCard: { backgroundColor: colors.errorSoft },
  errorText: { flex: 1, color: colors.error, fontSize: 15, lineHeight: 21 },
  bottomBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: space.xxl,
    paddingTop: space.lg,
    paddingBottom: space.md,
  },
  sideButton: { width: 48, height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center' },
  sideButtonOn: { backgroundColor: colors.onChrome },
  shutterRing: {
    width: 78,
    height: 78,
    borderRadius: 39,
    borderWidth: 4,
    borderColor: colors.onChrome,
    alignItems: 'center',
    justifyContent: 'center',
  },
  shutterPressed: { transform: [{ scale: 0.94 }] },
  shutter: { width: 62, height: 62, borderRadius: 31, backgroundColor: colors.onChrome, alignItems: 'center', justifyContent: 'center' },
});
