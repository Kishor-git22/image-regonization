import Ionicons from '@expo/vector-icons/Ionicons';
import { useEffect, useState } from 'react';
import {
  AccessibilityInfo,
  ActivityIndicator,
  Image,
  type ImageSourcePropType,
  type LayoutChangeEvent,
  Linking,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import Svg, { ClipPath, Defs, Polygon, Rect as SvgRect } from 'react-native-svg';

import { type Artist, type Artwork, type PaletteColour, type ScanResult, imageSource } from '../api';
import { formatRange } from '../galleries';
import { type Area, containedRect, isPartial, polygonPoints } from '../matchArea';
import { offersFullSize, resultImage } from '../images';
import type { Photo } from '../photo';
import type { Settings } from '../settings';
import { colors, fonts, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { useAndroidBack } from '../useAndroidBack';
import { HelpImprove } from './HelpImprove';

interface ResultScreenProps {
  result: ScanResult;
  /** The photo of this scan, only after no match: the visitor may choose to send it (#494). */
  photo?: Photo | null;
  settings: Settings;
  device?: Record<string, string>;
  onDone: () => void;
}

interface ArtworkProps {
  artwork: Artwork;
  artist: Artist | null;
  settings: Settings;
  device: Record<string, string>;
}

function artistLine(artist: Artist | null): string | null {
  if (!artist) return null;
  return artist.life ? `${artist.name} (${artist.life})` : artist.name;
}

/** At or above this system text size the result screen stacks rows, so long text is never cut. */
export const LARGE_TEXT_SCALE = 1.3;

function useLargeText(): boolean {
  return useWindowDimensions().fontScale >= LARGE_TEXT_SCALE;
}

/** Hides an icon that only decorates text next to it, so screen readers skip it. */
const DECORATIVE = { accessible: false, accessibilityElementsHidden: true, importantForAccessibility: 'no-hide-descendants' } as const;

const LOADING_IMAGE = 'Loading the image';
const LINK_FAILED = "Couldn't open the museum page.";

type LoadState = 'loading' | 'loaded' | 'failed';

/** Where an image is: loading, shown, or failed. Starts again when the picture changes. */
function useLoadState(uri: string | undefined): [LoadState, (state: LoadState) => void] {
  const [seen, setSeen] = useState<{ uri: string | undefined; state: LoadState }>({ uri, state: 'loading' });
  const state = seen.uri === uri ? seen.state : 'loading';
  return [state, (next: LoadState) => setSeen({ uri, state: next })];
}

function uriOf(source: ImageSourcePropType): string | undefined {
  return typeof source === 'object' && source !== null && 'uri' in source ? source.uri : undefined;
}

/** A small picture in a choice or the nearest artwork: an icon in its place if it fails. */
function Thumb({ testID, source }: { testID: string; source: ImageSourcePropType }) {
  const [state, setState] = useLoadState(uriOf(source));
  if (state === 'failed') {
    return (
      <View testID={`${testID}-failed`} style={[styles.thumb, styles.thumbFailed]} {...DECORATIVE}>
        <Ionicons name="image-outline" size={24} color={colors.muted} />
      </View>
    );
  }
  return (
    <Image
      testID={testID}
      source={source}
      style={styles.thumb}
      resizeMode="cover"
      accessible={false}
      accessibilityIgnoresInvertColors
      onLoad={() => setState('loaded')}
      onError={() => setState('failed')}
    />
  );
}

/** The artwork on a white mat, like it hangs on the wall; gallery uploads can show their skeleton. */
function HungImage({ artwork, settings, device, matchArea = null }: Omit<ArtworkProps, 'artist'> & { matchArea?: Area | null }) {
  const [full, setFull] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [box, setBox] = useState({ width: 0, height: 0 });
  const [natural, setNatural] = useState({ width: 0, height: 0 });
  const outline = matchArea && isPartial(matchArea) ? matchArea : null;
  const shown = containedRect(box, natural);
  const skeletonUrl = artwork.gallery?.skeletonUrl ?? null;
  const showDrawing = drawing && skeletonUrl !== null;
  const source = showDrawing ? { ...imageSource(settings, artwork, device), uri: `${settings.apiUrl}${skeletonUrl}` } : resultImage(settings, artwork, device, full);
  const [load, setLoad] = useLoadState(uriOf(source));
  // iOS ignores accessibilityLiveRegion (Android only), so VoiceOver is told directly.
  useEffect(() => {
    if (load === 'loading') AccessibilityInfo.announceForAccessibility(LOADING_IMAGE);
  }, [load]);
  if (load === 'failed') {
    return (
      <View style={styles.mat}>
        <View testID="image-failed" style={[styles.image, styles.imageFailed]} accessible accessibilityLabel={`Image of ${artwork.title} unavailable`}>
          <Ionicons name="image-outline" size={40} color={colors.muted} {...DECORATIVE} />
          <Text style={shared.muted}>Image unavailable</Text>
        </View>
        {full || showDrawing ? (
          // The skeleton or full-size image failed: offer the normal image again.
          <View style={styles.imageActions}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Show the artwork"
              onPress={() => {
                setFull(false);
                setDrawing(false);
              }}
              style={styles.fullSize}
              hitSlop={8}
            >
              <Ionicons name="image-outline" size={16} color={colors.ink} {...DECORATIVE} />
              <Text style={styles.fullSizeText}>Show artwork</Text>
            </Pressable>
          </View>
        ) : null}
      </View>
    );
  }
  return (
    <View style={styles.mat}>
      <Image
        accessibilityLabel={showDrawing ? `Skeleton drawing of ${artwork.title}` : artwork.title}
        source={source}
        style={styles.image}
        resizeMode="contain"
        onLayout={(event: LayoutChangeEvent) => setBox(event.nativeEvent.layout)}
        onLoad={(event) => {
          const { width, height } = event.nativeEvent.source;
          setNatural({ width, height });
          setLoad('loaded');
        }}
        onError={() => setLoad('failed')}
      />
      {load === 'loading' ? (
        <View testID="image-loading" style={[styles.overlay, styles.loading]} pointerEvents="none" accessibilityLiveRegion="polite">
          <ActivityIndicator color={colors.muted} accessibilityLabel={LOADING_IMAGE} />
        </View>
      ) : null}
      {outline && shown.width > 0 ? (
        <View style={[styles.overlay, { width: box.width, height: box.height }]} pointerEvents="none">
          <Svg testID="match-outline" width={box.width} height={box.height} accessibilityLabel="The part of the artwork your photo showed">
            <Defs>
              <ClipPath id="artwork">
                <SvgRect x={shown.x} y={shown.y} width={shown.width} height={shown.height} />
              </ClipPath>
            </Defs>
            <Polygon
              points={polygonPoints(outline, shown)}
              clipPath="url(#artwork)"
              fill="rgba(47,107,63,0.12)"
              stroke={colors.success}
              strokeWidth={3}
              strokeDasharray="8 6"
              strokeLinejoin="round"
            />
          </Svg>
        </View>
      ) : null}
      <View style={styles.imageActions}>
        {skeletonUrl ? (
          <Pressable
            accessibilityRole="switch"
            accessibilityLabel="Skeleton view"
            accessibilityState={{ checked: drawing }}
            onPress={() => setDrawing((value) => !value)}
            style={styles.fullSize}
            hitSlop={8}
          >
            <Ionicons name={drawing ? 'image-outline' : 'git-network-outline'} size={16} color={colors.ink} {...DECORATIVE} />
            <Text style={styles.fullSizeText}>{drawing ? 'Show artwork' : 'View skeleton'}</Text>
          </Pressable>
        ) : null}
        {offersFullSize() && !full && !showDrawing ? (
          <Pressable accessibilityRole="button" accessibilityLabel="View full size" onPress={() => setFull(true)} style={styles.fullSize} hitSlop={8}>
            <Ionicons name="expand-outline" size={16} color={colors.ink} {...DECORATIVE} />
            <Text style={styles.fullSizeText}>View full size</Text>
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

/** The artwork's main colours as a strip, each as wide as its share of the picture. */
export function Palette({ colours }: { colours: PaletteColour[] }) {
  if (!colours.length) return null;
  const summary = colours.map((colour) => `${colour.hex} ${Math.round(colour.share * 100)}%`).join(', ');
  return (
    <View style={styles.palette} accessible accessibilityLabel={`Colour palette: ${summary}`}>
      <Text style={shared.eyebrow}>Colour palette</Text>
      <View style={styles.paletteStrip}>
        {colours.map((colour) => (
          <View key={colour.hex} testID={`swatch-${colour.hex}`} style={{ flex: Math.max(colour.share, 0.04), backgroundColor: colour.hex }} />
        ))}
      </View>
      <View style={styles.paletteLabels}>
        {colours.map((colour) => (
          <Text key={colour.hex} style={styles.paletteLabel}>
            {colour.hex.toUpperCase()} · {Math.round(colour.share * 100)}%
          </Text>
        ))}
      </View>
    </View>
  );
}

/** Title, artist, details and credit, laid out like a museum wall label. */
function WallLabel({ artwork, artist }: Pick<ArtworkProps, 'artwork' | 'artist'>) {
  const byline = artistLine(artist);
  const details = [artwork.date, artwork.medium].filter(Boolean).join(' · ');
  const sourceUrl = artwork.sourceUrl;
  const [linkFailed, setLinkFailed] = useState(false);
  const openMuseum = (url: string) => {
    setLinkFailed(false);
    Linking.openURL(url).catch(() => {
      setLinkFailed(true);
      AccessibilityInfo.announceForAccessibility(LINK_FAILED);
    });
  };
  return (
    <View style={styles.label}>
      <Text style={shared.title} accessibilityRole="header">
        {artwork.title}
      </Text>
      {byline ? <Text style={styles.artist}>{byline}</Text> : null}
      {details ? <Text style={shared.muted}>{details}</Text> : null}
      <View style={styles.rule} />
      <Text style={styles.source}>{artwork.source}</Text>
      {artwork.gallery?.event ? (
        <Text style={shared.muted}>
          {artwork.gallery.event.name} · {formatRange({ id: 0, name: '', description: null, startsOn: artwork.gallery.event.startsOn, endsOn: artwork.gallery.event.endsOn, artworkCount: 0 })}
          {artwork.gallery.event.city ? ` · ${artwork.gallery.event.city}` : ''}
        </Text>
      ) : null}
      {artwork.gallery?.price ? <Text style={styles.credit}>{artwork.gallery.price}</Text> : null}
      {artwork.creditLine && !artwork.gallery ? <Text style={styles.credit}>{artwork.creditLine}</Text> : null}
      {sourceUrl ? (
        <Pressable
          accessibilityRole="link"
          accessibilityLabel="View at the museum"
          accessibilityHint="Opens in your browser"
          onPress={() => openMuseum(sourceUrl)}
          style={styles.museumLink}
          hitSlop={8}
        >
          <Text style={shared.link}>View at the museum</Text>
          <Ionicons name="open-outline" size={16} color={colors.accent} {...DECORATIVE} />
        </Pressable>
      ) : null}
      {linkFailed ? (
        <Text testID="link-failed" style={styles.error} accessibilityLiveRegion="polite" accessibilityRole="alert">
          {LINK_FAILED}
        </Text>
      ) : null}
    </View>
  );
}

function Match({
  artwork,
  artist,
  settings,
  device,
  duplicates,
  picked = false,
  matchArea = null,
}: ArtworkProps & { duplicates: { artwork: Artwork }[]; picked?: boolean; matchArea?: Area | null }) {
  return (
    <>
      <View style={styles.badge}>
        <Ionicons name={picked ? 'hand-left-outline' : 'checkmark-circle'} size={16} color={picked ? colors.accent : colors.success} {...DECORATIVE} />
        <Text style={[styles.badgeText, picked && styles.badgePicked]}>{picked ? 'Your pick' : 'Recognised'}</Text>
      </View>
      <HungImage artwork={artwork} settings={settings} device={device} matchArea={matchArea} />
      {matchArea && isPartial(matchArea) ? <Text style={shared.muted}>The outline shows the part your photo matched.</Text> : null}
      <WallLabel artwork={artwork} artist={artist} />
      {artwork.gallery ? <Palette colours={artwork.gallery.palette} /> : null}
      {duplicates.length ? (
        <Text style={shared.muted}>Also held as: {duplicates.map((d) => `${d.artwork.title} (${d.artwork.source})`).join('; ')}</Text>
      ) : null}
    </>
  );
}

/** How many choices the not-sure screen offers; the API sends at most this many too. */
export const MAX_CHOICES = 3;

type Choice = { artwork: Artwork; artist: Artist | null };

/** One choice: a small picture and its label, tapped to say "this is the one". */
function ChoiceCard({ choice, settings, device, onPick }: { choice: Choice; onPick: () => void } & Pick<ArtworkProps, 'settings' | 'device'>) {
  const byline = artistLine(choice.artist);
  const large = useLargeText();
  const lines = (count: number) => (large ? undefined : count);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`It is ${choice.artwork.title}${byline ? `, by ${byline}` : ''}`}
      onPress={onPick}
      style={({ pressed }) => [styles.choice, large && styles.stacked, pressed && styles.choicePressed]}
    >
      <Thumb testID={`choice-image-${choice.artwork.id}`} source={resultImage(settings, choice.artwork, device, false)} />
      <View style={[styles.choiceText, large && styles.stackedText]}>
        <Text style={styles.choiceTitle} numberOfLines={lines(2)}>
          {choice.artwork.title}
        </Text>
        {byline ? (
          <Text style={styles.artistSmall} numberOfLines={lines(1)}>
            {byline}
          </Text>
        ) : null}
        <Text style={shared.muted} numberOfLines={lines(1)}>
          {choice.artwork.source}
        </Text>
      </View>
      {large ? null : <Ionicons name="chevron-forward" size={18} color={colors.muted} {...DECORATIVE} />}
    </Pressable>
  );
}

function Candidates({ candidates, settings, device, onPick, onNone }: { candidates: Choice[]; onPick: (index: number) => void; onNone: () => void } & Pick<ArtworkProps, 'settings' | 'device'>) {
  return (
    <>
      <Text style={shared.eyebrow}>Not sure</Text>
      <Text style={shared.title} accessibilityRole="header">
        Not sure. Is it one of these?
      </Text>
      <Text style={shared.muted}>Tap the one in front of you.</Text>
      {candidates.slice(0, MAX_CHOICES).map((choice, index) => (
        <ChoiceCard key={choice.artwork.id} choice={choice} settings={settings} device={device} onPick={() => onPick(index)} />
      ))}
      <View style={styles.hint}>
        <Ionicons name="resize-outline" size={20} color={colors.accent} {...DECORATIVE} />
        <Text style={[shared.body, styles.fill]}>None of these? Step back a little so the whole artwork fits in the frame, then scan again.</Text>
      </View>
      <Button label="None of these, scan again" variant="secondary" icon="scan-outline" onPress={onNone} />
    </>
  );
}

const TIPS: { icon: 'resize-outline' | 'crop-outline' | 'sunny-outline' | 'phone-portrait-outline'; text: string }[] = [
  { icon: 'resize-outline', text: 'Step back a little so the whole artwork fits' },
  { icon: 'crop-outline', text: 'Fill the frame with the artwork, not the wall' },
  { icon: 'sunny-outline', text: 'Step aside from glare and reflections' },
  { icon: 'phone-portrait-outline', text: 'Hold the phone straight and steady' },
];

/** The closest artwork on a no-match: a picture and a label, never presented as the answer. */
function Nearest({ choice, settings, device }: { choice: Choice } & Pick<ArtworkProps, 'settings' | 'device'>) {
  const byline = artistLine(choice.artist);
  const large = useLargeText();
  return (
    <View testID="nearest" style={styles.nearest} accessibilityRole="summary">
      <Text style={shared.body}>
        We couldn&apos;t confirm this artwork. The closest one we have is <Text style={styles.choiceTitle}>{choice.artwork.title}</Text>
        {byline ? ` by ${byline}` : ''} — it&apos;s probably a different artwork.
      </Text>
      <View style={[styles.nearestRow, large && styles.stacked]}>
        <Thumb testID={`nearest-image-${choice.artwork.id}`} source={resultImage(settings, choice.artwork, device, false)} />
        <Text style={[shared.muted, !large && styles.fill]} numberOfLines={large ? undefined : 2}>
          {choice.artwork.source}
        </Text>
      </View>
    </View>
  );
}

function NoMatch({ nearest, photo, onSending, settings, device }: { nearest?: Choice; photo?: Photo | null; onSending: (sending: boolean) => void } & Pick<ArtworkProps, 'settings' | 'device'>) {
  return (
    <View style={styles.noMatch}>
      <Ionicons name="search-outline" size={44} color={colors.muted} {...DECORATIVE} />
      <Text style={[shared.title, styles.centered]} accessibilityRole="header">
        No match
      </Text>
      <Text style={[shared.body, styles.centered]}>Not found. Try stepping back a little.</Text>
      <Text style={[shared.muted, styles.centered]}>The artwork may not be in ArtLens yet, or the photo was unclear.</Text>
      {nearest ? <Nearest choice={nearest} settings={settings} device={device} /> : null}
      <View style={styles.tips}>
        {TIPS.map((tip) => (
          <View key={tip.text} style={styles.tip}>
            <Ionicons name={tip.icon} size={20} color={colors.accent} {...DECORATIVE} />
            <Text style={[shared.body, styles.fill]}>{tip.text}</Text>
          </View>
        ))}
      </View>
      {photo ? <HelpImprove photo={photo} settings={settings} onSending={onSending} /> : null}
    </View>
  );
}

export function ResultScreen({ result, photo, settings, device = {}, onDone }: ResultScreenProps) {
  const [picked, setPicked] = useState<number | null>(null);
  // While a photo is being sent (#494) nobody leaves the page: its answer brings the code that deletes it.
  const [sending, setSending] = useState(false);
  // From a picked artwork, Android's Back returns to the choices, as the arrow does; else App decides.
  useAndroidBack(() => {
    if (sending) return true;
    if (picked === null) return false;
    setPicked(null);
    return true;
  });
  const choice = result.status === 'candidates' && picked !== null ? result.candidates[picked] : undefined;
  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <ScrollView contentContainerStyle={shared.content} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
        {result.status === 'match' ? (
          <Match artwork={result.artwork} artist={result.artist} settings={settings} device={device} duplicates={result.duplicates} matchArea={result.matchArea} />
        ) : null}
        {choice ? (
          <>
            <Button label="Back to the choices" variant="quiet" icon="chevron-back" onPress={() => setPicked(null)} />
            <Match artwork={choice.artwork} artist={choice.artist} settings={settings} device={device} duplicates={[]} picked />
          </>
        ) : null}
        {result.status === 'candidates' && !choice ? (
          <Candidates candidates={result.candidates} settings={settings} device={device} onPick={setPicked} onNone={onDone} />
        ) : null}
        {result.status === 'no_match' ? <NoMatch nearest={result.nearest} photo={photo} onSending={setSending} settings={settings} device={device} /> : null}
      </ScrollView>
      <View style={styles.footer}>
        <View testID="footer-column" style={[shared.column, styles.footerColumn]}>
          <Button label="Scan another" icon="scan-outline" disabled={sending} onPress={onDone} />
        </View>
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  nearest: { alignSelf: 'stretch', gap: space.sm, padding: space.md, borderRadius: radius.sm, borderWidth: 1, borderColor: colors.wall },
  nearestRow: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  badge: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start' },
  badgeText: { color: colors.success, fontWeight: '700', fontSize: 13, letterSpacing: 1, textTransform: 'uppercase' },
  mat: {
    backgroundColor: colors.surface,
    padding: space.lg,
    borderRadius: radius.sm,
    shadowColor: '#000',
    shadowOpacity: 0.12,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 6 },
    elevation: 4,
  },
  image: { width: '100%', aspectRatio: 1, backgroundColor: colors.wall },
  fullSize: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: 'rgba(255,255,255,0.92)',
    paddingVertical: 6,
    paddingHorizontal: 10,
    borderRadius: radius.pill,
  },
  overlay: { position: 'absolute', left: space.lg, top: space.lg },
  imageActions: {
    position: 'absolute',
    right: space.lg + space.sm,
    bottom: space.lg + space.sm,
    flexDirection: 'row',
    gap: space.sm,
  },
  palette: { gap: space.sm },
  paletteStrip: { flexDirection: 'row', height: 36, borderRadius: radius.sm, overflow: 'hidden', borderWidth: StyleSheet.hairlineWidth, borderColor: colors.line },
  paletteLabels: { flexDirection: 'row', flexWrap: 'wrap', columnGap: space.md, rowGap: 2 },
  paletteLabel: { fontSize: 12, color: colors.muted, fontVariant: ['tabular-nums'] },
  fullSizeText: { fontSize: 13, fontWeight: '600', color: colors.ink },
  label: { backgroundColor: colors.surface, borderRadius: radius.md, padding: space.lg, gap: 6, borderWidth: 1, borderColor: colors.line },
  artist: { fontFamily: fonts.serif, fontSize: 18, color: colors.ink, fontStyle: 'italic' },
  rule: { height: 1, backgroundColor: colors.line, marginVertical: space.sm },
  source: { fontSize: 14, fontWeight: '700', color: colors.ink },
  credit: { fontSize: 13, lineHeight: 19, color: colors.muted },
  museumLink: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  badgePicked: { color: colors.accent },
  choice: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
  },
  choicePressed: { backgroundColor: colors.wall, borderColor: colors.accent },
  thumb: { width: 88, height: 88, borderRadius: radius.sm, backgroundColor: colors.wall },
  thumbFailed: { alignItems: 'center', justifyContent: 'center' },
  imageFailed: { alignItems: 'center', justifyContent: 'center', gap: space.sm },
  loading: { right: space.lg, aspectRatio: 1, alignItems: 'center', justifyContent: 'center' },
  stacked: { flexDirection: 'column', alignItems: 'flex-start' },
  stackedText: { flex: 0, alignSelf: 'stretch' },
  error: { fontSize: 14, lineHeight: 20, color: colors.accent },
  choiceText: { flex: 1, gap: 2 },
  choiceTitle: { fontFamily: fonts.serif, fontSize: 18, lineHeight: 23, color: colors.ink },
  artistSmall: { fontFamily: fonts.serif, fontSize: 15, color: colors.ink, fontStyle: 'italic' },
  hint: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md, padding: space.lg, borderRadius: radius.md, backgroundColor: colors.surface },
  fill: { flex: 1 },
  noMatch: { alignItems: 'center', gap: space.md, paddingTop: space.xxl },
  centered: { textAlign: 'center' },
  tips: { alignSelf: 'stretch', gap: space.md, marginTop: space.lg, backgroundColor: colors.surface, borderRadius: radius.md, padding: space.lg },
  tip: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  footerColumn: { paddingHorizontal: space.xl },
  footer: { paddingTop: space.md, paddingBottom: space.md, borderTopWidth: 1, borderTopColor: colors.line, backgroundColor: colors.wall },
});
