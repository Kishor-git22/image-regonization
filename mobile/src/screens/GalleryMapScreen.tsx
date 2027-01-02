import Ionicons from '@expo/vector-icons/Ionicons';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Animated, Easing, type GestureResponderEvent, type LayoutChangeEvent, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import Svg, { Path } from 'react-native-svg';

import { type Gallery, fetchGalleries } from '../galleries';
import { INDIA_PATH, MAP_HEIGHT, MAP_WIDTH, OUTLINE_LENGTH, project } from '../indiaMap';
import type { Settings } from '../settings';
import { CONTENT_MAX, colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { useKept } from '../useKept';

const AnimatedPath = Animated.createAnimatedComponent(Path);
/** For a gallery added after the pins were made: shown straight away. */
const FULL = new Animated.Value(1);

/** How long the outline takes to draw itself in, then each pin's delay after the one before. */
export const DRAW_MS = 1400;
export const PIN_STAGGER_MS = 90;
/** The shorter side of the smallest tablet, in dp, and how much of the height is left for the map under the title. */
const TABLET_MIN = 600;
const MAP_SHARE = 0.6;
const PIN = 14;
const EVENT_PIN = 18;
/** The area to tap around a pin, in dp (Android asks for at least 48). */
const PIN_TOUCH = 48;

interface GalleryMapScreenProps {
  settings: Settings;
  onOpen: (gallery: Gallery) => void;
  onBack: () => void;
}

/** Galleries first by whether they have events, then by name. */
export function sortGalleries(galleries: Gallery[]): Gallery[] {
  return [...galleries].sort((a, b) => Number(b.hasEvents) - Number(a.hasEvents) || a.name.localeCompare(b.name));
}

export function GalleryMapScreen({ settings, onOpen, onBack }: GalleryMapScreenProps) {
  const { data: galleries, error, retry } = useKept(
    settings,
    'galleries',
    useCallback(() => fetchGalleries(settings).then(sortGalleries), [settings]),
  );

  const withEvents = galleries?.filter((gallery) => gallery.hasEvents).length;
  // A tablet held sideways: map and list side by side, the map no taller than the screen has room for.
  const { width, height } = useWindowDimensions();
  const sideways = width > height && height >= TABLET_MIN;
  const mapWidth = Math.min(width * 0.5, (height * MAP_SHARE * MAP_WIDTH) / MAP_HEIGHT);

  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <View style={styles.header}>
        <Pressable accessibilityRole="button" accessibilityLabel="Back to the camera" onPress={onBack} hitSlop={8} style={styles.back}>
          <Ionicons name="chevron-back" size={24} color={colors.ink} />
        </Pressable>
        <Text style={shared.eyebrow}>Galleries</Text>
      </View>
      <ScrollView testID="map-page" contentContainerStyle={[shared.content, sideways && { maxWidth: mapWidth + space.xl + CONTENT_MAX }]}>
        <Text style={shared.title} accessibilityRole="header">
          Galleries in India
        </Text>
        {!galleries && !error ? <ActivityIndicator color={colors.accent} accessibilityLabel="Loading galleries" /> : null}
        {error ? (
          <View style={styles.errorBox} accessible accessibilityRole="alert">
            <Text style={shared.error}>{error}</Text>
            <Button label="Try again" variant="secondary" icon="refresh" onPress={retry} />
          </View>
        ) : null}
        {galleries?.length === 0 ? <Text style={shared.muted}>No galleries are listed yet.</Text> : null}
        {galleries?.length ? (
          <>
            <Text style={shared.muted}>
              {galleries.length} {galleries.length === 1 ? 'gallery' : 'galleries'} · {withEvents} with events
            </Text>
            <View style={[styles.parts, sideways && styles.sideways]}>
              <View testID="map-part" style={[styles.parts, sideways && { width: mapWidth }]}>
                <IndiaMap galleries={galleries} onOpen={onOpen} />
                <View style={styles.legend}>
                  <View style={styles.legendItem}>
                    <View style={[styles.legendDot, styles.eventDot]} />
                    <Text style={[shared.muted, styles.legendText]}>Events on now or coming up</Text>
                  </View>
                  <View style={styles.legendItem}>
                    <View style={[styles.legendDot, styles.quietDot]} />
                    <Text style={[shared.muted, styles.legendText]}>Gallery</Text>
                  </View>
                </View>
              </View>
              <View testID="list-part" style={[styles.parts, sideways && styles.list]}>
                {galleries.map((gallery) => (
                  <Pressable
                    key={gallery.id}
                    accessibilityRole="button"
                    accessibilityLabel={`${gallery.name}, ${gallery.city}${gallery.hasEvents ? ', has events' : ''}`}
                    onPress={() => onOpen(gallery)}
                    style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
                  >
                    <View style={styles.rowText}>
                      <Text style={styles.rowName}>{gallery.name}</Text>
                      <Text style={shared.muted}>{gallery.city}</Text>
                    </View>
                    {gallery.hasEvents ? <Text style={styles.badge}>Events</Text> : null}
                    <Ionicons name="chevron-forward" size={18} color={colors.muted} />
                  </Pressable>
                ))}
              </View>
            </View>
          </>
        ) : null}
      </ScrollView>
    </SafeAreaView>
  );
}

