import Ionicons from '@expo/vector-icons/Ionicons';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { features } from '../features';
import { type EventStatus, type Gallery, type GalleryEvent, GalleryError, eventStatus, fetchEvents, formatRange, localDate } from '../galleries';
import type { Settings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';

interface GalleryScreenProps {
  settings: Settings;
  gallery: Gallery;
  onBack: () => void;
  /** Opens the upload screen for an event; without it the page is read-only. */
  onUpload?: (event: GalleryEvent) => void;
  /** For tests: the phone's date as YYYY-MM-DD. */
  today?: string;
}


type Load = { state: 'loading' } | { state: 'error'; message: string } | { state: 'ready'; events: GalleryEvent[] };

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
  const [load, setLoad] = useState<Load>({ state: 'loading' });

  const fetchNow = useCallback(
    () =>
      fetchEvents(settings, gallery.id).then(
        (events): Load => ({ state: 'ready', events }),
        (failure: unknown): Load => ({
          state: 'error',
          message: failure instanceof GalleryError ? failure.message : 'Something went wrong. Please try again.',
        }),
      ),
    [settings, gallery.id],
  );

  useEffect(() => {
    let live = true;
    fetchNow().then((next) => live && setLoad(next));
    return () => {
      live = false;
    };
  }, [fetchNow]);

  function retry() {
    setLoad({ state: 'loading' });
    fetchNow().then(setLoad);
  }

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
        {load.state === 'loading' ? <ActivityIndicator color={colors.accent} accessibilityLabel="Loading events" /> : null}
        {load.state === 'error' ? (
          <View style={styles.errorBox} accessible accessibilityRole="alert">
            <Text style={shared.error}>{load.message}</Text>
            <Button label="Try again" variant="secondary" icon="refresh" onPress={retry} />
          </View>
        ) : null}
        {load.state === 'ready' && load.events.length === 0 ? <Text style={shared.muted}>No events yet. Check back for the next weekend show.</Text> : null}
        {load.state === 'ready'
          ? groupEvents(load.events, today).map((group) => (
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
        <Text style={[shared.heading, past && styles.pastText]}>{event.name}</Text>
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
  cardTop: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: space.md },
  dates: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  badge: { fontSize: 12, fontWeight: '700', paddingVertical: 3, paddingHorizontal: space.sm, borderRadius: radius.pill, overflow: 'hidden' },
  'badge_on-now': { color: colors.onAccent, backgroundColor: colors.accent },
  badge_upcoming: { color: colors.success, backgroundColor: '#E3EFE6' },
  badge_past: { color: colors.muted, backgroundColor: colors.line },
});
