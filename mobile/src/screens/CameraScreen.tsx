import Ionicons from '@expo/vector-icons/Ionicons';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import {
  AccessibilityInfo,
  ActivityIndicator,
  Animated,
  type GestureResponderEvent,
  Image,
  type LayoutChangeEvent,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Camera, useCameraDevice, useCameraPermission, usePhotoOutput } from 'react-native-vision-camera';

import { hintForAuto, toPreview } from '../autoFrame/judge';
import { type StickyArtwork, type StickyLabel, follow } from '../autoFrame/sticky';
import { useAutoCapture } from '../autoFrame/useAutoCapture';
import { useAutoFrame } from '../autoFrame/useAutoFrame';
import { useGlide } from '../autoFrame/useGlide';
import { autoZoomTarget, glideZoom, pinchZoom, zoomLabel, zoomRange } from '../autoFrame/zoom';
import { features } from '../features';

import { type FrameMode, currentFrame, hintFor, isAuto } from '../frameModes';
import { type Photo, type Rect, type Size, cropForFrame } from '../photo';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { CaptureRing } from './CaptureRing';
import { FrameModePicker } from './FrameModePicker';

interface CameraScreenBaseProps {
  busy: string | null;
  error: string | null;
  /** `automatic` is true when Hands-free took the photo, false for a tap on the shutter. */
  onCapture: (photo: Photo, crop: ReturnType<typeof cropForFrame>, automatic: boolean) => void;
  onSettings: () => void;
  /** Opens the galleries map; the button is hidden when this is missing or switched off. */
  onGalleries?: () => void;
  /** Shown at the top of the camera view, for example scans waiting for signal. */
  banner?: ReactNode;
  /** After a scan: Hands-free waits for the visitor to move to a new artwork before it captures again. */
  waitForNewArtwork?: boolean;
  /** Hands-free's last capture was the artwork just shown: keep trying while the shot stays perfect. */
  sameArtwork?: boolean;
  /** Sticky Lens (#376): the artwork just matched, labelled on the camera until it is lost. */
  sticky?: StickyArtwork | null;
  /** The label's Details button: open the full result. */
  onDetails?: () => void;
  /** The labelled artwork left the frame or the view changed: the label is gone and scanning carries on. */
  onStickyLost?: () => void;
}

/** The frame mode, kept by the parent so it survives leaving the camera (for example to see a result); both or neither. */
type FrameModeProps = { mode: FrameMode; onModeChange: (mode: FrameMode) => void } | { mode?: undefined; onModeChange?: undefined };

type CameraScreenProps = CameraScreenBaseProps & FrameModeProps;