/** Where a gallery's pin is on a map drawn at `ratio`. */
function pinAt(gallery: Gallery, ratio: number): { x: number; y: number } {
  const { x, y } = project(gallery.latitude, gallery.longitude);
  return { x: x * ratio, y: y * ratio };
}

/**
 * The gallery whose pin is nearest to the touch. The areas to tap overlap where pins are close together,
 * so the one on top is not always the one meant. A screen reader gives no place: then it is the pin it chose.
 */
export function nearestPin(pressed: Gallery, galleries: Gallery[], ratio: number, touch: { locationX?: number; locationY?: number }): Gallery {
  const { locationX, locationY } = touch;
  if (typeof locationX !== 'number' || typeof locationY !== 'number') return pressed;
  const centre = pinAt(pressed, ratio);
  const x = centre.x + locationX - PIN_TOUCH / 2;
  const y = centre.y + locationY - PIN_TOUCH / 2;
  const distance = (gallery: Gallery) => {
    const pin = pinAt(gallery, ratio);
    return Math.hypot(pin.x - x, pin.y - y);
  };
  return galleries.reduce((best, gallery) => (distance(gallery) < distance(best) ? gallery : best), pressed);
}

function IndiaMap({ galleries, onOpen }: { galleries: Gallery[]; onOpen: (gallery: Gallery) => void }) {
  const [width, setWidth] = useState(0);
  const [draw] = useState(() => new Animated.Value(0));
  const [pins] = useState(() => galleries.map(() => new Animated.Value(0)));
  const [pulse] = useState(() => new Animated.Value(0));

  useEffect(() => {
    const drop = Animated.stagger(
      PIN_STAGGER_MS,
      pins.map((pin) => Animated.spring(pin, { toValue: 1, friction: 5, useNativeDriver: true })),
    );
    const intro = Animated.sequence([Animated.timing(draw, { toValue: 1, duration: DRAW_MS, easing: Easing.inOut(Easing.cubic), useNativeDriver: false }), drop]);
    const beat = Animated.loop(Animated.timing(pulse, { toValue: 1, duration: 1600, easing: Easing.out(Easing.quad), useNativeDriver: true }));
    intro.start();
    beat.start();
    return () => {
      intro.stop();
      beat.stop();
    };
  }, [draw, pins, pulse]);

  const ratio = width / MAP_WIDTH;
  const dashOffset = draw.interpolate({ inputRange: [0, 1], outputRange: [OUTLINE_LENGTH, 0] });
  const fillOpacity = draw.interpolate({ inputRange: [0, 0.6, 1], outputRange: [0, 0, 1] });

  return (
    <View
      testID="india-map"
      style={[styles.map, { height: width ? MAP_HEIGHT * ratio : undefined, aspectRatio: width ? undefined : MAP_WIDTH / MAP_HEIGHT }]}
      onLayout={(event: LayoutChangeEvent) => setWidth(event.nativeEvent.layout.width)}
      accessibilityLabel={`Map of India with ${galleries.length} galleries`}
    >
      {width ? (
        <Svg width={width} height={MAP_HEIGHT * ratio} viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}>
          <AnimatedPath
            d={INDIA_PATH}
            fill={colors.line}
            fillOpacity={fillOpacity}
            stroke={colors.muted}
            strokeWidth={3}
            strokeLinejoin="round"
            strokeDasharray={`${OUTLINE_LENGTH} ${OUTLINE_LENGTH}`}
            strokeDashoffset={dashOffset}
          />
        </Svg>
      ) : null}
      {width
        ? galleries.map((gallery, index) => {
            const point = pinAt(gallery, ratio);
            const size = gallery.hasEvents ? EVENT_PIN : PIN;
            const pin = pins[index] ?? FULL;
            const lift = pin.interpolate({ inputRange: [0, 1], outputRange: [-24, 0] });
            return (
              <Animated.View
                key={gallery.id}
                style={[styles.pinSpot, { left: point.x - PIN_TOUCH / 2, top: point.y - PIN_TOUCH / 2, opacity: pin, transform: [{ translateY: lift }] }]}
              >
                {gallery.hasEvents ? (
                  <Animated.View
                    pointerEvents="none"
                    style={[
                      styles.pulse,
                      { width: size, height: size, borderRadius: size / 2 },
                      {
                        opacity: pulse.interpolate({ inputRange: [0, 1], outputRange: [0.6, 0] }),
                        transform: [{ scale: pulse.interpolate({ inputRange: [0, 1], outputRange: [1, 2.6] }) }],
                      },
                    ]}
                  />
                ) : null}
                <Pressable
                  testID={`pin-${gallery.id}`}
                  accessibilityRole="button"
                  accessibilityLabel={`${gallery.name} on the map`}
                  onPress={(event: GestureResponderEvent) => onOpen(nearestPin(gallery, galleries, ratio, event.nativeEvent))}
                  style={styles.pinTouch}
                >
                  {/* Takes no touches itself, so a touch is always measured from the corner of the area to tap. */}
                  <View
                    testID={`dot-${gallery.id}`}
                    pointerEvents="none"
                    style={[styles.pin, { width: size, height: size, borderRadius: size / 2 }, gallery.hasEvents ? styles.eventDot : styles.quietDot]}
                  />
                </Pressable>
              </Animated.View>
            );
          })
        : null}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm },
  back: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center', marginLeft: -space.sm },
  errorBox: { gap: space.md, padding: space.lg, borderRadius: radius.md, backgroundColor: colors.errorSoft },
  parts: { gap: space.lg },
  sideways: { flexDirection: 'row', alignItems: 'flex-start', gap: space.xl },
  list: { flex: 1 },
  map: { width: '100%', position: 'relative' },
  pinSpot: { position: 'absolute', width: PIN_TOUCH, height: PIN_TOUCH, alignItems: 'center', justifyContent: 'center' },
  pinTouch: { width: PIN_TOUCH, height: PIN_TOUCH, alignItems: 'center', justifyContent: 'center' },
  pin: { borderWidth: 2, borderColor: colors.surface },
  pulse: { position: 'absolute', backgroundColor: colors.accent },
  eventDot: { backgroundColor: colors.accent },
  quietDot: { backgroundColor: colors.muted },
  legend: { flexDirection: 'row', alignItems: 'center', gap: space.sm, flexWrap: 'wrap' },
  // Dot and words stay together: with large text the whole item moves to the next line.
  legendItem: { flexDirection: 'row', alignItems: 'center', gap: space.sm, maxWidth: '100%' },
  legendText: { flexShrink: 1 },
  legendDot: { width: 10, height: 10, borderRadius: 5 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.lg,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.line,
  },
  rowPressed: { backgroundColor: colors.wall },
  rowText: { flex: 1, gap: 2 },
  rowName: { fontSize: 17, fontWeight: '600', color: colors.ink },
  badge: {
    color: colors.onAccent,
    backgroundColor: colors.accent,
    fontSize: 12,
    fontWeight: '700',
    paddingVertical: 3,
    paddingHorizontal: space.sm,
    borderRadius: radius.pill,
    overflow: 'hidden',
  },
});
