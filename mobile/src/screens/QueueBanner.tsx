import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { ScanResult } from '../api';
import type { Finished } from '../queue';

interface QueueBannerProps {
  waiting: number;
  ready: Finished[];
  onOpen: (id: string, result: ScanResult) => void;
}

function title(result: ScanResult): string {
  if (result.status === 'match') return result.artwork.title;
  if (result.status === 'candidates') return 'Not sure: tap to choose';
  return 'No match';
}

/** Scans waiting for signal, and saved scans that have now finished. */
export function QueueBanner({ waiting, ready, onOpen }: QueueBannerProps) {
  if (!waiting && !ready.length) return null;
  return (
    <View style={styles.banner} accessibilityLiveRegion="polite">
      {waiting ? (
        <Text style={styles.text}>
          {waiting === 1 ? '1 scan is' : `${waiting} scans are`} waiting for signal
        </Text>
      ) : null}
      {ready.map((item) => (
        <Pressable key={item.id} accessibilityRole="button" onPress={() => onOpen(item.id, item.result)}>
          <Text style={styles.ready}>Ready: {title(item.result)}</Text>
        </Pressable>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  banner: { position: 'absolute', top: 56, left: 16, right: 16, backgroundColor: 'rgba(0,0,0,0.75)', borderRadius: 10, padding: 12, gap: 6 },
  text: { color: '#ffffff', fontSize: 14 },
  ready: { color: '#93c5fd', fontSize: 15, fontWeight: '600', paddingVertical: 4 },
});