export function CameraScreen({
  busy,
  error,
  onCapture,
  onSettings,
  onGalleries,
  banner,
  waitForNewArtwork,
  sameArtwork = false,
  sticky = null,
  onDetails,
  onStickyLost,
  mode: chosenMode,
  onModeChange,
}: CameraScreenProps) {
  const { hasPermission, requestPermission } = useCameraPermission();
  // The multi-lens camera where there is one: 0.5× (ultra-wide) to zoom out, switching lenses smoothly as it zooms.
  // A phone with a single lens still gets its normal back camera.
  const device = useCameraDevice('back', { physicalDevices: BACK_LENSES });
  const hasTorch = device?.hasTorch === true;
  const photoOutput = usePhotoOutput({});
  const auto = useAutoFrame();
  const [torch, setTorch] = useState(false);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [view, setView] = useState<Size | null>(null);
  const [ownMode, setOwnMode] = useState<FrameMode>('portrait');
  const mode = chosenMode ?? ownMode;
  const setMode = onModeChange ?? setOwnMode;

  const autoOn = features.autoFrame && isAuto(mode);
  const autoRect = autoOn && view && auto.detection && auto.frameSize ? toPreview(auto.detection, auto.frameSize, view) : null;
  const perfect = autoOn && auto.state === 'perfect';
  const range = useMemo(() => (device ? zoomRange(device) : null), [device]);
  const [zoom, setZoom] = useState<number | null>(null);
  const [cameraRunning, setCameraRunning] = useState(false);
  const [zoomTarget, setZoomTarget] = useState<number | null>(null);
  const shownZoom = zoom ?? range?.neutral ?? 1;
  const gliding = zoomTarget !== null && zoomTarget !== shownZoom;

  // Auto and hands-free: a new detection may pick a new zoom, when the artwork is too small (far away) or cut off.
  // Detections lag the zoom, so none is used while the zoom moves, nor for a few readings after it lands.
  const autoDetection = autoOn ? auto.detection : null;
  const [seenDetection, setSeenDetection] = useState(autoDetection);
  const [settling, setSettling] = useState(0);
  // The zoom the artwork last overflowed at (too close): zooming back in stays below it for a while,
  // so a close-up does not loop in and out.
  const [overflowAt, setOverflowAt] = useState<number | null>(null);
  const zoomLimit = overflowAt === null ? undefined : overflowAt * OVERFLOW_BACKOFF;
  if (autoDetection !== seenDetection) {
    setSeenDetection(autoDetection);
    if (autoOn && range && !auto.detection) {
      // The artwork is lost: back to the normal lens, to find it again, and forget the overflow.
      setZoomTarget(range.neutral);
      setOverflowAt(null);
    } else if (range && auto.detection && !gliding) {
      if (settling > 0) {
        setSettling(settling - 1);
      } else {
        const target = autoZoomTarget(shownZoom, auto.detection, range, zoomLimit);
        if (target !== shownZoom) {
          setZoomTarget(target);
          setSettling(ZOOM_SETTLE_READINGS);
          if (target < shownZoom) setOverflowAt(shownZoom);
        }
      }
    }
  }

  // Sticky Lens: the label follows each finder reading; a lost artwork drops it (and tells the parent once).
  const [label, setLabel] = useState<StickyLabel | null>(null);
  const [labelFor, setLabelFor] = useState<StickyArtwork | null>(null);
  const [labelReading, setLabelReading] = useState<{ detection: typeof autoDetection; missing: boolean } | null>(null);
  const [labelMode, setLabelMode] = useState(mode);
  if (sticky !== labelFor) {
    setLabelFor(sticky);
    setLabelMode(mode);
    setLabelReading({ detection: autoDetection, missing: auto.missing });
    // In Auto the first reading already counts: an artwork lost during the upload is not labelled.
    const fresh = sticky ? { artwork: sticky, at: null } : null;
    setLabel(fresh && autoOn ? follow(fresh, autoDetection, auto.missing) : fresh);
  } else if (label && mode !== labelMode) {
    // A new frame shape means a new aim: the label belonged to the old one.
    setLabelMode(mode);
    setLabel(null);
  } else if (label && autoOn && (labelReading?.detection !== autoDetection || labelReading?.missing !== auto.missing)) {
    setLabelReading({ detection: autoDetection, missing: auto.missing });
    setLabel(follow(label, autoDetection, auto.missing));
  }
  const lost = !!sticky && labelFor === sticky && !label;
  useEffect(() => {
    if (lost) onStickyLost?.();
  }, [lost, onStickyLost]);
  // Outside Auto nothing tracks the artwork, so the label cannot tell when the phone has moved on: it fades after a while.
  const untracked = !!label && !autoOn;
  useEffect(() => {
    if (!untracked) return undefined;
    const fade = setTimeout(() => setLabel(null), STICKY_UNTRACKED_MS);
    return () => clearTimeout(fade);
  }, [untracked, labelFor]);
  // VoiceOver has no live regions: say the artwork once when its label appears (Android reads the live region).
  const labelled = label?.artwork ?? null;
  useEffect(() => {
    if (labelled && Platform.OS === 'ios') AccessibilityInfo.announceForAccessibility(labelText(labelled));
  }, [labelled]);

  // The overflow memory fades, so walking back later can zoom in fully again.
  useEffect(() => {
    if (overflowAt === null) return undefined;
    const fade = setTimeout(() => setOverflowAt(null), OVERFLOW_MEMORY_MS);
    return () => clearTimeout(fade);
  }, [overflowAt]);

  // Too close: the artwork overflows the picture, so no four sides are found. Step out, down to the widest lens (0.5×),
  // until it fits again (each step waits for the glide and a fresh look).
  const canWiden = !!range && shownZoom > range.min * 1.01;
  useEffect(() => {
    if (!autoOn || !range || !auto.missing || !canWiden || gliding) return undefined;
    const step = setTimeout(() => {
      setOverflowAt(shownZoom);
      setZoomTarget(Math.max(range.min, shownZoom * ZOOM_OUT_STEP));
    }, ZOOM_OUT_WAIT_MS);
    return () => clearTimeout(step);
  }, [autoOn, range, auto.missing, canWiden, gliding, shownZoom]);

  const rescale = auto.rescale;
  // Glide to the chosen zoom in small steps, so the picture never jumps.
  useEffect(() => {
    if (zoomTarget === null || zoomTarget === shownZoom) return;
    const step = setTimeout(() => {
      const next = glideZoom(shownZoom, zoomTarget);
      // The remembered artwork moves with the zoom, so the frame follows at once and the next choice is not stale.
      if (autoOn) rescale(next / shownZoom);
      setZoom(next);
    }, ZOOM_STEP_MS);
    return () => clearTimeout(step);
  }, [zoomTarget, shownZoom, autoOn, rescale]);

  // Manual: two fingers pinch to zoom.
  const pinch = useRef<{ distance: number; zoom: number } | null>(null);
  const zoomNow = useRef(shownZoom);
  useEffect(() => {
    zoomNow.current = shownZoom;
  }, [shownZoom]);
  const pinchHandlers = useMemo(() => {
    const spread = (e: GestureResponderEvent) => {
      const [a, b] = e.nativeEvent.touches;
      return a && b ? Math.hypot(a.pageX - b.pageX, a.pageY - b.pageY) : 0;
    };
    const twoFingers = (e?: GestureResponderEvent) => e?.nativeEvent?.touches?.length === 2;
    const end = () => {
      pinch.current = null;
    };
    return {
      // Nothing under this layer takes taps, so it can always answer; only two fingers zoom.
      onStartShouldSetResponder: () => true,
      onMoveShouldSetResponder: twoFingers,
      onResponderMove: (e: GestureResponderEvent) => {
        const distance = spread(e);
        if (!range || distance <= 0) {
          // A finger lifted: the next two-finger touch starts a new pinch.
          pinch.current = null;
          return;
        }
        if (!pinch.current) pinch.current = { distance, zoom: zoomNow.current };
        setZoomTarget(null);
        setZoom(pinchZoom(pinch.current.zoom, distance / pinch.current.distance, range));
      },
      onResponderRelease: end,
      onResponderTerminate: end,
    };
  }, [range]);

  async function capture(automatic = false) {
    setCaptureError(null);
    try {
      const file = await photoOutput.capturePhotoToFile({}, {});
      const uri = file.filePath.startsWith('file://') ? file.filePath : `file://${file.filePath}`;
      const size = await Image.getSize(uri);
      const photo = { uri, width: size.width, height: size.height };
      // While the zoom moves, the Auto frame is from before the zoom: keep the whole photo rather than a wrong crop.
      // When Auto is not sure (the frame is not "perfect"), send a wider area so the matcher can find the artwork
      // itself even if the frame sits on the keyboard or the wall beside it.
      const cropUsable = view && !(autoOn && gliding);
      const frame = view ? currentFrame(view, mode, autoRect) : null;
      const area = view && frame && autoOn && auto.state !== 'perfect' ? widen(frame, view) : frame;
      onCapture(photo, cropUsable && view && area ? cropForFrame(photo, view, area) : null, automatic);
    } catch {
      setCaptureError('The photo could not be taken. Try again.');
    }
  }

  // Auto-capture: takes the photo itself once the Auto frame has been perfect for a moment.
  const autoCapture = useAutoCapture({
    enabled: features.autoCapture && autoOn && mode === 'hands-free',
    state: auto.state,
    // Never while the zoom moves: the frame is from before the zoom, and the shot is not settled.
    busy: !!busy || gliding,
    onCapture: () => void capture(true),
    waitForNewArtwork,
    keepWatching: sameArtwork,
  });

  if (!hasPermission) {
    return (
      <SafeAreaView style={[shared.screen, styles.permission]}>
        <Ionicons name="camera-outline" size={56} color={colors.accent} />
        <Text style={[shared.title, styles.center]}>Camera access</Text>
        <Text style={[shared.body, styles.center]}>
          ArtLens looks at the artwork through your camera. Photos are only used to find the artwork, and are not stored unless you choose to send one.
        </Text>
        <Button label="Allow camera" icon="camera-outline" onPress={() => void requestPermission()} />
      </SafeAreaView>
    );
  }
  if (!device) {
    return (
      <SafeAreaView style={[shared.screen, styles.permission]}>
        <Ionicons name="camera-outline" size={56} color={colors.muted} />
        <Text style={[shared.title, styles.center]}>No camera found</Text>
        <Text style={[shared.body, styles.center]}>ArtLens needs the phone’s back camera.</Text>
      </SafeAreaView>
    );
  }

  const message = error ?? captureError;
  const frame = view ? currentFrame(view, mode, autoRect) : null;
  const hint = autoCapture.counting
    ? 'The frame is perfect — hold still…'
    : autoCapture.waiting
      ? sameArtwork
        ? 'Same artwork — point at the next one'
        : 'Hands-free: waiting for the next artwork…'
      : autoOn
        ? hintForAuto(auto.state)
        : hintFor(mode);
  return (
    <SafeAreaView style={styles.container} edges={['top', 'bottom']}>
      <View style={styles.topBar}>
        <FrameModePicker mode={mode} onChange={setMode} />
        {features.galleries && onGalleries ? (
          <Pressable accessibilityRole="button" accessibilityLabel="Galleries" onPress={onGalleries} style={styles.galleryButton} hitSlop={8}>
            <Ionicons name="business-outline" size={16} color={colors.onChrome} />
            <Text style={styles.galleryLabel}>Gallery</Text>
          </Pressable>
        ) : null}
        <Pressable accessibilityRole="button" accessibilityLabel="Settings" onPress={onSettings} style={styles.iconButton} hitSlop={8}>
          <Ionicons name="settings-outline" size={22} color={colors.onChrome} />
        </Pressable>
      </View>

      <View testID="camera-area" style={styles.camera} onLayout={(e: LayoutChangeEvent) => setView(e.nativeEvent.layout)}>
        <Camera
          style={StyleSheet.absoluteFill}
          device={device}
          isActive
          outputs={autoOn ? [photoOutput, auto.output] : [photoOutput]}
          // A camera without a flash refuses any torch setting, even 'off' (the emulator, some phones).
          torchMode={hasTorch ? (torch ? 'on' : 'off') : undefined}
          // Zoom only once the camera runs: Android refuses a zoom before that ("Camera is not active").
          zoom={cameraRunning ? shownZoom : undefined}
          onStarted={() => setCameraRunning(true)}
          onStopped={() => setCameraRunning(false)}
          onError={reportCameraError}
        />
        {autoOn ? null : <View testID="pinch-area" style={StyleSheet.absoluteFill} {...pinchHandlers} />}
        {view && frame ? <FrameOverlay view={view} frame={frame} hint={hint} ready={perfect} /> : null}
        {range ? (
          <View style={[styles.zoomBadge, banner ? styles.zoomBadgeLow : null]} pointerEvents="none">
            <Text testID="zoom-level" accessibilityLabel={`Zoom ${zoomLabel(shownZoom, range)}`} style={styles.zoomText}>
              {zoomLabel(shownZoom, range)}
            </Text>
          </View>
        ) : null}
        {label ? (
          <StickyTag
            artwork={label.artwork}
            place={autoOn && view && label.at && auto.frameSize ? { rect: toPreview(label.at, auto.frameSize, view), view } : null}
            // Docked, it sits above the scanning or error card rather than on it.
            raised={!!(busy || message)}
            onDetails={onDetails}
          />
        ) : null}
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
        {hasTorch ? (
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
        ) : (
          <View style={styles.sideButton} />
        )}
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Scan"
          accessibilityState={{ busy: !!busy, disabled: !!busy }}
          onPress={() => void capture()}
          disabled={!!busy}
          style={({ pressed }) => [styles.shutterRing, pressed && styles.shutterPressed]}
        >
          <View style={styles.shutter}>{busy ? <ActivityIndicator color={colors.chrome} /> : null}</View>
          {autoCapture.counting ? <CaptureRing progress={autoCapture.progress} size={78} /> : null}
        </Pressable>
        <View style={styles.sideButton} />
      </View>
    </SafeAreaView>
  );
}

