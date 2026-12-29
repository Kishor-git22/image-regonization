import Ionicons from '@expo/vector-icons/Ionicons';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { ScanResult } from '../api';
import type { Finished } from '../queue';
import { colors, radius, space } from '../theme';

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
        <View style={styles.row}>
          <Ionicons name="cloud-offline-outline" size={18} color={colors.muted} />
          <Text style={styles.text}>{waiting === 1 ? '1 scan is' : `${waiting} scans are`} waiting for signal</Text>
        </View>
      ) : null}
      {ready.map((item) => (
        <Pressable key={item.id} accessibilityRole="button" onPress={() => onOpen(item.id, item.result)} style={styles.row} hitSlop={6}>
          <Ionicons name="checkmark-circle" size={18} color={colors.success} />
          <Text style={styles.ready} numberOfLines={1}>
            Ready: {title(item.result)}
          </Text>
          <Ionicons name="chevron-forward" size={16} color={colors.muted} />
        </Pressable>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  banner: { backgroundColor: colors.wall, borderRadius: radius.md, paddingVertical: space.sm, paddingHorizontal: space.md, gap: space.xs },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingVertical: 6 },
  text: { flex: 1, color: colors.ink, fontSize: 14 },
  ready: { flex: 1, color: colors.ink, fontSize: 15, fontWeight: '600' },
});
