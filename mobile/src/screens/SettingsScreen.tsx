import { useState } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { type Settings, validateSettings } from '../settings';
import { colors, styles as shared } from '../theme';

interface SettingsScreenProps {
  initial: Settings | null;
  onSave: (settings: Settings) => Promise<void>;
}

export function SettingsScreen({ initial, onSave }: SettingsScreenProps) {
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
    <View style={shared.screen}>
      <Text style={shared.title}>Connect to ArtLens</Text>
      <Text style={shared.body}>Enter the address of the ArtLens API on your network, and its key.</Text>
      <Text style={styles.label}>API address</Text>
      <TextInput
        accessibilityLabel="API address"
        style={styles.input}
        value={apiUrl}
        onChangeText={setApiUrl}
        placeholder="http://192.168.1.20:8000"
        placeholderTextColor={colors.muted}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
      />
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
      {error ? (
        <Text accessibilityRole="alert" style={shared.error}>
          {error}
        </Text>
      ) : null}
      <Pressable accessibilityRole="button" style={shared.button} onPress={save} disabled={saving}>
        <Text style={shared.buttonText}>{saving ? 'Saving…' : 'Save'}</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  label: { color: colors.text, fontSize: 15, fontWeight: '600', marginTop: 16, marginBottom: 6 },
  input: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    padding: 12,
    fontSize: 16,
    color: colors.text,
  },
});
