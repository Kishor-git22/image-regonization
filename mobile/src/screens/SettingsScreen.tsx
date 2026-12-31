import Ionicons from '@expo/vector-icons/Ionicons';
import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { exampleApiUrl, type Settings, validateSettings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';
import { DeleteSentPhoto } from './DeleteSentPhoto';
import { ErrorReports } from './ErrorReports';

interface SettingsScreenProps {
  initial: Settings | null;
  onSave: (settings: Settings) => Promise<void>;
  /** Development builds only: open the result screen with sample results. */
  onPreviewResults?: () => void;
}

export function SettingsScreen({ initial, onSave, onPreviewResults }: SettingsScreenProps) {
  const [apiUrl, setApiUrl] = useState(initial?.apiUrl ?? '');
  const [apiKey, setApiKey] = useState(initial?.apiKey ?? '');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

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

  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={[shared.content, styles.content]} keyboardShouldPersistTaps="handled">
          <Text style={shared.eyebrow}>ArtLens</Text>
          <Text style={shared.title}>Connect to ArtLens</Text>
          <Text style={[shared.body, styles.lead]}>Enter the address of the ArtLens API on your network, and its key.</Text>

          <View style={styles.card}>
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
            <Text style={styles.help}>The Mac’s Wi-Fi address and port, as shown when the API starts.</Text>

            <Text style={[styles.label, styles.spaced]}>API key</Text>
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
              <Text style={styles.help}>Kept in this phone’s secure storage, never shared.</Text>
            </View>
          </View>

          {error ? (
            <View accessible accessibilityRole="alert" style={styles.error}>
              <Ionicons name="alert-circle-outline" size={20} color={colors.error} />
              <Text style={[shared.error, styles.errorText]}>{error}</Text>
            </View>
          ) : null}

          <Button label={saving ? 'Saving…' : 'Save'} onPress={save} loading={saving} />
          {initial ? <DeleteSentPhoto settings={initial} /> : null}
          <ErrorReports />
          {__DEV__ && onPreviewResults ? <Button label="Preview result screens" variant="quiet" icon="eye-outline" onPress={onPreviewResults} /> : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  content: { paddingTop: space.xxl },
  lead: { color: colors.muted },
  card: { backgroundColor: colors.surface, borderRadius: radius.md, padding: space.lg, borderWidth: 1, borderColor: colors.line },
  label: { color: colors.ink, fontSize: 15, fontWeight: '600', marginBottom: space.sm },
  spaced: { marginTop: space.lg },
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
