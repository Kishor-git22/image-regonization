import { Ionicons } from '@expo/vector-icons';
import { useState } from 'react';
import { Image, Linking, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import type { Artist, Artwork, ScanResult } from '../api';
import { offersFullSize, resultImage } from '../images';
import type { Settings } from '../settings';
import { colors, fonts, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';

interface ResultScreenProps {
  result: ScanResult;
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

/** The artwork on a white mat, like it hangs on the wall. */
function HungImage({ artwork, settings, device }: Omit<ArtworkProps, 'artist'>) {
  const [full, setFull] = useState(false);
  return (
    <View style={styles.mat}>
      <Image accessibilityLabel={artwork.title} source={resultImage(settings, artwork, device, full)} style={styles.image} resizeMode="contain" />
      {offersFullSize() && !full ? (
        <Pressable accessibilityRole="button" accessibilityLabel="View full size" onPress={() => setFull(true)} style={styles.fullSize} hitSlop={8}>
          <Ionicons name="expand-outline" size={16} color={colors.ink} />
          <Text style={styles.fullSizeText}>View full size</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

/** Title, artist, details and credit, laid out like a museum wall label. */
function WallLabel({ artwork, artist }: Pick<ArtworkProps, 'artwork' | 'artist'>) {
  const byline = artistLine(artist);
  const details = [artwork.date, artwork.medium].filter(Boolean).join(' · ');
  const sourceUrl = artwork.sourceUrl;
  return (
    <View style={styles.label}>
      <Text style={shared.title}>{artwork.title}</Text>
      {byline ? <Text style={styles.artist}>{byline}</Text> : null}
      {details ? <Text style={shared.muted}>{details}</Text> : null}
      <View style={styles.rule} />
      <Text style={styles.source}>{artwork.source}</Text>
      {artwork.creditLine ? <Text style={styles.credit}>{artwork.creditLine}</Text> : null}
      {sourceUrl ? (
        <Pressable accessibilityRole="link" onPress={() => Linking.openURL(sourceUrl)} style={styles.museumLink} hitSlop={8}>
          <Text style={shared.link}>View at the museum</Text>
          <Ionicons name="open-outline" size={16} color={colors.accent} />
        </Pressable>
      ) : null}
    </View>
  );
}

function Match({ artwork, artist, settings, device, duplicates }: ArtworkProps & { duplicates: { artwork: Artwork }[] }) {
  return (
    <>
      <View style={styles.badge}>
        <Ionicons name="checkmark-circle" size={16} color={colors.success} />
        <Text style={styles.badgeText}>Recognised</Text>
      </View>
      <HungImage artwork={artwork} settings={settings} device={device} />
      <WallLabel artwork={artwork} artist={artist} />
      {duplicates.length ? (
        <Text style={shared.muted}>Also held as: {duplicates.map((d) => `${d.artwork.title} (${d.artwork.source})`).join('; ')}</Text>
      ) : null}
    </>
  );
}

function Candidates({ candidates, settings, device }: { candidates: { artwork: Artwork; artist: Artist | null }[] } & Pick<ArtworkProps, 'settings' | 'device'>) {
  return (
    <>
      <Text style={shared.eyebrow}>Not sure</Text>
      <Text style={shared.title}>Not sure. Is it one of these?</Text>
      {candidates.map((c) => (
        <View key={c.artwork.id} style={styles.candidate}>
          <HungImage artwork={c.artwork} settings={settings} device={device} />
          <WallLabel artwork={c.artwork} artist={c.artist} />
        </View>
      ))}
    </>
  );
}

const TIPS: { icon: 'crop-outline' | 'sunny-outline' | 'phone-portrait-outline'; text: string }[] = [
  { icon: 'crop-outline', text: 'Fill the frame with the whole artwork' },
  { icon: 'sunny-outline', text: 'Step aside from glare and reflections' },
  { icon: 'phone-portrait-outline', text: 'Hold the phone straight and steady' },
];

function NoMatch() {
  return (
    <View style={styles.noMatch}>
      <Ionicons name="search-outline" size={44} color={colors.muted} />
      <Text style={[shared.title, styles.centered]}>No match</Text>
      <Text style={[shared.body, styles.centered]}>This artwork isn’t in the ArtLens collection yet, or the photo was unclear.</Text>
      <View style={styles.tips}>
        {TIPS.map((tip) => (
          <View key={tip.text} style={styles.tip}>
            <Ionicons name={tip.icon} size={20} color={colors.accent} />
            <Text style={shared.body}>{tip.text}</Text>
          </View>
        ))}
      </View>
    </View>
  );
}

export function ResultScreen({ result, settings, device = {}, onDone }: ResultScreenProps) {
  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <ScrollView contentContainerStyle={shared.content}>
        {result.status === 'match' ? (
          <Match artwork={result.artwork} artist={result.artist} settings={settings} device={device} duplicates={result.duplicates} />
        ) : null}
        {result.status === 'candidates' ? <Candidates candidates={result.candidates} settings={settings} device={device} /> : null}
        {result.status === 'no_match' ? <NoMatch /> : null}
      </ScrollView>
      <View style={styles.footer}>
        <Button label="Scan another" icon="scan-outline" onPress={onDone} />
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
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
    position: 'absolute',
    right: space.lg + space.sm,
    bottom: space.lg + space.sm,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: 'rgba(255,255,255,0.92)',
    paddingVertical: 6,
    paddingHorizontal: 10,
    borderRadius: radius.pill,
  },
  fullSizeText: { fontSize: 13, fontWeight: '600', color: colors.ink },
  label: { backgroundColor: colors.surface, borderRadius: radius.md, padding: space.lg, gap: 6, borderWidth: 1, borderColor: colors.line },
  artist: { fontFamily: fonts.serif, fontSize: 18, color: colors.ink, fontStyle: 'italic' },
  rule: { height: 1, backgroundColor: colors.line, marginVertical: space.sm },
  source: { fontSize: 14, fontWeight: '700', color: colors.ink },
  credit: { fontSize: 13, lineHeight: 19, color: colors.muted },
  museumLink: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  candidate: { gap: space.md, marginBottom: space.lg },
  noMatch: { alignItems: 'center', gap: space.md, paddingTop: space.xxl },
  centered: { textAlign: 'center' },
  tips: { alignSelf: 'stretch', gap: space.md, marginTop: space.lg, backgroundColor: colors.surface, borderRadius: radius.md, padding: space.lg },
  tip: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  footer: { paddingHorizontal: space.xl, paddingTop: space.md, paddingBottom: space.md, borderTopWidth: 1, borderTopColor: colors.line, backgroundColor: colors.wall },
});
