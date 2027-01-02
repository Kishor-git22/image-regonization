import Ionicons from '@expo/vector-icons/Ionicons';
import { useCallback } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { features } from '../features';
import { type EventStatus, type Gallery, type GalleryEvent, eventStatus, fetchEvents, formatRange, localDate } from '../galleries';
import type { Settings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { useKept } from '../useKept';

interface GalleryScreenProps {
  settings: Settings;
  gallery: Gallery;
  onBack: () => void;
  /** Opens the upload screen for an event; without it the page is read-only. */
  onUpload?: (event: GalleryEvent) => void;
  /** For tests: the phone's date as YYYY-MM-DD. */
  today?: string;
}

const LABELS: Record<EventStatus, string> = { 'on-now': 'On now', upcoming: 'Upcoming', past: 'Past' };
const ORDER: EventStatus[] = ['on-now', 'upcoming', 'past'];

/** Events grouped as On now, Upcoming, Past; past events newest first. */
export function groupEvents(events: GalleryEvent[], today: string): { status: EventStatus; events: GalleryEvent[] }[] {
  return ORDER.map((status) => {
    const matching = events.filter((event) => eventStatus(event, today) === status);
    const sorted = [...matching].sort((a, b) => (status === 'past' ? b.startsOn.localeCompare(a.startsOn) : a.startsOn.localeCompare(b.startsOn)));
    return { status, events: sorted };
  }).filter((group) => group.events.length > 0);
}

export function GalleryScreen({ settings, gallery, onBack, onUpload, today = localDate() }: GalleryScreenProps) {
  const { data: events, error, retry } = useKept(
    settings,
    `events-${gallery.id}`,
    useCallback(() => fetchEvents(settings, gallery.id), [settings, gallery.id]),
  );

  const upload = features.galleryUploads ? onUpload : undefined;

  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <View style={styles.header}>
        <Pressable accessibilityRole="button" accessibilityLabel="Back to the map" onPress={onBack} hitSlop={8} style={styles.back}>
          <Ionicons name="chevron-back" size={24} color={colors.ink} />
        </Pressable>
        <Text style={shared.eyebrow}>{gallery.city}</Text>
      </View>
      <ScrollView contentContainerStyle={shared.content}>
        <Text style={shared.title} accessibilityRole="header">
          {gallery.name}
        </Text>
        {!events && !error ? <ActivityIndicator color={colors.accent} accessibilityLabel="Loading events" /> : null}
        {error ? (
          <View style={styles.errorBox} accessible accessibilityRole="alert">
            <Text style={shared.error}>{error}</Text>
            <Button label="Try again" variant="secondary" icon="refresh" onPress={retry} />
          </View>
        ) : null}
        {events?.length === 0 ? <Text style={shared.muted}>No events yet. Check back for the next weekend show.</Text> : null}
        {events
          ? groupEvents(events, today).map((group) => (
              <View key={group.status} style={styles.group}>
                <Text style={shared.eyebrow}>{LABELS[group.status]}</Text>
                {group.events.map((event) => (
                  <EventCard key={event.id} event={event} status={group.status} onUpload={upload && group.status !== 'past' ? () => upload(event) : undefined} />
                ))}
              </View>
            ))
          : null}
      </ScrollView>
    </SafeAreaView>
  );
}

function EventCard({ event, status, onUpload }: { event: GalleryEvent; status: EventStatus; onUpload?: () => void }) {
  const past = status === 'past';
  return (
    <View testID={`event-${event.id}`} style={[styles.card, status === 'on-now' && styles.cardNow, past && styles.cardPast]}>
      <View style={styles.cardTop}>
        <Text style={[shared.heading, styles.cardName, past && styles.pastText]}>{event.name}</Text>
        <Text style={[styles.badge, styles[`badge_${status}`]]}>{LABELS[status]}</Text>
      </View>
      <View style={styles.dates}>
        <Ionicons name="calendar-outline" size={16} color={colors.muted} />
        <Text style={shared.muted}>{formatRange(event)}</Text>
      </View>
      {event.description ? <Text style={[shared.body, past && styles.pastText]}>{event.description}</Text> : null}
      {event.artworkCount > 0 ? (
        <Text style={shared.muted}>
          {event.artworkCount} {event.artworkCount === 1 ? 'artwork' : 'artworks'}
        </Text>
      ) : null}
      {onUpload ? <Button label="Add artworks" icon="images-outline" variant="secondary" onPress={onUpload} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm },
  back: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center', marginLeft: -space.sm },
  errorBox: { gap: space.md, padding: space.lg, borderRadius: radius.md, backgroundColor: colors.errorSoft },
  group: { gap: space.md },
  card: {
    gap: space.sm,
    padding: space.lg,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.line,
  },
  cardNow: { borderColor: colors.accent, borderWidth: 2 },
  cardPast: { backgroundColor: colors.wall },
  pastText: { color: colors.muted },
  cardTop: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: space.md, flexWrap: 'wrap' },
  cardName: { flexShrink: 1 },
  dates: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  badge: { fontSize: 12, fontWeight: '700', paddingVertical: 3, paddingHorizontal: space.sm, borderRadius: radius.pill, overflow: 'hidden' },
  'badge_on-now': { color: colors.onAccent, backgroundColor: colors.accent },
  badge_upcoming: { color: colors.success, backgroundColor: '#E3EFE6' },
  badge_past: { color: colors.muted, backgroundColor: colors.line },
});
