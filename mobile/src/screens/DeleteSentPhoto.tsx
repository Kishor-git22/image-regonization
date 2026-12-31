import { useState } from 'react';
import { AccessibilityInfo, StyleSheet, Text, TextInput, View } from 'react-native';

import { ScanError } from '../api';
import { deletePhoto } from '../contributions';
import type { Settings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { Problem } from './HelpImprove';

/** In Settings: delete a photo sent with "Help improve ArtLens" (#494), with the code it came with. */
export function DeleteSentPhoto({ settings }: { settings: Settings }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleted, setDeleted] = useState(false);

  async function remove() {
    setBusy(true);
    setError(null);
    setDeleted(false);
    try {
      await deletePhoto(code, settings);
      setDeleted(true);
      setCode('');
      AccessibilityInfo.announceForAccessibility('Your photo is deleted.'); // iOS has no live regions
    } catch (failure: unknown) {
      const message = failure instanceof ScanError ? failure.message : 'Something went wrong. Please try again.';
      setError(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={styles.card}>
      <Text style={styles.label}>Photos you sent</Text>
      <Text style={shared.muted}>Did you send a photo with Help improve ArtLens? Delete it with its code.</Text>
      <TextInput
        accessibilityLabel="Code of the photo"
        style={styles.input}
        value={code}
        onChangeText={setCode}
        autoCapitalize="characters"
        autoCorrect={false}
        maxLength={64}
      />
      <Problem text={error} />
      {deleted ? (
        <Text style={shared.body}>Your photo is deleted.</Text>
      ) : null}
      <Button label="Delete photo" variant="secondary" loading={busy} disabled={code.trim() === ''} onPress={remove} />
    </View>
  );
}

const styles = StyleSheet.create({
  card: { gap: space.md, padding: space.lg, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  label: { fontSize: 15, fontWeight: '600', color: colors.ink },
  input: { borderWidth: 1, borderColor: colors.line, borderRadius: radius.sm, padding: space.md, fontSize: 16, color: colors.ink, backgroundColor: colors.wall },
});