/** The frame grown by WIDEN_BY on every side, within the camera view. */
export function widen(frame: Rect, view: Size): Rect {
  const dx = frame.width * WIDEN_BY;
  const dy = frame.height * WIDEN_BY;
  const x = Math.max(0, frame.x - dx);
  const y = Math.max(0, frame.y - dy);
  return { x, y, width: Math.min(view.width, frame.x + frame.width + dx) - x, height: Math.min(view.height, frame.y + frame.height + dy) - y };
}

/**
 * A camera error worth showing. Android cancels a zoom step when the next one arrives (the zoom glides in
 * small steps: "Cancelled due to another zoom value being set") or while the camera restarts (switching to
 * Auto adds the frame analyser: "Camera is not active"). Those cancellations are expected and harmless,
 * so they are dropped; every other error is still reported.
 */
export function reportCameraError(error: Error): void {
  // Only these two exact zoom cancellations: any other cancellation (torch, focus) or a camera that
  // really stopped must still be reported.
  const zoomCancelled = /OperationCanceledException: (Camera is not active|Cancelled due to another zoom value being set)/;
  if (zoomCancelled.test(error.message)) return;
  console.error(error);
}

/** Dims everything outside the frame and marks its corners, so the target is unmistakable. */
function FrameOverlay({ view, frame, hint, ready }: { view: Size; frame: Rect; hint: string; ready: boolean }) {
  // Every edge glides to its new place, so the frame moves like stabilised video.
  const { left, top, width, height } = useGlide(frame);
  const right = Animated.add(left, width);
  const bottom = Animated.add(top, height);
  const tone = ready ? { borderColor: colors.success } : null;
  const hintTop = Math.min(frame.y + frame.height + space.md, view.height - 44);
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <Animated.View style={[styles.dim, { top: 0, left: 0, right: 0, height: top }]} />
      <Animated.View style={[styles.dim, { top: bottom, left: 0, right: 0, bottom: 0 }]} />
      <Animated.View style={[styles.dim, { top, left: 0, width: left, height }]} />
      <Animated.View style={[styles.dim, { top, left: right, right: 0, height }]} />
      <Animated.View testID="frame" style={[styles.frame, { left, top, width, height }]}>
        <View style={[styles.corner, styles.topLeft, tone]} />
        <View style={[styles.corner, styles.topRight, tone]} />
        <View style={[styles.corner, styles.bottomLeft, tone]} />
        <View style={[styles.corner, styles.bottomRight, tone]} />
      </Animated.View>
      <View style={[styles.hintWrap, { top: hintTop }]}>
        <Text accessibilityLiveRegion="polite" style={[styles.hint, ready && styles.hintReady]}>
          {ready ? '✓ ' : ''}
          {hint}
        </Text>
      </View>
    </View>
  );
}

