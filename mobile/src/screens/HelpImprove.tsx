import Ionicons from '@expo/vector-icons/Ionicons';
import { useEffect, useState } from 'react';
import { AccessibilityInfo, Image, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { ScanError } from '../api';
import { MAX_NAME, type Sent, deletePhoto, formatDay, photosWanted, sendPhoto } from '../contributions';
import type { Photo } from '../photo';
import type { Settings } from '../settings';
import { colors, fonts, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';

/** What the visitor agrees to. Keep it the same as in website/scan.html. */
function consentPoints(keepDays: number): { head: string; text: string }[] {
  return [
    {
      head: 'What we keep:',
      text: "this one photo, the day, and the artwork's name if you give it. The location and other hidden details are removed first. We don't keep who sent it with the photo.",
    },
    { head: 'Why:', text: "to find out why it wasn't recognised, and to test and train ArtLens." },
    { head: 'Who sees it:', text: 'only the owner of ArtLens.' },
    { head: 'How long:', text: `${keepDays} days, then it is deleted by itself.` },
    { head: 'Delete it sooner:', text: 'you get a code that deletes it at any time. What ArtLens has already learned from it stays.' },
  ];
}

function messageOf(failure: unknown): string {
  return failure instanceof ScanError ? failure.message : 'Something went wrong. Please try again.';
}

/**
 * "Help improve ArtLens" on the no-match page (#494). Shows nothing unless the server takes photos,
 * and sends nothing until the visitor has read what happens to the photo and agreed, every time.
 */
export function HelpImprove({ photo, settings, onSending }: { photo: Photo; settings: Settings; onSending: (sending: boolean) => void }) {
  const [keepDays, setKeepDays] = useState<number | null>(null);
  const [asking, setAsking] = useState(false);
  const [name, setName] = useState('');
  const [unknown, setUnknown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<Sent | null>(null);
  const [deleted, setDeleted] = useState(false);

  useEffect(() => {
    let left = false;
    void photosWanted(settings).then((days) => {
      if (!left) setKeepDays(days);
    });
    return () => {
      left = true;
    };
  }, [settings]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (failure: unknown) {
      setError(messageOf(failure));
      AccessibilityInfo.announceForAccessibility(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }

  const send = () =>
    run(async () => {
      // The page must stay until the answer: it brings the only copy of the code.
      onSending(true);
      try {
        setSent(await sendPhoto(photo, unknown ? null : name, settings));
      } finally {
        onSending(false);
      }
      AccessibilityInfo.announceForAccessibility('Thank you. Your photo is sent.');
    });
  const remove = (code: string) =>
    run(async () => {
      await deletePhoto(code, settings);
      setDeleted(true);
      AccessibilityInfo.announceForAccessibility('Your photo is deleted.');
    });

  if (deleted) return <Text style={shared.body}>Your photo is deleted.</Text>;
  if (sent) {
    return (
      <View style={styles.card}>
        <Text style={shared.heading} accessibilityRole="header">
          Thank you
        </Text>
        <Text style={shared.body}>Your photo is deleted on {formatDay(sent.deleteOn)}. To delete it sooner, use this code in Settings:</Text>
        <Text testID="sent-code" selectable style={styles.code}>
          {sent.code}
        </Text>
        <Text style={shared.muted}>The code is shown only now. Write it down or take a screenshot.</Text>
        <Problem text={error} />
        <Button label="Delete my photo now" variant="secondary" loading={busy} onPress={() => void remove(sent.code)} />
      </View>
    );
  }
  if (keepDays === null) return null;
  if (!asking) {
    return (
      <View style={styles.offer}>
        <Text style={[shared.muted, styles.centered]}>You can send us this photo, so we can find out why it wasn&apos;t recognised.</Text>
        <Button label="Help improve ArtLens" variant="secondary" icon="heart-outline" onPress={() => setAsking(true)} />
      </View>
    );
  }
  return (
    <View style={styles.card}>
      <Text style={shared.heading} accessibilityRole="header">
        Send this photo to ArtLens?
      </Text>
      <Image source={{ uri: photo.uri }} style={styles.photo} resizeMode="contain" accessibilityLabel="The photo you just took" />
      {consentPoints(keepDays).map((point) => (
        <Text key={point.head} style={shared.body}>
          <Text style={styles.strong}>{point.head}</Text> {point.text}
        </Text>
      ))}
      <Text style={shared.body}>Please don&apos;t send photos that show people. We delete them.</Text>
      <Text style={styles.strong}>What is the artwork called?</Text>
      <TextInput
        accessibilityLabel="What is the artwork called?"
        style={[styles.input, unknown && styles.off]}
        value={name}
        onChangeText={setName}
        editable={!unknown && !busy}
        maxLength={MAX_NAME}
      />
      <Pressable
        accessibilityRole="checkbox"
        accessibilityLabel="I don't know"
        accessibilityState={{ checked: unknown, disabled: busy }}
        disabled={busy}
        onPress={() => setUnknown((value) => !value)}
        style={styles.check}
        hitSlop={8}
      >
        <Ionicons name={unknown ? 'checkbox' : 'square-outline'} size={24} color={colors.accent} />
        <Text style={shared.body}>I don&apos;t know</Text>
      </Pressable>
      <Problem text={error} />
      <Button label="I agree, send this photo" loading={busy} disabled={!unknown && name.trim() === ''} onPress={() => void send()} />
      <Button
        label="Don't send"
        variant="quiet"
        disabled={busy}
        onPress={() => {
          setAsking(false);
          setError(null);
        }}
      />
    </View>
  );
}

export function Problem({ text }: { text: string | null }) {
  return text ? (
    <Text style={shared.error} accessibilityRole="alert">
      {text}
    </Text>
  ) : null;
}

const styles = StyleSheet.create({
  offer: { alignSelf: 'stretch', gap: space.md, marginTop: space.lg },
  centered: { textAlign: 'center' },
  card: { alignSelf: 'stretch', gap: space.md, marginTop: space.lg, padding: space.lg, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  photo: { width: '100%', height: 200, borderRadius: radius.sm, backgroundColor: colors.wall },
  strong: { fontSize: 16, fontWeight: '700', color: colors.ink },
  input: { borderWidth: 1, borderColor: colors.muted, borderRadius: radius.sm, padding: space.md, fontSize: 16, color: colors.ink, backgroundColor: colors.wall },
  off: { opacity: 0.5 },
  check: { flexDirection: 'row', alignItems: 'center', gap: space.sm, minHeight: 44 },
  code: { fontFamily: fonts.serif, fontSize: 20, lineHeight: 28, color: colors.ink, padding: space.md, borderRadius: radius.sm, backgroundColor: colors.wall },
});
