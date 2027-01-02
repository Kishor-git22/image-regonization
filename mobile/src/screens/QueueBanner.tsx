import Ionicons from '@expo/vector-icons/Ionicons';
import { Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';

import type { ScanResult } from '../api';
import type { Finished } from '../queue';
import { colors, radius, space, styles as shared } from '../theme';

interface QueueBannerProps {
  waiting: number;
  ready: Pick<Finished, 'id' | 'result'>[];
  /** Waiting scans given up without an answer; the message stays until it is tapped. */
  lost?: number;
  onLostSeen?: () => void;
  onOpen: (id: string, result: ScanResult) => void;
  /** Puts an answer away unopened; without it there is no button for that. */
  onDismiss?: (id: string) => void;
}

/** Answers now outlive the app, so more can pile up than the camera view has room for. */
export const MAX_SHOWN = 3;
/** From this text size on, one answer at a time leaves room for the camera. */
const LARGE_TEXT_SCALE = 1.3;

function title(result: ScanResult): string {
  if (result.status === 'match') return result.artwork.title;
  if (result.status === 'candidates') return 'Not sure: tap to choose';
  return 'No match';
}

/** Scans waiting for signal, and saved scans that have now finished. */
export function QueueBanner({ waiting, ready, lost = 0, onLostSeen, onOpen, onDismiss }: QueueBannerProps) {
  const shown = useWindowDimensions().fontScale >= LARGE_TEXT_SCALE ? 1 : MAX_SHOWN;
  if (!waiting && !ready.length && !lost) return null;
  return (
    <View testID="queue-banner" style={[shared.column, styles.banner]} accessibilityLiveRegion="polite">
      {waiting ? (
        <View style={styles.row}>
          <Ionicons name="cloud-offline-outline" size={18} color={colors.muted} />
          <Text style={styles.text}>{waiting === 1 ? '1 scan is' : `${waiting} scans are`} waiting for signal</Text>
        </View>
      ) : null}
      {lost ? (
        <Pressable accessibilityRole="button" accessibilityHint="Closes this message" onPress={onLostSeen} style={[styles.row, styles.tappable]}>
          <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
          <Text style={styles.text}>
            {lost === 1 ? '1 saved scan got no answer. Please scan it again.' : `${lost} saved scans got no answer. Please scan them again.`}
          </Text>
          <Ionicons name="close" size={16} color={colors.muted} />
        </Pressable>
      ) : null}
      {ready.slice(0, shown).map((item) => (
        <View key={item.id} style={styles.answer}>
          <Pressable accessibilityRole="button" onPress={() => onOpen(item.id, item.result)} style={[styles.row, styles.tappable, styles.open]}>
            <Ionicons name="checkmark-circle" size={18} color={colors.success} />
            <Text style={styles.ready} numberOfLines={1}>
              Ready: {title(item.result)}
            </Text>
            {onDismiss ? null : <Ionicons name="chevron-forward" size={16} color={colors.muted} />}
          </Pressable>
          {onDismiss ? (
            <Pressable accessibilityRole="button" accessibilityLabel={`Dismiss ${title(item.result)}`} onPress={() => onDismiss(item.id)} style={styles.dismiss}>
              <Ionicons name="close" size={16} color={colors.muted} />
            </Pressable>
          ) : null}
        </View>
      ))}
      {ready.length > shown ? <Text style={styles.more}>{ready.length - shown} more ready</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  banner: { backgroundColor: colors.wall, borderRadius: radius.md, paddingVertical: space.sm, paddingHorizontal: space.md, gap: space.xs },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingVertical: 6 },
  tappable: { minHeight: 48 },
  answer: { flexDirection: 'row', alignItems: 'center' },
  open: { flex: 1 },
  // Reaches into the banner's padding, so the title keeps its room.
  dismiss: { width: 48, height: 48, marginRight: -space.md, alignItems: 'center', justifyContent: 'center' },
  text: { flex: 1, color: colors.ink, fontSize: 14 },
  more: { color: colors.muted, fontSize: 14 },
  ready: { flex: 1, color: colors.ink, fontSize: 15, fontWeight: '600' },
});