/**
 * The matched artwork's label. In Auto it sits just above the artwork the finder tracks (below it when
 * there is no room); in the fixed frames nothing tracks, so it sits at the bottom of the camera view.
 */
function StickyTag({
  artwork,
  place,
  raised,
  onDetails,
}: {
  artwork: StickyArtwork;
  place: { rect: Rect; view: Size } | null;
  raised: boolean;
  onDetails?: () => void;
}) {
  const top = place ? tagTop(place.rect, place.view) : null;
  const position = top === null ? [styles.tagDocked, raised && styles.tagRaised] : { top, left: space.md, right: space.md };
  return (
    <View testID="sticky-label" style={[styles.tag, position]} accessible={false}>
      <View style={styles.tagText} accessible accessibilityLiveRegion="polite" accessibilityLabel={labelText(artwork)}>
        <Text style={styles.tagTitle} numberOfLines={1}>
          {artwork.title}
        </Text>
        {artwork.artist ? (
          <Text style={styles.tagArtist} numberOfLines={1}>
            {artwork.artist}
          </Text>
        ) : null}
      </View>
      {onDetails ? (
        <Pressable accessibilityRole="button" accessibilityLabel={`Details about ${artwork.title}`} onPress={onDetails} style={styles.tagButton} hitSlop={12}>
          <Text style={styles.tagButtonText}>Details</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

function labelText(artwork: StickyArtwork): string {
  return `${artwork.title}${artwork.artist ? `, ${artwork.artist}` : ''}`;
}

/** Just above the artwork, or just below it when there is no room above. */
function tagTop(rect: Rect, view: Size): number {
  const above = rect.y - TAG_HEIGHT - space.sm;
  return above >= 0 ? above : Math.min(rect.y + rect.height + space.sm, view.height - TAG_HEIGHT);
}

/** The back lenses to combine, widest first. */
const BACK_LENSES: ('ultra-wide-angle' | 'wide-angle' | 'telephoto')[] = ['ultra-wide-angle', 'wide-angle', 'telephoto'];

/** How much an unsure Auto crop grows on each side, as a share of the frame. */
const WIDEN_BY = 0.35;
const CORNER = 28;
/** Time between two zoom glide steps. */
const ZOOM_STEP_MS = 60;
/** After the artwork overflows at a zoom, auto zoom stays below this share of it. */
const OVERFLOW_BACKOFF = 0.8;
/** How long that limit lasts. */
const OVERFLOW_MEMORY_MS = 6000;
/** Each step out when the artwork is missing keeps this share of the zoom. */
const ZOOM_OUT_STEP = 0.7;
/** Wait this long after a step before the next, so the finder can look again. */
const ZOOM_OUT_WAIT_MS = 400;
/** Detections to skip after a zoom change, so the next choice sees the artwork at the new zoom. */
const ZOOM_SETTLE_READINGS = 2;
const CORNER_WIDTH = 4;
/** The label's height, to place it above or below the artwork. */
const TAG_HEIGHT = 56;
/** Outside Auto, the label fades after this long: nothing tells it when the phone has moved on. */
export const STICKY_UNTRACKED_MS = 20000;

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
  galleryButton: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 7,
    paddingHorizontal: 10,
    marginRight: space.xs,
    borderRadius: radius.pill,
    backgroundColor: 'rgba(244,240,232,0.14)',
  },
  galleryLabel: { color: colors.onChrome, fontSize: 13, fontWeight: '600' },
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
  hintReady: { backgroundColor: colors.success },
  zoomBadge: {
    position: 'absolute',
    top: space.md,
    right: space.md,
    backgroundColor: 'rgba(16,15,13,0.7)',
    borderRadius: radius.pill,
    paddingVertical: 4,
    paddingHorizontal: 10,
  },
  zoomBadgeLow: { top: 72 },
  zoomText: { color: colors.onChrome, fontSize: 13, fontWeight: '700' },
  banner: { position: 'absolute', top: space.md, left: space.md, right: space.md },
  tag: {
    position: 'absolute',
    minHeight: TAG_HEIGHT,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    backgroundColor: colors.wall,
    borderRadius: radius.md,
    paddingVertical: space.sm,
    paddingHorizontal: space.lg,
  },
  tagDocked: { left: space.md, right: space.md, bottom: space.md },
  // Above the scanning or error card (about 50 pt tall) at the bottom of the view.
  tagRaised: { bottom: space.md + 64 },
  tagText: { flex: 1 },
  tagTitle: { color: colors.ink, fontSize: 16, fontWeight: '700' },
  tagArtist: { color: colors.muted, fontSize: 14 },
  tagButton: { minHeight: 44, justifyContent: 'center', paddingVertical: 8, paddingHorizontal: 14, borderRadius: radius.pill, backgroundColor: colors.accent },
  tagButtonText: { color: colors.onChrome, fontSize: 14, fontWeight: '700' },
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
