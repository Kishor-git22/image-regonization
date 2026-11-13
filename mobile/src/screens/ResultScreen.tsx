import { useState } from 'react';
import { Image, Linking, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { Artist, Artwork, ScanResult } from '../api';
import { offersFullSize, resultImage } from '../images';
import type { Settings } from '../settings';
import { styles as shared } from '../theme';

interface ResultScreenProps {
  result: ScanResult;
  settings: Settings;
  device?: Record<string, string>;
  onDone: () => void;
}

interface ArtworkDetailsProps {
  artwork: Artwork;
  artist: Artist | null;
  settings: Settings;
  device: Record<string, string>;
}

function ArtworkDetails({ artwork, artist, settings, device }: ArtworkDetailsProps) {
  const sourceUrl = artwork.sourceUrl;
  const [full, setFull] = useState(false);
  return (
    <View style={styles.card}>
      <Image accessibilityLabel={artwork.title} source={resultImage(settings, artwork, device, full)} style={styles.image} resizeMode="contain" />
      {offersFullSize() && !full ? (
        <Pressable accessibilityRole="button" onPress={() => setFull(true)}>
          <Text style={shared.link}>View full size</Text>
        </Pressable>
      ) : null}
      <Text style={shared.title}>{artwork.title}</Text>
      {artist ? <Text style={shared.body}>{artist.life ? `${artist.name} (${artist.life})` : artist.name}</Text> : null}
      {artwork.date ? <Text style={shared.muted}>{artwork.date}</Text> : null}
      {artwork.medium ? <Text style={shared.muted}>{artwork.medium}</Text> : null}
      <Text style={styles.credit}>
        {artwork.source}
        {artwork.creditLine ? ` · ${artwork.creditLine}` : ''}
      </Text>
      {sourceUrl ? (
        <Pressable accessibilityRole="link" onPress={() => Linking.openURL(sourceUrl)}>
          <Text style={shared.link}>View at the museum</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

export function ResultScreen({ result, settings, device = {}, onDone }: ResultScreenProps) {
  return (
    <ScrollView contentContainerStyle={shared.screen}>
      {result.status === 'match' ? (
        <>
          <ArtworkDetails artwork={result.artwork} artist={result.artist} settings={settings} device={device} />
          {result.duplicates.length ? (
            <Text style={shared.muted}>
              Also held as: {result.duplicates.map((d) => `${d.artwork.title} (${d.artwork.source})`).join('; ')}
            </Text>
          ) : null}
        </>
      ) : null}
      {result.status === 'candidates' ? (
        <>
          <Text style={shared.title}>Not sure. Is it one of these?</Text>
          {result.candidates.map((c) => (
            <ArtworkDetails key={c.artwork.id} artwork={c.artwork} artist={c.artist} settings={settings} device={device} />
          ))}
        </>
      ) : null}
      {result.status === 'no_match' ? (
        <>
          <Text style={shared.title}>No match</Text>
          <Text style={shared.body}>
            This artwork is not in the ArtLens catalog, or the photo was unclear. Try again with the whole artwork in view.
          </Text>
        </>
      ) : null}
      <Pressable accessibilityRole="button" style={shared.button} onPress={onDone}>
        <Text style={shared.buttonText}>Scan another</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  card: { marginBottom: 24, gap: 4 },
  image: { width: '100%', aspectRatio: 1, backgroundColor: '#f3f3f3', marginBottom: 12, borderRadius: 8 },
  credit: { fontSize: 13, color: '#444444', marginTop: 8 },
});
