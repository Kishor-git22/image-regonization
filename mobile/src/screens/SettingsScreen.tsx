import Ionicons from '@expo/vector-icons/Ionicons';
import { useEffect, useState } from 'react';
import { AccessibilityInfo, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { fetchGalleries } from '../galleries';
import { exampleApiUrl, type Settings, validateSettings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { DeleteSentPhoto } from './DeleteSentPhoto';
import { ErrorReports } from './ErrorReports';

interface SettingsScreenProps {
  initial: Settings | null;
  onSave: (settings: Settings) => Promise<void>;
  /** Back to the camera; left out before the app is set up, when there is no page to go back to. */
  onBack?: () => void;
  /** Development builds only: open the result screen with sample results. */
  onPreviewResults?: () => void;
}

const STATUS = {
  none: 'Not connected yet. Enter the address and key of your ArtLens server.',
  checking: 'Checking the connection…',
  connected: 'Connected to ArtLens.',
  failed: 'Could not connect to ArtLens. Check your internet, or try again later. If you use your own server, check it under Advanced.',
};

export function SettingsScreen({ initial, onSave, onBack, onPreviewResults }: SettingsScreenProps) {
  // Only what was typed: a key the app renews meanwhile is never overwritten by the old one.
  const [typedUrl, setApiUrl] = useState<string | null>(null);
  const [typedKey, setApiKey] = useState<string | null>(null);
  const apiUrl = typedUrl ?? initial?.apiUrl ?? '';
  const apiKey = typedKey ?? initial?.apiKey ?? '';
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [connection, setConnection] = useState<keyof typeof STATUS>(initial ? 'checking' : 'none');
  // The server's fields: open at the top until the app is set up, then closed at the end of the page.
  const [open, setOpen] = useState(!initial);
  const [attempt, setAttempt] = useState(0);

  // Ask the server for something small that needs the key, so a refused key shows here too.
  useEffect(() => {
    if (!initial) return;
    let live = true;
    fetchGalleries(initial).then(
      () => live && setConnection('connected'),
      () => live && setConnection('failed'),
    );
    return () => {
      live = false;
    };
  }, [initial, attempt]);

  // Live regions do nothing on an iPhone.
  useEffect(() => {
    if (Platform.OS === 'ios' && (connection === 'connected' || connection === 'failed')) AccessibilityInfo.announceForAccessibility(STATUS[connection]);
  }, [connection]);

  function tryAgain() {
    setConnection('checking');
    setAttempt((before) => before + 1);
  }

  async function save() {
    const checked = validateSettings(apiUrl, apiKey);
    if ('error' in checked) {
      setError(checked.error);
      return;
    }
    setError(null);
    setSaving(true);
    try {
      await onSave(checked);
    } catch {
      setError('Could not save the settings on this phone. Try again.');
    } finally {
      setSaving(false);
    }
  }

  const advanced = (
    <View style={styles.card}>
      <Pressable accessibilityRole="button" accessibilityLabel="Advanced" accessibilityState={{ expanded: open }} onPress={() => setOpen(!open)} style={styles.toggle}>
        <Text style={styles.toggleText}>Advanced</Text>
        <Ionicons name={open ? 'chevron-up' : 'chevron-down'} size={20} color={colors.ink} />
      </Pressable>
      {open ? (
        <View style={styles.fields}>
          <Text style={shared.muted}>Only for people who run their own ArtLens server.</Text>
          <View>
            <Text style={styles.label}>API address</Text>
            <TextInput
              accessibilityLabel="API address"
              style={styles.input}
              value={apiUrl}
              onChangeText={setApiUrl}
              placeholder={exampleApiUrl()}
              placeholderTextColor={colors.muted}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
            />
            <Text style={styles.help}>The address of your server, with its port if it has one.</Text>
          </View>
          <View>
            <Text style={styles.label}>API key</Text>
            <TextInput
              accessibilityLabel="API key"
              style={styles.input}
              value={apiKey}
              onChangeText={setApiKey}
              secureTextEntry
              autoCapitalize="none"
              autoCorrect={false}
            />
            <View style={styles.secure}>
              <Ionicons name="lock-closed-outline" size={14} color={colors.muted} />
              <Text style={[styles.help, styles.fill]}>Kept in this phone’s secure storage, never shared.</Text>
            </View>
          </View>
          {error ? (
            <View accessible accessibilityRole="alert" style={styles.error}>
              <Ionicons name="alert-circle-outline" size={20} color={colors.error} />
              <Text style={[shared.error, styles.errorText]}>{error}</Text>
            </View>
          ) : null}
          <Button label={saving ? 'Saving…' : 'Save'} onPress={save} loading={saving} />
        </View>
      ) : null}
    </View>
  );

  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <View style={[styles.header, !onBack && [shared.column, styles.headerAlone]]}>
        {onBack ? (
          <Pressable accessibilityRole="button" accessibilityLabel="Back to the camera" onPress={onBack} style={styles.back}>
            <Ionicons name="chevron-back" size={24} color={colors.ink} />
          </Pressable>
        ) : null}
        <Text style={shared.eyebrow}>ArtLens</Text>
      </View>
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={shared.content} keyboardShouldPersistTaps="handled">
          <Text style={shared.title} accessibilityRole="header">
            Settings
          </Text>
          <Text style={[shared.body, styles.lead]} accessibilityLiveRegion="polite">
            {STATUS[connection]}
          </Text>
          {connection === 'failed' ? <Button label="Try again" variant="secondary" icon="refresh" onPress={tryAgain} /> : null}
          {initial ? null : advanced}
          {initial ? <DeleteSentPhoto settings={initial} /> : null}
          <ErrorReports />
          {initial ? advanced : null}
          {__DEV__ && onPreviewResults ? <Button label="Preview result screens" variant="quiet" icon="eye-outline" onPress={onPreviewResults} /> : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm },
  headerAlone: { paddingHorizontal: space.xl, paddingTop: space.xl },
  back: { width: 48, height: 48, alignItems: 'center', justifyContent: 'center', marginLeft: -space.md },
  lead: { color: colors.muted },
  card: { backgroundColor: colors.surface, borderRadius: radius.md, paddingHorizontal: space.lg, borderWidth: 1, borderColor: colors.line },
  toggle: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.md, minHeight: 56 },
  toggleText: { flexShrink: 1, color: colors.ink, fontSize: 15, fontWeight: '600' },
  fields: { gap: space.lg, paddingBottom: space.lg },
  label: { color: colors.ink, fontSize: 15, fontWeight: '600', marginBottom: space.sm },
  input: {
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.wall,
    borderRadius: radius.sm,
    paddingVertical: space.md,
    paddingHorizontal: space.md,
    fontSize: 16,
    color: colors.ink,
  },
  help: { color: colors.muted, fontSize: 13, lineHeight: 18, marginTop: 6 },
  secure: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  error: { flexDirection: 'row', gap: space.sm, alignItems: 'flex-start', backgroundColor: colors.errorSoft, borderRadius: radius.md, padding: space.md },
  errorText: { flex: 1, marginTop: 0 },
});
