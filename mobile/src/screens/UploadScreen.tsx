import Ionicons from '@expo/vector-icons/Ionicons';
import * as ImagePicker from 'expo-image-picker';
import { useState } from 'react';
import { Image, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import type { GalleryEvent } from '../galleries';
import { type ArtworkDraft, LIMITS, MAX_PHOTOS, UploadError, canSave, emptyDraft, missingFields, uploadArtworks } from '../uploads';
import type { Settings } from '../settings';
import { colors, radius, space, styles as shared } from '../theme';
import { Button } from '../ui/Button';

interface UploadScreenProps {
  settings: Settings;
  galleryName: string;
  event: GalleryEvent;
  onDone: (count: number) => void;
  onBack: () => void;
}

type Field = keyof typeof LIMITS;

const FIELDS: { field: Field; label: string; required?: boolean; multiline?: boolean }[] = [
  { field: 'title', label: 'Title', required: true },
  { field: 'artist', label: 'Artist', required: true },
  { field: 'medium', label: 'Medium', required: true },
  { field: 'year', label: 'Year' },
  { field: 'size', label: 'Size (cm)' },
  { field: 'price', label: 'Price' },
  { field: 'description', label: 'Description', multiline: true },
];

export function UploadScreen({ settings, galleryName, event, onDone, onBack }: UploadScreenProps) {
  const [drafts, setDrafts] = useState<ArtworkDraft[]>([]);
  const [rights, setRights] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const room = MAX_PHOTOS - drafts.length;
  const ready = canSave(drafts, rights);

  async function pick() {
    setError(null);
    const picked = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ['images'],
      allowsMultipleSelection: true,
      selectionLimit: room,
      quality: 1,
      exif: false,
    });
    if (picked.canceled) return;
    const added = picked.assets.slice(0, room).map((asset) => emptyDraft({ uri: asset.uri, width: asset.width, height: asset.height }));
    setDrafts((current) => [...current, ...added].slice(0, MAX_PHOTOS));
  }

  function change(index: number, field: Field, value: string) {
    setDrafts((current) => current.map((draft, at) => (at === index ? { ...draft, [field]: value } : draft)));
  }

  function remove(index: number) {
    setDrafts((current) => current.filter((_, at) => at !== index));
  }

  async function save() {
    setError(null);
    setBusy(true);
    try {
      onDone(await uploadArtworks(settings, event.id, drafts, rights));
    } catch (failure: unknown) {
      setError(failure instanceof UploadError ? failure.message : 'Something went wrong. Nothing was saved; try again.');
    } finally {
      setBusy(false);
    }
  }

  const incomplete = drafts.filter((draft) => missingFields(draft).length > 0).length;
  const status = drafts.length === 0 ? 'Add photos to start.' : incomplete > 0 ? `${incomplete} of ${drafts.length} still need Title, Artist and Medium.` : !rights ? 'Confirm the rights to save.' : `Ready to save ${drafts.length}.`;

  return (
    <SafeAreaView style={shared.screen} edges={['top', 'bottom']}>
      <View style={styles.header}>
        <Pressable accessibilityRole="button" accessibilityLabel="Back to the gallery" onPress={onBack} hitSlop={8} style={styles.back}>
          <Ionicons name="chevron-back" size={24} color={colors.ink} />
        </Pressable>
        <Text style={shared.eyebrow}>{galleryName}</Text>
      </View>
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={shared.content} keyboardShouldPersistTaps="handled">
          <Text style={shared.title} accessibilityRole="header">
            Add artworks
          </Text>
          <Text style={shared.muted}>
            To “{event.name}”. Up to {MAX_PHOTOS} photos at a time; fields marked * are required.
          </Text>
          {drafts.map((draft, index) => (
            <View key={draft.uri + index} testID={`draft-${index}`} style={styles.card}>
              <View style={styles.cardTop}>
                <Image source={{ uri: draft.uri }} style={styles.thumb} accessibilityIgnoresInvertColors />
                <View style={styles.cardTitle}>
                  <Text style={styles.label}>Photo {index + 1}</Text>
                  {missingFields(draft).length ? <Text style={styles.missing}>Needs {missingFields(draft).join(', ')}</Text> : <Text style={styles.done}>✓ Complete</Text>}
                </View>
                <Pressable accessibilityRole="button" accessibilityLabel={`Remove photo ${index + 1}`} onPress={() => remove(index)} hitSlop={8}>
                  <Ionicons name="close-circle" size={24} color={colors.muted} />
                </Pressable>
              </View>
              {FIELDS.map(({ field, label, required, multiline }) => (
                <View key={field} style={styles.field}>
                  <Text style={styles.label}>
                    {label}
                    {required ? ' *' : ''}
                  </Text>
                  <TextInput
                    accessibilityLabel={`${label} for photo ${index + 1}`}
                    value={draft[field]}
                    onChangeText={(value) => change(index, field, value)}
                    maxLength={LIMITS[field]}
                    multiline={multiline}
                    style={[styles.input, multiline && styles.multiline]}
                  />
                </View>
              ))}
            </View>
          ))}
          {room > 0 ? <Button label={drafts.length ? `Add more photos (${room} left)` : 'Choose photos'} variant="secondary" icon="images-outline" onPress={pick} disabled={busy} /> : null}
          <Pressable
            accessibilityRole="checkbox"
            accessibilityState={{ checked: rights }}
            accessibilityLabel="I own the rights to these images, or have permission to share them"
            onPress={() => setRights((value) => !value)}
            style={styles.rights}
          >
            <Ionicons name={rights ? 'checkbox' : 'square-outline'} size={24} color={rights ? colors.accent : colors.muted} />
            <Text style={[shared.body, styles.rightsText]}>I own the rights to these images, or have permission to share them in ArtLens.</Text>
          </Pressable>
          <Text style={shared.muted} accessibilityLiveRegion="polite">
            {status}
          </Text>
          {error ? (
            <Text style={shared.error} accessibilityRole="alert">
              {error}
            </Text>
          ) : null}
          <Button label={busy ? 'Uploading…' : 'Save'} icon="cloud-upload-outline" onPress={save} loading={busy} disabled={!ready} />
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  field: { gap: space.xs },
  label: { fontSize: 14, fontWeight: '600', color: colors.ink },
  input: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.sm,
    paddingHorizontal: space.md,
    paddingVertical: 12,
    fontSize: 16,
    color: colors.ink,
  },
  fill: { flex: 1 },
  header: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm },
  back: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center', marginLeft: -space.sm },
  card: {
    gap: space.md,
    padding: space.lg,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.line,
  },
  cardTop: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  cardTitle: { flex: 1, gap: 2 },
  thumb: { width: 72, height: 72, borderRadius: radius.sm, backgroundColor: colors.line },
  missing: { fontSize: 13, color: colors.error },
  done: { fontSize: 13, color: colors.success, fontWeight: '600' },
  multiline: { minHeight: 80, textAlignVertical: 'top' },
  rights: { flexDirection: 'row', alignItems: 'flex-start', gap: space.md, paddingVertical: space.sm },
  rightsText: { flex: 1 },
});
